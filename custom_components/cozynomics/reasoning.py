"""The single place that turns a room decision's raw facts into a sentence.

Used everywhere that reasoning is shown to a person: the room's own
Reasoning sensor (coordinator.py, steady state — refreshed every cycle), the
Logbook describer (logbook.py, replaying stored `cozynomics_decision` event
data, hence plain keyword args here rather than a `RoomDecision` — that
doesn't survive a restart), and the notification fired when a room becomes
blocked. One place, so richer reasoning — the cost estimator's projected
€/hour comparison, once it exists — only has to change here.
"""

from __future__ import annotations

from .const import (
    DIRECTION_HEAT,
    MODE_OFF,
    SOURCE_AC,
    SOURCE_BOILER,
    SOURCE_HEATER,
)


def describe(
    *,
    mode: str | None,
    window_open: bool,
    source: str | None,
    direction: str | None,
    target: float | None,
    current: float | None,
    note: str | None,
    pinned_device: str | None = None,
) -> str:
    """The sentence explaining what a room is doing and why, e.g. "lost the
    shared AC unit to a room with a conflicting request, and nothing else is
    wired up here"."""
    note = note or ""

    if mode == MODE_OFF:
        message = note or "turned off"
    elif window_open:
        message = f"paused — {note or 'a window is open'}"
    elif pinned_device:
        message = note or f"{pinned_device} was changed by hand"
    else:
        temps = (
            f" ({current:.1f}°C → {target:.1f}°C)"
            if isinstance(target, (int, float)) and isinstance(current, (int, float))
            else ""
        )

        if source == SOURCE_BOILER:
            message = f"heating via the boiler{temps}"
            if note:
                message = f"{message} — {note}"
        elif source == SOURCE_AC:
            verb = "heating" if direction == DIRECTION_HEAT else "cooling"
            message = f"{verb} via the AC unit{temps}"
            if note:
                message = f"{message} — {note}"
        elif source == SOURCE_HEATER:
            message = f"heating via the electric heater{temps}"
            if note:
                message = f"{message} — {note}"
        elif direction is None:
            # `note` says why nothing runs when it isn't simply that the room
            # is comfortable: no reading, coasting, a heat- or cool-only
            # thermostat.
            message = note or "reached target — comfort satisfied, nothing running"
        else:
            # Nothing is being commanded, but there's a specific reason why
            # (forced to a source that isn't wired up, no capable device at
            # all) — `note` already spells it out, so use it directly rather
            # than a generic fallback.
            message = note or f"wants to {direction} but nothing capable is wired up for this room"

    return message


def is_blocked(direction: str | None, source: str | None) -> bool:
    """True when a room wants something this cycle (`direction` is set) but
    nothing ended up serving it (`source` is None) — it lost the shared AC
    unit with no radiator to fall back on, or its mode is forced onto
    equipment that isn't wired up. There's nothing automatic left to try;
    only a person (or a config change) can move this room forward."""
    return direction is not None and source is None
