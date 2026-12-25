"""Full blast: a setpoint past the house's limits asks for all a room can get."""

from __future__ import annotations

import pytest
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
