"""Manual device changes: the room follows the person, then takes over again.

Each room has one thermostat, and CozyNomics picks the device that reaches its
target. People can still change a device directly (a dashboard, the AC's
remote, the knob on a radiator valve). When they do:

  * the room's thermostat takes the device's new target (and mode), so the
    one control per room always shows what is happening;
  * that device alone serves the room: CozyNomics leaves it exactly as set
    and keeps the room's other devices idle;
  * a second device turned on by hand in the same block (the AC, after the
    radiator was turned up) means the person wants both. The first device
    keeps leading and heats to the target as set; the later ones help:
    CozyNomics runs them, in the mode the person chose, only while the room
    is more than its comfort band short of the target (and from the moment
    they were turned on until the target is reached). The room's thermostat
    keeps the leading device's target. Switching a helper off drops it;
    switching the leading device off hands the lead to the first helper;
  * the override lasts like any change by hand (schedule.py): until the
    next schedule change, or the one after if it was made shortly before
    it; or until the room's thermostat is set by hand, or the room is
    switched off. Then CozyNomics is in charge again, including of the
    device that was overridden.

A change made on the device itself (an AC's IR remote, read back by its
CN105 board; a radiator valve's knob, reported over Zigbee) arrives as a
state change like any other, so it counts the same as one from a dashboard.

Telling a person's change from CozyNomics' own takes two checks, because a
device's confirmation can arrive under a fresh context (a sleepy Zigbee
valve answers late): the change must come from a context CozyNomics didn't
create, and it must differ from what CozyNomics last asked of that device.

One exception to the first check: Home Assistant hands a device's next
report the context of the last command sent to it, for a few seconds
(`homeassistant.helpers.entity.CONTEXT_RECENT_TIME`). An AC switched off on
its remote just after CozyNomics set its temperature reports "off" under
CozyNomics' own context. So a mode that contradicts what CozyNomics asked,
and that it hasn't asked for lately either (`ECHO_WINDOW`, for a late echo
of a quick heat-then-off), counts as a person's even under CozyNomics' own
context.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
import time
from datetime import datetime
from typing import Any

from homeassistant.core import Context, State

KIND_AC = "ac"
KIND_VALVE = "valve"
KIND_HEATER = "heater"

# Climate states that don't say anything about what a person wants.
_NO_DATA = (None, "unknown", "unavailable")

# A mode CozyNomics asked of a device this recently (seconds) can still
# arrive as a late echo, so it isn't taken as a person's change.
ECHO_WINDOW = 60.0


@dataclass(slots=True)
class ManualOverride:
    """One room following a device someone changed by hand."""

    room_id: str
    device: str
    kind: str
    # The device's mode and target right after the change; mode "off" means
    # the person switched it off.
    mode: str
    target: float | None
    since: datetime
    # Devices turned on by hand after this one, in the same block: they
    # help when the room falls short (see the module docstring).
    helpers: list[ManualOverride] = field(default_factory=list)
    # For a helper: whether it is running now.
    helping: bool = True

    @property
    def devices(self) -> list[str]:
        return [self.device, *(h.device for h in self.helpers)]


def climate_target(state: State | None) -> float | None:
    """A climate entity's target: `temperature`, or the heating edge of a
    range-only one."""
    if state is None:
        return None
    for key in ("temperature", "target_temp_low"):
        value = state.attributes.get(key)
        if value is not None:
            try:
                return float(value)
            except (TypeError, ValueError):
                return None
    return None


class OwnCommands:
    """Remembers what CozyNomics itself asked of each device."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self._contexts: deque[str] = deque(maxlen=1024)
        self._expected: dict[str, dict[str, Any]] = {}
        # Per device: (monotonic time, mode) of the modes asked lately.
        self._asked_modes: dict[str, deque[tuple[float, str]]] = {}

    def context(self, context: Context | None = None) -> Context:
        """A context for a CozyNomics command, remembered as its own."""
        context = context or Context()
        if context.id not in self._contexts:
            self._contexts.append(context.id)
        return context

    def is_own(self, context: Context | None) -> bool:
        if context is None:
            return False
        return context.id in self._contexts or (
            context.parent_id is not None and context.parent_id in self._contexts
        )

    def expect(self, entity_id: str, **values: Any) -> None:
        """What a device should report once it has done as asked."""
        self._expected.setdefault(entity_id, {}).update(values)
        if (mode := values.get("mode")) is not None:
            self._asked_modes.setdefault(entity_id, deque(maxlen=16)).append(
                (time.monotonic(), mode)
            )

    def _asked_lately(self, entity_id: str, mode: str) -> bool:
        cutoff = time.monotonic() - ECHO_WINDOW
        return any(
            when >= cutoff and asked == mode
            for when, asked in self._asked_modes.get(entity_id, ())
        )

    def _contradicts(self, new: State) -> bool:
        """Whether a device's new mode goes against what CozyNomics asked of
        it, and isn't a late echo of something it asked just before."""
        wanted = self._expected.get(new.entity_id, {}).get("mode")
        return (
            wanted is not None
            and wanted != new.state
            and not self._asked_lately(new.entity_id, new.state)
        )

    def is_manual_change(self, old: State | None, new: State | None) -> bool:
        """Whether a climate entity's state change is a person's doing."""
        if old is None or new is None or old.state in _NO_DATA or new.state in _NO_DATA:
            return False
        mode_changed = old.state != new.state
        target = climate_target(new)
        old_target = climate_target(old)
        target_changed = (
            target is not None and old_target is not None and abs(target - old_target) >= 0.05
        )
        if not (mode_changed or target_changed):
            return False
        if self.is_own(new.context) and not (mode_changed and self._contradicts(new)):
            return False
        expected = self._expected.get(new.entity_id, {})
        if not mode_changed and new.state == "off" and expected.get("mode") == "off":
            # A device CozyNomics switched off can still report a new setpoint
            # afterwards, under a context of its own (a SONOFF TRVZB drops to
            # its own off setpoint a few seconds later). The setpoint of a
            # device that is off heats or cools nothing, so it is no
            # person's change; turning the device back on still is.
            return False
        wanted = expected.get("target")
        manual = (mode_changed and expected.get("mode") != new.state) or (
            target_changed and (wanted is None or abs(wanted - target) >= 0.05)
        )
        if manual:
            # What the person set is the reference now: switching it back
            # to what CozyNomics last asked is a change by hand too.
            self._expected.pop(new.entity_id, None)
        return manual


# One per Home Assistant instance: CozyNomics runs as a single config entry,
# and the drivers' module-level service helpers record into it.
OWN_COMMANDS = OwnCommands()
