"""While a room on full blast makes the boiler's water hotter, the other
rooms take less of it (night.hot_water_share, coordinator._spare_hot_water)."""

from __future__ import annotations

from typing import Any

import pytest
from homeassistant.core import HomeAssistant

from custom_components.cozynomics.const import (
    BOILER_DEMAND_FLOW_SETPOINT,
    DEFAULT_BOILER,
)
from custom_components.cozynomics.drivers import spared_opening
from custom_components.cozynomics.night import hot_water_share

from .test_decision_loop import (
    AC,
    EMMA,
    VALVE,
    VALVE_OPENING,
    Services,
    _ac,
    _coordinator,
    _emma,
    _register_trvzb,
    _room,
    _room_temp,
    _run,
    _thermostat,
    _valve,
)

FLOW = "number.living_room_thermostat_external_heat_demand"
NIGHT = "input_boolean.night"
OTHER_THERMOSTAT = "climate.other_thermostat"
OTHER_SENSOR = "sensor.other_temperature"
OTHER_VALVE = "climate.other_valve"


@pytest.fixture
def services(hass: HomeAssistant) -> Services:
    return Services(hass)


def _boiler(**overrides: Any) -> dict[str, Any]:
    return {
        **DEFAULT_BOILER,
        "enabled": True,
        "climate_entity": EMMA,
        "flow_entity": FLOW,
        "demand_strategy": BOILER_DEMAND_FLOW_SETPOINT,
        "valve_control": "position",
        "flow_setpoint": 55,
        "night_flow_setpoint": 40,
        "full_blast_flow_setpoint": 55,
        **overrides,
    }


def test_share_follows_how_much_hotter_the_water_is() -> None:
    boiler = _boiler()
    # Night: 40 °C water usually, 55 °C on full blast; a room heating to 18 °C.
    assert hot_water_share(boiler, night=True, target=18) == pytest.approx(22 / 37)
    # By day the water is no hotter than usual: nothing to spare.
    assert hot_water_share(boiler, night=False, target=18) is None
    assert hot_water_share({**boiler, "full_blast_flow_setpoint": 65}, night=False, target=18) == (
        pytest.approx(37 / 47)
    )
    assert hot_water_share({**boiler, "full_blast_spare_rooms": False}, night=True, target=18) is None
    # Without a flow temperature CozyNomics sets, the water's heat is unknown.
    assert hot_water_share({**boiler, "demand_strategy": "hvac_mode"}, night=True, target=18) is None


def test_spared_opening_rounds_and_keeps_the_minimum() -> None:
    boiler = {"valve_min_opening": 20}
    assert spared_opening(100, 22 / 37, boiler) == 60
    assert spared_opening(30, 22 / 37, boiler) == 20
    assert spared_opening(100, None, boiler) == 100
    assert spared_opening(0, 0.5, boiler) == 0


async def _house(hass: HomeAssistant, **room: Any):
    _register_trvzb(hass, position=True)
    coordinator = await _coordinator(
        hass,
        _room(radiator_entities=[VALVE], **room),
        _room(
            room_id="other",
            name="Other",
            thermostat_entity=OTHER_THERMOSTAT,
            current_temp_entity=OTHER_SENSOR,
            radiator_entities=[OTHER_VALVE],
        ),
        boiler=_boiler(),
    )
    coordinator._config.data["general"]["night_entity"] = NIGHT
    hass.states.async_set(NIGHT, "on")
    hass.states.async_set(FLOW, "0", {"min": 0, "max": 90})
    _thermostat(hass, 18)
    _room_temp(hass, 16.0)
    _valve(hass)
    _emma(hass, own=20.0)
    hass.states.async_set(OTHER_THERMOSTAT, "auto", {"temperature": 21})
    hass.states.async_set(OTHER_SENSOR, "18.0")
    hass.states.async_set(
        OTHER_VALVE, "heat", {"temperature": 12, "hvac_action": "idle", "min_temp": 4, "max_temp": 35}
    )
    return coordinator


async def test_a_radiator_only_room_opens_less(hass: HomeAssistant, services: Services) -> None:
    coordinator = await _house(hass)
    await _run(hass, coordinator)
    # Two degrees short: fully open as usual.
    assert coordinator.room_decisions["room"].hot_water_share is None

    await coordinator.async_set_full_blast("other", True)
    services.clear()
    await _run(hass, coordinator)

    decision = coordinator.room_decisions["room"]
    assert decision.source == "boiler"
    assert decision.hot_water_share == pytest.approx(22 / 37)
    assert services.to("number.set_value", VALVE_OPENING) == [
        {"entity_id": VALVE_OPENING, "value": 60.0}
    ]
    assert [c["value"] for c in services.to("number.set_value", FLOW)][-1] == 55


async def test_a_room_with_an_ac_closes_its_radiators(
    hass: HomeAssistant, services: Services
) -> None:
    coordinator = await _house(hass, ac_entities=[AC])
    _ac(hass)
    await _run(hass, coordinator)
    assert coordinator.room_decisions["room"].radiator_assist

    await coordinator.async_set_full_blast("other", True)
    await _run(hass, coordinator)

    decision = coordinator.room_decisions["room"]
    assert decision.source == "ac"
    assert decision.radiator_assist is None
    assert coordinator._drivers.valve_openings[VALVE] == 0.0
    assert "room" not in coordinator.boiler_status.room_ids


async def test_by_day_a_radiator_only_room_is_left_alone(
    hass: HomeAssistant, services: Services
) -> None:
    coordinator = await _house(hass)
    hass.states.async_set(NIGHT, "off")  # day: 55 °C water either way
    await coordinator.async_set_full_blast("other", True)
    await _run(hass, coordinator)

    decision = coordinator.room_decisions["room"]
    assert decision.source == "boiler"
    assert decision.hot_water_share is None


async def test_by_day_a_room_with_an_ac_still_closes_its_radiators(
    hass: HomeAssistant, services: Services
) -> None:
    coordinator = await _house(hass, ac_entities=[AC])
    _ac(hass)
    hass.states.async_set(NIGHT, "off")
    await coordinator.async_set_full_blast("other", True)
    await _run(hass, coordinator)
    assert coordinator.room_decisions["room"].source == "ac"
    assert coordinator.room_decisions["room"].radiator_assist is None
