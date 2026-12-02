"""A device changed by hand: the room follows it until its next target change."""

from __future__ import annotations

import pytest
from homeassistant.core import Context, HomeAssistant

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
    _thermostat,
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
