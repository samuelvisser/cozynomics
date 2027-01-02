"""The automation blueprints in blueprints/automation/cozynomics/.

Each runs as a real automation built from the blueprint, against made-up
entities; the actions it calls are recorded instead of carried out, except for
the helpers (input_boolean, input_text) whose state the blueprint reads back.
"""

from __future__ import annotations

import shutil
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
    async_mock_service,
)

BLUEPRINTS = Path(__file__).parent.parent / "blueprints" / "automation" / "cozynomics"


@pytest.fixture
def blueprints(hass: HomeAssistant) -> None:
    target = Path(hass.config.path("blueprints/automation/cozynomics"))
    target.mkdir(parents=True, exist_ok=True)
    for path in BLUEPRINTS.glob("*.yaml"):
        shutil.copy(path, target / path.name)


async def _automation(hass: HomeAssistant, blueprint: str, inputs: dict[str, Any]) -> None:
    assert await async_setup_component(
        hass,
        "automation",
        {
            "automation": {
                "alias": blueprint,
                "use_blueprint": {"path": f"cozynomics/{blueprint}.yaml", "input": inputs},
            }
        },
    )
    await hass.async_block_till_done()
    assert hass.states.get(f"automation.{blueprint}").state == "on"


async def _flag(hass: HomeAssistant, name: str = "away", initial: bool = False) -> str:
    assert await async_setup_component(
        hass, "input_boolean", {"input_boolean": {name: {"initial": initial}}}
    )
    return f"input_boolean.{name}"


async def _settle() -> None:
    import asyncio

    for _ in range(20):
        await asyncio.sleep(0)


def _room(hass: HomeAssistant, room: str, entities: dict[str, tuple[str, dict]]) -> None:
    """A made-up CozyNomics room device with entities (suffix -> state, attributes)."""
    entry = MockConfigEntry(domain="cozynomics", entry_id=f"entry_{room}")
    entry.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={("cozynomics", f"room_{room}")}, name=room
    )
    registry = er.async_get(hass)
    for entity_id, (state, attributes) in entities.items():
        domain, object_id = entity_id.split(".")
        registry.async_get_or_create(
            domain,
            "cozynomics",
            entity_id,
            suggested_object_id=object_id,
            device_id=device.id,
            config_entry=entry,
        )
        hass.states.async_set(entity_id, state, attributes)


@pytest.mark.usefixtures("blueprints")
async def test_alerts_urgent_only_as_critical(hass: HomeAssistant) -> None:
    calls = async_mock_service(hass, "notify", "phone")
    await _automation(
        hass, "alert_notifications", {"notify_services": ["notify.phone"], "which": "urgent"}
    )
    hass.bus.async_fire(
        "cozynomics_alert",
        {"kind": "radiator_advice", "urgent": False, "room_id": "a", "title": "T", "message": "M"},
    )
    hass.bus.async_fire(
        "cozynomics_alert",
        {"kind": "frost_emergency", "urgent": True, "room_id": "a", "title": "Frost", "message": "Cold"},
    )
    await hass.async_block_till_done()
    assert len(calls) == 1
    assert calls[0].data["title"] == "Frost"
    assert calls[0].data["data"]["push"]["interruption-level"] == "critical"
    assert calls[0].data["data"]["tag"] == "cozynomics_frost_emergency_a"


@pytest.mark.usefixtures("blueprints")
async def test_alerts_by_kind(hass: HomeAssistant) -> None:
    calls = async_mock_service(hass, "notify", "phone")
    await _automation(
        hass,
        "alert_notifications",
        {"notify_services": ["notify.phone"], "kinds": ["radiator_advice"], "critical": False},
    )
    for kind in ("frost_emergency", "radiator_advice", "something_new"):
        hass.bus.async_fire(
            "cozynomics_alert", {"kind": kind, "urgent": True, "title": kind, "message": "M"}
        )
    await hass.async_block_till_done()
    assert [c.data["title"] for c in calls] == ["radiator_advice"]
    assert "push" not in calls[0].data["data"]


@pytest.mark.usefixtures("blueprints")
async def test_alerts_open_their_page_on_tap(hass: HomeAssistant) -> None:
    calls = async_mock_service(hass, "notify", "phone")
    await _automation(hass, "alert_notifications", {"notify_services": ["notify.phone"]})
    hass.bus.async_fire(
        "cozynomics_alert",
        {"kind": "radiator_advice", "urgent": True, "room_id": "a", "title": "T",
         "message": "M", "url": "/config/devices/device/x"},
    )
    hass.bus.async_fire("cozynomics_alert", {"kind": "radiator_advice", "title": "T", "message": "M"})
    await hass.async_block_till_done()
    assert calls[0].data["data"]["url"] == "/config/devices/device/x"
    assert calls[0].data["data"]["clickAction"] == "/config/devices/device/x"
    assert calls[0].data["data"]["push"]["interruption-level"] == "critical"
    assert "url" not in calls[1].data["data"]


@pytest.mark.usefixtures("blueprints")
async def test_alerts_open_a_page_of_your_own(hass: HomeAssistant) -> None:
    calls = async_mock_service(hass, "notify", "phone")
    await _automation(
        hass, "alert_notifications",
        {"notify_services": ["notify.phone"], "open_page": "/home/room-{room_slug}"},
    )
    for room in ("baby_room", None):
        hass.bus.async_fire(
            "cozynomics_alert",
            {"kind": "radiator_advice", "room_id": room, "title": "T", "message": "M",
             "url": "/config/devices/device/x"},
        )
    await hass.async_block_till_done()
    assert [c.data["data"]["url"] for c in calls] == [
        "/home/room-baby-room", "/config/devices/device/x",
    ]


@pytest.mark.usefixtures("blueprints")
async def test_attention_after_a_while_then_cleared(hass: HomeAssistant, freezer: Any) -> None:
    calls = async_mock_service(hass, "notify", "phone")
    sensor = "binary_sensor.cozynomics_study_attention_needed"
    _room(hass, "Study", {sensor: ("off", {"reason": ""})})
    await _automation(
        hass,
        "attention_notifications",
        {"attention_sensors": [sensor], "notify_services": ["notify.phone"], "minutes": 30},
    )
    hass.states.async_set(sensor, "on", {"reason": "its AC is offline"})
    await hass.async_block_till_done()
    assert calls == []

    later = dt_util.utcnow() + timedelta(minutes=31)
    freezer.move_to(later)
    async_fire_time_changed(hass, later)
    await hass.async_block_till_done()
    assert len(calls) == 1
    assert calls[0].data["title"] == "Study needs attention"
    assert calls[0].data["message"] == "its AC is offline"

    hass.states.async_set(sensor, "off", {"reason": ""})
    await hass.async_block_till_done()
    assert calls[-1].data["message"] == "clear_notification"

    # A short blip is neither told nor cleared.
    hass.states.async_set(sensor, "on", {"reason": "x"})
    await hass.async_block_till_done()
    hass.states.async_set(sensor, "off", {"reason": ""})
    await hass.async_block_till_done()
    assert len(calls) == 2


@pytest.mark.usefixtures("blueprints")
async def test_away_from_home(hass: HomeAssistant) -> None:
    flag = await _flag(hass)
    assert await async_setup_component(
        hass, "input_text", {"input_text": {"away_rooms": {"max": 255}}}
    )
    turn_off = async_mock_service(hass, "climate", "turn_off")
    set_mode = async_mock_service(hass, "climate", "set_hvac_mode")
    scenes = async_mock_service(hass, "scene", "turn_on")
    # Study: no schedule. Lounge: scheduled. Nursery: in a "No schedule" slot.
    # Hall: already off when Away began.
    _room(
        hass,
        "Study",
        {
            "climate.cozynomics_study": ("heat", {}),
            "select.cozynomics_study_scheduled_preset": ("unknown", {}),
            "number.cozynomics_study_scheduled_temperature": ("unknown", {}),
        },
    )
    _room(
        hass,
        "Lounge",
        {
            "climate.cozynomics_lounge": ("auto", {}),
            "select.cozynomics_lounge_scheduled_preset": ("unknown", {}),
            "number.cozynomics_lounge_scheduled_temperature": ("15.0", {}),
        },
    )
    _room(
        hass,
        "Nursery",
        {
            "climate.cozynomics_nursery": ("heat", {}),
            "select.cozynomics_nursery_scheduled_preset": ("No schedule", {}),
            "number.cozynomics_nursery_scheduled_temperature": ("19.0", {}),
        },
    )
    _room(hass, "Hall", {"climate.cozynomics_hall": ("off", {})})
    rooms = [f"climate.cozynomics_{r}" for r in ("study", "lounge", "nursery", "hall")]
    await _automation(
        hass,
        "away_from_home",
        {
            "away_flag": flag,
            "rooms": rooms,
            "memory": "input_text.away_rooms",
            "scenes": ["scene.lights_off"],
            "restore_delay": 0,
        },
    )

    await hass.services.async_call("input_boolean", "turn_on", {"entity_id": flag}, blocking=True)
    await hass.async_block_till_done()
    assert hass.states.get("input_text.away_rooms").state == (
        "cozynomics_study=heat,cozynomics_lounge=auto,cozynomics_nursery=heat"
    )
    assert turn_off[0].data["entity_id"] == rooms
    assert scenes[0].data["entity_id"] == ["scene.lights_off"]

    for room in rooms:
        hass.states.async_set(room, "off")
    await hass.services.async_call("input_boolean", "turn_off", {"entity_id": flag}, blocking=True)
    await hass.async_block_till_done()
    assert sorted((c.data["entity_id"], c.data["hvac_mode"]) for c in set_mode) == [
        (["climate.cozynomics_nursery"], "heat"),
        (["climate.cozynomics_study"], "heat"),
    ]
    assert hass.states.get("input_text.away_rooms").state == ""


@pytest.mark.usefixtures("blueprints")
async def test_room_schedule(hass: HomeAssistant) -> None:
    numbers = async_mock_service(hass, "number", "set_value")
    selects = async_mock_service(hass, "select", "select_option")
    schedule = "schedule.study_heating"
    hass.states.async_set(schedule, "off")
    await _automation(
        hass,
        "room_schedule",
        {
            "schedule": schedule,
            "scheduled_temperature": "number.cozynomics_study_scheduled_temperature",
            "scheduled_cooling_temperature": [
                "number.cozynomics_study_scheduled_cooling_temperature"
            ],
            "scheduled_preset": ["select.cozynomics_study_scheduled_preset"],
            "on_temperature": 20.5,
            "off_preset": "Eco",
        },
    )

    hass.states.async_set(schedule, "on", {"next_event": "a"})
    await hass.async_block_till_done()
    assert [(c.data["entity_id"], c.data["value"]) for c in numbers] == [
        (["number.cozynomics_study_scheduled_temperature"], 20.5),
        (["number.cozynomics_study_scheduled_cooling_temperature"], 24.0),
    ]

    # Only the next event changed: nothing to write.
    hass.states.async_set(schedule, "on", {"next_event": "b"})
    await hass.async_block_till_done()
    assert len(numbers) == 2

    # The next block has its own temperature.
    hass.states.async_set(schedule, "on", {"next_event": "c", "temperature": 18})
    await hass.async_block_till_done()
    assert numbers[2].data["value"] == 18.0

    hass.states.async_set(schedule, "off", {"next_event": "d"})
    await hass.async_block_till_done()
    assert selects[0].data == {
        "entity_id": ["select.cozynomics_study_scheduled_preset"],
        "option": "Eco",
    }

    # Coming back after a restart writes nothing: a change by hand still holds.
    hass.states.async_set(schedule, "unavailable")
    await hass.async_block_till_done()
    hass.states.async_set(schedule, "on")
    await hass.async_block_till_done()
    assert len(numbers) == 4 and len(selects) == 1


@pytest.mark.usefixtures("blueprints")
async def test_away_from_presence(hass: HomeAssistant) -> None:
    flag = await _flag(hass)
    hass.states.async_set("person.a", "home")
    hass.states.async_set("person.b", "not_home")
    await _automation(
        hass,
        "away_from_presence",
        {"away_flag": flag, "people": ["person.a", "person.b"], "away_minutes": 0},
    )
    hass.states.async_set("person.a", "Work")
    await hass.async_block_till_done()
    assert hass.states.get(flag).state == "on"

    hass.states.async_set("person.b", "home")
    await hass.async_block_till_done()
    assert hass.states.get(flag).state == "off"


@pytest.mark.usefixtures("blueprints")
async def test_away_from_presence_ignores_unknown(hass: HomeAssistant) -> None:
    flag = await _flag(hass, initial=True)
    hass.states.async_set("person.a", "not_home")
    hass.states.async_set("person.b", "not_home")
    await _automation(
        hass,
        "away_from_presence",
        {"away_flag": flag, "people": ["person.a", "person.b"], "away_minutes": 0},
    )
    hass.states.async_set("person.a", "unavailable")
    await hass.async_block_till_done()
    hass.states.async_set("person.a", "home")
    await hass.async_block_till_done()
    assert hass.states.get(flag).state == "on"


@pytest.mark.usefixtures("blueprints")
async def test_warm_up_on_return(hass: HomeAssistant) -> None:
    flag = await _flag(hass, initial=True)
    turn_on = async_mock_service(hass, "switch", "turn_on")
    _room(
        hass,
        "Study",
        {
            "climate.cozynomics_study": ("heat", {"current_temperature": 14.5}),
            "switch.cozynomics_study_full_blast": ("off", {}),
        },
    )
    _room(
        hass,
        "Lounge",
        {
            "climate.cozynomics_lounge": ("heat", {"current_temperature": 18.0}),
            "switch.cozynomics_lounge_full_blast": ("off", {}),
        },
    )
    _room(
        hass,
        "Hall",
        {
            "climate.cozynomics_hall": ("off", {"current_temperature": 12.0}),
            "switch.cozynomics_hall_full_blast": ("off", {}),
        },
    )
    await _automation(
        hass,
        "warm_up_on_return",
        {
            "away_flag": flag,
            "full_blast_switches": [
                f"switch.cozynomics_{r}_full_blast" for r in ("study", "lounge", "hall")
            ],
            "delay": 0,
        },
    )
    await hass.services.async_call("input_boolean", "turn_off", {"entity_id": flag}, blocking=True)
    await hass.async_block_till_done()
    assert [c.data["entity_id"] for c in turn_on] == [["switch.cozynomics_study_full_blast"]]


@pytest.mark.usefixtures("blueprints")
async def test_gas_heating_split(hass: HomeAssistant) -> None:
    selects = async_mock_service(hass, "select", "select_option")
    hass.states.async_set("binary_sensor.boiler_heating", "off")
    hass.states.async_set("sensor.gas_meter", "100.0")
    await _automation(
        hass,
        "gas_heating_split",
        {
            "heat_demand": "binary_sensor.boiler_heating",
            "gas_meter": "sensor.gas_meter",
            "tariff_select": "select.gas_use",
        },
    )
    hass.states.async_set("binary_sensor.boiler_heating", "on")
    await hass.async_block_till_done()
    assert selects[-1].data["option"] == "space_heating"

    # After heating it waits for the next reading before switching back.
    # (The run keeps waiting, so don't wait for it to finish.)
    hass.states.async_set("binary_sensor.boiler_heating", "off")
    await _settle()
    assert len(selects) == 1
    hass.states.async_set("sensor.gas_meter", "100.1")
    await _settle()
    later = dt_util.utcnow() + timedelta(seconds=3)
    async_fire_time_changed(hass, later)
    await hass.async_block_till_done()
    assert selects[-1].data["option"] == "hot_water_other"


@pytest.mark.usefixtures("blueprints")
async def test_gas_heating_split_numeric_demand(hass: HomeAssistant) -> None:
    selects = async_mock_service(hass, "select", "select_option")
    hass.states.async_set("sensor.boiler_heat_demand", "0")
    await _automation(
        hass,
        "gas_heating_split",
        {
            "heat_demand": "sensor.boiler_heat_demand",
            "gas_meter": "sensor.gas_meter",
            "tariff_select": "select.gas_use",
            "heating_tariff": "heating",
        },
    )
    hass.states.async_set("sensor.boiler_heat_demand", "100")
    await hass.async_block_till_done()
    assert selects[-1].data["option"] == "heating"


async def _leave_setup(hass: HomeAssistant, **inputs: Any) -> tuple[str, str, str]:
    assert await async_setup_component(hass, "homeassistant", {})
    assert await async_setup_component(
        hass,
        "input_boolean",
        {"input_boolean": {"armed": {}, "away": {"initial": True}, "heading_home": {}}},
    )
    armed, away, heading = (
        f"input_boolean.{name}" for name in ("armed", "away", "heading_home")
    )
    assert await async_setup_component(
        hass, "input_text", {"input_text": {"warm_up_spot": {"max": 100}}}
    )
    hass.states.async_set(
        "person.sam", "not_home", {"latitude": 52.0, "longitude": 5.0, "gps_accuracy": 10}
    )
    _room(
        hass,
        "Study",
        {
            "climate.cozynomics_study": (
                "heat", {"current_temperature": 15.0, "target_temp_low": 19.0}
            ),
            "switch.cozynomics_study_full_blast": ("off", {}),
        },
    )
    _room(
        hass,
        "Lounge",
        {
            "climate.cozynomics_lounge": ("heat", {"current_temperature": 18.5, "temperature": 19.0}),
            "switch.cozynomics_lounge_full_blast": ("off", {}),
        },
    )
    await _automation(
        hass,
        "warm_up_when_leaving",
        {
            "person": "person.sam",
            "armed": armed,
            "spot": "input_text.warm_up_spot",
            "away_flags": [away],
            "heading_home_flags": [heading],
            "full_blast_switches": [
                "switch.cozynomics_study_full_blast", "switch.cozynomics_lounge_full_blast"
            ],
            "delay": 0,
            **inputs,
        },
    )
    return armed, away, heading


def _move(hass: HomeAssistant, lat: float, lon: float = 5.0, accuracy: float = 10) -> None:
    hass.states.async_set(
        "person.sam", "not_home", {"latitude": lat, "longitude": lon, "gps_accuracy": accuracy}
    )


async def _later(hass: HomeAssistant, freezer: Any, minutes: float) -> None:
    later = dt_util.utcnow() + timedelta(minutes=minutes)
    freezer.move_to(later)
    async_fire_time_changed(hass, later)
    await hass.async_block_till_done()


@pytest.mark.usefixtures("blueprints")
async def test_warm_up_when_leaving(hass: HomeAssistant, freezer: Any) -> None:
    turn_on = async_mock_service(hass, "switch", "turn_on")
    armed, away, heading = await _leave_setup(hass)
    await hass.services.async_call("input_boolean", "turn_on", {"entity_id": armed}, blocking=True)
    await hass.async_block_till_done()
    assert hass.states.get("input_text.warm_up_spot").state.startswith("52.000000,5.000000,")

    # Walking around the spot (about 300 m) and a rough location jump do nothing.
    await _later(hass, freezer, 20)
    _move(hass, 52.0027)
    await hass.async_block_till_done()
    _move(hass, 52.05, accuracy=1500)
    await hass.async_block_till_done()
    assert hass.states.get(armed).state == "on"
    assert hass.states.get(away).state == "on"

    # Leaving (about 2 km): Away off, heading home on, only the cold room on full blast.
    _move(hass, 52.018)
    await hass.async_block_till_done()
    assert hass.states.get(armed).state == "off"
    assert hass.states.get(away).state == "off"
    assert hass.states.get(heading).state == "on"
    assert hass.states.get("input_text.warm_up_spot").state == ""
    assert [c.data["entity_id"] for c in turn_on] == [["switch.cozynomics_study_full_blast"]]

    # Once fired, it stays off: later moves do nothing.
    _move(hass, 52.05)
    await hass.async_block_till_done()
    assert len(turn_on) == 1


@pytest.mark.usefixtures("blueprints")
async def test_warm_up_when_leaving_switched_on_on_the_way(hass: HomeAssistant, freezer: Any) -> None:
    armed, away, _ = await _leave_setup(hass, stay=15)
    await hass.services.async_call("input_boolean", "turn_on", {"entity_id": armed}, blocking=True)
    await hass.async_block_till_done()

    # Still driving: each move within the stay time moves the spot along.
    for step in range(1, 4):
        await _later(hass, freezer, 5)
        _move(hass, 52.0 + step * 0.05)
        await hass.async_block_till_done()
        assert hass.states.get(armed).state == "on"
    assert hass.states.get("input_text.warm_up_spot").state.startswith("52.150000,")

    # Arrived and stayed; then leaving fires.
    await _later(hass, freezer, 60)
    _move(hass, 52.13)
    await hass.async_block_till_done()
    assert hass.states.get(armed).state == "off"
    assert hass.states.get(away).state == "off"


@pytest.mark.usefixtures("blueprints")
async def test_warm_up_when_leaving_gives_up(hass: HomeAssistant, freezer: Any) -> None:
    armed, away, heading = await _leave_setup(hass, expire=2)
    hass.states.async_set("input_boolean.away", "off")
    await hass.services.async_call("input_boolean", "turn_on", {"entity_id": armed}, blocking=True)
    await hass.async_block_till_done()
    await _later(hass, freezer, 121)
    assert hass.states.get(armed).state == "off"
    assert hass.states.get("input_text.warm_up_spot").state == ""

    # Home again also switches it off, without warming anything.
    await hass.services.async_call("input_boolean", "turn_on", {"entity_id": armed}, blocking=True)
    await hass.async_block_till_done()
    hass.states.async_set("person.sam", "home", {"latitude": 52.3, "longitude": 5.0, "gps_accuracy": 10})
    await hass.async_block_till_done()
    assert hass.states.get(armed).state == "off"
    assert hass.states.get(heading).state == "off"
