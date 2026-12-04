"""A radiator under position control as it really is, and its power set by hand."""

from __future__ import annotations

from datetime import timedelta

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.cozynomics.const import DOMAIN, OPT_BOILER, OPT_GENERAL
from custom_components.cozynomics.coordinator import TEMP_VALVE_POWER
from custom_components.cozynomics.meters import valve_opening
from custom_components.cozynomics.windows import RoomWindow

from .test_decision_loop import (
    SENSOR,
    THERMOSTAT,
    VALVE,
    VALVE_CLOSING,
    VALVE_OPENING,
    Services,
    _emma,
    _emma_boiler,
    _position_room,
    _register_trvzb,
    _room,
    _room_temp,
    _run,
    _thermostat,
)

POWER = "fan.cozynomics_room_valve_power"
CONTROL = "climate.cozynomics_room_valve"


@pytest.fixture
def services(hass: HomeAssistant) -> Services:
    return Services(hass)


def _age_hold(coordinator, hours: float) -> None:
    hold = coordinator.schedule.room("room").temporary[f"{TEMP_VALVE_POWER}{VALVE}"]
    hold.since -= timedelta(hours=hours)


async def test_power_set_by_hand_holds_the_valve(hass: HomeAssistant, services: Services) -> None:
    coordinator = await _position_room(hass)
    _room_temp(hass, 21.5)  # warm: CozyNomics would close it
    await _run(hass, coordinator)
    assert coordinator.valve_openings[VALVE] == 0
    services.clear()

    await coordinator.async_set_valve_power(VALVE, 60)
    await hass.async_block_till_done()

    assert services.to("number.set_value", VALVE_OPENING)[-1]["value"] == 60
    assert services.to("number.set_value", VALVE_CLOSING)[-1]["value"] == 40
    assert services.to("climate.set_temperature", VALVE)[-1]["temperature"] == 35
    assert coordinator.valve_openings[VALVE] == 60
    assert coordinator.boiler_status.firing is True
    assert "held at 60% by hand" in coordinator.room_decisions["room"].note

    # Off: held closed while the room would heat.
    _room_temp(hass, 19.0)
    await coordinator.async_set_valve_power(VALVE, 0)
    await hass.async_block_till_done()
    assert coordinator.valve_openings[VALVE] == 0


async def test_power_set_by_hand_may_pass_the_rooms_maximum(
    hass: HomeAssistant, services: Services
) -> None:
    coordinator = await _position_room(hass, valve_max_opening=30)
    _room_temp(hass, 19.0)
    await _run(hass, coordinator)
    assert coordinator.valve_openings[VALVE] == 30

    await coordinator.async_set_valve_power(VALVE, 80)
    assert coordinator.valve_openings[VALVE] == 80


async def test_power_ends_at_the_next_schedule_change(
    hass: HomeAssistant, services: Services
) -> None:
    coordinator = await _position_room(hass)
    _room_temp(hass, 21.5)
    await coordinator.async_set_valve_power(VALVE, 50)
    _age_hold(coordinator, 3)  # set well before the change

    await coordinator.async_scheduled_targets("room", {"low": 21.0})
    await hass.async_block_till_done()

    assert VALVE not in coordinator.valve_power
    assert coordinator.valve_openings[VALVE] == 0


async def test_power_set_just_before_a_change_holds_one_more_block(
    hass: HomeAssistant, services: Services
) -> None:
    coordinator = await _position_room(hass)
    _room_temp(hass, 21.5)
    await coordinator.async_set_valve_power(VALVE, 50)

    await coordinator.async_scheduled_targets("room", {"low": 21.0})
    assert coordinator.valve_power[VALVE] == 50
    assert "until the schedule after next" in coordinator.room_decisions["room"].note

    await coordinator.async_scheduled_targets("room", {"low": 19.0})  # ~same time: one change
    assert coordinator.valve_power[VALVE] == 50
    coordinator.schedule.room("room").last_change -= timedelta(hours=1)
    await coordinator.async_scheduled_targets("room", {"low": 20.0})
    assert VALVE not in coordinator.valve_power


async def test_open_window_pauses_the_power(
    hass: HomeAssistant, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    coordinator = await _position_room(hass)
    monkeypatch.setattr(RoomWindow, "update", lambda *args, **kwargs: "sensor")
    _room_temp(hass, 19.0)
    await coordinator.async_set_valve_power(VALVE, 70)
    assert coordinator.valve_openings[VALVE] == 0
    assert coordinator.valve_power[VALVE] == 70


async def test_preset_auto_and_away(hass: HomeAssistant, services: Services) -> None:
    coordinator = await _position_room(hass)
    _room_temp(hass, 21.5)
    await coordinator.async_set_valve_power(VALVE, 70)
    await coordinator.async_set_valve_power(VALVE, None)
    assert VALVE not in coordinator.valve_power
    assert coordinator.valve_openings[VALVE] == 0

    await coordinator.async_set_valve_power(VALVE, 70)
    await coordinator.async_set_away(True)
    assert coordinator.valve_power == {}
    with pytest.raises(ServiceValidationError):
        await coordinator.async_set_valve_power(VALVE, 70)


async def test_radiator_target_by_hand(hass: HomeAssistant, services: Services) -> None:
    """The same as turning the valve itself: the room's target, radiators
    only, still by opening; it ends a power set by hand."""
    coordinator = await _position_room(hass)
    _room_temp(hass, 21.5)
    await coordinator.async_set_valve_power(VALVE, 40)
    services.clear()

    await coordinator.async_set_radiator_target(VALVE, 23.0)
    await hass.async_block_till_done()

    assert VALVE not in coordinator.valve_power
    assert coordinator.overrides["room"].device == VALVE
    assert services.to("climate.set_temperature", THERMOSTAT)[-1]["temperature"] == 23.0
    # The valve's own setpoint isn't touched for the target.
    assert all(c["temperature"] == 35 for c in services.to("climate.set_temperature", VALVE))


def test_meters_count_a_held_valve_while_the_boiler_fires(hass: HomeAssistant) -> None:
    hass.states.async_set(VALVE, "heat", {"hvac_action": "idle"})
    assert valve_opening(hass, VALVE, 40.0, boiler_firing=True) == pytest.approx(0.4)
    assert valve_opening(hass, VALVE, 40.0, boiler_firing=False) == 0.0
    assert valve_opening(hass, VALVE) == 0.0


# -- The entities ---------------------------------------------------------------


async def _setup(hass: HomeAssistant) -> MockConfigEntry:
    _register_trvzb(hass, position=True)
    _thermostat(hass, 21)
    hass.states.async_set(
        VALVE,
        "heat",
        {
            "friendly_name": "Room radiator valve",
            "temperature": 35.0,
            "hvac_action": "idle",
            "hvac_modes": ["off", "auto", "heat"],
            "min_temp": 4,
            "max_temp": 35,
        },
    )
    _emma(hass, own=20.0)
    _room_temp(hass, 19.0)
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        unique_id=DOMAIN,
        options={OPT_GENERAL: {}, OPT_BOILER: _emma_boiler(valve_control="position")},
        subentries_data=[_room(radiator_entities=[VALVE])],
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await entry.runtime_data.coordinator.async_run_once()
    await hass.async_block_till_done()
    return entry


async def test_radiator_entities(hass: HomeAssistant, services: Services) -> None:
    entry = await _setup(hass)
    coordinator = entry.runtime_data.coordinator

    control = hass.states.get(CONTROL)
    assert control.state == "heat"
    assert control.attributes["temperature"] == 21
    assert control.attributes["current_temperature"] == 19.0
    assert control.attributes["hvac_action"] == "heating"
    assert control.attributes["hvac_modes"] == ["off", "heat"]

    power = hass.states.get(POWER)
    assert power.state == "on"
    assert power.attributes["percentage"] == 100
    assert power.attributes["preset_mode"] == "auto"
    assert power.attributes["friendly_name"] == "Room radiator power"

    await hass.services.async_call(
        "fan", "set_percentage", {"entity_id": POWER, "percentage": 45}, blocking=True
    )
    await hass.async_block_till_done()
    power = hass.states.get(POWER)
    assert power.attributes["percentage"] == 45
    assert power.attributes["preset_mode"] is None
    assert power.attributes["set_by_hand"] is True

    await hass.services.async_call("fan", "turn_off", {"entity_id": POWER}, blocking=True)
    await hass.async_block_till_done()
    assert hass.states.get(POWER).state == "off"
    assert hass.states.get(CONTROL).attributes["hvac_action"] == "idle"

    # Warm room, back to CozyNomics: closed, idle.
    hass.states.async_set(SENSOR, "21.6")
    await hass.services.async_call(
        "fan", "set_preset_mode", {"entity_id": POWER, "preset_mode": "auto"}, blocking=True
    )
    await hass.async_block_till_done()
    assert coordinator.valve_power == {}
    assert hass.states.get(POWER).state == "off"
    assert hass.states.get(CONTROL).attributes["hvac_action"] == "idle"


def test_radiator_name_under_a_renamed_room(hass: HomeAssistant) -> None:
    """The room "Bedroom" whose device was renamed "Master bedroom"."""
    from homeassistant.helpers import device_registry as dr

    from custom_components.cozynomics.fan import _radiator_name

    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(DOMAIN, "room_bedroom")}, name="Bedroom"
    )
    dr.async_get(hass).async_update_device(device.id, name_by_user="Master bedroom")
    hass.states.async_set(VALVE, "heat", {"friendly_name": "Master bedroom radiator valve"})
    room = {"id": "bedroom", "name": "Bedroom"}
    assert _radiator_name(hass, VALVE, room) == "radiator power"
