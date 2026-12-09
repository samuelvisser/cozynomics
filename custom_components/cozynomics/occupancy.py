"""Empty rooms: a lower target while nobody is there.

A room can list occupancy sensors (mmWave presence, motion, a PIR in a
night light; several are combined). Once every one of them has been clear
for `occupancy_empty_minutes`, during the house's occupancy hours, the room
is held at its setback temperatures instead of its own targets: heating
stops at `occupancy_setback_heat`, cooling waits for `occupancy_setback_cool`.
As soon as any sensor sees someone, the room's own targets apply again.

The setback only ever lowers the heating target and raises the cooling one,
so it never heats or cools more than the room asks for. It does not change
the room's thermostat or schedule: nothing counts as a hand change, and the
room goes back to whatever its schedule says the moment someone is seen.

Sensors that are unavailable or unknown are left out. A room whose sensors
are all unavailable is treated as occupied: a broken sensor must not make a
room cold.

Occupancy hours keep the setback out of times when presence sensing is
weakest (someone asleep and still) and comfort matters most. They default to
the day, 09:00 to 21:00, and may cross midnight like the night does.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .night import in_period

# States of an occupancy, motion or presence entity that mean "nobody".
CLEAR_STATES = ("off", "clear", "not_home", "away")
_NO_DATA = (None, "unknown", "unavailable")


# Used when neither the room nor the house sets a value.
DEFAULTS: dict[str, Any] = {
    "occupancy_empty_minutes": 20.0,
    "occupancy_setback_heat": 17.0,
    "occupancy_setback_cool": 28.0,
    "occupancy_start": "09:00:00",
    "occupancy_end": "21:00:00",
}


@dataclass(slots=True, frozen=True)
class OccupancySettings:
    empty_minutes: float
    setback_heat: float | None
    setback_cool: float | None
    start: str | None
    end: str | None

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
            empty_minutes=float(pick("occupancy_empty_minutes")),
            setback_heat=None if heat is None else float(heat),
            setback_cool=None if cool is None else float(cool),
            start=general.get("occupancy_start") or DEFAULTS["occupancy_start"],
            end=general.get("occupancy_end") or DEFAULTS["occupancy_end"],
        )


@dataclass(slots=True, frozen=True)
class Setback:
    """An empty room's targets, and how long it has been empty."""

    low: float
    high: float
    empty_for: timedelta


def empty_since(hass: HomeAssistant, entities: list[str]) -> datetime | None:
    """When the room last had someone in it, if nobody is there now: the
    latest moment one of its sensors went clear. None while anyone is seen,
    or when no sensor has a reading."""
    latest: datetime | None = None
    for entity_id in entities:
        state = hass.states.get(entity_id)
        if state is None or state.state in _NO_DATA:
            continue
        if state.state not in CLEAR_STATES:
            return None
        if latest is None or state.last_changed > latest:
            latest = state.last_changed
    return latest


def setback(
    hass: HomeAssistant,
    room: dict[str, Any],
    general: dict[str, Any],
    low: float,
    high: float,
    now: datetime | None = None,
) -> Setback | None:
    """The room's targets while it is empty, or None when its own targets
    apply (someone is there, not empty long enough, outside occupancy hours,
    no sensors, or a setback that would change nothing)."""
    entities = room.get("occupancy_entities") or []
    if not entities:
        return None
    settings = OccupancySettings.for_room(room, general)
    now = now or dt_util.utcnow()
    if not in_period(settings.start, settings.end, now, whole_day_when_equal=True):
        return None
    since = empty_since(hass, entities)
    if since is None:
        return None
    empty_for = now - since
    if empty_for < timedelta(minutes=settings.empty_minutes):
        return None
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
