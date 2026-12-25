"""Schedules and changes by hand: when a room's schedule may move its target.

A room has one target (its CozyNomics thermostat). A schedule (the Scheduler
integration, an automation, anything) moves it by writing the room's
*scheduled temperature* entities (number.py), never the thermostat itself, so
CozyNomics knows a schedule from a person:

  * a schedule writes `number.cozynomics_<room>_scheduled_temperature`
    (and, for rooms that can cool, `..._scheduled_cooling_temperature`);
  * a person changes the thermostat, or a device of the room (see
    overrides.py); either way the room's thermostat shows the new target.

A change by hand holds until the next schedule change. One made shortly
before a schedule change (within the override window, 2 hours by default,
per room in its settings) also holds through that next block and ends at
the change after it. Pausing schedules (schedule_pause.py) holds every
schedule back: the latest scheduled target of each room applies when the
pause ends. A "No schedule" slot (room_mode.SCHEDULE_RELEASE_PRESET) stops
scheduling a room until its next scheduled value: it keeps what it has, and a
pause ending leaves it alone.

Several values written at one schedule change (heating and cooling) count as
one change: arrivals within `SAME_CHANGE` of each other share one decision.
Within `REPLAY_WINDOW` after a restart, a schedule writing the same values it
last wrote is replaying its current slot: no new change. A slot missed while
Home Assistant was down, replayed with other values, is a change as usual,
so what it should have ended ends.

The same rule (`ManualHold.survives`) holds for everything else a schedule
sets: the room's auto level (a level set by hand also ends at a temperature
change, as before), and its other scheduled settings, such as the AC fan
(scheduled_settings.py), each against the schedule's writes of that setting.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

# Writes this close together belong to the same schedule change.
SAME_CHANGE = timedelta(seconds=90)
# Just after a restart a schedule writes its current slot again (the
# Scheduler integration does): the same values it last wrote are that slot
# again, not a new schedule change, so changes by hand hold on.
REPLAY_WINDOW = timedelta(minutes=10)

EDGE_LOW = "low"
EDGE_HIGH = "high"


@dataclass(slots=True)
class ManualHold:
    """Something set by hand (a room target, a level, a device setting),
    holding back the schedule."""

    since: datetime
    # Already held through one schedule change (made within the window).
    carried: bool = False
    # When that schedule change arrived.
    carried_at: datetime | None = None

    def survives(self, now: datetime, window: timedelta) -> bool:
        """A schedule change arrived: whether this holds through it. Only
        one made within `window` before the change does, and only once."""
        if not self.carried and now - self.since <= window:
            self.carried = True
            self.carried_at = now
            return True
        return False


@dataclass(slots=True)
class RoomSchedule:
    """What the schedule last asked of one room, and whether it applies."""

    targets: dict[str, float] = field(default_factory=dict)
    hold: ManualHold | None = None
    # When the last schedule change arrived, and whether it was applied.
    last_change: datetime | None = None
    last_applied: bool = True
    # The preset the schedule picked last; None for a custom temperature.
    preset: str | None = None
    # Temporary states (an auto level, full blast) by name, ending at a
    # schedule change like a change by hand.
    temporary: dict[str, ManualHold] = field(default_factory=dict)
    # An off mode the schedule picked during a pause, applied when it ends
    # (room_mode.py); None once the schedule asked for temperatures again.
    off: str | None = None
    # The schedule's latest slot is an off mode: `targets` then still holds
    # the temperatures of the slot before it.
    scheduled_off: bool = False
    # The mode the schedule switched the room off from: a later scheduled
    # temperature turns it back on in it. None when a person switched the
    # room off, or changed it since.
    resume: str | None = None


# Defaults for a new room's preset temperatures: (heating, cooling).
_PRESET_DEFAULTS: dict[str, tuple[float, float]] = {
    "comfort": (20.0, 24.0),
    "eco": (17.0, 27.0),
    "sleep": (18.0, 26.0),
}
_OTHER_PRESET = (19.0, 25.0)


def preset_default(preset: str, edge: str) -> float:
    low, high = _PRESET_DEFAULTS.get(preset.strip().lower(), _OTHER_PRESET)
    return low if edge == EDGE_LOW else high


class Presets:
    """Each room's temperatures for each named preset."""

    def __init__(self) -> None:
        self._values: dict[str, dict[str, dict[str, float]]] = {}

    def set(self, room_id: str, preset: str, edge: str, value: float) -> None:
        self._values.setdefault(room_id, {}).setdefault(preset, {})[edge] = value

    def targets(self, room_id: str, preset: str) -> dict[str, float]:
        return dict(self._values.get(room_id, {}).get(preset, {}))

    def keep(self, room_ids: set[str], presets: set[str]) -> None:
        for room_id in set(self._values) - room_ids:
            del self._values[room_id]
        for values in self._values.values():
            for preset in set(values) - presets:
                del values[preset]


class ScheduleHolds:
    """Decides, per room, whether a schedule change moves the room's target."""

    def __init__(self) -> None:
        self._rooms: dict[str, RoomSchedule] = {}
        # (room, name) of temporary states the last schedule change ended.
        self.ended: list[tuple[str, str]] = []
        # When CozyNomics started (see REPLAY_WINDOW); None: no replays.
        self.started: datetime | None = None

    def _replay(self, state: RoomSchedule, targets: dict[str, float], now: datetime) -> bool:
        """Whether `targets` are the schedule's last slot written again just
        after a restart."""
        return (
            self.started is not None
            and now - self.started <= REPLAY_WINDOW
            and state.last_change is not None
            and state.last_change < self.started
            and bool(targets)
            and all(state.targets.get(edge) == value for edge, value in targets.items())
        )

    def set_temporary(self, room_id: str, name: str, now: datetime) -> None:
        """A temporary state began: it ends like a change by hand."""
        self.room(room_id).temporary[name] = ManualHold(since=now)

    def clear_temporary(self, room_id: str, name: str | None = None) -> None:
        temporary = self.room(room_id).temporary
        if name is None:
            temporary.clear()
        else:
            temporary.pop(name, None)

    def temporary_scheduled(
        self, room_id: str, name: str, now: datetime, window: timedelta
    ) -> bool:
        """The schedule set the value temporary state `name` stands in for
        (the auto level). Returns whether the schedule's value applies now
        (False: set by hand within the window, it holds through this
        change). A state that ends is listed in `ended`."""
        state = self.room(room_id)
        temp = state.temporary.get(name)
        if temp is None:
            return True
        if temp.carried_at is not None and now - temp.carried_at <= SAME_CHANGE:
            return False  # part of the temperature change that just carried it
        if temp.survives(now, window):
            return False
        del state.temporary[name]
        self.ended.append((room_id, name))
        return True

    def room(self, room_id: str) -> RoomSchedule:
        return self._rooms.setdefault(room_id, RoomSchedule())

    def room_ids(self) -> list[str]:
        return list(self._rooms)

    def manual_change(self, room_id: str, now: datetime) -> None:
        """A person set the room's target (on its thermostat or a device)."""
        self.room(room_id).hold = ManualHold(since=now)

    def hold(self, room_id: str) -> ManualHold | None:
        return self._rooms[room_id].hold if room_id in self._rooms else None

    def scheduled(
        self, room_id: str, targets: dict[str, float], now: datetime, window: timedelta
    ) -> bool:
        """The schedule set the room's `targets` (edge -> value). Returns
        whether they apply now (False: a change by hand holds them back)."""
        state = self.room(room_id)
        if self._replay(state, targets, now):
            return state.last_applied  # the same slot again after a restart
        state.targets.update(targets)
        if state.last_change is not None and now - state.last_change <= SAME_CHANGE:
            # Part of the change that just arrived: same answer.
            state.last_change = now
            return state.last_applied
        state.last_change = now
        for name, temp in list(state.temporary.items()):
            if not temp.survives(now, window):
                del state.temporary[name]
                self.ended.append((room_id, name))
        hold = state.hold
        if hold is not None and hold.survives(now, window):
            state.last_applied = False
        else:
            state.hold = None
            state.last_applied = True
        return state.last_applied

    def unschedule(self, room_id: str, preset: str) -> None:
        """The schedule stopped scheduling the room (a "No schedule" slot):
        it keeps its mode and target, and nothing scheduled is waiting for
        it, so a pause ending leaves it as it is."""
        state = self.room(room_id)
        state.targets.clear()
        state.hold = None
        state.preset = preset
        state.off = None
        state.scheduled_off = False
        state.resume = None

    def release_all(self) -> dict[str, dict[str, float]]:
        """Every change by hand ends (a pause ended): what each room's schedule
        asks for now."""
        for state in self._rooms.values():
            state.hold = None
        return {room_id: dict(s.targets) for room_id, s in self._rooms.items() if s.targets}

    def forget(self, room_ids: set[str]) -> None:
        for room_id in set(self._rooms) - room_ids:
            del self._rooms[room_id]

    def describe(self, room_id: str) -> str | None:
        """Why the room's target isn't the schedule's, for its status."""
        hold = self.hold(room_id)
        if hold is None:
            return None
        if hold.carried:
            return "set by hand just before the last schedule change, so it holds until the next one"
        return "set by hand, so it holds until the next schedule change"
