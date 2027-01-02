"""Whether a temperature sensor is still alive, learned per sensor.

A sensor that stops checking in can't be trusted: its last reading would
keep a room heating (or not) on stale data. But "quiet" isn't "dead". Many
sensors only report a change, and Home Assistant drops a repeated MQTT value
without touching the state, so a steady room can look silent for hours.

So each sensor is judged by when it was last *seen*, not when its value last
changed: the heartbeat its device offers (see `HEARTBEATS`, e.g.
Zigbee2MQTT's "last seen" sensor, which moves with every message the device
sends), or without one its own state's `last_reported`. Where the device has
a heartbeat, only the heartbeat counts: a device without power can have its
last reading re-sent by its bridge and look fresh while its heartbeat stays
put. How long a sensor may stay
unseen is learned from its own check-ins: twice its usual longest gap (the
median of its longest gap per day over the past week), and never less than
an hour. A sensor without enough history yet gets the house setting
`sensor_max_age_minutes` instead.

A sensor silent past its limit is unreliable: it is left out of its room's
temperature, and a room left with no reliable sensor has no temperature, so
CozyNomics keeps its hands off it and says why (see roomtemp.py).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from statistics import median
from typing import Any

from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import DOMAIN

_STORAGE_KEY = f"{DOMAIN}.check_ins"
_STORAGE_VERSION = 1
# Where the learned check-ins live, for roomtemp.py to find.
DATA_CHECK_INS = f"{DOMAIN}_check_ins"

# The learned limit: this many times the usual longest gap...
GAP_FACTOR = 2.0
# ...never shorter than this...
MIN_LIMIT = timedelta(hours=1)
# ...learned from this many days of longest gaps...
HISTORY_DAYS = 7
# ...once the sensor has been watched for at least this long.
LEARNING_PERIOD = timedelta(days=2)
_NO_DATA = (None, "unknown", "unavailable")


@dataclass(frozen=True, slots=True)
class Heartbeat:
    """A sensor of the same device that moves whenever the device checks
    in, even when nothing it measures changed."""

    name: str
    matches: Callable[[er.RegistryEntry], bool]


# Every kind of heartbeat CozyNomics recognises; add one here to support
# another integration's.
HEARTBEATS: tuple[Heartbeat, ...] = (
    Heartbeat(
        "Zigbee2MQTT last seen",
        lambda entry: entry.domain == "sensor"
        and (entry.entity_id.endswith("_last_seen") or entry.original_name == "Last seen"),
    ),
)


def _parse(value: Any) -> datetime | None:
    if value in _NO_DATA:
        return None
    parsed = dt_util.parse_datetime(str(value))
    if parsed is None:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=dt_util.UTC)


def heartbeat_entity(hass: HomeAssistant, entity_id: str) -> str | None:
    """The heartbeat sensor of the device `entity_id` belongs to, if any."""
    registry = er.async_get(hass)
    entry = registry.async_get(entity_id)
    if entry is None or entry.device_id is None:
        return None
    for sibling in er.async_entries_for_device(registry, entry.device_id):
        if sibling.disabled_by is None and any(h.matches(sibling) for h in HEARTBEATS):
            return sibling.entity_id
    return None


def last_seen(hass: HomeAssistant, entity_id: str) -> datetime | None:
    """When the sensor (or its device) last checked in."""
    state = hass.states.get(entity_id)
    if state is None or state.state in _NO_DATA:
        return None
    if (beat := heartbeat_entity(hass, entity_id)) is not None and (
        beat_state := hass.states.get(beat)
    ) is not None and (beat_time := _parse(beat_state.state)) is not None:
        # The device's own word wins: a reading that reappears without the
        # device checking in (a bridge re-sending its last value after a
        # reconnect) is an old value, not a sign of life.
        return beat_time
    return state.last_reported


@dataclass(slots=True)
class SensorCheckIns:
    """One sensor's check-in history."""

    watched_since: datetime
    last: datetime | None = None
    # Its longest gap between check-ins per day, in seconds.
    longest: dict[date, float] = field(default_factory=dict)

    def observe(self, seen: datetime) -> None:
        if self.last is not None and seen > self.last:
            gap = (seen - self.last).total_seconds()
            day = dt_util.as_local(seen).date()
            self.longest[day] = max(self.longest.get(day, 0.0), gap)
            cutoff = day - timedelta(days=HISTORY_DAYS)
            self.longest = {d: g for d, g in self.longest.items() if d > cutoff}
        if self.last is None or seen > self.last:
            self.last = seen

    def usual_longest_gap(self, now: datetime) -> timedelta | None:
        """The median of its daily longest gaps, once it has been watched
        long enough to know."""
        if now - self.watched_since < LEARNING_PERIOD or not self.longest:
            return None
        return timedelta(seconds=median(self.longest.values()))

    def as_dict(self) -> dict[str, Any]:
        return {
            "watched_since": self.watched_since.isoformat(),
            "last": self.last.isoformat() if self.last else None,
            "longest": {d.isoformat(): g for d, g in self.longest.items()},
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> SensorCheckIns | None:
        watched = _parse(raw.get("watched_since"))
        if watched is None:
            return None
        longest: dict[date, float] = {}
        for day, gap in (raw.get("longest") or {}).items():
            try:
                longest[date.fromisoformat(day)] = float(gap)
            except (TypeError, ValueError):
                continue
        return cls(watched, _parse(raw.get("last")), longest)


class CheckIns:
    """Every temperature sensor's learned check-in limit, kept across
    restarts."""

    def __init__(self, hass: HomeAssistant) -> None:
        self._hass = hass
        self._store: Store[dict[str, Any]] = Store(hass, _STORAGE_VERSION, _STORAGE_KEY)
        self.sensors: dict[str, SensorCheckIns] = {}

    async def async_load(self) -> None:
        stored = await self._store.async_load() or {}
        self.sensors = {
            entity: parsed
            for entity, raw in (stored.get("sensors") or {}).items()
            if isinstance(raw, dict) and (parsed := SensorCheckIns.from_dict(raw)) is not None
        }

    def observe(self, entity_ids: Iterable[str]) -> None:
        """Note the latest check-in of each sensor; forget sensors no room
        uses any more."""
        now = dt_util.utcnow()
        wanted = set(entity_ids)
        changed = False
        for entity_id in wanted:
            seen = last_seen(self._hass, entity_id)
            if seen is None:
                continue
            sensor = self.sensors.setdefault(entity_id, SensorCheckIns(now))
            before = sensor.last
            sensor.observe(seen)
            changed = changed or sensor.last != before
        for entity_id in set(self.sensors) - wanted:
            del self.sensors[entity_id]
            changed = True
        if changed:
            self._store.async_delay_save(self._as_dict, 60)

    def _as_dict(self) -> dict[str, Any]:
        return {"sensors": {e: s.as_dict() for e, s in self.sensors.items()}}

    def limit(self, entity_id: str, fallback: timedelta | None) -> timedelta | None:
        """How long the sensor may stay unseen: learned, else `fallback`."""
        sensor = self.sensors.get(entity_id)
        usual = sensor.usual_longest_gap(dt_util.utcnow()) if sensor else None
        if usual is None:
            return fallback
        return max(MIN_LIMIT, usual * GAP_FACTOR)


def check_ins(hass: HomeAssistant) -> CheckIns | None:
    return hass.data.get(DATA_CHECK_INS)


@dataclass(frozen=True, slots=True)
class Silence:
    """A sensor that has been unseen for longer than its limit."""

    entity_id: str
    unseen_for: timedelta
    limit: timedelta


def silence(
    hass: HomeAssistant, entity_id: str, fallback: timedelta | None
) -> Silence | None:
    """Why a sensor can't be trusted now, or None if it can."""
    learned = check_ins(hass)
    limit = learned.limit(entity_id, fallback) if learned else fallback
    if limit is None:
        return None
    seen = last_seen(hass, entity_id)
    if seen is None:
        return None  # no reading at all: left out as unavailable anyway
    unseen = dt_util.utcnow() - seen
    return Silence(entity_id, unseen, limit) if unseen > limit else None


def describe_silence(hass: HomeAssistant, quiet: Silence) -> str:
    state: State | None = hass.states.get(quiet.entity_id)
    name = state.name if state is not None else quiet.entity_id
    return (
        f"{name} hasn't checked in for {_duration(quiet.unseen_for)}"
        f" (allowed {_duration(quiet.limit)})"
    )


def _duration(span: timedelta) -> str:
    minutes = round(span.total_seconds() / 60)
    if minutes < 90:
        return f"{minutes} min"
    return f"{minutes / 60:.1f} h"
