"""The room thermostat CozyNomics creates, as Home Assistant and HomeKit see it."""

from __future__ import annotations

from datetime import timedelta

from homeassistant.components.climate import ClimateEntityFeature, HVACAction
from homeassistant.config_entries import ConfigSubentryData
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.cozynomics.const import (
    DEFAULT_BOILER,
    DOMAIN,
    OPT_BOILER,
    OPT_GENERAL,
    SUBENTRY_ROOM,
)
from custom_components.cozynomics.migration import CONFIG_ENTRY_VERSION

THERMOSTAT = "climate.cozynomics_bedroom"
AC = "climate.bedroom_ac"
VALVE = "climate.bedroom_radiator_valve"


async def _setup(hass: HomeAssistant, **room: object) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=CONFIG_ENTRY_VERSION,
        unique_id=DOMAIN,
        options={OPT_GENERAL: {}, OPT_BOILER: dict(DEFAULT_BOILER)},
        subentries_data=[
            ConfigSubentryData(
                data={
                    "room_id": "bedroom",
                    "name": "Bedroom",
                    "current_temp_entity": "sensor.bedroom_temperature",
                    "ac_entities": [AC],
                    **room,
                },
                subentry_type=SUBENTRY_ROOM,
                title="Bedroom",
                unique_id="bedroom",
            )
        ],
    )
    entry.add_to_hass(hass)
    hass.states.async_set("sensor.bedroom_temperature", "18.0")
    hass.states.async_set(AC, "off", {"temperature": 20, "target_temp_step": 1})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_thermostat_gives_homekit_no_fan_or_swing(hass: HomeAssistant) -> None:
    """The HomeKit Bridge adds a fan to a thermostat whose fan modes include
    low/middle/medium/high, or auto with on. The room's fan modes are its
    auto levels ("1 gentle"...), none of those, so the Home app gets no fan."""
    await _setup(hass)
    state = hass.states.get(THERMOSTAT)
    features = ClimateEntityFeature(state.attributes["supported_features"])

    # A room with an AC has a heating and a cooling setpoint, like a
    # Plugwise Emma, and no single target next to it.
    assert ClimateEntityFeature.TARGET_TEMPERATURE_RANGE in features
    assert ClimateEntityFeature.TARGET_TEMPERATURE not in features
    assert ClimateEntityFeature.FAN_MODE in features
    homekit_fan_names = {"low", "middle", "medium", "high", "auto", "on", "off"}
    assert not homekit_fan_names & {mode.lower() for mode in state.attributes["fan_modes"]}
    for unwanted in (
        ClimateEntityFeature.SWING_MODE,
        ClimateEntityFeature.SWING_HORIZONTAL_MODE,
        ClimateEntityFeature.TARGET_HUMIDITY,
    ):
        assert unwanted not in features
    assert "swing_modes" not in state.attributes
    assert state.attributes["current_temperature"] == 18.0


async def test_setting_the_thermostat_routes_the_room_and_shows_heating(
    hass: HomeAssistant,
) -> None:
    """A change from the Home app takes effect right away, not at the next
    tick. (What the AC is then told is covered in test_decision_loop.py.)"""
    entry = await _setup(hass)
    assert hass.states.get(THERMOSTAT).attributes["hvac_action"] == HVACAction.OFF

    await hass.services.async_call(
        "climate",
        "set_temperature",
        {"entity_id": THERMOSTAT, "target_temp_low": 21, "target_temp_high": 25},
        blocking=True,
    )
    await hass.services.async_call(
        "climate", "set_hvac_mode", {"entity_id": THERMOSTAT, "hvac_mode": "heat"}, blocking=True
    )
    await hass.async_block_till_done()

    decision = entry.runtime_data.coordinator.room_decisions["bedroom"]
    assert (decision.source, decision.direction) == ("ac", "heat")
    assert hass.states.get(THERMOSTAT).attributes["hvac_action"] == HVACAction.HEATING


async def test_thermostat_takes_a_heat_cool_range(hass: HomeAssistant) -> None:
    await _setup(hass)
    state = hass.states.get(THERMOSTAT)
    assert "heat_cool" in state.attributes["hvac_modes"]
    assert ClimateEntityFeature.TARGET_TEMPERATURE_RANGE in ClimateEntityFeature(
        state.attributes["supported_features"]
    )

    await hass.services.async_call(
        "climate",
        "set_temperature",
        {
            "entity_id": THERMOSTAT,
            "hvac_mode": "heat_cool",
            "target_temp_low": 19,
            "target_temp_high": 24,
        },
        blocking=True,
    )
    await hass.async_block_till_done()

    state = hass.states.get(THERMOSTAT)
    assert state.state == "heat_cool"
    assert (state.attributes["target_temp_low"], state.attributes["target_temp_high"]) == (19, 24)


async def test_heat_mode_heats_to_the_low_setpoint_only(hass: HomeAssistant) -> None:
    entry = await _setup(hass)
    hass.states.async_set("sensor.bedroom_temperature", "27.0")
    await hass.services.async_call(
        "climate",
        "set_temperature",
        {"entity_id": THERMOSTAT, "hvac_mode": "heat", "target_temp_low": 20, "target_temp_high": 25},
        blocking=True,
    )
    await hass.async_block_till_done()

    # 27 °C is above the cooling setpoint, but the mode is Heat: no cooling.
    decision = entry.runtime_data.coordinator.room_decisions["bedroom"]
    assert decision.direction is None


async def _select_heat_source(hass: HomeAssistant, option: str) -> None:
    await hass.services.async_call(
        "select",
        "select_option",
        {"entity_id": "select.cozynomics_heat_source", "option": option},
        blocking=True,
    )
    await hass.async_block_till_done()


async def _set_preset(hass: HomeAssistant, preset: str) -> None:
    await hass.services.async_call(
        "climate",
        "set_preset_mode",
        {"entity_id": THERMOSTAT, "preset_mode": preset},
        blocking=True,
    )
    await hass.async_block_till_done()


async def test_room_source_follows_the_house_heat_source(hass: HomeAssistant, freezer) -> None:
    """AC only or boiler only shows on every room's source preset; a change
    to it shows for a moment, then goes back. Back on auto, the room's own
    choice returns."""
    hass.states.async_set(VALVE, "heat", {"temperature": 7})
    await _setup(hass, radiator_entities=[VALVE])
    await _set_preset(hass, "boiler")
    assert hass.states.get(THERMOSTAT).attributes["preset_mode"] == "boiler"

    await _select_heat_source(hass, "ac_only")
    state = hass.states.get(THERMOSTAT)
    assert state.attributes["preset_mode"] == "ac"
    assert state.attributes["room_preset_mode"] == "boiler"

    # A change by hand shows, then goes back; the room's choice is unchanged.
    await _set_preset(hass, "auto")
    assert hass.states.get(THERMOSTAT).attributes["preset_mode"] == "auto"
    later = dt_util.utcnow() + timedelta(seconds=2)
    freezer.move_to(later)
    async_fire_time_changed(hass, later)
    await hass.async_block_till_done()
    state = hass.states.get(THERMOSTAT)
    assert state.attributes["preset_mode"] == "ac"
    assert state.attributes["room_preset_mode"] == "boiler"

    await _select_heat_source(hass, "auto")
    assert hass.states.get(THERMOSTAT).attributes["preset_mode"] == "boiler"


async def test_room_without_the_house_source_keeps_its_own(hass: HomeAssistant) -> None:
    """A room with no radiator can't show boiler: it keeps its own choice,
    which still can't be changed while the house decides."""
    await _setup(hass)
    await _set_preset(hass, "ac")
    await _select_heat_source(hass, "boiler_only")
    assert hass.states.get(THERMOSTAT).attributes["preset_mode"] == "ac"
    await _set_preset(hass, "auto")
    assert hass.states.get(THERMOSTAT).attributes["room_preset_mode"] == "ac"
