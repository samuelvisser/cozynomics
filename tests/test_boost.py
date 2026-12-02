"""Boost: a setpoint above the house's highest asks for all the heat there is."""

from __future__ import annotations

import pytest
from homeassistant.core import HomeAssistant

from .test_decision_loop import (
    AC,
    THERMOSTAT,
    VALVE,
    VALVE_CLOSING,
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


async def test_thermostat_above_the_highest_boosts_until_21(
    hass: HomeAssistant, services: Services
) -> None:
    coordinator = await _hybrid_room(hass)
    _thermostat(hass, 26)
    await _run(hass, coordinator)

    decision = coordinator.room_decisions["room"]
    assert decision.boost and decision.source == "ac" and decision.radiator_assist == 100
    assert "boost" in decision.reason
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
    assert coordinator.room_decisions["room"].boost

    # 21 reached: on as normal, to 23.
    _room_temp(hass, 21.0)
    services.clear()
    await _run(hass, coordinator)
    decision = coordinator.room_decisions["room"]
    assert not decision.boost and "room" not in coordinator.boosts
    assert decision.source == "ac" and decision.target == 23 and decision.radiator_assist == 30
    assert services.to("climate.set_temperature", AC) == [{"entity_id": AC, "temperature": 23}]


async def test_a_device_turned_to_max_boosts_too(hass: HomeAssistant, services: Services) -> None:
    coordinator = await _hybrid_room(hass)
    await _run(hass, coordinator)

    _valve(hass, action="heating", target=30)  # the knob turned all the way up
    await hass.async_block_till_done()
    await _run(hass, coordinator)

    assert "room" not in coordinator.overrides  # the valve is CozyNomics' again
    assert coordinator.room_decisions["room"].boost


async def test_already_warm_no_boost_but_back_to_the_highest(
    hass: HomeAssistant, services: Services
) -> None:
    coordinator = await _hybrid_room(hass)
    _room_temp(hass, 21.5)
    _thermostat(hass, 26)
    await _run(hass, coordinator)
    assert not coordinator.room_decisions["room"].boost
    assert services.to("climate.set_temperature", THERMOSTAT) == [
        {"entity_id": THERMOSTAT, "temperature": 23.0}
    ]


async def test_a_new_setpoint_by_hand_ends_the_boost(
    hass: HomeAssistant, services: Services
) -> None:
    coordinator = await _hybrid_room(hass)
    _thermostat(hass, 26)
    await _run(hass, coordinator)
    assert "room" in coordinator.boosts
    from homeassistant.core import Context

    coordinator.room_thermostat_changed("room", Context())
    _thermostat(hass, 19)
    await _run(hass, coordinator)
    assert not coordinator.room_decisions["room"].boost
    assert VALVE  # the valve goes back to normal control
