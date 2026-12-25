"""Changes by hand survive a restart (hand_memory.py)."""

from __future__ import annotations

from datetime import timedelta

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.cozynomics.full_blast import FullBlast
from custom_components.cozynomics.hand_memory import (
    full_blast_from_dict,
    full_blast_to_dict,
    hold_from_dict,
    hold_to_dict,
    override_from_dict,
    override_to_dict,
)
from custom_components.cozynomics.overrides import ManualOverride
from custom_components.cozynomics.schedule import ManualHold

from .test_decision_loop import (
    AC,
    THERMOSTAT,
    Services,
    _ac,
    _coordinator,
    _room,
    _room_temp,
    _run,
)


@pytest.fixture
def services(hass: HomeAssistant) -> Services:
    return Services(hass)


def test_overrides_and_holds_round_trip() -> None:
    now = dt_util.utcnow()
    helper = ManualOverride("room", "climate.b", "ac", "heat", 21.0, now, helping=False)
    override = ManualOverride("room", "climate.a", "valve", "off", None, now, helpers=[helper])
    assert override_from_dict(override_to_dict(override)) == override
    hold = ManualHold(since=now, carried=True, carried_at=now)
    assert hold_from_dict(hold_to_dict(hold)) == hold
    assert override_from_dict({"room_id": "room"}) is None
    blast = FullBlast("heat", now, manual=True, until=12.5)
    assert full_blast_from_dict(full_blast_to_dict(blast)) == blast
    assert full_blast_from_dict({"direction": "sideways", "since": now.isoformat()}) is None


async def test_full_blast_and_the_auto_level_stay_after_a_restart(
    hass: HomeAssistant, services: Services, freezer
) -> None:
    room = _room(ac_entities=[AC])
    coordinator = await _coordinator(hass, room)
    hass.states.async_set(THERMOSTAT, "heat", {"temperature": 21, "hvac_modes": ["off", "heat"]})
    _room_temp(hass, 17.0)
    _ac(hass, "heat", 21)
    await _run(hass, coordinator)
    await coordinator.async_set_full_blast("room", True)
    await coordinator.async_set_auto_level("room", 3)
    assert coordinator.full_blasts["room"].manual
    await hass.async_block_till_done()
    freezer.tick(timedelta(seconds=10))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()

    restarted = await _coordinator(hass, room)
    await _run(hass, restarted)
    assert restarted.full_blasts["room"].manual
    assert restarted.room_decisions["room"].full_blast == "heat"
    assert restarted.auto_levels["room"] == 3


async def test_an_ac_switched_off_by_hand_stays_off_after_a_restart(
    hass: HomeAssistant, services: Services
) -> None:
    room = _room(ac_entities=[AC])
    coordinator = await _coordinator(hass, room)
    hass.states.async_set(THERMOSTAT, "heat", {"temperature": 23, "hvac_modes": ["off", "heat"]})
    _room_temp(hass, 18.0)
    _ac(hass, "heat", 23)
    await _run(hass, coordinator)

    _ac(hass, "off", 23)  # the remote
    await hass.async_block_till_done()
    await _run(hass, coordinator)
    assert coordinator.overrides["room"].mode == "off"
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=10))
    await hass.async_block_till_done()

    # Home Assistant restarts: a new coordinator, the room still on heat.
    restarted = await _coordinator(hass, room)
    services.clear()
    await _run(hass, restarted)
    assert restarted.overrides["room"].mode == "off"
    assert restarted.schedule.hold("room") is not None
    assert "switched off by hand" in restarted.room_decisions["room"].reason
    assert services.to("climate.set_hvac_mode", AC) == []


async def _blast_carried_through_a_change(hass: HomeAssistant, freezer):
    """A room put on full blast and set to 22 by hand just before its
    schedule's 19, then Home Assistant restarts."""
    room = _room(ac_entities=[AC])
    coordinator = await _coordinator(hass, room)
    hass.states.async_set(THERMOSTAT, "heat", {"temperature": 22, "hvac_modes": ["off", "heat"]})
    _room_temp(hass, 18.0)
    _ac(hass, "heat", 22)
    await _run(hass, coordinator)
    await coordinator.async_set_full_blast("room", True)
    freezer.tick(timedelta(minutes=10))
    await coordinator.async_scheduled_targets("room", {"low": 19.0})  # carried through
    assert "room" in coordinator.full_blasts
    await hass.async_block_till_done()
    freezer.tick(timedelta(seconds=10))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    freezer.tick(timedelta(minutes=4))  # a restart takes minutes
    return room, await _coordinator(hass, room)


async def test_a_schedule_replaying_its_slot_after_a_restart_is_no_new_change(
    hass: HomeAssistant, services: Services, freezer
) -> None:
    _, restarted = await _blast_carried_through_a_change(hass, freezer)
    # The Scheduler writes its current slot again at startup.
    await restarted.async_scheduled_targets("room", {"low": 19.0})
    await _run(hass, restarted)
    assert "room" in restarted.full_blasts
    assert restarted.schedule.hold("room") is None or restarted.schedule.hold("room").carried


async def test_a_slot_missed_during_a_restart_still_ends_what_it_should(
    hass: HomeAssistant, services: Services, freezer
) -> None:
    _, restarted = await _blast_carried_through_a_change(hass, freezer)
    # A later slot fell while Home Assistant was down: replayed with its value.
    await restarted.async_scheduled_targets("room", {"low": 15.0})
    await _run(hass, restarted)
    assert "room" not in restarted.full_blasts


async def test_a_device_set_by_hand_during_full_blast_stays_so_after_a_restart(
    hass: HomeAssistant, services: Services, freezer
) -> None:
    room = _room(ac_entities=[AC])
    coordinator = await _coordinator(hass, room)
    hass.states.async_set(THERMOSTAT, "heat", {"temperature": 21, "hvac_modes": ["off", "heat"]})
    _room_temp(hass, 17.0)
    _ac(hass, "heat", 31)
    await _run(hass, coordinator)
    await coordinator.async_set_full_blast("room", True)
    _ac(hass, "heat", 24)  # its remote
    await hass.async_block_till_done()
    assert coordinator.blast_hand["room"] == {AC}
    freezer.tick(timedelta(seconds=10))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()

    restarted = await _coordinator(hass, room)
    services.clear()
    await _run(hass, restarted)
    assert restarted.room_decisions["room"].hand_set == [AC]
    assert services.to("climate.set_temperature", AC) == []
