"""Boiler demand as a flow temperature (Plugwise External Control)."""

from __future__ import annotations

from datetime import timedelta

import pytest
from homeassistant.core import HomeAssistant

from custom_components.cozynomics.const import (
    BOILER_DEMAND_FLOW_SETPOINT,
    BOILER_DEMAND_THERMOSTAT_SETPOINT,
    DEFAULT_BOILER,
)

from .test_decision_loop import (
    EMMA,
    VALVE,
    Services,
    _coordinator,
    _emma,
    _room,
    _room_temp,
    _run,
    _thermostat,
    _valve,
)

FLOW = "number.living_room_thermostat_external_heat_demand"


@pytest.fixture
def services(hass: HomeAssistant) -> Services:
    return Services(hass)


def _boiler(**overrides) -> dict:
    return {
        **DEFAULT_BOILER,
        "enabled": True,
        "climate_entity": EMMA,
        "flow_entity": FLOW,
        "demand_strategy": BOILER_DEMAND_FLOW_SETPOINT,
        "flow_setpoint": 55,
        # The same as by day, so these tests don't depend on the clock.
        "night_flow_setpoint": 55,
        "min_on_minutes": 10,
        "min_off_minutes": 10,
        **overrides,
    }


def _flow(hass: HomeAssistant, value: float) -> None:
    hass.states.async_set(FLOW, str(value), {"min": 0, "max": 90})


def _values(services: Services) -> list[float]:
    return [c["value"] for c in services.to("number.set_value", FLOW)]


async def test_flow_temperature_while_rooms_need_heat(
    hass: HomeAssistant, services: Services, freezer
) -> None:
    coordinator = await _coordinator(hass, _room(radiator_entities=[VALVE]), boiler=_boiler())
    _thermostat(hass, 21)
    _room_temp(hass, 19.0)
    _valve(hass)
    _emma(hass)
    _flow(hass, 0)

    await _run(hass, coordinator)
    assert _values(services) == [55]
    assert coordinator.boiler_status.firing
    # The Emma's own setpoint is left alone.
    assert services.to("climate.set_temperature", EMMA) == []

    # Unchanged and recent: not rewritten every cycle...
    _flow(hass, 55)
    services.clear()
    await _run(hass, coordinator)
    assert _values(services) == []
    # ...but well within the device's timeout.
    freezer.tick(timedelta(seconds=301))
    await _run(hass, coordinator)
    assert _values(services) == [55]

    # The room is warm, but the burner keeps its minimum on time.
    _room_temp(hass, 21.0)
    services.clear()
    await _run(hass, coordinator)
    assert _values(services) == []
    assert coordinator.boiler_status.firing

    freezer.tick(timedelta(minutes=10))
    await _run(hass, coordinator)
    assert _values(services) == [0]
    assert not coordinator.boiler_status.firing

    # Cold again within the minimum off time: wait.
    _flow(hass, 0)
    _room_temp(hass, 19.0)
    services.clear()
    freezer.tick(timedelta(minutes=2))
    await _run(hass, coordinator)
    assert _values(services) == []
    freezer.tick(timedelta(minutes=9))
    await _run(hass, coordinator)
    assert _values(services) == [55]


async def test_switching_strategy_gives_the_thermostat_its_setpoint_back(
    hass: HomeAssistant, services: Services
) -> None:
    room = _room(radiator_entities=[VALVE])
    coordinator = await _coordinator(
        hass, room, boiler={**_boiler(), "demand_strategy": BOILER_DEMAND_THERMOSTAT_SETPOINT}
    )
    _thermostat(hass, 21)
    _room_temp(hass, 19.0)
    _valve(hass)
    _emma(hass, own=20.0, target=19.0)
    _flow(hass, 0)
    await _run(hass, coordinator)
    assert services.to("climate.set_temperature", EMMA) == [{"entity_id": EMMA, "temperature": 21.5}]

    _emma(hass, own=20.0, target=21.5)
    coordinator._config._data["boiler"] = {**coordinator._config.data["boiler"], **_boiler()}
    services.clear()
    await _run(hass, coordinator)
    assert services.to("climate.set_temperature", EMMA) == [{"entity_id": EMMA, "temperature": 19.0}]
    assert _values(services) == [55]


async def test_cooler_water_at_night_except_on_full_blast(
    hass: HomeAssistant, services: Services, freezer
) -> None:
    from homeassistant.util import dt as dt_util

    from custom_components.cozynomics.night import flow_setpoint, is_night

    general = {"night_start": "23:00:00", "night_end": "08:00:00"}
    local = dt_util.get_default_time_zone()
    late = dt_util.now().replace(hour=23, minute=30, tzinfo=local)
    early = late.replace(hour=7, minute=59)
    day = late.replace(hour=8, minute=0)
    assert is_night(general, late) and is_night(general, early) and not is_night(general, day)
    assert not is_night({"night_start": "23:00", "night_end": "23:00"}, late)  # no night
    assert is_night({"night_start": "01:00", "night_end": "05:00"}, late.replace(hour=2))

    boiler = _boiler(night_flow_setpoint=40)
    assert flow_setpoint(boiler, general, full_blast=False, now=late) == 40
    assert flow_setpoint(boiler, general, full_blast=True, now=late) == 55
    assert flow_setpoint(boiler, general, full_blast=False, now=day) == 55

    freezer.move_to(late)
    coordinator = await _coordinator(
        hass, _room(radiator_entities=[VALVE]), boiler=boiler
    )
    _thermostat(hass, 21)
    _room_temp(hass, 19.0)
    _valve(hass)
    _emma(hass)
    _flow(hass, 0)

    await _run(hass, coordinator)
    assert _values(services) == [40]
