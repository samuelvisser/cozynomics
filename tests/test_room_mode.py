"""Room modes: off, heat, cool, auto and frost protection (room_mode.py)."""

from __future__ import annotations

import json
from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from homeassistant.config_entries import ConfigSubentryData
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.cozynomics.const import (
    DEFAULT_BOILER,
    DOMAIN,
    OPT_BOILER,
    OPT_GENERAL,
    SUBENTRY_ROOM,
)
from custom_components.cozynomics.hand_memory import KEPT
from custom_components.cozynomics.migration import CONFIG_ENTRY_VERSION
from custom_components.cozynomics.room_mode import (
    ROOM_MODE_AUTO,
    ROOM_MODE_COOL,
    ROOM_MODE_FROST,
    ROOM_MODE_HEAT,
    ROOM_MODE_OFF,
    frost_limit,
    hvac_for_mode,
    mode_from_hvac,
    mode_options,
)

from .test_decision_loop import (
    EMMA,
    VALVE,
    Services,
    _coordinator,
    _emma,
    _emma_boiler,
    _room,
    _room_temp,
    _run,
)
from .test_decision_loop import (
    THERMOSTAT as PLAIN_THERMOSTAT,
)

THERMOSTAT = "climate.cozynomics_bedroom"
MODE = "select.cozynomics_bedroom_room_mode"
PRESET = "select.cozynomics_bedroom_scheduled_preset"
SCHEDULED = "number.cozynomics_bedroom_scheduled_temperature"
SENSOR = "sensor.bedroom_temperature"
AC = "climate.bedroom_ac"
STANDBY = DEFAULT_BOILER["valve_standby_temp"]


# -- The mapping ---------------------------------------------------------------------


def test_both_off_modes_show_as_off_on_the_thermostat() -> None:
    hvacs = ["off", "heat", "cool", "heat_cool"]
    assert hvac_for_mode(ROOM_MODE_FROST, hvacs) == "off"
    assert hvac_for_mode(ROOM_MODE_OFF, hvacs) == "off"
    assert hvac_for_mode(ROOM_MODE_AUTO, hvacs) == "heat_cool"
    assert mode_from_hvac("off", ROOM_MODE_FROST) == ROOM_MODE_FROST
    assert mode_from_hvac("heat_cool", ROOM_MODE_FROST) == ROOM_MODE_AUTO


def test_a_heat_only_room_offers_no_cool() -> None:
    assert mode_options(["off", "heat", "auto"]) == [
        ROOM_MODE_OFF, ROOM_MODE_HEAT, ROOM_MODE_AUTO, ROOM_MODE_FROST
    ]


# -- In Home Assistant -----------------------------------------------------------------


async def _setup(hass: HomeAssistant, **room: Any) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=CONFIG_ENTRY_VERSION,
        unique_id=DOMAIN,
        options={OPT_GENERAL: {}, OPT_BOILER: dict(DEFAULT_BOILER)},
        subentries_data=[
            ConfigSubentryData(
                data={
                    "room_id": "bedroom",
                    "name": "Bedroom",
                    "current_temp_entity": SENSOR,
                    "ac_entities": [AC],
                    **room,
                },
                subentry_type=SUBENTRY_ROOM,
                title="Bedroom",
                unique_id="bedroom",
            )
        ],
    )
    entry.add_to_hass(hass)
    hass.states.async_set(SENSOR, "18.0")
    hass.states.async_set(AC, "off", {"temperature": 20, "target_temp_step": 1})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def _select(hass: HomeAssistant, entity_id: str, option: str) -> None:
    await hass.services.async_call(
        "select", "select_option", {"entity_id": entity_id, "option": option}, blocking=True
    )
    await hass.async_block_till_done()


async def _hvac(hass: HomeAssistant, mode: str) -> None:
    await hass.services.async_call(
        "climate", "set_hvac_mode", {"entity_id": THERMOSTAT, "hvac_mode": mode}, blocking=True
    )
    await hass.async_block_till_done()


async def _cycle(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    await entry.runtime_data.coordinator.async_run_once()
    await hass.async_block_till_done()


async def test_the_room_mode_select_sets_the_thermostat(hass: HomeAssistant) -> None:
    await _setup(hass)
    assert hass.states.get(MODE).attributes["options"] == [
        ROOM_MODE_OFF, ROOM_MODE_HEAT, ROOM_MODE_COOL, ROOM_MODE_AUTO, ROOM_MODE_FROST
    ]

    await _select(hass, MODE, ROOM_MODE_HEAT)
    assert hass.states.get(THERMOSTAT).state == "heat"
    assert hass.states.get(MODE).state == ROOM_MODE_HEAT

    await _select(hass, MODE, ROOM_MODE_FROST)
    assert hass.states.get(THERMOSTAT).state == "off"
    assert hass.states.get(MODE).state == ROOM_MODE_FROST

    await _select(hass, MODE, ROOM_MODE_OFF)
    assert hass.states.get(THERMOSTAT).state == "off"
    assert hass.states.get(MODE).state == ROOM_MODE_OFF

    await _select(hass, MODE, ROOM_MODE_AUTO)
    assert hass.states.get(THERMOSTAT).state == "heat_cool"


@pytest.mark.parametrize(("off_mode", "expected"), [(None, ROOM_MODE_FROST), ("off", ROOM_MODE_OFF)])
async def test_switching_the_thermostat_off_uses_the_rooms_off_mode(
    hass: HomeAssistant, off_mode: str | None, expected: str
) -> None:
    await _setup(hass, **({"off_mode": off_mode} if off_mode else {}))
    await _hvac(hass, "heat")
    await _select(hass, MODE, ROOM_MODE_OFF if expected == ROOM_MODE_FROST else ROOM_MODE_FROST)
    await _hvac(hass, "heat")
    await _hvac(hass, "off")  # the Home app
    assert hass.states.get(MODE).state == expected


async def test_a_room_in_frost_protection_turns_on_when_too_cold(hass: HomeAssistant) -> None:
    entry = await _setup(hass)
    await _hvac(hass, "heat")
    await hass.services.async_call(
        "climate", "set_temperature",
        {"entity_id": THERMOSTAT, "target_temp_low": 20, "target_temp_high": 25},
        blocking=True,
    )
    await _select(hass, MODE, ROOM_MODE_FROST)
    await _cycle(hass, entry)
    assert hass.states.get("sensor.bedroom_reasoning").state.startswith("frost protection")

    hass.states.async_set(SENSOR, str(STANDBY - 0.5))
    await _cycle(hass, entry)
    state = hass.states.get(THERMOSTAT)
    assert state.state == "heat"
    assert state.attributes["target_temp_low"] == STANDBY + 2
    assert hass.states.get(MODE).state == ROOM_MODE_HEAT

    hass.states.async_set(SENSOR, str(STANDBY + 1))
    await _cycle(hass, entry)
    assert hass.states.get(THERMOSTAT).state == "heat"  # not there yet

    hass.states.async_set(SENSOR, str(STANDBY + 2.1))
    await _cycle(hass, entry)
    state = hass.states.get(THERMOSTAT)
    assert state.state == "off"
    assert state.attributes["target_temp_low"] == 20  # its own setpoint back
    assert hass.states.get(MODE).state == ROOM_MODE_FROST


async def test_a_room_switched_off_doesnt_turn_on_when_cold(hass: HomeAssistant) -> None:
    entry = await _setup(hass)
    await _select(hass, MODE, ROOM_MODE_OFF)
    hass.states.async_set(SENSOR, str(STANDBY - 3))
    await _cycle(hass, entry)
    assert hass.states.get(THERMOSTAT).state == "off"


async def test_a_person_changing_a_woken_room_keeps_it_on(hass: HomeAssistant) -> None:
    entry = await _setup(hass)
    await _select(hass, MODE, ROOM_MODE_FROST)
    hass.states.async_set(SENSOR, str(STANDBY - 1))
    await _cycle(hass, entry)
    await hass.services.async_call(
        "climate", "set_temperature",
        {"entity_id": THERMOSTAT, "target_temp_low": 19, "target_temp_high": 25},
        blocking=True,
    )
    hass.states.async_set(SENSOR, str(STANDBY + 5))
    await _cycle(hass, entry)
    assert hass.states.get(THERMOSTAT).state == "heat"


async def test_a_schedule_switches_the_room_to_frost_protection_and_back(
    hass: HomeAssistant,
) -> None:
    entry = await _setup(hass)
    coordinator = entry.runtime_data.coordinator
    await _hvac(hass, "heat")
    coordinator.schedule.room("bedroom").hold = None  # no change by hand pending

    await _select(hass, PRESET, "Frost protection")
    assert hass.states.get(THERMOSTAT).state == "off"
    assert hass.states.get(MODE).state == ROOM_MODE_FROST

    coordinator.schedule.room("bedroom").last_change = None  # the next slot
    await hass.services.async_call(
        "number", "set_value", {"entity_id": SCHEDULED, "value": 20}, blocking=True
    )
    await hass.async_block_till_done()
    state = hass.states.get(THERMOSTAT)
    assert state.state == "heat"
    assert state.attributes["target_temp_low"] == 20


async def test_a_scheduled_temperature_turns_an_off_room_on(hass: HomeAssistant) -> None:
    """Also when the schedule didn't switch it off (by hand earlier, or
    before a restart): the next slot with a temperature turns it on."""
    entry = await _setup(hass)
    coordinator = entry.runtime_data.coordinator
    await _hvac(hass, "off")  # by hand, long before the schedule change
    coordinator.schedule.room("bedroom").hold = None
    await hass.services.async_call(
        "number", "set_value", {"entity_id": SCHEDULED, "value": 20}, blocking=True
    )
    await hass.async_block_till_done()
    assert hass.states.get(THERMOSTAT).state == "heat"


async def test_switched_off_by_hand_just_before_the_schedule_stays_off(
    hass: HomeAssistant,
) -> None:
    entry = await _setup(hass)
    await _hvac(hass, "heat")
    await _hvac(hass, "off")  # by hand, within the window: holds
    entry.runtime_data.coordinator.schedule.room("bedroom").last_change = None
    await hass.services.async_call(
        "number", "set_value", {"entity_id": SCHEDULED, "value": 20}, blocking=True
    )
    await hass.async_block_till_done()
    assert hass.states.get(THERMOSTAT).state == "off"


# -- Radiator valves and the boiler ----------------------------------------------------------


@pytest.fixture
def services(hass: HomeAssistant) -> Services:
    return Services(hass)


def _room_thermostat_off(hass: HomeAssistant) -> None:
    hass.states.async_set(
        PLAIN_THERMOSTAT, "off", {"temperature": 20, "hvac_modes": ["off", "heat"], "min_temp": 7}
    )


def _standby_valve(hass: HomeAssistant, current: float, action: str = "heating") -> None:
    hass.states.async_set(
        VALVE,
        "heat",
        {
            "temperature": STANDBY,
            "current_temperature": current,
            "hvac_action": action,
            "min_temp": 4,
            "max_temp": 35,
        },
    )


async def test_frost_protection_keeps_the_valve_on_standby(
    hass: HomeAssistant, services: Services
) -> None:
    """Even in a room whose valves go off while idle: frost protection
    always keeps them at the frost protection temperature."""
    coordinator = await _coordinator(hass, _room(radiator_entities=[VALVE], valve_idle="off"))
    _room_thermostat_off(hass)
    _room_temp(hass, 18.0)
    _standby_valve(hass, 18.0, "idle")
    await _run(hass, coordinator)
    assert services.to("climate.set_hvac_mode", VALVE) == []

    coordinator.off_modes["room"] = ROOM_MODE_OFF
    await _run(hass, coordinator)
    assert services.to("climate.set_hvac_mode", VALVE) == [{"entity_id": VALVE, "hvac_mode": "off"}]


async def test_a_standby_valve_in_a_guarded_room_doesnt_fire_the_boiler(
    hass: HomeAssistant, services: Services
) -> None:
    """The valve at its frost standby calls for heat by itself; the room's
    own temperature is fine, so CozyNomics doesn't fire the boiler for it
    (it turns the room on itself if it gets that cold)."""
    coordinator = await _coordinator(hass, _room(radiator_entities=[VALVE]), boiler=_emma_boiler())
    _room_thermostat_off(hass)
    _room_temp(hass, STANDBY + 3)
    _standby_valve(hass, STANDBY - 1)  # its own sensor reads low
    _emma(hass, own=20.0)

    await _run(hass, coordinator)
    assert coordinator.boiler_status.valve_entities == []
    assert not coordinator.boiler_status.firing
    assert services.to("climate.set_temperature", EMMA) == []


async def test_a_room_near_its_frost_limit_joins_the_boiler(
    hass: HomeAssistant, services: Services
) -> None:
    """The boiler fires for one room; another room in frost protection a
    little above its limit turns on too, on its radiators, so it doesn't
    fire the boiler on its own a little later. Back once the other is done."""
    other_valve, other_sensor, other_thermostat = (
        "climate.other_valve", "sensor.other_temperature", "climate.other_thermostat"
    )
    coordinator = await _coordinator(
        hass,
        _room(radiator_entities=[VALVE]),
        _room(
            room_id="other", name="Other", radiator_entities=[other_valve],
            thermostat_entity=other_thermostat, current_temp_entity=other_sensor,
        ),
        boiler=_emma_boiler(),
    )
    modes = {"hvac_modes": ["off", "heat"], "min_temp": 7}
    hass.states.async_set(PLAIN_THERMOSTAT, "heat", {"temperature": 21, **modes})
    _room_temp(hass, 18.0)
    hass.states.async_set(
        VALVE, "heat", {"temperature": 21, "hvac_action": "idle", "min_temp": 4, "max_temp": 35}
    )
    hass.states.async_set(other_thermostat, "off", {"temperature": 20, **modes})
    hass.states.async_set(other_sensor, str(STANDBY + 0.5))
    hass.states.async_set(
        other_valve, "heat",
        {"temperature": STANDBY, "hvac_action": "idle", "min_temp": 4, "max_temp": 35},
    )
    _emma(hass, own=20.0)

    await _run(hass, coordinator)
    assert coordinator.boiler_status.firing
    services.clear()
    await _run(hass, coordinator)
    # The room turns on: what it does shows in its state.
    assert services.to("climate.set_hvac_mode", other_thermostat) == [
        {"entity_id": other_thermostat, "hvac_mode": "heat"}
    ]
    assert services.to("climate.set_temperature", other_thermostat) == [
        {"entity_id": other_thermostat, "temperature": STANDBY + 2}
    ]
    hass.states.async_set(other_thermostat, "heat", {"temperature": STANDBY + 2, **modes})
    await _run(hass, coordinator)
    other = coordinator.room_decisions["other"]
    assert other.frost_wake and other.source == "boiler"  # radiators, not the AC

    # The first room is warm: no one else needs the boiler, back to frost protection.
    _room_temp(hass, 21.5)
    await _run(hass, coordinator)
    services.clear()
    await _run(hass, coordinator)
    assert services.to("climate.set_hvac_mode", other_thermostat) == [
        {"entity_id": other_thermostat, "hvac_mode": "off"}
    ]
    assert services.to("climate.set_temperature", other_thermostat) == [
        {"entity_id": other_thermostat, "temperature": 20}
    ]


async def test_a_room_well_above_its_frost_limit_doesnt_join(
    hass: HomeAssistant, services: Services
) -> None:
    other_thermostat, other_sensor = "climate.other_thermostat", "sensor.other_temperature"
    coordinator = await _coordinator(
        hass,
        _room(radiator_entities=[VALVE]),
        _room(
            room_id="other", name="Other", radiator_entities=["climate.other_valve"],
            thermostat_entity=other_thermostat, current_temp_entity=other_sensor,
        ),
        boiler=_emma_boiler(),
    )
    modes = {"hvac_modes": ["off", "heat"], "min_temp": 7}
    hass.states.async_set(PLAIN_THERMOSTAT, "heat", {"temperature": 21, **modes})
    _room_temp(hass, 18.0)
    hass.states.async_set(other_thermostat, "off", {"temperature": 20, **modes})
    hass.states.async_set(other_sensor, str(STANDBY + 3))
    _emma(hass, own=20.0)
    await _run(hass, coordinator)
    await _run(hass, coordinator)
    assert coordinator.boiler_status.firing
    assert services.to("climate.set_hvac_mode", other_thermostat) == []


async def test_no_joining_without_another_room_firing(
    hass: HomeAssistant, services: Services
) -> None:
    coordinator = await _coordinator(hass, _room(radiator_entities=[VALVE]), boiler=_emma_boiler())
    _room_thermostat_off(hass)
    _room_temp(hass, STANDBY + 0.5)
    _standby_valve(hass, STANDBY + 0.5, "idle")
    _emma(hass, own=20.0)
    await _run(hass, coordinator)
    await _run(hass, coordinator)
    assert services.to("climate.set_hvac_mode", PLAIN_THERMOSTAT) == []
    assert not coordinator.boiler_status.firing


def test_cooler_water_makes_gas_heat_cheaper() -> None:
    from custom_components.cozynomics.cost import cooler_water_gain

    assert 1.05 < cooler_water_gain(55, 35) < 1.12
    assert cooler_water_gain(55, 55) == 1.0
    assert cooler_water_gain(None, 35) == 1.0


async def test_a_room_far_below_its_frost_limit_goes_full_blast(
    hass: HomeAssistant, services: Services
) -> None:
    """Frost heating can't keep up: every source at full until it is back."""
    coordinator = await _coordinator(hass, _room(radiator_entities=[VALVE]), boiler=_emma_boiler())
    _room_thermostat_off(hass)
    _room_temp(hass, 1.5)
    _standby_valve(hass, 1.5, "idle")
    _emma(hass, own=20.0)
    await _run(hass, coordinator)
    blast = coordinator.full_blasts["room"]
    assert blast.until == STANDBY + 2

    hass.states.async_set(
        PLAIN_THERMOSTAT, "heat", {"temperature": STANDBY + 2, "hvac_modes": ["off", "heat"]}
    )
    await _run(hass, coordinator)
    decision = coordinator.room_decisions["room"]
    assert decision.full_blast == "heat"
    assert not coordinator.boiler_status.frost_only  # normal water temperature

    _room_temp(hass, STANDBY + 2.1)  # back: full blast and the wake-up end
    await _run(hass, coordinator)
    assert "room" not in coordinator.full_blasts


async def test_frost_heating_gets_no_radiator_base_for_comfort(
    hass: HomeAssistant, services: Services
) -> None:
    from .test_decision_loop import AC, _ac

    coordinator = await _coordinator(
        hass, _room(radiator_entities=[VALVE], ac_entities=[AC]), boiler=_emma_boiler()
    )
    _room_thermostat_off(hass)
    _room_temp(hass, STANDBY - 1)
    _standby_valve(hass, STANDBY - 1, "idle")
    _ac(hass)
    _emma(hass, own=20.0)
    await _run(hass, coordinator)
    assert coordinator.room_decisions["room"].frost_wake
    hass.states.async_set(
        PLAIN_THERMOSTAT, "heat", {"temperature": STANDBY + 2, "hvac_modes": ["off", "heat"]}
    )
    await _run(hass, coordinator)
    decision = coordinator.room_decisions["room"]
    assert decision.source is not None
    assert decision.radiator_assist is None


async def test_one_frost_emergency_brings_every_cold_frost_room_along(
    hass: HomeAssistant, services: Services
) -> None:
    other_sensor, other_thermostat = "sensor.other_temperature", "climate.other_thermostat"
    coordinator = await _coordinator(
        hass,
        _room(radiator_entities=[VALVE]),
        _room(
            room_id="other", name="Other", radiator_entities=["climate.other_valve"],
            thermostat_entity=other_thermostat, current_temp_entity=other_sensor,
        ),
        boiler=_emma_boiler(),
    )
    modes = {"temperature": 20, "hvac_modes": ["off", "heat"], "min_temp": 7}
    _room_thermostat_off(hass)
    _room_temp(hass, 1.5)  # the emergency
    hass.states.async_set(other_thermostat, "off", modes)
    hass.states.async_set(other_sensor, str(STANDBY + 1.5))  # fine on its own
    _emma(hass, own=20.0)
    await _run(hass, coordinator)
    await _run(hass, coordinator)
    assert coordinator.full_blasts["other"].until == STANDBY + 2
    assert services.to("climate.set_hvac_mode", other_thermostat) == [
        {"entity_id": other_thermostat, "hvac_mode": "heat"}
    ]


async def test_an_alert_is_an_event_and_a_notification(hass: HomeAssistant) -> None:
    """CozyNomics tells Home Assistant; an automation decides who hears it."""
    from homeassistant.components import persistent_notification
    from pytest_homeassistant_custom_component.common import async_capture_events

    from custom_components.cozynomics.alerts import EVENT_ALERT, send_alert

    events = async_capture_events(hass, EVENT_ALERT)
    send_alert(
        hass, "frost_emergency", urgent=True, room_id="room", room_name="Room",
        title="Frost emergency: Room", message="cold", notification_id="x",
    )
    await hass.async_block_till_done()
    assert [e.data for e in events] == [{
        "kind": "frost_emergency", "urgent": True, "room_id": "room", "room_name": "Room",
        "title": "Frost emergency: Room", "message": "cold", "entity_id": None, "url": None,
    }]
    assert "x" in persistent_notification._async_get_or_create_notifications(hass)


async def test_an_alert_links_to_where_to_act(hass: HomeAssistant) -> None:
    """The notification and the event carry the page with the setting to change."""
    from homeassistant.components import persistent_notification
    from homeassistant.helpers import device_registry as dr
    from homeassistant.helpers import entity_registry as er
    from pytest_homeassistant_custom_component.common import (
        MockConfigEntry,
        async_capture_events,
    )

    from custom_components.cozynomics.alerts import EVENT_ALERT, send_alert

    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    room = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(DOMAIN, "room_nursery")}
    )
    setting = er.async_get(hass).async_get_or_create(
        "number", DOMAIN, "cozynomics_nursery_radiator_set_to",
        config_entry=entry, device_id=room.id,
    ).entity_id
    events = async_capture_events(hass, EVENT_ALERT)
    for notification_id, entity_id in (("a", setting), ("b", None), ("c", "sensor.loose")):
        send_alert(
            hass, "radiator_advice", room_id="nursery", room_name="Nursery",
            title="Nursery radiator", message="Set it to 20%.",
            notification_id=notification_id, entity_id=entity_id, link_text="Open it",
        )
    await hass.async_block_till_done()
    page = f"/config/devices/device/{room.id}"
    assert [(e.data["entity_id"], e.data["url"]) for e in events] == [
        (setting, page), (None, page), ("sensor.loose", "/history?entity_id=sensor.loose"),
    ]
    assert events[0].data["message"] == "Set it to 20%."
    shown = persistent_notification._async_get_or_create_notifications(hass)["a"]
    assert shown["message"] == f"Set it to 20%.\n\n[Open it]({page})"


# -- Two stages: warmer at first, then the frost protection temperature -------------------


def test_frost_limit_is_warmer_for_its_first_hours() -> None:
    now = dt_util.utcnow()
    general = {"frost_first_temp": 12.0, "frost_first_hours": 24.0}
    assert frost_limit(5.0, {}, general, now - timedelta(hours=23), now) == 12.0
    assert frost_limit(5.0, {}, general, now - timedelta(hours=25), now) == 5.0
    assert frost_limit(5.0, {}, general, None, now) == 5.0
    # The room's own hours win; 0 goes straight down.
    assert frost_limit(5.0, {"frost_first_hours": 0}, general, now, now) == 5.0
    assert frost_limit(5.0, {"frost_first_hours": 48}, general, now - timedelta(hours=30), now) == 12.0
    # Never below the frost protection temperature itself.
    assert frost_limit(14.0, {}, general, now, now) == 14.0
    # Unset: 12 °C for 24 h.
    assert frost_limit(5.0, {}, {}, now - timedelta(hours=1), now) == 12.0


def _frost_boiler() -> dict[str, Any]:
    return {**DEFAULT_BOILER, "valve_standby_temp": 5.0}


def _valve_targets(services: Services) -> list[float]:
    return [call["temperature"] for call in services.to("climate.set_temperature", VALVE)]


async def test_frost_protection_holds_12_degrees_for_a_day_then_5(
    hass: HomeAssistant, services: Services, freezer
) -> None:
    coordinator = await _coordinator(
        hass, _room(radiator_entities=[VALVE], valve_control="thermostatic"), boiler=_frost_boiler()
    )
    _room_thermostat_off(hass)
    _room_temp(hass, 15.0)
    hass.states.async_set(
        VALVE, "heat",
        {"temperature": 5.0, "current_temperature": 15.0, "hvac_action": "idle",
         "min_temp": 4, "max_temp": 35},
    )
    await _run(hass, coordinator)
    assert coordinator.room_mode("room") == ROOM_MODE_FROST
    assert coordinator.room_decisions["room"].frost_limit == 12.0
    assert _valve_targets(services)[-1] == 12.0
    assert "below 12°C" in coordinator.room_decisions["room"].note

    hass.states.async_set(
        VALVE, "heat",
        {"temperature": 12.0, "current_temperature": 15.0, "hvac_action": "idle",
         "min_temp": 4, "max_temp": 35},
    )
    freezer.tick(timedelta(hours=24, minutes=1))
    await _run(hass, coordinator)
    assert coordinator.room_decisions["room"].frost_limit == 5.0
    assert _valve_targets(services)[-1] == 5.0


async def test_a_room_in_its_first_frost_day_turns_on_below_12(
    hass: HomeAssistant, services: Services
) -> None:
    coordinator = await _coordinator(hass, _room(radiator_entities=[VALVE]), boiler=_frost_boiler())
    _room_thermostat_off(hass)
    _room_temp(hass, 11.5)
    _standby_valve(hass, 11.5, "idle")
    await _run(hass, coordinator)
    assert coordinator.room_decisions["room"].frost_wake
    targets = services.to("climate.set_temperature", PLAIN_THERMOSTAT)
    assert targets and targets[-1]["temperature"] == 14.0  # 12 + the 2 °C recovery


async def test_leaving_frost_protection_starts_the_first_stage_over(
    hass: HomeAssistant, services: Services, freezer
) -> None:
    coordinator = await _coordinator(hass, _room(radiator_entities=[VALVE]), boiler=_frost_boiler())
    _room_thermostat_off(hass)
    _room_temp(hass, 15.0)
    _standby_valve(hass, 15.0, "idle")
    await _run(hass, coordinator)
    freezer.tick(timedelta(hours=30))
    await _run(hass, coordinator)
    assert coordinator.frost_limit("room") == 5.0

    hass.states.async_set(
        PLAIN_THERMOSTAT, "heat", {"temperature": 20, "hvac_modes": ["off", "heat"], "min_temp": 7}
    )
    await _run(hass, coordinator)
    assert "room" not in coordinator.frost_since
    _room_thermostat_off(hass)
    await _run(hass, coordinator)
    assert coordinator.frost_limit("room") == 12.0


def test_when_frost_protection_started_survives_a_restart() -> None:
    since = dt_util.utcnow() - timedelta(hours=3)
    before = SimpleNamespace(frost_since={"room": since})
    after = SimpleNamespace(frost_since={})
    kept = next(k for k in KEPT if k.key == "frost_since")
    kept.load(after, json.loads(json.dumps(kept.dump(before))))
    assert after.frost_since == {"room": since}
