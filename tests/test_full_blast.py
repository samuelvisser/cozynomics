"""Full blast: a setpoint past the house's limits asks for all a room can get."""

from __future__ import annotations

import pytest

from custom_components.cozynomics.coordinator import STARTUP_HOLD
from homeassistant.core import HomeAssistant

from .test_decision_loop import (
    AC,
    _ac,
    _coordinator,
    _emma,
    _emma_boiler,
    _room,
    THERMOSTAT,
    VALVE,
    VALVE_CLOSING,
    SENSOR,
    Services,
    _hybrid_room,
    _room_temp,
    _run,
    _thermostat,
    _valve,
)


@pytest.fixture
def services(hass: HomeAssistant) -> Services:
    return Services(hass)


async def test_thermostat_above_23_is_full_blast_heating_until_21(
    hass: HomeAssistant, services: Services
) -> None:
    coordinator = await _hybrid_room(hass)
    _thermostat(hass, 26)
    await _run(hass, coordinator)

    decision = coordinator.room_decisions["room"]
    assert decision.full_blast == "heat" and decision.source == "ac" and decision.radiator_assist == 100
    assert "full blast heating" in decision.reason
    # The AC as high as it goes, the valve wide open, the boiler firing.
    assert services.to("climate.set_temperature", AC) == [{"entity_id": AC, "temperature": 31}]
    assert services.to("number.set_value", VALVE_CLOSING) == [{"entity_id": VALVE_CLOSING, "value": 0.0}]
    assert coordinator.boiler_status.firing
    # The room's setpoint goes back to the highest, 23.
    assert services.to("climate.set_temperature", THERMOSTAT) == [
        {"entity_id": THERMOSTAT, "temperature": 23.0}
    ]
    _thermostat(hass, 23)

    _room_temp(hass, 20.5)
    await _run(hass, coordinator)
    assert coordinator.room_decisions["room"].full_blast == "heat"

    # 21 reached: on as normal, to 23.
    _room_temp(hass, 21.0)
    services.clear()
    await _run(hass, coordinator)
    decision = coordinator.room_decisions["room"]
    assert not decision.full_blast == "heat" and "room" not in coordinator.full_blasts
    assert decision.source == "ac" and decision.target == 23 and decision.radiator_assist == 30
    assert services.to("climate.set_temperature", AC) == [{"entity_id": AC, "temperature": 23}]


async def test_full_blast_fires_the_boiler_for_a_manual_radiator_too(
    hass: HomeAssistant, services: Services
) -> None:
    """A room whose radiator CozyNomics can't shut still gets its radiator
    heat on full blast: the AC at full and the boiler firing."""
    coordinator = await _coordinator(
        hass,
        _room(ac_entities=[AC], manual_radiator=True),
        boiler=_emma_boiler(),
    )
    _room_temp(hass, 19.0)
    _ac(hass)
    _emma(hass, own=20.0)
    _thermostat(hass, 26)
    await _run(hass, coordinator)

    decision = coordinator.room_decisions["room"]
    assert decision.full_blast == "heat" and decision.source == "ac"
    assert services.to("climate.set_temperature", AC) == [{"entity_id": AC, "temperature": 31}]
    assert coordinator.boiler_status.room_ids == ["room"]
    assert coordinator.boiler_status.firing and coordinator.boiler_status.full_blast


async def test_full_blast_ac_only_for_a_manual_radiator_by_setting(
    hass: HomeAssistant, services: Services
) -> None:
    """full_blast_manual_radiator "ac": the boiler's heat would reach every
    open manual radiator, so it stays off while the AC can heat."""
    coordinator = await _coordinator(
        hass,
        _room(ac_entities=[AC], manual_radiator=True),
        boiler=_emma_boiler(full_blast_manual_radiator="ac"),
    )
    _room_temp(hass, 19.0)
    _ac(hass)
    _emma(hass, own=20.0)
    _thermostat(hass, 26)
    await _run(hass, coordinator)

    decision = coordinator.room_decisions["room"]
    assert decision.full_blast == "heat" and decision.source == "ac"
    assert decision.radiator_assist is None
    assert not coordinator.boiler_status.firing


async def test_a_room_can_choose_its_own_manual_radiator_full_blast(
    hass: HomeAssistant, services: Services
) -> None:
    coordinator = await _coordinator(
        hass,
        _room(ac_entities=[AC], manual_radiator=True, full_blast_manual_radiator="boiler"),
        boiler=_emma_boiler(full_blast_manual_radiator="ac"),
    )
    _room_temp(hass, 19.0)
    _ac(hass)
    _emma(hass, own=20.0)
    _thermostat(hass, 26)
    await _run(hass, coordinator)

    assert coordinator.room_decisions["room"].radiator_assist == 100
    assert coordinator.boiler_status.firing


async def test_a_device_set_by_hand_during_full_blast_leaves_the_rest_at_full(
    hass: HomeAssistant, services: Services
) -> None:
    """The AC changed by hand during full blast follows the person; the
    radiators and the boiler stay at full, and full blast carries on."""
    coordinator = await _hybrid_room(hass)
    _thermostat(hass, 26)
    await _run(hass, coordinator)
    _thermostat(hass, 23)
    _ac(hass, "heat", 31)
    await _run(hass, coordinator)
    services.clear()

    _ac(hass, "heat", 21)  # someone turns the AC down with its remote
    await hass.async_block_till_done()
    await _run(hass, coordinator)

    assert "room" not in coordinator.overrides
    decision = coordinator.room_decisions["room"]
    assert decision.full_blast == "heat" and decision.radiator_assist == 100
    assert decision.hand_set == [AC] and not decision.pinned_device
    assert "set by hand, left as it is" in decision.reason
    assert services.to("climate.set_temperature", AC) == []  # left at 21
    assert services.to("climate.set_temperature", THERMOSTAT) == []  # target kept
    assert coordinator.boiler_status.firing

    # Full blast over: the AC is CozyNomics' again.
    _room_temp(hass, 21.0)
    await _run(hass, coordinator)
    await _run(hass, coordinator)
    assert coordinator.room_decisions["room"].hand_set == []
    assert "room" not in coordinator.blast_hand


async def test_just_after_startup_a_room_without_a_reading_keeps_its_ac_running(
    hass: HomeAssistant, services: Services
) -> None:
    coordinator = await _hybrid_room(hass)
    _thermostat(hass, 26)
    await _run(hass, coordinator)
    _ac(hass, "heat", 31)
    services.clear()

    hass.states.async_set(SENSOR, "unavailable")  # sensors not back yet
    await _run(hass, coordinator)

    assert coordinator.room_decisions["room"].holding
    assert services.to("climate.set_hvac_mode", AC) == []
    assert services.to("climate.set_temperature", AC) == []

    # Long after startup a lost reading still stops the room.
    coordinator._started -= STARTUP_HOLD
    await _run(hass, coordinator)
    assert not coordinator.room_decisions["room"].holding
    assert services.to("climate.set_hvac_mode", AC) == [{"entity_id": AC, "hvac_mode": "off"}]


async def test_full_blast_leaves_a_manual_radiator_set_to_off_alone(
    hass: HomeAssistant, services: Services
) -> None:
    coordinator = await _coordinator(
        hass,
        _room(ac_entities=[AC], manual_radiator=True),
        boiler=_emma_boiler(),
    )
    coordinator.radiator_advice.set_current("room", 0)
    _room_temp(hass, 19.0)
    _ac(hass)
    _emma(hass, own=20.0)
    _thermostat(hass, 26)
    await _run(hass, coordinator)

    decision = coordinator.room_decisions["room"]
    assert decision.full_blast == "heat" and decision.source == "ac"
    assert decision.radiator_assist is None
    assert not coordinator.boiler_status.firing


async def test_a_device_turned_to_max_is_full_blast_too(hass: HomeAssistant, services: Services) -> None:
    coordinator = await _hybrid_room(hass)
    await _run(hass, coordinator)

    _valve(hass, action="heating", target=30)  # the knob turned all the way up
    await hass.async_block_till_done()
    await _run(hass, coordinator)

    assert "room" not in coordinator.overrides  # the valve is CozyNomics' again
    assert coordinator.room_decisions["room"].full_blast == "heat"


async def test_already_warm_no_full_blast_but_back_to_the_limit(
    hass: HomeAssistant, services: Services
) -> None:
    coordinator = await _hybrid_room(hass)
    _room_temp(hass, 21.5)
    _thermostat(hass, 26)
    await _run(hass, coordinator)
    assert coordinator.room_decisions["room"].full_blast is None
    assert services.to("climate.set_temperature", THERMOSTAT) == [
        {"entity_id": THERMOSTAT, "temperature": 23.0}
    ]


async def test_a_new_setpoint_by_hand_ends_full_blast(
    hass: HomeAssistant, services: Services
) -> None:
    coordinator = await _hybrid_room(hass)
    _thermostat(hass, 26)
    await _run(hass, coordinator)
    assert "room" in coordinator.full_blasts
    from homeassistant.core import Context

    coordinator.room_thermostat_changed("room", Context())
    _thermostat(hass, 19)
    await _run(hass, coordinator)
    assert coordinator.room_decisions["room"].full_blast is None
    assert VALVE  # the valve goes back to normal control


async def test_cooling_below_17_is_full_blast_until_18(
    hass: HomeAssistant, services: Services
) -> None:
    coordinator = await _coordinator(hass, _room(ac_entities=[AC]))
    _thermostat(hass, 16, mode="cool")
    _room_temp(hass, 24.0)
    _ac(hass)
    await _run(hass, coordinator)

    decision = coordinator.room_decisions["room"]
    assert decision.full_blast == "cool" and decision.source == "ac"
    assert "full blast cooling" in decision.reason
    assert services.to("climate.set_hvac_mode", AC) == [{"entity_id": AC, "hvac_mode": "cool"}]
    assert services.to("climate.set_temperature", AC) == [{"entity_id": AC, "temperature": 16}]
    assert services.to("climate.set_temperature", THERMOSTAT) == [
        {"entity_id": THERMOSTAT, "temperature": 17.0}
    ]
    _thermostat(hass, 17, mode="cool")

    _room_temp(hass, 18.0)
    services.clear()
    await _run(hass, coordinator)
    decision = coordinator.room_decisions["room"]
    assert decision.full_blast is None and decision.direction == "cool"
    assert services.to("climate.set_temperature", AC) == [{"entity_id": AC, "temperature": 17}]


async def test_a_low_heating_setpoint_is_not_full_blast_cooling(
    hass: HomeAssistant, services: Services
) -> None:
    coordinator = await _coordinator(hass, _room(ac_entities=[AC]))
    _thermostat(hass, 15, mode="heat")  # a night setback, not a request to cool
    _room_temp(hass, 18.0)
    _ac(hass)
    await _run(hass, coordinator)
    assert coordinator.room_decisions["room"].full_blast is None
    assert services.to("climate.set_temperature", THERMOSTAT) == []


async def test_full_blast_wins_a_shared_outdoor_unit() -> None:
    from custom_components.cozynomics.full_blast import RULE_BY_DIRECTION

    cool = RULE_BY_DIRECTION["cool"]
    assert cool.past_limit(16.5, 17) and not cool.past_limit(17, 17)
    assert cool.reached(18.0, 18) and not cool.reached(18.5, 18)


async def test_an_ac_remote_past_the_limit_leaves_the_room_at_until(
    hass: HomeAssistant, services: Services
) -> None:
    """An AC remote still holding 25 °C, pressed On, means full blast; the
    room then settles at 21 (full blast heating until), not at 23."""
    coordinator = await _hybrid_room(hass)
    await _run(hass, coordinator)
    services.clear()

    _ac(hass, "heat", 25)  # the remote
    await hass.async_block_till_done()
    _thermostat(hass, 25)  # the room followed the AC
    await _run(hass, coordinator)

    assert coordinator.room_decisions["room"].full_blast == "heat"
    assert services.to("climate.set_temperature", THERMOSTAT)[-1] == {
        "entity_id": THERMOSTAT, "temperature": 21.0
    }


async def test_full_blast_device_until_off_keeps_the_limit(
    hass: HomeAssistant, services: Services
) -> None:
    coordinator = await _hybrid_room(hass)
    coordinator._config.data["general"]["full_blast_device_until"] = False
    await _run(hass, coordinator)
    services.clear()

    _ac(hass, "heat", 25)
    await hass.async_block_till_done()
    _thermostat(hass, 25)
    await _run(hass, coordinator)

    assert services.to("climate.set_temperature", THERMOSTAT)[-1] == {
        "entity_id": THERMOSTAT, "temperature": 23.0
    }


async def test_turning_the_room_off_ends_full_blast(hass: HomeAssistant, services: Services) -> None:
    coordinator = await _hybrid_room(hass)
    await coordinator.async_set_full_blast("room", True)
    assert "room" in coordinator.full_blasts

    _thermostat(hass, 21, mode="off")
    await _run(hass, coordinator)
    assert "room" not in coordinator.full_blasts
    assert "full_blast" not in coordinator.schedule.room("room").temporary

    # Back on: no full blast until someone asks for it again.
    _thermostat(hass, 21)
    await _run(hass, coordinator)
    assert "room" not in coordinator.full_blasts
    assert not coordinator.room_decisions["room"].full_blast


async def test_turning_the_room_off_ends_a_setpoint_full_blast(
    hass: HomeAssistant, services: Services
) -> None:
    coordinator = await _hybrid_room(hass)
    _thermostat(hass, 26)
    await _run(hass, coordinator)
    assert coordinator.room_decisions["room"].full_blast == "heat"

    _thermostat(hass, 23, mode="off")
    await _run(hass, coordinator)
    assert "room" not in coordinator.full_blasts


async def test_an_ac_switched_off_by_hand_leaves_the_room_to_its_radiators(
    hass: HomeAssistant, services: Services
) -> None:
    """An AC switched off by hand stays off for the schedule block, also
    after full blast ends; the room is heated as if it had no AC."""
    coordinator = await _coordinator(
        hass,
        _room(ac_entities=[AC], manual_radiator=True),
        boiler=_emma_boiler(),
    )
    _room_temp(hass, 19.0)
    _ac(hass)
    _emma(hass, own=20.0)
    _thermostat(hass, 26)
    await _run(hass, coordinator)
    _thermostat(hass, 23)
    _ac(hass, "heat", 31)
    await _run(hass, coordinator)

    _ac(hass, "off", 31)  # switched off with its remote
    await hass.async_block_till_done()
    await _run(hass, coordinator)
    assert coordinator.overrides["room"].mode == "off"
    decision = coordinator.room_decisions["room"]
    assert decision.full_blast == "heat" and decision.source == "boiler"
    assert decision.hand_set == [AC]
    assert "switched off by hand, left off" in decision.reason
    assert coordinator.boiler_status.firing

    # Full blast over: the radiators carry on to the target, the AC stays off.
    _room_temp(hass, 21.0)
    services.clear()
    await _run(hass, coordinator)
    await _run(hass, coordinator)
    decision = coordinator.room_decisions["room"]
    assert not decision.full_blast and decision.source == "boiler"
    assert coordinator.boiler_status.firing
    assert services.to("climate.set_hvac_mode", AC) == []
    assert services.to("climate.set_temperature", AC) == []


async def test_full_blast_never_counts_on_the_boiler_in_ac_only(
    hass: HomeAssistant, services: Services
) -> None:
    """With the house on AC only, full blast heats with the AC alone: the
    valves stay shut and the boiler doesn't fire."""
    coordinator = await _hybrid_room(hass)
    await coordinator.async_set_heat_source("ac_only")
    services.clear()
    _thermostat(hass, 26)
    await _run(hass, coordinator)

    decision = coordinator.room_decisions["room"]
    assert decision.full_blast == "heat" and decision.source == "ac"
    assert decision.radiator_assist is None
    assert "AC only" in decision.reason
    assert services.to("climate.set_temperature", AC) == [{"entity_id": AC, "temperature": 31}]
    assert not coordinator.boiler_status.firing


async def test_an_ac_switched_off_during_full_blast_in_ac_only_leaves_nothing_heating(
    hass: HomeAssistant, services: Services
) -> None:
    """The AC switched off by hand during full blast with the house on AC
    only: the room has nothing left that may heat it, so nothing claims to,
    and the boiler stays off."""
    coordinator = await _coordinator(
        hass,
        _room(ac_entities=[AC], manual_radiator=True),
        boiler=_emma_boiler(),
    )
    await coordinator.async_set_heat_source("ac_only")
    _room_temp(hass, 19.0)
    _ac(hass)
    _emma(hass, own=20.0)
    _thermostat(hass, 26)
    await _run(hass, coordinator)
    assert not coordinator.boiler_status.firing
    _thermostat(hass, 23)
    _ac(hass, "heat", 31)
    await _run(hass, coordinator)

    _ac(hass, "off", 31)  # switched off with its remote
    await hass.async_block_till_done()
    await _run(hass, coordinator)
    decision = coordinator.room_decisions["room"]
    assert decision.full_blast == "heat" and decision.source is None
    assert decision.source != "boiler"
    assert not coordinator.boiler_status.firing


async def test_full_blast_in_ac_only_never_uses_the_boiler_below_the_floor(
    hass: HomeAssistant, services: Services
) -> None:
    """AC only has no boiler safety net any more (user rule 2027-01-02):
    below the heat source floor (16 °C) full blast is still the AC alone."""
    coordinator = await _hybrid_room(hass)
    await coordinator.async_set_heat_source("ac_only")
    _room_temp(hass, 15.0)
    _thermostat(hass, 26)
    await _run(hass, coordinator)

    decision = coordinator.room_decisions["room"]
    assert decision.full_blast == "heat" and decision.source == "ac"
    assert decision.radiator_assist is None
    assert not coordinator.boiler_status.firing
