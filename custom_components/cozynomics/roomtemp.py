"""One temperature per room, blended from every reading the room has.

A room often has several thermometers: a wall sensor, the AC's return-air
sensor, a radiator valve's own sensor. Each is off in its own way (the AC
reads the air near the ceiling, the valve sits next to a hot radiator). A
room's temperature is their weighted average after each is corrected by its
own offset, both set per room in the room's calibration step. A source with
weight 0 is shown but not used; a source that is unavailable is left out.

A source that hasn't reported for longer than the house's
`sensor_max_age_minutes` is left out too, but only while another source of
the room is still reporting: then a sensor with a flat battery can't pull the
room's temperature toward its last reading. When every source is that quiet
the room keeps its readings, because quiet isn't the same as dead. Many
sensors (a radiator valve, most Zigbee sensors) only report a change, and
Home Assistant drops a repeated MQTT value without touching the state, so a
room that holds steady reads as silent for hours. A dead device shows up as
unavailable instead, through its integration's own availability check.

Climate entities count too: their `current_temperature` is the reading.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from homeassistant.core import HomeAssistant, State
from homeassistant.util import dt as dt_util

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
    """What one source reads right now, uncorrected; None when it has nothing
    to say."""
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


def is_quiet(state: State, max_age: timedelta) -> bool:
    """Whether a state hasn't been reported for longer than `max_age`."""
    return dt_util.utcnow() - state.last_reported > max_age


def room_temperature(
    hass: HomeAssistant,
    sources: Iterable[TemperatureSource],
    max_age: timedelta | None = None,
) -> float | None:
    """The weighted, corrected average of the sources that read something:
    the ones still reporting, or all of them when every one is quiet (see
    the module docstring)."""
    used = [source for source in sources if source.weight > 0]
    readings = [(source, reading(hass, source.entity)) for source in used]
    readings = [(source, value) for source, value in readings if value is not None]
    if max_age is not None:
        fresh = [
            (source, value)
            for source, value in readings
            if (state := hass.states.get(source.entity)) is not None
            and not is_quiet(state, max_age)
        ]
        readings = fresh or readings
    total = weights = 0.0
    for source, value in readings:
        total += (value + source.offset) * source.weight
        weights += source.weight
    return round(total / weights, 2) if weights else None


def room_sources(room: Mapping[str, Any]) -> list[TemperatureSource]:
    return sources_from(room.get("temperature_sources") or [])


def room_max_age(room: Mapping[str, Any]) -> timedelta | None:
    """How long a room's sensors may stay silent (set house-wide)."""
    minutes = room.get("sensor_max_age_minutes")
    return timedelta(minutes=minutes) if minutes else None


def room_current(hass: HomeAssistant, room: Mapping[str, Any]) -> float | None:
    """A room's temperature: its blended sources, or, without any, what its
    (non-CozyNomics) thermostat reads."""
    if (blended := room_temperature(hass, room_sources(room), room_max_age(room))) is not None:
        return blended
    thermostat = room.get("thermostat_entity") or ""
    if thermostat.startswith("climate.") and room.get("thermostat_source") != "virtual":
        return reading(hass, thermostat)
    return None
