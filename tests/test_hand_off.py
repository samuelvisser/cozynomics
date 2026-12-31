"""A device switched off by hand wants less heat, never another device
instead: what else was running carries on, nothing new starts."""

from __future__ import annotations

from datetime import timedelta

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.cozynomics.const import SOURCE_AC, SOURCE_BOILER, SOURCE_HEATER
from custom_components.cozynomics.decision import RoomDecision
from custom_components.cozynomics.hand_memory import (
    override_from_dict,
    override_to_dict,
)
from custom_components.cozynomics.overrides import (
    MANUAL_RADIATOR,
    ManualOverride,
    kept_sources,
    sources_in_use,
)
from custom_components.cozynomics.room_mode import FrostWake

from .test_decision_loop import (
    AC,
    VALVE,
    VALVE_OPENING,
    Services,
    _ac,
    _coordinator,
    _hybrid_room,
    _room,
    _run,
)


@pytest.fixture
def services(hass: HomeAssistant) -> Services:
    return Services(hass)


def _ac_cheaper(coordinator) -> None:
    """AC heat clearly cheaper than gas heat: no radiator base under the AC."""
    coordinator._config.data["general"].update(
        electricity_price_source="static", electricity_static_price=0.30,
        gas_price_source="static", gas_static_price=1.40,
    )


async def _switch_off(hass: HomeAssistant, coordinator, entity_id: str) -> None:
    state = hass.states.get(entity_id)
    hass.states.async_set(entity_id, "off", dict(state.attributes))  # its remote or knob
    await hass.async_block_till_done()
    await _run(hass, coordinator)


async def test_the_only_running_ac_switched_off_stops_the_room(
    hass: HomeAssistant, services: Services
) -> None:
    """The AC heats alone, its radiator closed. Switched off by hand, the
    radiator must not take over: nothing heats the room."""
    coordinator = await _hybrid_room(hass)
    _ac_cheaper(coordinator)
    await _run(hass, coordinator)
    decision = coordinator.room_decisions["room"]
    assert decision.source == "ac" and decision.radiator_assist is None
    _ac(hass, "heat", 21)
    await _run(hass, coordinator)

    services.clear()
    await _switch_off(hass, coordinator, AC)
    await _run(hass, coordinator)

    override = coordinator.overrides["room"]
    assert override.mode == "off" and override.kept == []
    decision = coordinator.room_decisions["room"]
    assert decision.source is None
    assert "nothing heats or cools this room" in decision.note
    assert not coordinator.boiler_status.firing
    assert all(c["value"] == 0.0 for c in services.to("number.set_value", VALVE_OPENING))
    assert services.to("climate.set_hvac_mode", AC) == []


async def test_an_ac_switched_off_keeps_its_running_radiator(
    hass: HomeAssistant, services: Services
) -> None:
    """The AC heats with a radiator base: switched off, the radiator carries
    on. The radiator switched off too: nothing heats the room."""
    coordinator = await _hybrid_room(hass)
    await _run(hass, coordinator)
    assert coordinator.room_decisions["room"].radiator_assist == 30
    _ac(hass, "heat", 21)
    await _run(hass, coordinator)

    services.clear()
    await _switch_off(hass, coordinator, AC)
    await _run(hass, coordinator)

    assert coordinator.overrides["room"].kept == [SOURCE_BOILER]
    decision = coordinator.room_decisions["room"]
    assert decision.source == "boiler" and decision.ac_unit_ids == []
    assert decision.hand_set == [AC]
    assert "switched off by hand, left off" in decision.reason
    assert coordinator.boiler_status.firing
    assert services.to("climate.set_hvac_mode", AC) == []

    await _switch_off(hass, coordinator, VALVE)
    await _run(hass, coordinator)
    override = coordinator.overrides["room"]
    assert override.device == VALVE and override.kept == []
    assert coordinator.room_decisions["room"].source is None
    assert not coordinator.boiler_status.firing


async def test_what_was_kept_survives_a_restart(
    hass: HomeAssistant, services: Services
) -> None:
    coordinator = await _hybrid_room(hass)
    room = coordinator._config.data["rooms"][0]
    await _run(hass, coordinator)
    _ac(hass, "heat", 21)
    await _run(hass, coordinator)
    await _switch_off(hass, coordinator, AC)
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=10))
    await hass.async_block_till_done()

    # Home Assistant restarts: the radiator carries on, the AC stays off.
    restarted = await _coordinator(
        hass,
        _room(radiator_entities=room["radiator_entities"], ac_entities=[AC]),
        boiler=coordinator._config.data["boiler"],
    )
    services.clear()
    await _run(hass, restarted)
    await _run(hass, restarted)
    assert restarted.overrides["room"].kept == [SOURCE_BOILER]
    assert restarted.room_decisions["room"].source == "boiler"
    assert services.to("climate.set_hvac_mode", AC) == []


async def test_frost_protection_still_heats_after_a_hand_off(
    hass: HomeAssistant, services: Services
) -> None:
    """Nothing heats the room after its AC was switched off, until frost
    protection turns it on: then its radiator keeps it from freezing."""
    coordinator = await _hybrid_room(hass)
    _ac_cheaper(coordinator)
    await _run(hass, coordinator)
    _ac(hass, "heat", 21)
    await _run(hass, coordinator)
    await _switch_off(hass, coordinator, AC)
    assert coordinator.room_decisions["room"].source is None

    coordinator._frost_wakes["room"] = FrostWake(target=25.0, restore=None)
    services.clear()
    await _run(hass, coordinator)
    decision = coordinator.room_decisions["room"]
    assert decision.source == "boiler" and coordinator.boiler_status.firing
    assert decision.hand_set == [AC]
    assert services.to("climate.set_hvac_mode", AC) == []


def test_sources_in_use() -> None:
    devices = {SOURCE_AC: [AC], SOURCE_BOILER: [VALVE], SOURCE_HEATER: []}
    ac = RoomDecision("room", "Room", "auto", source="ac", direction="heat")
    assert sources_in_use(ac, devices) == {SOURCE_AC}
    ac.radiator_assist = 0.0
    assert sources_in_use(ac, devices) == {SOURCE_AC}
    ac.radiator_assist = 30.0
    assert sources_in_use(ac, devices) == {SOURCE_AC, SOURCE_BOILER}
    pinned = RoomDecision("room", "Room", "auto", pinned_device=VALVE)
    assert sources_in_use(pinned, devices) == {SOURCE_BOILER}
    idle = RoomDecision("room", "Room", "auto", source="ac")
    assert sources_in_use(idle, devices) == set()
    assert sources_in_use(None, devices) == set()


def test_kept_sources_leave_out_the_device_switched_off() -> None:
    blast = RoomDecision("room", "Room", "auto", full_blast="heat")
    devices = {SOURCE_AC: [AC], SOURCE_BOILER: [MANUAL_RADIATOR], SOURCE_HEATER: []}
    # The heater kind has no device, the AC was the one switched off.
    assert kept_sources(blast, devices, AC) == [SOURCE_BOILER]
    two_acs = {SOURCE_AC: [AC, "climate.other_ac"]}
    assert kept_sources(blast, two_acs, AC) == [SOURCE_AC]


def test_kept_is_stored_and_old_records_keep_nothing() -> None:
    override = ManualOverride(
        room_id="room", device=AC, kind="ac", mode="off", target=None,
        since=dt_util.utcnow(), kept=[SOURCE_BOILER],
    )
    assert override_from_dict(override_to_dict(override)).kept == [SOURCE_BOILER]
    old = override_to_dict(override)
    del old["kept"]
    assert override_from_dict(old).kept is None
