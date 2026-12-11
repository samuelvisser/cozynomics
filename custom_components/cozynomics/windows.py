"""Open windows: from window sensors, and from a sudden drop in temperature.

A room pauses while a window is open, so CozyNomics doesn't heat (or cool)
the street. Two ways to notice it:

  * **Window sensors.** A window counts as open once it has been open for
    `window_open_delay` seconds (so a door walked through doesn't pause the
    room), and as closed once every window has been shut for
    `window_close_delay` seconds (so the air can mix before heating
    starts again).
  * **Temperature drop**, for rooms without window sensors (or windows the
    sensors don't cover). When the room's temperature falls at
    `window_drop_rate` °C per hour or faster, by at least
    `window_drop_min` °C, the room is treated as having an open window. It
    ends when the temperature stops falling, or after
    `window_drop_max_minutes` at the latest, whichever comes first. Rooms
    being cooled are left out: there a drop is the point. After a pause,
    the drop check rests for `DROP_COOLDOWN`, so the same open window (or a
    room still cooling down) doesn't pause it again straight away.

    The defaults follow established products and projects:
      - 3 °C per hour, and the end when the temperature stops falling:
        Versatile Thermostat's auto window detection (recommended open
        threshold 3 °C/h, close threshold 0), the Home Assistant project
        closest to this, which also judges a room sensor's slope;
      - at least 1 °C: between Danfoss Eco's 0.5 °C in 3 minutes, measured
        right at the radiator, and FRITZ!DECT's medium 1.1 °C in 2 minutes;
        a room sensor sits further from the window, and an AC's reports
        in 0.5 °C steps, so one step must not be enough;
      - a pause of 30 minutes at most: Danfoss Eco and Danfoss Link;
      - 15 minutes' rest afterwards: tado°'s block after a window pause.

A drop isn't a window when hot water explains it. A shower or bath fills a
small room with warm steam: its temperature jumps by several degrees, then
falls just as fast once the steam clears, which looks exactly like an open
window. A room can list "hot water in use" sensors (a shower detected from
humidity, a flow switch); while any of them is on, and for `HOT_WATER_SETTLE`
after the last one turns off, a falling temperature doesn't pause the room.
The temperature itself is left as it is: the room really is warmer.

A drop isn't a window either when the room's only thermometer is its AC's
own. An AC reads the air at its intake, near the ceiling: while it blows warm
air the reading climbs, and it falls by degrees within minutes once the AC
stops or slows down (seen in a baby room on 11 Dec 2026: 24 → 21 °C, paused
nine times in a day). Drop detection needs a reading of the room itself, so
`reads_only_ac` turns it off for rooms without one.

Either way a pause ends after `window_override_minutes` (0 = never): a room
aired all afternoon is heated again rather than left to go cold. While
paused, radiator valves fall back to their standby temperature, so the room
stays frost-safe.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from .roomtemp import room_sources

# States of a window, door or cover entity that mean "open".
OPEN_STATES = ("on", "open", "opening")
_NO_DATA = (None, "unknown", "unavailable")

# How far back the temperature drop is judged.
DROP_SPAN = timedelta(minutes=15)
# Below this much data the slope says nothing.
DROP_MIN_SPAN = timedelta(minutes=8)
# After a drop pause, no new one for this long (as tado° does).
DROP_COOLDOWN = timedelta(minutes=15)
# After hot water stops, its steam keeps clearing (and the room cooling) for
# about this long. Measured on a bathroom (8 Dec 2026): the room fell from
# 22.9 to 18.9 °C within 45 minutes of a shower, most of it in the first 25.
# A drop judged over DROP_SPAN must not reach back into that.
HOT_WATER_SETTLE = timedelta(minutes=30)


@dataclass(slots=True)
class WindowSettings:
    open_delay: float = 30.0  # seconds
    close_delay: float = 60.0  # seconds
    override_minutes: int = 0  # 0 = the pause lasts as long as the window is open
    drop_detection: bool = False
    drop_rate: float = 3.0  # °C per hour
    drop_min: float = 1.0  # °C
    drop_max_minutes: int = 30

    @classmethod
    def for_room(cls, room: dict[str, Any], general: dict[str, Any]) -> WindowSettings:
        def pick(key: str, default: Any) -> Any:
            value = room.get(key)
            if value is None:
                value = general.get(f"default_{key}")
            return default if value is None else value

        return cls(
            open_delay=float(pick("window_open_delay", cls.open_delay)),
            close_delay=float(pick("window_close_delay", cls.close_delay)),
            override_minutes=int(pick("window_override_minutes", cls.override_minutes)),
            drop_detection=bool(room.get("window_drop_detection", False)),
            drop_rate=float(pick("window_drop_rate", cls.drop_rate)),
            drop_min=float(pick("window_drop_min", cls.drop_min)),
            drop_max_minutes=int(pick("window_drop_max_minutes", cls.drop_max_minutes)),
        )


def reads_only_ac(hass: HomeAssistant, room: dict[str, Any]) -> bool:
    """Whether every temperature the room counts comes from one of its ACs:
    the AC entity itself, or a sensor of the AC's device. Without sources
    the room reads its thermostat, which may be an AC as well."""
    acs = set(room.get("ac_entities") or [])
    if not acs:
        return False
    registry = er.async_get(hass)

    def device_of(entity_id: str) -> str | None:
        entry = registry.async_get(entity_id)
        return entry.device_id if entry is not None else None

    ac_devices = {device for e in acs if (device := device_of(e)) is not None}
    used = [s.entity for s in room_sources(room) if s.weight > 0]
    if not used:
        thermostat = room.get("thermostat_entity") or ""
        used = [thermostat] if thermostat and room.get("thermostat_source") != "virtual" else []
    if not used:
        return False
    return all(e in acs or device_of(e) in ac_devices for e in used)


def hot_water_in_use(
    hass: HomeAssistant, entities: list[str], now: datetime, settle: timedelta = HOT_WATER_SETTLE
) -> bool:
    """Whether hot water is warming the room: one of `entities` is on, or
    the last one turned off less than `settle` ago. A sensor without data
    says nothing."""
    for entity_id in entities:
        state = hass.states.get(entity_id)
        if state is None or state.state in _NO_DATA:
            continue
        if state.state in OPEN_STATES or now - state.last_changed < settle:
            return True
    return False


def slope_per_hour(samples: list[tuple[datetime, float]]) -> float | None:
    """Least-squares slope of (time, temperature) samples, in °C per hour."""
    if len(samples) < 2:
        return None
    t0 = samples[0][0]
    xs = [(t - t0).total_seconds() / 3600 for t, _ in samples]
    ys = [v for _, v in samples]
    n = len(xs)
    mean_x, mean_y = sum(xs) / n, sum(ys) / n
    var = sum((x - mean_x) ** 2 for x in xs)
    if var == 0:
        return None
    return sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys, strict=True)) / var


@dataclass
class RoomWindow:
    """What one room's windows are doing, across cycles."""

    samples: deque[tuple[datetime, float]] = field(default_factory=lambda: deque(maxlen=120))
    # When the temperature drop was first seen; None when there is none.
    drop_since: datetime | None = None
    # When the current pause began, for `override_minutes`.
    paused_since: datetime | None = None
    # Why the room is paused: "sensor", "drop" or None.
    cause: str | None = None
    # No new drop pause before this (see DROP_COOLDOWN).
    drop_rest_until: datetime | None = None

    def add_sample(self, now: datetime, temperature: float | None) -> None:
        if temperature is None:
            return
        self.samples.append((now, temperature))
        while self.samples and now - self.samples[0][0] > DROP_SPAN:
            self.samples.popleft()

    def _sensor_open(
        self, hass: HomeAssistant, entities: list[str], now: datetime, settings: WindowSettings
    ) -> bool:
        states = [s for e in entities if (s := hass.states.get(e)) and s.state not in _NO_DATA]
        opened = [s for s in states if s.state in OPEN_STATES]
        if opened:
            longest = min(s.last_changed for s in opened)
            if (now - longest).total_seconds() >= settings.open_delay:
                return True
            # Only just opened: count it once the delay has passed, but stay
            # paused if the room was already paused for it.
            return self.cause == "sensor"
        if self.cause == "sensor" and states:
            closed_for = min((now - s.last_changed).total_seconds() for s in states)
            return closed_for < settings.close_delay
        return False

    def _drop_open(
        self, now: datetime, settings: WindowSettings, cooling: bool, hot_water: bool
    ) -> bool:
        if not settings.drop_detection or cooling or hot_water:
            self.drop_since = None
            return False
        samples = list(self.samples)
        if not samples or samples[-1][0] - samples[0][0] < DROP_MIN_SPAN:
            if self.drop_since is not None and not self._drop_running(now, settings):
                self._end_drop(now)
            return self.drop_since is not None
        slope = slope_per_hour(samples)
        span_h = (samples[-1][0] - samples[0][0]).total_seconds() / 3600
        falling = slope is not None and slope <= -settings.drop_rate
        if self.drop_since is None:
            if self.drop_rest_until is not None and now < self.drop_rest_until:
                return False
            if falling and -slope * span_h >= settings.drop_min:
                self.drop_since = now
                return True
            return False
        # Ongoing: until the temperature stops falling, or the time is up.
        if slope is None or slope >= 0 or not self._drop_running(now, settings):
            self._end_drop(now)
            return False
        return True

    def _end_drop(self, now: datetime) -> None:
        self.drop_since = None
        self.drop_rest_until = now + DROP_COOLDOWN

    def _drop_running(self, now: datetime, settings: WindowSettings) -> bool:
        assert self.drop_since is not None
        return now - self.drop_since < timedelta(minutes=settings.drop_max_minutes)

    def update(
        self,
        hass: HomeAssistant,
        entities: list[str],
        now: datetime,
        settings: WindowSettings,
        *,
        cooling: bool = False,
        hot_water: bool = False,
    ) -> str | None:
        """Whether the room should pause now, and why ("sensor" or "drop").
        `hot_water`: steam is warming the room (see `hot_water_in_use`), so a
        drop is it clearing, not a window."""
        cause = None
        if self._sensor_open(hass, entities, now, settings):
            cause = "sensor"
        elif self._drop_open(now, settings, cooling, hot_water):
            cause = "drop"
        if cause is None:
            self.paused_since = None
        elif self.paused_since is None:
            self.paused_since = now
        self.cause = cause
        if (
            cause is not None
            and settings.override_minutes > 0
            and now - self.paused_since >= timedelta(minutes=settings.override_minutes)
        ):
            # Open too long: heat (or cool) again regardless.
            return None
        return cause
