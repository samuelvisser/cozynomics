"""Schedules versus changes by hand, and presets."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

import pytest

from homeassistant.config_entries import ConfigSubentryData
from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import ServiceValidationError
from pytest_homeassistant_custom_component.common import MockConfigEntry, mock_restore_cache

from custom_components.cozynomics.const import (
    DEFAULT_BOILER,
    DOMAIN,
    OPT_BOILER,
    OPT_GENERAL,
    SUBENTRY_ROOM,
)
from custom_components.cozynomics.migration import CONFIG_ENTRY_VERSION
from custom_components.cozynomics.schedule import EDGE_LOW, ScheduleHolds

WINDOW = timedelta(hours=2)
T0 = datetime(2026, 12, 2, 8, 0)

THERMOSTAT = "climate.cozynomics_bedroom"
SCHEDULED = "number.cozynomics_bedroom_scheduled_temperature"
SCHEDULED_COOL = "number.cozynomics_bedroom_scheduled_cooling_temperature"
PRESET = "select.cozynomics_bedroom_scheduled_preset"
AC = "climate.bedroom_ac"
PAUSE = "switch.cozynomics_pause_schedules"
AWAY = "input_boolean.away"


def _at(hours: float) -> datetime:
    return T0 + timedelta(hours=hours)


# -- The rule itself -------------------------------------------------------------------


def test_a_hand_change_holds_until_the_next_schedule_change() -> None:
    holds = ScheduleHolds()
    assert holds.scheduled("room", {EDGE_LOW: 19}, _at(0), WINDOW)
    holds.manual_change("room", _at(1))  # 21 by hand at 09:00
    assert holds.scheduled("room", {EDGE_LOW: 17}, _at(9), WINDOW)  # 17:00: schedule wins
    assert holds.hold("room") is None


def test_a_hand_change_just_before_a_schedule_change_holds_one_block_longer() -> None:
    holds = ScheduleHolds()
    holds.manual_change("room", _at(8))  # 16:00, an hour before the 17:00 change
    assert not holds.scheduled("room", {EDGE_LOW: 17}, _at(9), WINDOW)
    assert holds.hold("room").carried
    assert holds.scheduled("room", {EDGE_LOW: 15}, _at(15), WINDOW)  # 23:00 ends it
    assert holds.hold("room") is None


def test_heating_and_cooling_written_together_are_one_change() -> None:
    holds = ScheduleHolds()
    holds.manual_change("room", _at(8))
    assert not holds.scheduled("room", {EDGE_LOW: 17}, _at(9), WINDOW)
    # The cooling setpoint of the same slot, a moment later: held back too.
    assert not holds.scheduled("room", {"high": 26}, _at(9) + timedelta(seconds=2), WINDOW)
    assert holds.hold("room") is not None


def test_no_window_means_the_next_change_always_wins() -> None:
    holds = ScheduleHolds()
    holds.manual_change("room", _at(8.9))
    assert holds.scheduled("room", {EDGE_LOW: 17}, _at(9), timedelta(0))


# -- In Home Assistant -----------------------------------------------------------------


async def _setup(hass: HomeAssistant, **general: Any) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=CONFIG_ENTRY_VERSION,
        unique_id=DOMAIN,
        options={OPT_GENERAL: general, OPT_BOILER: dict(DEFAULT_BOILER)},
        subentries_data=[
            ConfigSubentryData(
                data={
                    "room_id": "bedroom",
                    "name": "Bedroom",
                    "current_temp_entity": "sensor.bedroom_temperature",
                    "ac_entities": [AC],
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


async def _number(hass: HomeAssistant, entity_id: str, value: float) -> None:
    await hass.services.async_call(
        "number", "set_value", {"entity_id": entity_id, "value": value}, blocking=True
    )
    await hass.async_block_till_done()


def _range(hass: HomeAssistant) -> tuple[float, float]:
    attrs = hass.states.get(THERMOSTAT).attributes
    return attrs["target_temp_low"], attrs["target_temp_high"]


async def test_the_schedule_sets_the_room_unless_held_by_hand(hass: HomeAssistant) -> None:
    entry = await _setup(hass)
    coordinator = entry.runtime_data.coordinator
    assert hass.states.get(SCHEDULED) and hass.states.get(SCHEDULED_COOL)

    await _number(hass, SCHEDULED, 20.5)
    assert _range(hass)[0] == 20.5

    # Set by hand (the Home app), then the schedule changes within the window.
    await hass.services.async_call(
        "climate", "set_temperature",
        {"entity_id": THERMOSTAT, "target_temp_low": 22, "target_temp_high": 25},
        blocking=True,
    )
    await hass.async_block_till_done()
    coordinator.schedule.room("bedroom").last_change = None  # a new slot, not the same one
    await _number(hass, SCHEDULED, 17)
    assert _range(hass)[0] == 22  # held through this block
    assert coordinator.room_decisions["bedroom"].schedule_hold

    coordinator.schedule.room("bedroom").last_change = None
    await _number(hass, SCHEDULED, 18)
    assert _range(hass)[0] == 18  # the change after ends it


async def test_a_preset_sets_its_temperatures(hass: HomeAssistant) -> None:
    await _setup(hass)
    assert hass.states.get(PRESET).attributes["options"] == [
        "Comfort", "Eco", "Sleep", "Frost protection", "Off", "No schedule"
    ]
    assert hass.states.get("number.cozynomics_bedroom_eco_temperature").state == "17.0"

    await hass.services.async_call(
        "select", "select_option", {"entity_id": PRESET, "option": "Eco"}, blocking=True
    )
    await hass.async_block_till_done()
    assert _range(hass) == (17, 27)
    assert hass.states.get(SCHEDULED).state == "17.0"

    # Changing Eco while the room is on it moves the room along.
    await _number(hass, "number.cozynomics_bedroom_eco_temperature", 16.5)
    assert _range(hass)[0] == 16.5


async def _switch(hass: HomeAssistant, on: bool) -> None:
    await hass.services.async_call(
        "switch", "turn_on" if on else "turn_off", {"entity_id": PAUSE}, blocking=True
    )
    await hass.async_block_till_done()


async def _heat(hass: HomeAssistant) -> None:
    await hass.services.async_call(
        "climate", "set_hvac_mode", {"entity_id": THERMOSTAT, "hvac_mode": "heat"}, blocking=True
    )
    await hass.async_block_till_done()


async def test_pausing_holds_the_schedule_until_it_ends(hass: HomeAssistant) -> None:
    await _setup(hass)
    await _number(hass, SCHEDULED, 20)
    await _switch(hass, True)
    assert hass.states.get(PAUSE).state == "on"
    await _number(hass, SCHEDULED, 21)
    assert _range(hass)[0] == 20
    await _switch(hass, False)
    assert _range(hass)[0] == 21


async def test_a_room_switched_off_while_paused_stays_off(hass: HomeAssistant) -> None:
    """Switching the rooms off (an Away scene) holds while schedules are
    paused; when the pause ends, a room the schedule wants warm comes back
    on at its current scheduled temperature."""
    await _setup(hass)
    await _heat(hass)
    await _number(hass, SCHEDULED, 20)
    await _switch(hass, True)
    await hass.services.async_call(
        "climate", "set_hvac_mode", {"entity_id": THERMOSTAT, "hvac_mode": "off"}, blocking=True
    )
    await _number(hass, SCHEDULED, 21)
    assert hass.states.get(THERMOSTAT).state == "off"

    await _switch(hass, False)
    state = hass.states.get(THERMOSTAT)
    assert state.state == "heat"
    assert state.attributes["target_temp_low"] == 21


async def _preset(hass: HomeAssistant, option: str) -> None:
    await hass.services.async_call(
        "select", "select_option", {"entity_id": PRESET, "option": option}, blocking=True
    )
    await hass.async_block_till_done()


def test_no_schedule_forgets_what_the_schedule_asked() -> None:
    holds = ScheduleHolds()
    holds.scheduled("room", {EDGE_LOW: 19}, _at(0), WINDOW)
    holds.manual_change("room", _at(1))
    holds.unschedule("room", "No schedule")
    assert holds.hold("room") is None
    assert holds.release_all() == {}


async def test_no_schedule_keeps_the_room_as_it_is(hass: HomeAssistant) -> None:
    """A "No schedule" slot (the bedroom by day) leaves the room's mode and
    target alone and stops scheduling it: the scheduled temperature goes
    blank, and the room doesn't follow the earlier slot when a pause ends."""
    entry = await _setup(hass)
    holds = entry.runtime_data.coordinator.schedule
    await _number(hass, SCHEDULED, 20.5)
    holds.room("bedroom").last_change = None  # a new slot
    await _preset(hass, "No schedule")
    assert _range(hass)[0] == 20.5
    assert hass.states.get(THERMOSTAT).state != "off"
    assert hass.states.get(SCHEDULED).state == "unknown"
    assert hass.states.get(PRESET).state == "No schedule"

    # The next slot that sets something schedules the room again.
    holds.room("bedroom").last_change = None
    await _number(hass, SCHEDULED, 19.5)
    assert _range(hass)[0] == 19.5
    assert hass.states.get(PRESET).state == "unknown"
    holds.room("bedroom").last_change = None
    await _preset(hass, "No schedule")

    # Someone switches the room off by day; Away comes and goes.
    await hass.services.async_call(
        "climate", "set_hvac_mode", {"entity_id": THERMOSTAT, "hvac_mode": "off"}, blocking=True
    )
    await hass.async_block_till_done()
    await _switch(hass, True)
    await _switch(hass, False)
    assert hass.states.get(THERMOSTAT).state == "off"


async def test_a_room_switched_off_by_the_schedule_before_a_pause_stays_off(
    hass: HomeAssistant,
) -> None:
    """The schedule's latest slot is an off mode, picked before the pause
    began: when the pause ends the room stays off, rather than taking the
    temperature of the slot before it."""
    entry = await _setup(hass)
    await _heat(hass)
    await _number(hass, SCHEDULED, 20)
    entry.runtime_data.coordinator.schedule.room("bedroom").last_change = None  # a new slot
    await _preset(hass, "Frost protection")
    assert hass.states.get(THERMOSTAT).state == "off"

    await _switch(hass, True)
    await _switch(hass, False)
    assert hass.states.get(THERMOSTAT).state == "off"
    assert hass.states.get("select.cozynomics_bedroom_room_mode").state == "frost_protection"


async def test_an_off_slot_is_remembered_across_a_restart(hass: HomeAssistant) -> None:
    """After a restart the scheduled preset is restored; an off one still
    keeps the room off when a pause ends."""
    mock_restore_cache(hass, [State(PRESET, "Frost protection"), State(SCHEDULED, "20.0")])
    entry = await _setup(hass)
    assert entry.runtime_data.coordinator.schedule.room("bedroom").scheduled_off

    await _switch(hass, True)
    await _switch(hass, False)
    assert hass.states.get(THERMOSTAT).state == "off"


async def test_a_flag_pauses_schedules_and_keeps_them_paused(hass: HomeAssistant) -> None:
    hass.states.async_set(AWAY, "off")
    await _setup(hass, schedule_pause_entities=[AWAY])
    await _number(hass, SCHEDULED, 20)
    assert hass.states.get(PAUSE).state == "off"

    hass.states.async_set(AWAY, "on")
    await hass.async_block_till_done()
    assert hass.states.get(PAUSE).state == "on"
    assert hass.states.get(PAUSE).attributes["paused_by"] == [AWAY]
    await _number(hass, SCHEDULED, 21)
    assert _range(hass)[0] == 20

    # Can't resume by hand while the flag is on.
    with pytest.raises(ServiceValidationError):
        await _switch(hass, False)
    hass.states.async_set(AWAY, "unavailable")  # a restart: still paused
    await hass.async_block_till_done()
    assert hass.states.get(PAUSE).state == "on"

    hass.states.async_set(AWAY, "off")
    await hass.async_block_till_done()
    assert hass.states.get(PAUSE).state == "off"
    assert _range(hass)[0] == 21


async def test_a_pause_by_hand_outlasts_the_flag(hass: HomeAssistant) -> None:
    hass.states.async_set(AWAY, "off")
    await _setup(hass, schedule_pause_entities=[AWAY])
    await _number(hass, SCHEDULED, 20)
    await _switch(hass, True)
    hass.states.async_set(AWAY, "on")
    await hass.async_block_till_done()
    hass.states.async_set(AWAY, "off")
    await hass.async_block_till_done()

    assert hass.states.get(PAUSE).state == "on"
    await _number(hass, SCHEDULED, 21)
    assert _range(hass)[0] == 20
    await _switch(hass, False)
    assert _range(hass)[0] == 21


async def test_a_device_set_by_hand_holds_like_the_thermostat(hass: HomeAssistant) -> None:
    """The AC's remote (or a valve's knob) counts as a change by hand: the
    room follows the device, which alone serves it until the schedule
    takes over again."""
    entry = await _setup(hass)
    coordinator = entry.runtime_data.coordinator
    await _number(hass, SCHEDULED, 19)

    # The IR remote: the AC reports heat at 23 under a context of its own.
    hass.states.async_set(AC, "heat", {"temperature": 23, "target_temp_step": 1})
    await hass.async_block_till_done()
    assert coordinator.overrides["bedroom"].device == AC
    assert _range(hass)[0] == 23

    coordinator.schedule.room("bedroom").last_change = None
    await _number(hass, SCHEDULED, 17)  # within the window: still the AC
    assert coordinator.overrides["bedroom"].device == AC
    assert _range(hass)[0] == 23

    coordinator.schedule.room("bedroom").last_change = None
    await _number(hass, SCHEDULED, 18)
    assert "bedroom" not in coordinator.overrides
    assert _range(hass)[0] == 18


async def test_status_says_off_not_unavailable(hass: HomeAssistant) -> None:
    entry = await _setup(hass)
    coordinator = entry.runtime_data.coordinator
    await coordinator.async_run_once()
    await hass.async_block_till_done()
    assert hass.states.get("sensor.bedroom_status").state == "off"  # thermostat off
    # Off on the thermostat is frost protection by default (room_mode.py).
    assert hass.states.get("sensor.bedroom_reasoning").state.startswith("frost protection")
