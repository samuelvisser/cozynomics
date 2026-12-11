"""Auto levels 1/2/3 and the Full blast switch: temporary, like a car's."""

from __future__ import annotations

from datetime import timedelta

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import async_mock_service

from custom_components.cozynomics.auto_level import (
    OPTIONS,
    device_setpoint,
    from_option,
    has_levels,
    level,
)
from custom_components.cozynomics.schedule import EDGE_LOW, ScheduleHolds

from .test_decision_loop import (
    AC,
    VALVE,
    Services,
    _ac,
    _coordinator,
    _room,
    _room_temp,
    _run,
    _thermostat,
    _valve,
)
from .test_schedule import SCHEDULED, T0, WINDOW, _number, _setup


@pytest.fixture
def services(hass: HomeAssistant) -> Services:
    return Services(hass)


async def _heat(hass: HomeAssistant) -> None:
    await hass.services.async_call(
        "climate", "set_hvac_mode",
        {"entity_id": "climate.cozynomics_bedroom", "hvac_mode": "heat"}, blocking=True,
    )
    await hass.async_block_till_done()


def _at(hours: float):
    return T0 + timedelta(hours=hours)


def test_temporary_states_end_like_a_change_by_hand() -> None:
    holds = ScheduleHolds()
    holds.set_temporary("room", "auto_level", _at(1))
    holds.scheduled("room", {EDGE_LOW: 19}, _at(9), WINDOW)
    assert holds.ended == [("room", "auto_level")]

    holds.ended.clear()
    holds.set_temporary("room", "full_blast", _at(16.5))  # half an hour before
    holds.scheduled("room", {EDGE_LOW: 17}, _at(17), WINDOW)
    assert holds.ended == []  # carried through this block
    holds.scheduled("room", {EDGE_LOW: 15}, _at(23), WINDOW)
    assert holds.ended == [("room", "full_blast")]


def test_the_device_setpoint_per_level() -> None:
    gentle, normal, fast = level(1), level(2), level(3)
    assert device_setpoint(21, 18, True, gentle) == 19  # creeps up, a degree ahead
    assert device_setpoint(21, 20.5, True, gentle) == 21
    assert device_setpoint(21, 18, True, normal) == 21
    assert device_setpoint(21, 18, True, fast) == 23
    assert device_setpoint(21, 20.8, True, fast) == 21  # nearly there: no push
    assert device_setpoint(22, 26, False, gentle) == 25
    assert device_setpoint(22, 26, False, fast) == 20
    # The AC reads 1.5 °C warmer than the room: a degree past its own reading.
    assert device_setpoint(21, 18, True, gentle, own=19.5) == 20.5
    assert device_setpoint(21, 18, True, gentle, own=20.5) == 21  # never past the target


async def test_level_1_keeps_the_ac_gentle(hass: HomeAssistant, services: Services) -> None:
    coordinator = await _coordinator(hass, _room(ac_entities=[AC]))
    coordinator.auto_levels["room"] = 1
    _thermostat(hass, 21)
    _room_temp(hass, 18.0)
    _ac(hass)
    await _run(hass, coordinator)
    assert coordinator.room_decisions["room"].direction == "heat"
    assert services.to("climate.set_temperature", AC) == [{"entity_id": AC, "temperature": 19}]


async def test_levels_leave_the_radiators_alone(hass: HomeAssistant, services: Services) -> None:
    openings = []
    for value in (1, 2, 3):
        coordinator = await _coordinator(hass, _room(radiator_entities=[VALVE]))
        coordinator.auto_levels["room"] = value
        _thermostat(hass, 21)
        _room_temp(hass, 18.0)
        _valve(hass)
        await _run(hass, coordinator)
        decision = coordinator.room_decisions["room"]
        openings.append((decision.direction, decision.source, decision.helper_devices))
    assert openings[0] == openings[1] == openings[2]


async def test_level_3_brings_in_the_heaters_when_far_behind(
    hass: HomeAssistant, services: Services
) -> None:
    plug = "switch.room_heater_plug"
    turn_on = async_mock_service(hass, "switch", "turn_on")
    for value, helps in ((2, False), (3, True)):
        coordinator = await _coordinator(hass, _room(ac_entities=[AC], heater_entities=[plug]))
        coordinator.auto_levels["room"] = value
        _thermostat(hass, 21)
        _room_temp(hass, 18.0)
        _ac(hass)
        hass.states.async_set(plug, "off")
        await _run(hass, coordinator)
        decision = coordinator.room_decisions["room"]
        assert (plug in decision.helper_devices) is helps
    assert [call.data["entity_id"] for call in turn_on] == [plug]


async def test_level_3_pushes_the_ac_while_behind(
    hass: HomeAssistant, services: Services
) -> None:
    coordinator = await _coordinator(hass, _room(ac_entities=[AC]))
    coordinator.auto_levels["room"] = 3
    _thermostat(hass, 20)
    _room_temp(hass, 18.0)
    _ac(hass)
    await _run(hass, coordinator)
    assert services.to("climate.set_temperature", AC) == [{"entity_id": AC, "temperature": 22}]


async def test_select_and_switch_reset_at_the_schedule(hass: HomeAssistant) -> None:
    entry = await _setup(hass)  # the bedroom at 18 °C
    coordinator = entry.runtime_data.coordinator
    level = "select.cozynomics_bedroom_auto_level"
    blast = "switch.cozynomics_bedroom_full_blast"
    assert hass.states.get(level).state == "2 normal"
    assert hass.states.get(blast).state == "off"

    await _number(hass, SCHEDULED, 21)
    await _heat(hass)
    coordinator.schedule.room("bedroom").hold = None
    coordinator.schedule.room("bedroom").last_change = None
    await hass.services.async_call(
        "select", "select_option", {"entity_id": level, "option": "3 strong"}, blocking=True
    )
    await hass.services.async_call("switch", "turn_on", {"entity_id": blast}, blocking=True)
    await hass.async_block_till_done()
    assert coordinator.auto_levels["bedroom"] == 3
    assert hass.states.get(blast).state == "on"
    assert coordinator.room_decisions["bedroom"].full_blast == "heat"

    # Set just now, so the next schedule change carries them; the one after ends them.
    await _number(hass, SCHEDULED, 21.5)
    assert hass.states.get(level).state == "3 strong"
    coordinator.schedule.room("bedroom").last_change = None
    for temp in coordinator.schedule.room("bedroom").temporary.values():
        temp.since -= timedelta(hours=3)
    await _number(hass, SCHEDULED, 21)
    await hass.async_block_till_done()
    assert hass.states.get(level).state == "2 normal"
    assert hass.states.get(blast).state == "off"


async def test_the_switch_stops_within_a_degree(hass: HomeAssistant) -> None:
    entry = await _setup(hass)
    coordinator = entry.runtime_data.coordinator
    blast = "switch.cozynomics_bedroom_full_blast"
    await _number(hass, SCHEDULED, 21)
    await _heat(hass)
    await hass.services.async_call("switch", "turn_on", {"entity_id": blast}, blocking=True)
    await hass.async_block_till_done()
    assert hass.states.get(blast).state == "on"

    hass.states.async_set("sensor.bedroom_temperature", "20.0")  # within 1 °C of 21
    await coordinator.async_run_once()
    await hass.async_block_till_done()
    assert hass.states.get(blast).state == "off"
    assert coordinator.room_decisions["bedroom"].full_blast is None


async def test_the_switch_does_nothing_when_close_already(hass: HomeAssistant) -> None:
    entry = await _setup(hass)
    await _number(hass, SCHEDULED, 18.5)  # the room is at 18
    await _heat(hass)
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": "switch.cozynomics_bedroom_full_blast"}, blocking=True
    )
    await hass.async_block_till_done()
    assert hass.states.get("switch.cozynomics_bedroom_full_blast").state == "off"
    assert "bedroom" not in entry.runtime_data.coordinator.full_blasts


def test_options_read_well_and_old_spellings_still_work() -> None:
    assert OPTIONS == ["1 gentle", "2 normal", "3 strong"]
    assert from_option("1 gentle").level == 1
    assert from_option("3_fast").level == 3  # as spelled before 0.17
    assert from_option("3 fast").level == 3  # as named before 0.23
    assert from_option("3_strong").level == 3
    assert from_option("2").level == 2
    with pytest.raises(ValueError):
        from_option("4 warp")


def test_only_rooms_with_noisy_sources_have_levels() -> None:
    assert has_levels({"ac_unit_ids": ["clim3"]})
    assert has_levels({"heater_entities": ["switch.heater"]})
    assert not has_levels({"radiator_entities": ["climate.valve"], "ac_unit_ids": []})


async def test_the_room_thermostat_sets_the_level_as_its_fan_mode(hass: HomeAssistant) -> None:
    entry = await _setup(hass)
    coordinator = entry.runtime_data.coordinator
    thermostat = "climate.cozynomics_bedroom"
    attrs = hass.states.get(thermostat).attributes
    assert attrs["fan_modes"] == OPTIONS
    assert attrs["fan_mode"] == "2 normal"

    await hass.services.async_call(
        "climate", "set_fan_mode", {"entity_id": thermostat, "fan_mode": "3 strong"}, blocking=True
    )
    await hass.async_block_till_done()
    assert coordinator.auto_levels["bedroom"] == 3
    assert hass.states.get("select.cozynomics_bedroom_auto_level").state == "3 strong"
    assert hass.states.get(thermostat).attributes["fan_mode"] == "3 strong"

    # The select moves the thermostat along.
    await hass.services.async_call(
        "select", "select_option",
        {"entity_id": "select.cozynomics_bedroom_auto_level", "option": "1 gentle"},
        blocking=True,
    )
    await hass.async_block_till_done()
    assert hass.states.get(thermostat).attributes["fan_mode"] == "1 gentle"


# -- The level a schedule sets ----------------------------------------------------

LEVEL = "select.cozynomics_bedroom_auto_level"
SCHEDULED_LEVEL = "select.cozynomics_bedroom_scheduled_auto_level"


async def _select(hass: HomeAssistant, entity_id: str, option: str) -> None:
    await hass.services.async_call(
        "select", "select_option", {"entity_id": entity_id, "option": option}, blocking=True
    )
    await hass.async_block_till_done()


async def test_the_schedule_sets_the_level(hass: HomeAssistant) -> None:
    entry = await _setup(hass)
    coordinator = entry.runtime_data.coordinator
    assert hass.states.get(SCHEDULED_LEVEL) is not None
    await _select(hass, SCHEDULED_LEVEL, "1 gentle")
    assert hass.states.get(LEVEL).state == "1 gentle"
    assert coordinator.room_level("bedroom") == 1
    assert coordinator.auto_levels == {}  # the schedule's, not a hand change


async def test_a_level_set_by_hand_just_before_a_slot_holds_through_it(
    hass: HomeAssistant, freezer
) -> None:
    entry = await _setup(hass)
    coordinator = entry.runtime_data.coordinator
    await _select(hass, SCHEDULED_LEVEL, "1 gentle")

    freezer.tick(timedelta(hours=5))
    await _select(hass, LEVEL, "3 strong")  # by hand
    freezer.tick(timedelta(hours=1))  # within the window
    await _select(hass, SCHEDULED_LEVEL, "2 normal")
    assert hass.states.get(LEVEL).state == "3 strong"

    freezer.tick(timedelta(hours=8))
    await _select(hass, SCHEDULED_LEVEL, "1 gentle")
    assert hass.states.get(LEVEL).state == "1 gentle"
    assert coordinator.auto_levels == {}


async def test_a_level_set_by_hand_long_before_goes_back_to_the_schedules(
    hass: HomeAssistant, freezer
) -> None:
    entry = await _setup(hass)
    await _select(hass, SCHEDULED_LEVEL, "1 gentle")
    await _select(hass, LEVEL, "3 strong")
    freezer.tick(timedelta(hours=3))
    # A temperature slot ends it too, as before: back to the schedule's level, not 2.
    await _number(hass, SCHEDULED, 20)
    await entry.runtime_data.coordinator.async_run_once()
    await hass.async_block_till_done()
    assert hass.states.get(LEVEL).state == "1 gentle"


async def test_picking_the_schedules_level_by_hand_ends_the_hand_change(
    hass: HomeAssistant,
) -> None:
    entry = await _setup(hass)
    coordinator = entry.runtime_data.coordinator
    await _select(hass, SCHEDULED_LEVEL, "1 gentle")
    await _select(hass, LEVEL, "3 strong")
    await _select(hass, LEVEL, "1 gentle")
    assert coordinator.auto_levels == {}
    assert "auto_level" not in coordinator.schedule.room("bedroom").temporary


def test_a_level_and_temperatures_in_one_slot_are_one_change() -> None:
    holds = ScheduleHolds()
    holds.set_temporary("room", "auto_level", _at(16.5))
    holds.scheduled("room", {EDGE_LOW: 17}, _at(17), WINDOW)  # carries it
    # The level, written in the same slot a few seconds later: same answer.
    assert not holds.temporary_scheduled("room", "auto_level", _at(17) + timedelta(seconds=5), WINDOW)
    assert holds.ended == []
    # The next slot ends it.
    assert holds.temporary_scheduled("room", "auto_level", _at(20), WINDOW)
    assert holds.ended == [("room", "auto_level")]
