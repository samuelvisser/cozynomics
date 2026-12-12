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
    hass: HomeAssistant, services: Services
) -> None:
    from custom_components.cozynomics.night import flow_setpoint, is_night

    night = "schedule.night"
    general = {"night_entity": night}
    hass.states.async_set(night, "on")
    assert is_night(hass, general)
    hass.states.async_set(night, "off")
    assert not is_night(hass, general)
    hass.states.async_set(night, "unavailable")
    assert not is_night(hass, general)  # no reading: day
    assert not is_night(hass, {})  # no night entity: no night

    boiler = _boiler(night_flow_setpoint=40, full_blast_flow_setpoint=65)
    assert flow_setpoint(boiler, night=True, full_blast=False) == 40
    assert flow_setpoint(boiler, night=True, full_blast=True) == 65
    assert flow_setpoint(boiler, night=False, full_blast=True) == 65
    assert flow_setpoint(boiler, night=False, full_blast=False) == 55
    # Older installs without the setting: the default, 55 like the day.
    assert DEFAULT_BOILER["full_blast_flow_setpoint"] == 55

    hass.states.async_set(night, "on")
    coordinator = await _coordinator(
        hass, _room(radiator_entities=[VALVE]), boiler=boiler
    )
    coordinator._config.data["general"]["night_entity"] = night
    _thermostat(hass, 21)
    _room_temp(hass, 19.0)
    _valve(hass)
    _emma(hass)
    _flow(hass, 0)

    await _run(hass, coordinator)
    assert _values(services) == [40]


# -- Frost protection: cool water (room_mode.frost_flow_setpoint) ----------------------


def test_frost_flow_rises_in_a_hard_frost() -> None:
    from custom_components.cozynomics.room_mode import frost_flow_setpoint

    boiler = _boiler()
    assert frost_flow_setpoint(boiler, 5.0) == 35
    assert frost_flow_setpoint(boiler, -5.0) == 40
    assert frost_flow_setpoint(boiler, -15.0) == 45
    assert frost_flow_setpoint(boiler, None) == 45  # unknown: the safe side
    # Never above the normal flow temperature.
    assert frost_flow_setpoint(_boiler(flow_setpoint=30), -15.0) == 30


async def test_only_frost_protection_gets_cool_water(
    hass: HomeAssistant, services: Services
) -> None:
    from .test_decision_loop import THERMOSTAT

    coordinator = await _coordinator(hass, _room(radiator_entities=[VALVE]), boiler=_boiler())
    standby = DEFAULT_BOILER["valve_standby_temp"]
    hass.states.async_set(
        THERMOSTAT, "off", {"temperature": 20, "hvac_modes": ["off", "heat"], "min_temp": 7}
    )
    _room_temp(hass, standby - 1)  # too cold for frost protection
    _valve(hass)
    _emma(hass)
    _flow(hass, 0)

    await _run(hass, coordinator)  # frost protection turns the room on...
    assert services.to("climate.set_hvac_mode", THERMOSTAT) == [
        {"entity_id": THERMOSTAT, "hvac_mode": "heat"}
    ]
    # ...which the (mocked) thermostat now shows.
    hass.states.async_set(
        THERMOSTAT, "heat",
        {"temperature": standby + 2, "hvac_modes": ["off", "heat"], "min_temp": 7},
    )
    services.clear()
    await _run(hass, coordinator)
    assert coordinator.boiler_status.firing
    assert _values(services) == [45]  # no outside sensor: the hard-frost value

    # Someone turns the room up: the normal flow temperature.
    hass.states.async_set(
        THERMOSTAT, "heat", {"temperature": 21, "hvac_modes": ["off", "heat"], "min_temp": 7}
    )
    coordinator.room_thermostat_changed("room", None)
    services.clear()
    await _run(hass, coordinator)
    assert _values(services) == [55]
