"""One temperature per room, blended from every reading the room has.

A room often has several thermometers: a wall sensor, the AC's return-air
sensor, a radiator valve's own sensor. Each is off in its own way (the AC
reads the air near the ceiling, the valve sits next to a hot radiator). A
room's temperature is their weighted average after each is corrected by its
own offset, both set per room in the room's calibration step. A source with
weight 0 is shown but not used; a source that is unavailable is left out.

A source that hasn't checked in for longer than it normally does is left
out too (liveness.py learns that per sensor, from its device's heartbeat
where it has one), so a sensor with a flat battery can't keep a room heating
on its last reading. A room left with no reliable source has no temperature,
and CozyNomics keeps its hands off it.

Climate entities count too: their `current_temperature` is the reading.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from homeassistant.core import HomeAssistant

from .corrections import READINGS
from .liveness import Silence, silence

_NO_DATA = (None, "unknown", "unavailable")


@dataclass(frozen=True, slots=True)
class TemperatureSource:
    entity: str
    # Share of the room's temperature, in percent of the weights in use.
    weight: float = 100.0
    # Added to the reading before averaging, in °C.
    offset: float = 0.0


def sources_from(raw: Iterable[Mapping[str, Any]]) -> list[TemperatureSource]:
    return [
        TemperatureSource(
            entity=item["entity"],
            weight=float(item.get("weight", 100.0)),
            offset=float(item.get("offset", 0.0)),
        )
        for item in raw
        if item.get("entity")
    ]


def reading(hass: HomeAssistant, entity_id: str) -> float | None:
    """What one source reads right now, before its room offset; None when it
    has nothing to say. A device CozyNomics shifts on purpose (a wall
    thermostat it keeps from calling, thermostat_hold.py) reads what it would
    without that shift (corrections.py)."""
    return READINGS.correct(entity_id, raw_reading(hass, entity_id))


def raw_reading(hass: HomeAssistant, entity_id: str) -> float | None:
    """What one source reports right now, exactly as the device says it."""
    state = hass.states.get(entity_id)
    if state is None or state.state in _NO_DATA:
        return None
    raw = (
        state.attributes.get("current_temperature")
        if entity_id.startswith("climate.")
        else state.state
    )
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def quiet_sources(
    hass: HomeAssistant,
    sources: Iterable[TemperatureSource],
    max_age: timedelta | None = None,
) -> list[Silence]:
    """The sources in use that have been unseen past their limit."""
    return [
        quiet
        for source in sources
        if source.weight > 0 and (quiet := silence(hass, source.entity, max_age)) is not None
    ]


def room_temperature(
    hass: HomeAssistant,
    sources: Iterable[TemperatureSource],
    max_age: timedelta | None = None,
) -> float | None:
    """The weighted, corrected average of the reliable sources that read
    something. `max_age` is the limit for a source whose own one isn't
    learned yet (see liveness.py)."""
    sources = list(sources)
    quiet = {q.entity_id for q in quiet_sources(hass, sources, max_age)}
    total = weights = 0.0
    for source in sources:
        if source.weight <= 0 or source.entity in quiet:
            continue
        if (value := reading(hass, source.entity)) is None:
            continue
        total += (value + source.offset) * source.weight
        weights += source.weight
    return round(total / weights, 2) if weights else None


def room_sources(room: Mapping[str, Any]) -> list[TemperatureSource]:
    return sources_from(room.get("temperature_sources") or [])


def room_max_age(room: Mapping[str, Any]) -> timedelta | None:
    """How long a room's sensors may stay unseen until their own limit is
    learned (set house-wide)."""
    minutes = room.get("sensor_max_age_minutes")
    return timedelta(minutes=minutes) if minutes else None


def room_current(hass: HomeAssistant, room: Mapping[str, Any]) -> float | None:
    """A room's temperature: its blended sources, or, without any, what its
    (non-CozyNomics) thermostat reads."""
    if (blended := room_temperature(hass, room_sources(room), room_max_age(room))) is not None:
        return blended
    thermostat = room.get("thermostat_entity") or ""
    if thermostat.startswith("climate.") and room.get("thermostat_source") != "virtual":
        if silence(hass, thermostat, room_max_age(room)) is not None:
            return None
        return reading(hass, thermostat)
    return None
