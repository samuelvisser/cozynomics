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
  * a device switched off by hand means the person wants less heat (or
    cooling), never another device instead: the room's other sources that
    were running then carry on (`kept`), and the ones that weren't stay
    off. With nothing else running, nothing heats or cools the room. Only
    frost protection still uses whatever else the room has;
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

import time
from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any

from homeassistant.core import Context, State

from .const import (
    DIRECTION_COOL,
    DIRECTION_HEAT,
    SOURCE_AC,
    SOURCE_BOILER,
    SOURCE_HEATER,
)

if TYPE_CHECKING:
    from .decision import RoomDecision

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
    # For a device switched off: the room's other heat sources (SOURCE_*)
    # that were running then, and carry on; the rest stay off. None (a
    # change stored before this was kept) counts as nothing.
    kept: list[str] | None = None

    @property
    def devices(self) -> list[str]:
        return [self.device, *(h.device for h in self.helpers)]


# What `devices_by_source` lists for a manual radiator: it has no entity,
# but the boiler heats the room through it.
MANUAL_RADIATOR = "manual_radiator"


def sources_in_use(
    decision: RoomDecision | None, devices_by_source: Mapping[str, Sequence[str]]
) -> set[str]:
    """The heat sources (SOURCE_*) a room's decision runs.

    `devices_by_source` lists the room's devices per source, to tell which
    source a device set by hand belongs to."""
    if decision is None or decision.window_open or decision.holding:
        return set()
    if decision.full_blast == DIRECTION_HEAT:
        return {SOURCE_AC, SOURCE_BOILER, SOURCE_HEATER}
    if decision.full_blast == DIRECTION_COOL:
        return {SOURCE_AC}
    if decision.pinned_device:
        devices = {decision.pinned_device, *decision.helper_devices}
        return {
            source
            for source, members in devices_by_source.items()
            if devices.intersection(members)
        }
    used: set[str] = set()
    if decision.direction is not None and decision.source is not None:
        used.add(decision.source)
    if (decision.radiator_assist or 0) > 0:
        used.add(SOURCE_BOILER)  # the radiator base under a heating AC
    return used


def kept_sources(
    decision: RoomDecision | None,
    devices_by_source: Mapping[str, Sequence[str]],
    device: str,
) -> list[str]:
    """What carries on once `device` is switched off by hand: the sources the
    room was running that have a device left besides that one."""
    return sorted(
        source
        for source in sources_in_use(decision, devices_by_source)
        if any(d != device for d in devices_by_source.get(source, ()))
    )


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
