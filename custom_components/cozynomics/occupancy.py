"""Empty rooms: a lower target while nobody is there.

A room can name one occupancy entity (`occupancy_entity`): on while someone
is in the room, off while it is empty. It is made in Home Assistant, so that
everything about *when* a room counts as empty is set there: a group of the
room's presence and motion sensors, a template binary sensor with a delay
before it goes off, a condition on the time of day (presence sensing is
weakest while someone sleeps). See flags.py.

While it is off, the room is held at its setback temperatures instead of its
own targets: heating stops at `occupancy_setback_heat`, cooling waits for
`occupancy_setback_cool`. As soon as it is on again, the room's own targets
apply.

The setback only ever lowers the heating target and raises the cooling one,
so it never heats or cools more than the room asks for. It does not change
the room's thermostat or schedule: nothing counts as a hand change, and the
room goes back to whatever its schedule says the moment someone is seen.

An entity that is unavailable or unknown counts as occupied: a broken sensor
must not make a room cold.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .flags import changed_at, flag

# Used when neither the room nor the house sets a value.
DEFAULTS: dict[str, Any] = {
    "occupancy_setback_heat": 17.0,
    "occupancy_setback_cool": 28.0,
}


@dataclass(slots=True, frozen=True)
class OccupancySettings:
    setback_heat: float | None
    setback_cool: float | None

    @classmethod
    def for_room(
        cls, room: dict[str, Any], general: dict[str, Any]
    ) -> OccupancySettings:
        def pick(key: str) -> Any:
            value = room.get(key)
            if value is None:
                value = general.get(f"default_{key}")
            return DEFAULTS[key] if value is None else value

        heat = pick("occupancy_setback_heat")
        cool = pick("occupancy_setback_cool")
        return cls(
            setback_heat=None if heat is None else float(heat),
            setback_cool=None if cool is None else float(cool),
        )


@dataclass(slots=True, frozen=True)
class Setback:
    """An empty room's targets, and how long it has been empty."""

    low: float
    high: float
    empty_for: timedelta


def setback(
    hass: HomeAssistant,
    room: dict[str, Any],
    general: dict[str, Any],
    low: float,
    high: float,
    now: datetime | None = None,
) -> Setback | None:
    """The room's targets while it is empty, or None when its own targets
    apply (someone is there, no occupancy entity or no reading from it, or a
    setback that would change nothing)."""
    entity_id = room.get("occupancy_entity")
    if flag(hass, entity_id) is not False:
        return None  # someone is there, or nothing to go by
    settings = OccupancySettings.for_room(room, general)
    now = now or dt_util.utcnow()
    since = changed_at(hass, entity_id) or now
    empty_for = max(now - since, timedelta(0))
    new_low = low if settings.setback_heat is None else min(low, settings.setback_heat)
    new_high = (
        high if settings.setback_cool is None else max(high, settings.setback_cool)
    )
    if new_low == low and new_high == high:
        return None
    return Setback(low=new_low, high=new_high, empty_for=empty_for)


def describe(result: Setback, heating: bool) -> str:
    minutes = int(result.empty_for.total_seconds() // 60)
    held = result.low if heating else result.high
    return f"nobody has been here for {minutes} min, so it is held at {held:g}°C"
