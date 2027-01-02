"""A room's temperature, blended and calibrated from all its sensors."""

from __future__ import annotations

from datetime import timedelta

import pytest
from homeassistant.config_entries import SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.cozynomics.config_model import temperature_sources
from custom_components.cozynomics.const import SUBENTRY_ROOM
from custom_components.cozynomics.liveness import (
    MIN_LIMIT,
    CheckIns,
    SensorCheckIns,
    last_seen,
)
from custom_components.cozynomics.roomtemp import (
    TemperatureSource,
    quiet_sources,
    room_current,
    room_measured,
    room_reading,
    room_temperature,
    room_temperature_entities,
)


async def test_weighted_and_corrected(hass: HomeAssistant) -> None:
    hass.states.async_set("sensor.ac", "18.6")
    hass.states.async_set("climate.valve", "heat", {"current_temperature": 20.0})
    hass.states.async_set("sensor.wall", "unavailable")
    sources = [
        TemperatureSource("sensor.ac", 75, -0.6),
        TemperatureSource("climate.valve", 25, -1.0),
        TemperatureSource("sensor.wall", 100, 0),
    ]
    # (18.0 * 75 + 19.0 * 25) / 100; the unavailable wall sensor is left out.
    assert room_temperature(hass, sources) == pytest.approx(18.25)


async def test_weight_zero_only_shown(hass: HomeAssistant) -> None:
    hass.states.async_set("sensor.ac", "18.6")
    hass.states.async_set("climate.valve", "heat", {"current_temperature": 21.0})
    sources = [TemperatureSource("sensor.ac", 100, -0.6), TemperatureSource("climate.valve", 0)]
    assert room_temperature(hass, sources) == pytest.approx(18.0)
    assert room_temperature(hass, [TemperatureSource("climate.valve", 0)]) is None


async def test_room_current_falls_back_to_thermostat(hass: HomeAssistant) -> None:
    hass.states.async_set("climate.emma", "heat", {"current_temperature": 19.5})
    room = {"thermostat_entity": "climate.emma", "thermostat_source": "existing"}
    assert room_current(hass, room) == 19.5
    assert room_current(hass, {**room, "thermostat_source": "virtual"}) is None


def test_config_sources_and_legacy() -> None:
    assert temperature_sources(
        {
            "temperature_entities": ["climate.valve", "sensor.ac"],
            "temperature_calibration": {
                "climate.valve": {"weight": 0, "offset": 0},
                "sensor.ac": {"weight": 100, "offset": -0.6},
            },
        }
    ) == {
        "temperature_sources": [
            {"entity": "climate.valve", "weight": 0.0, "offset": 0.0, "fallback": True},
            {"entity": "sensor.ac", "weight": 100.0, "offset": -0.6, "fallback": True},
        ],
        "current_temp_entity": "sensor.ac",
    }
    # A room from before 0.3.1 keeps its one sensor.
    assert temperature_sources({"current_temp_entity": "sensor.old"}) == {
        "temperature_sources": [
            {"entity": "sensor.old", "weight": 100.0, "offset": 0.0, "fallback": True}
        ],
        "current_temp_entity": "sensor.old",
    }


async def test_calibration_step_and_sensor(
    hass: HomeAssistant, config_entry: MockConfigEntry
) -> None:
    hass.states.async_set("sensor.bedroom_ac_temperature", "18.6")
    hass.states.async_set("climate.bedroom_valve", "heat", {"current_temperature": 19.4})
    config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    result = await hass.config_entries.subentries.async_init(
        (config_entry.entry_id, SUBENTRY_ROOM), context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"name": "Bedroom"}
    )
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"],
        {
            "thermostat_source": "virtual",
            "temperature_entities": ["sensor.bedroom_ac_temperature", "climate.bedroom_valve"],
            "manual_radiator": False,
            "mode": "auto",
        },
    )
    assert result["step_id"] == "calibration"
    assert "18.6" in result["description_placeholders"]["readings"]
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"],
        {
            "sensor.bedroom_ac_temperature": {"weight": 100, "offset": -0.6},
            "climate.bedroom_valve": {"weight": 0, "offset": 0},
        },
    )
    assert result["step_id"] == "settings"
    result = await hass.config_entries.subentries.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()

    state = hass.states.get("sensor.cozynomics_bedroom_temperature")
    assert state is not None
    assert float(state.state) == pytest.approx(18.0)
    assert hass.states.get("climate.cozynomics_bedroom").attributes[
        "current_temperature"
    ] == pytest.approx(18.0)

    hass.states.async_set("sensor.bedroom_ac_temperature", "19.1")
    await hass.async_block_till_done()
    assert float(hass.states.get("sensor.cozynomics_bedroom_temperature").state) == (
        pytest.approx(18.5)
    )

    # The sensor that counts drops out: the room runs on the valve, but its
    # Temperature sensor stays empty, so nothing feeds a device its own
    # reading back.
    hass.states.async_set("sensor.bedroom_ac_temperature", "unavailable")
    await hass.async_block_till_done()
    state = hass.states.get("sensor.cozynomics_bedroom_temperature")
    assert state.state == "unknown"
    assert state.attributes["fallback_temperature"] == pytest.approx(19.4)
    assert state.attributes["fallback_sources"] == ["climate.bedroom_valve"]
    assert hass.states.get("climate.cozynomics_bedroom").attributes[
        "current_temperature"
    ] == pytest.approx(19.4)


async def test_stand_ins_when_the_sources_drop_out(hass: HomeAssistant) -> None:
    """Weight-0 sources stand in (with their offsets) once every source that
    counts is out, unless told not to; then the room's own devices."""
    hass.states.async_set("sensor.wall", "unavailable")
    hass.states.async_set("sensor.plant", "15.0")
    hass.states.async_set("climate.valve", "heat", {"current_temperature": 21.0})
    hass.states.async_set("climate.ac", "heat", {"current_temperature": 22.0})
    room = {
        "thermostat_source": "virtual",
        "temperature_sources": [
            {"entity": "sensor.wall", "weight": 100},
            {"entity": "climate.valve", "weight": 0, "offset": -1.0},
            {"entity": "sensor.plant", "weight": 0, "fallback": False},
        ],
        "ac_entities": ["climate.ac"],
    }
    measured = room_reading(hass, room)
    # The valve (20.0 after its offset) and the AC (22.0, uncorrected).
    assert measured.value == pytest.approx(21.0)
    assert measured.fallback == ("climate.valve", "climate.ac")
    assert room_current(hass, room) == pytest.approx(21.0)
    assert room_measured(hass, room) is None
    assert room_temperature_entities(room) == [
        "sensor.wall",
        "climate.valve",
        "sensor.plant",
        "climate.ac",
    ]

    hass.states.async_set("sensor.wall", "19.5")
    measured = room_reading(hass, room)
    assert (measured.value, measured.fallback) == (pytest.approx(19.5), ())


async def test_room_without_sources_reads_its_ac(hass: HomeAssistant) -> None:
    """A room whose only sensor is gone still has its AC's reading."""
    hass.states.async_set("climate.ac", "heat", {"current_temperature": 21.5})
    room = {"thermostat_source": "virtual", "ac_entities": ["climate.ac"]}
    assert room_current(hass, room) == pytest.approx(21.5)
    hass.states.async_set("climate.ac", "unavailable")
    assert room_reading(hass, room).value is None


async def test_resent_reading_without_heartbeat_is_stale(
    hass: HomeAssistant, freezer
) -> None:
    """A device without power whose bridge re-sends its last reading looks
    fresh by its state, but its heartbeat gives it away."""
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=_entry(hass).entry_id, identifiers={("mqtt", "wall")}
    )
    registry = er.async_get(hass)
    wall = registry.async_get_or_create(
        "sensor", "mqtt", "wall", device_id=device.id, suggested_object_id="wall"
    )
    beat = registry.async_get_or_create(
        "sensor", "mqtt", "wall_last_seen", device_id=device.id,
        suggested_object_id="wall_last_seen",
    )
    hass.states.async_set(beat.entity_id, dt_util.utcnow().isoformat())
    hass.states.async_set(wall.entity_id, "19.3")
    sources = [TemperatureSource(wall.entity_id)]
    freezer.tick(timedelta(hours=4))
    # The bridge reconnects: the old reading comes back, the heartbeat doesn't move.
    hass.states.async_set(wall.entity_id, "unavailable")
    hass.states.async_set(wall.entity_id, "19.3")
    assert room_temperature(hass, sources, timedelta(hours=1)) is None


async def test_unseen_source_left_out(hass: HomeAssistant, freezer) -> None:
    """A sensor unseen past its limit is left out; a room with none left has
    no temperature, so CozyNomics keeps its hands off it."""
    hass.states.async_set("climate.valve", "off", {"current_temperature": 18.0})
    hass.states.async_set("sensor.wall", "19.0")
    sources = [TemperatureSource("climate.valve"), TemperatureSource("sensor.wall")]
    max_age = timedelta(minutes=180)
    assert room_temperature(hass, sources, max_age) == pytest.approx(18.5)

    freezer.tick(timedelta(hours=4))
    assert room_temperature(hass, sources, max_age) is None
    room = {
        "temperature_sources": [{"entity": "climate.valve"}],
        "sensor_max_age_minutes": 180,
        "thermostat_source": "virtual",
    }
    assert room_current(hass, room) is None
    assert [q.entity_id for q in quiet_sources(hass, sources, max_age)] == [
        "climate.valve",
        "sensor.wall",
    ]

    hass.states.async_set("sensor.wall", "19.0", force_update=True)
    assert room_temperature(hass, sources, max_age) == pytest.approx(19.0)


async def test_heartbeat_keeps_a_steady_sensor_alive(hass: HomeAssistant, freezer) -> None:
    """A device's "last seen" sensor counts as a check-in, even when the
    temperature itself didn't change (and so wasn't written)."""
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=_entry(hass).entry_id, identifiers={("mqtt", "valve")}
    )
    registry = er.async_get(hass)
    valve = registry.async_get_or_create(
        "climate", "mqtt", "valve", device_id=device.id, suggested_object_id="valve"
    )
    beat = registry.async_get_or_create(
        "sensor", "mqtt", "valve_last_seen", device_id=device.id,
        suggested_object_id="valve_last_seen",
    )
    hass.states.async_set(valve.entity_id, "off", {"current_temperature": 18.0})
    sources = [TemperatureSource(valve.entity_id)]
    freezer.tick(timedelta(hours=4))
    hass.states.async_set(beat.entity_id, dt_util.utcnow().isoformat())
    assert room_temperature(hass, sources, timedelta(hours=3)) == pytest.approx(18.0)
    assert last_seen(hass, valve.entity_id) == dt_util.utcnow()


def _entry(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(domain="mqtt")
    entry.add_to_hass(hass)
    return entry


def test_learned_limit(freezer) -> None:
    """Twice the usual longest daily gap, never under an hour; the fallback
    until two days of check-ins are in."""
    start = dt_util.utcnow()
    sensor = SensorCheckIns(start)
    fallback = timedelta(hours=3)
    for hour in range(72):
        sensor.observe(start + timedelta(hours=hour))
    # An outage of 6 h on one day doesn't move the median.
    sensor.observe(start + timedelta(hours=78))
    assert sensor.usual_longest_gap(start + timedelta(hours=24)) is None
    usual = sensor.usual_longest_gap(start + timedelta(hours=78))
    assert usual == timedelta(hours=1)

    learned = CheckIns.__new__(CheckIns)
    learned.sensors = {"sensor.x": sensor}
    freezer.move_to(start + timedelta(hours=78))
    assert learned.limit("sensor.x", fallback) == timedelta(hours=2)
    assert learned.limit("sensor.unknown", fallback) == fallback

    quick = SensorCheckIns(start)
    for minute in range(0, 3 * 24 * 60, 10):
        quick.observe(start + timedelta(minutes=minute))
    learned.sensors = {"sensor.quick": quick}
    freezer.move_to(start + timedelta(days=3))
    assert learned.limit("sensor.quick", fallback) == MIN_LIMIT
