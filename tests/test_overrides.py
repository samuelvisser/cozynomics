"""A device changed by hand (a dashboard, its remote, a valve knob): the room follows it."""

from __future__ import annotations

import pytest
from homeassistant.core import Context, HomeAssistant

from custom_components.cozynomics.drivers import set_hvac_mode
from custom_components.cozynomics.overrides import OWN_COMMANDS

from .test_decision_loop import (
    AC,
    THERMOSTAT,
    VALVE,
    Services,
    _ac,
    _coordinator,
    _emma,
    _emma_boiler,
    _room,
    _room_temp,
    _run,
    _valve,
)


@pytest.fixture
def services(hass: HomeAssistant) -> Services:
    return Services(hass)


def _thermostat_with_modes(hass: HomeAssistant, target: float, mode: str = "heat") -> None:
    hass.states.async_set(
        THERMOSTAT, mode, {"temperature": target, "hvac_modes": ["off", "heat", "cool"]}
    )


async def test_ac_set_by_hand_pins_the_room(hass: HomeAssistant, services: Services) -> None:
    coordinator = await _coordinator(hass, _room(ac_entities=[AC], radiator_entities=[VALVE]))
    _thermostat_with_modes(hass, 20)
    _room_temp(hass, 20.0)
    _ac(hass)
    _valve(hass)
    await _run(hass, coordinator)
    services.clear()

    # Someone turns the AC on at 23 from the device dashboard.
    _ac(hass, "cool", 23)
    await hass.async_block_till_done()

    assert coordinator.overrides["room"].device == AC
    # The room's thermostat shows what the AC was set to.
    assert services.to("climate.set_hvac_mode", THERMOSTAT) == [
        {"entity_id": THERMOSTAT, "hvac_mode": "cool"}
    ]
    assert services.to("climate.set_temperature", THERMOSTAT) == [
        {"entity_id": THERMOSTAT, "temperature": 23.0}
    ]
    decision = coordinator.room_decisions["room"]
    assert decision.pinned_device == AC
    assert "set by hand" in decision.reason
    # The AC is left exactly as set; the valve stays on standby.
    assert services.to("climate.set_hvac_mode", AC) == []
    assert services.to("climate.set_temperature", AC) == []


async def test_own_commands_are_not_mistaken_for_a_person(
    hass: HomeAssistant, services: Services
) -> None:
    coordinator = await _coordinator(hass, _room(ac_entities=[AC]))
    _thermostat_with_modes(hass, 21)
    _room_temp(hass, 19.0)
    _ac(hass)
    await _run(hass, coordinator)
    assert services.to("climate.set_hvac_mode", AC) == [{"entity_id": AC, "hvac_mode": "heat"}]

    # The AC confirms late, under a context of its own.
    _ac(hass, "heat", 21)
    await hass.async_block_till_done()
    assert coordinator.overrides == {}


async def test_next_target_change_ends_the_override(
    hass: HomeAssistant, services: Services
) -> None:
    coordinator = await _coordinator(hass, _room(ac_entities=[AC]))
    _thermostat_with_modes(hass, 20)
    _room_temp(hass, 20.0)
    _ac(hass)
    await _run(hass, coordinator)

    _ac(hass, "heat", 23)
    await hass.async_block_till_done()
    assert "room" in coordinator.overrides

    # CozyNomics following the device doesn't end it...
    coordinator.room_thermostat_changed("room", OWN_COMMANDS.context())
    assert "room" in coordinator.overrides
    # ...the next scheduled target does, and the AC is CozyNomics' again.
    coordinator.room_thermostat_changed("room", Context())
    assert coordinator.overrides == {}
    _thermostat_with_modes(hass, 19)
    services.clear()
    await _run(hass, coordinator)
    assert services.to("climate.set_hvac_mode", AC) == [{"entity_id": AC, "hvac_mode": "off"}]


async def test_valve_turned_by_hand_fires_the_boiler(
    hass: HomeAssistant, services: Services
) -> None:
    coordinator = await _coordinator(
        hass, _room(radiator_entities=[VALVE]), boiler=_emma_boiler()
    )
    _thermostat_with_modes(hass, 18)
    _room_temp(hass, 19.0)
    _valve(hass)
    _emma(hass, own=20.0, target=19.0)
    await _run(hass, coordinator)
    services.clear()

    _valve(hass, action="heating", target=22)
    await hass.async_block_till_done()

    assert coordinator.room_decisions["room"].pinned_device == VALVE
    assert services.to("climate.set_temperature", VALVE) == []  # left as set
    assert coordinator.boiler_status.firing is True


def _room_thermostat(hass: HomeAssistant, mode: str, target: float = 19.5) -> None:
    hass.states.async_set(
        THERMOSTAT,
        mode,
        {
            "temperature": target,
            "hvac_modes": ["off", "heat"],
            "min_temp": 7,
            "max_temp": 35,
        },
    )


async def test_valve_knob_below_the_room_floor_sets_the_floor(
    hass: HomeAssistant, services: Services
) -> None:
    """A valve knob at 6 °C under a room thermostat that goes down to 7 °C:
    the room follows at 7 °C, not at the target it had before."""
    coordinator = await _coordinator(hass, _room(radiator_entities=[VALVE]))
    _room_thermostat(hass, "heat")
    _room_temp(hass, 18.0)
    _valve(hass, target=10)
    await _run(hass, coordinator)
    services.clear()

    _valve(hass, target=6)
    await hass.async_block_till_done()

    assert services.to("climate.set_temperature", THERMOSTAT) == [
        {"entity_id": THERMOSTAT, "temperature": 7.0}
    ]


async def test_a_small_nudge_on_a_standby_valve_leaves_an_off_room_off(
    hass: HomeAssistant, services: Services
) -> None:
    """One step on a valve at standby (5 -> 6 °C, a glitch or a bump) is
    less than wake_room_min_change: the room stays off and isn't pinned."""
    coordinator = await _coordinator(hass, _room(radiator_entities=[VALVE]))
    _room_thermostat(hass, "off")
    _room_temp(hass, 18.0)
    _valve(hass, target=5)
    await _run(hass, coordinator)
    services.clear()

    _valve(hass, target=6)
    await hass.async_block_till_done()

    assert "room" not in coordinator.overrides
    assert services.to("climate.set_hvac_mode", THERMOSTAT) == []
    assert services.to("climate.set_temperature", THERMOSTAT) == []


async def test_a_device_set_below_the_room_floor_leaves_an_off_room_off(
    hass: HomeAssistant, services: Services
) -> None:
    """A big change, but to below the room thermostat's minimum (7 °C):
    the room stays off rather than coming on at its minimum."""
    coordinator = await _coordinator(hass, _room(radiator_entities=[VALVE]))
    _room_thermostat(hass, "off")
    _room_temp(hass, 18.0)
    _valve(hass, target=10)
    await _run(hass, coordinator)
    services.clear()

    _valve(hass, target=5)
    await hass.async_block_till_done()

    assert "room" not in coordinator.overrides
    assert services.to("climate.set_hvac_mode", THERMOSTAT) == []


async def test_a_big_enough_change_on_a_device_turns_an_off_room_on(
    hass: HomeAssistant, services: Services
) -> None:
    coordinator = await _coordinator(hass, _room(radiator_entities=[VALVE]))
    _room_thermostat(hass, "off")
    _room_temp(hass, 18.0)
    _valve(hass, target=17)
    await _run(hass, coordinator)
    services.clear()

    _valve(hass, target=20)  # 3 °C up: someone wants heat
    await hass.async_block_till_done()

    assert coordinator.overrides["room"].device == VALVE
    assert services.to("climate.set_hvac_mode", THERMOSTAT) == [
        {"entity_id": THERMOSTAT, "hvac_mode": "heat"}
    ]
    assert services.to("climate.set_temperature", THERMOSTAT) == [
        {"entity_id": THERMOSTAT, "temperature": 20.0}
    ]


async def test_a_second_device_by_hand_helps_the_first(
    hass: HomeAssistant, services: Services
) -> None:
    """Radiator turned up, then the AC turned back on: both are wanted. The
    radiator leads and heats to the target; the AC helps only while the
    room falls behind."""
    from .test_decision_loop import _hybrid_room, _thermostat

    coordinator = await _hybrid_room(hass)
    await _run(hass, coordinator)
    _ac(hass, "heat", 21)  # the AC confirms CozyNomics' own command
    await hass.async_block_till_done()
    assert coordinator.overrides == {}

    # The valve knob turned up to 22.5: the radiators alone serve the room,
    # and CozyNomics still sets how far they open.
    services.clear()
    _valve(hass, action="heating", target=22.5)
    await hass.async_block_till_done()
    _thermostat(hass, 22.5)  # the room follows the valve
    await _run(hass, coordinator)
    assert coordinator.overrides["room"].device == VALVE
    assert {"entity_id": AC, "hvac_mode": "off"} in services.to("climate.set_hvac_mode", AC)
    decision = coordinator.room_decisions["room"]
    assert decision.source == "boiler" and "set by hand" in decision.note
    assert services.to("climate.set_temperature", VALVE)[-1]["temperature"] == 35
    _ac(hass, "off", 21)
    await hass.async_block_till_done()

    # Then the AC is turned back on by hand: it helps, the valve leads.
    _ac(hass, "heat", 22)
    await hass.async_block_till_done()
    override = coordinator.overrides["room"]
    assert override.device == VALVE and [h.device for h in override.helpers] == [AC]
    services.clear()
    await _run(hass, coordinator)
    decision = coordinator.room_decisions["room"]
    assert decision.pinned_device == VALVE and decision.helper_devices == [AC]
    assert services.to("climate.set_temperature", AC) == [{"entity_id": AC, "temperature": 23.0}]
    # Still on position control: pushed open, not left to regulate itself.
    assert all(c["temperature"] == 35 for c in services.to("climate.set_temperature", VALVE))
    assert "leads" in decision.reason and "helping now" in decision.reason
    _ac(hass, "heat", 23)  # CozyNomics' own setting confirmed
    await hass.async_block_till_done()

    # The room reaches its target: the AC stops, the radiator carries on.
    _room_temp(hass, 22.5)
    services.clear()
    await _run(hass, coordinator)
    assert coordinator.room_decisions["room"].helper_devices == []
    assert services.to("climate.set_hvac_mode", AC) == [{"entity_id": AC, "hvac_mode": "off"}]
    _ac(hass, "off", 23)
    await hass.async_block_till_done()
    assert coordinator.overrides["room"].helpers  # still a helper, just not needed

    # A little short is the radiator's job; more than the band, the AC helps.
    _room_temp(hass, 22.3)
    await _run(hass, coordinator)
    assert coordinator.room_decisions["room"].helper_devices == []
    _room_temp(hass, 21.9)
    await _run(hass, coordinator)
    assert coordinator.room_decisions["room"].helper_devices == [AC]


async def test_switching_the_leading_device_off_hands_the_lead_on(
    hass: HomeAssistant, services: Services
) -> None:
    from .test_decision_loop import _hybrid_room

    coordinator = await _hybrid_room(hass)
    await _run(hass, coordinator)
    _ac(hass, "heat", 21)
    await hass.async_block_till_done()
    _valve(hass, action="heating", target=22.5)
    await hass.async_block_till_done()
    await _run(hass, coordinator)
    _ac(hass, "off", 21)
    await hass.async_block_till_done()
    _ac(hass, "heat", 22)
    await hass.async_block_till_done()
    assert [h.device for h in coordinator.overrides["room"].helpers] == [AC]

    # The AC off by hand again: it no longer helps.
    _ac(hass, "off", 22)
    await hass.async_block_till_done()
    assert coordinator.overrides["room"].device == VALVE
    assert coordinator.overrides["room"].helpers == []

    # Helper back, then the valve off by hand: the AC leads.
    _ac(hass, "heat", 22)
    await hass.async_block_till_done()
    hass.states.async_set(VALVE, "off", {"temperature": 22.5, "min_temp": 4, "max_temp": 35})
    await hass.async_block_till_done()
    override = coordinator.overrides["room"]
    assert override.device == AC and override.helpers == []


async def test_a_valve_set_by_hand_stays_on_position_control(
    hass: HomeAssistant, services: Services
) -> None:
    """Its setpoint becomes the room's; the radiators heat by opening, and
    close once the room is warm, as with any other target."""
    from .test_decision_loop import _hybrid_room, _thermostat

    coordinator = await _hybrid_room(hass)
    await _run(hass, coordinator)
    _ac(hass, "heat", 21)
    await hass.async_block_till_done()

    _valve(hass, action="heating", target=22.0)
    await hass.async_block_till_done()
    _thermostat(hass, 22.0)
    await _run(hass, coordinator)
    decision = coordinator.room_decisions["room"]
    assert decision.source == "boiler" and decision.direction == "heat"
    assert services.to("climate.set_temperature", VALVE)[-1]["temperature"] == 35

    # The valve reporting back the 35 °C CozyNomics sent is not a change
    # by hand: the room's target stays what the person set.
    _valve(hass, action="heating", target=35.0)
    await hass.async_block_till_done()
    await _run(hass, coordinator)
    assert coordinator.room_decisions["room"].target == 22.0

    services.clear()
    _room_temp(hass, 22.1)
    await _run(hass, coordinator)
    assert coordinator.room_decisions["room"].direction is None
    assert services.to("climate.set_temperature", VALVE)[-1]["temperature"] != 35
    assert coordinator.overrides["room"].device == VALVE  # still held until the schedule


async def test_a_valve_reporting_its_off_setpoint_after_cozynomics_closed_it_is_no_hand_change(
    hass: HomeAssistant, services: Services
) -> None:
    """A TRVZB switched off by CozyNomics reports its setpoint dropping (35 to
    7) a few seconds later under its own context; that isn't a person."""
    coordinator = await _coordinator(hass, _room(radiator_entities=[VALVE]), boiler=_emma_boiler())
    _thermostat_with_modes(hass, 20)
    _room_temp(hass, 19.0)
    _valve(hass, target=35)
    _emma(hass, own=20.0, target=19.0)
    await _run(hass, coordinator)

    # CozyNomics closes the valve; the valve confirms, then lowers its setpoint.
    await set_hvac_mode(hass, VALVE, "off")
    hass.states.async_set(
        VALVE,
        "off",
        {"temperature": 35, "min_temp": 4, "max_temp": 35},
        context=OWN_COMMANDS.context(),
    )
    await hass.async_block_till_done()
    hass.states.async_set(VALVE, "off", {"temperature": 7, "min_temp": 4, "max_temp": 35})
    await hass.async_block_till_done()

    assert coordinator.overrides == {}


async def test_a_valve_turned_back_on_by_hand_after_cozynomics_closed_it_still_counts(
    hass: HomeAssistant, services: Services
) -> None:
    coordinator = await _coordinator(hass, _room(radiator_entities=[VALVE]), boiler=_emma_boiler())
    _thermostat_with_modes(hass, 20)
    _room_temp(hass, 19.0)
    _valve(hass, target=35)
    _emma(hass, own=20.0, target=19.0)
    await _run(hass, coordinator)

    await set_hvac_mode(hass, VALVE, "off")
    hass.states.async_set(
        VALVE,
        "off",
        {"temperature": 7, "min_temp": 4, "max_temp": 35},
        context=OWN_COMMANDS.context(),
    )
    await hass.async_block_till_done()
    # Someone turns the knob up: the valve comes back on at 23.
    _valve(hass, action="heating", target=23)
    await hass.async_block_till_done()

    assert coordinator.room_decisions["room"].pinned_device == VALVE


async def test_an_ac_switched_off_right_after_a_cozynomics_command_counts(
    hass: HomeAssistant, services: Services
) -> None:
    """Home Assistant gives a device's next report the context of the last
    command sent to it for a few seconds. An AC switched off on its remote
    just after CozyNomics set its temperature reports "off" under
    CozyNomics' own context (baby room, 11 Dec 2026, 10:27): still a person."""
    coordinator = await _coordinator(hass, _room(ac_entities=[AC]))
    _thermostat_with_modes(hass, 23)
    _room_temp(hass, 20.0)
    _ac(hass)
    await _run(hass, coordinator)
    _ac(hass, "heat", 23)  # CozyNomics switched it on
    await hass.async_block_till_done()
    assert coordinator.overrides == {}

    # The remote's off, reported under the context of CozyNomics' last command.
    hass.states.async_set(
        AC,
        "off",
        {"temperature": 23, "target_temp_step": 1, "min_temp": 16, "max_temp": 31},
        context=OWN_COMMANDS.context(),
    )
    await hass.async_block_till_done()

    assert coordinator.overrides["room"].device == AC
    assert coordinator.overrides["room"].mode == "off"


async def test_a_late_echo_of_a_mode_cozynomics_asked_is_no_hand_change(
    hass: HomeAssistant, services: Services
) -> None:
    coordinator = await _coordinator(hass, _room(ac_entities=[AC]))
    _thermostat_with_modes(hass, 23)
    _room_temp(hass, 20.0)
    _ac(hass, "heat", 23)
    await set_hvac_mode(hass, AC, "off")
    await set_hvac_mode(hass, AC, "heat")
    await set_hvac_mode(hass, AC, "off")
    await hass.async_block_till_done()
    # The AC still reports the heat CozyNomics asked a moment ago.
    hass.states.async_set(
        AC,
        "off",
        {"temperature": 23, "target_temp_step": 1, "min_temp": 16, "max_temp": 31},
        context=OWN_COMMANDS.context(),
    )
    await hass.async_block_till_done()
    hass.states.async_set(
        AC,
        "heat",
        {"temperature": 23, "target_temp_step": 1, "min_temp": 16, "max_temp": 31},
        context=OWN_COMMANDS.context(),
    )
    await hass.async_block_till_done()

    assert coordinator.overrides == {}
