"""Room modes: what a room is set to do.

A room is off, heats, cools, picks either as needed (auto), or sits in frost
protection. Its thermostat (`climate.cozynomics_<room>`, or the room's own
climate entity) shows the mode, except that both ways of being off show as
Off there:

  * Off: nothing runs for the room, and its radiator valves are switched
    off too. For a room that is aired all day; nothing protects it.
  * Frost protection: nothing runs either, but the radiator valves stay on at
    the house's frost protection temperature (`valve_standby_temp`), so they
    keep the room from freezing on their own if Home Assistant stops.
    CozyNomics watches the room as well: once it drops below that
    temperature, the room turns on and heats to `frost_recovery` above it
    (with whatever is cheapest), then goes back to frost protection.

While the boiler fires for other rooms anyway, a room in frost protection
within `frost_join_margin` of its frost protection temperature turns on too,
on its radiators only, until it reaches `frost_recovery` above it or the
others are done: one longer burn instead of a short one per room. A room
that uses heat always shows on.

Frost protection comes in two stages (`frost_limit`): for the first
`frost_first_hours` (24 h) after a room goes to it, mostly through Away, the
room is kept at `frost_first_temp` (12 °C), so coming home soon finds the
house only a bit cool; after that it goes down to the frost protection
temperature itself. A room's own `frost_first_hours` replaces the house's
(0 for a room that is in frost protection every night, say). The radiator
valves hold whichever applies, so it still holds if Home Assistant stops.

Only cost counts for frost protection: no radiator base under the AC for
comfort, and gas heat is cheaper than usual there, the boiler running on
cooler water (`frost_flow_setpoint`, cost.cooler_water_gain). If a room
still drops below `frost_emergency_below` (2 °C), its frost heating not
keeping up, it goes full blast: every heat source, the boiler at its
normal water temperature, until it is back at the frost recovery target.
Every other room in frost protection below that target joins the emergency.

`select.cozynomics_<room>_room_mode` shows and sets the mode. Switching the
thermostat off (the Home app, a dashboard) puts the room in its own
`off_mode`, frost protection unless the room says otherwise. A schedule can
pick either off mode like a preset (`select.cozynomics_<room>_scheduled_preset`),
and a later scheduled temperature turns the room back on.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

ROOM_MODE_OFF = "off"
ROOM_MODE_HEAT = "heat"
ROOM_MODE_COOL = "cool"
ROOM_MODE_AUTO = "auto"
ROOM_MODE_FROST = "frost_protection"
# In the order a person reads them.
ROOM_MODE_OPTIONS = [ROOM_MODE_OFF, ROOM_MODE_HEAT, ROOM_MODE_COOL, ROOM_MODE_AUTO, ROOM_MODE_FROST]
# Both show as Off on the room's thermostat.
OFF_ROOM_MODES = (ROOM_MODE_OFF, ROOM_MODE_FROST)
DEFAULT_OFF_MODE = ROOM_MODE_FROST
# Rooms that heat when they get cold: CozyNomics itself keeps these from
# freezing (the boiler needn't fire for a valve's own frost standby).
FROST_GUARDED_MODES = (ROOM_MODE_HEAT, ROOM_MODE_AUTO, ROOM_MODE_FROST)


# Presets a schedule can pick to switch a room off (select.py), by name.
SCHEDULE_OFF_PRESETS: dict[str, str] = {
    "Frost protection": ROOM_MODE_FROST,
    "Off": ROOM_MODE_OFF,
}

# The option a schedule picks to stop scheduling the room from that slot on
# (select.py): the room keeps its mode and target, and is treated as having
# no schedule (resuming after a pause leaves it alone) until the next
# scheduled temperature or preset.
SCHEDULE_RELEASE_PRESET = "No schedule"

# Thermostat (hvac) modes per room mode, best first; auto is heat_cool on a
# thermostat with a heating and a cooling setpoint.
_HVAC_FOR_MODE: dict[str, tuple[str, ...]] = {
    ROOM_MODE_HEAT: ("heat",),
    ROOM_MODE_COOL: ("cool",),
    ROOM_MODE_AUTO: ("auto", "heat_cool"),
}


def room_off_mode(room: Mapping[str, Any]) -> str:
    """What Off on the room's thermostat means for this room."""
    mode = room.get("off_mode")
    return mode if mode in OFF_ROOM_MODES else DEFAULT_OFF_MODE


def mode_from_hvac(hvac: str | None, off_mode: str) -> str | None:
    """The room mode a thermostat in `hvac` mode stands for; None when the
    thermostat isn't there to say."""
    if hvac is None or hvac in ("unknown", "unavailable"):
        return None
    if hvac == "off":
        return off_mode
    for mode, hvacs in _HVAC_FOR_MODE.items():
        if hvac in hvacs:
            return mode
    return None


def hvac_for_mode(mode: str, hvac_modes: Iterable[str]) -> str | None:
    """The thermostat mode that puts a room in `mode`, among what the
    thermostat offers; None if it offers none."""
    offered = list(hvac_modes)
    if mode in OFF_ROOM_MODES:
        return "off" if "off" in offered else None
    return next((h for h in _HVAC_FOR_MODE.get(mode, ()) if h in offered), None)


def mode_options(hvac_modes: Iterable[str]) -> list[str]:
    """The room modes a thermostat offering `hvac_modes` can be put in."""
    offered = list(hvac_modes)
    return [mode for mode in ROOM_MODE_OPTIONS if hvac_for_mode(mode, offered) is not None]


# The frost flow temperature rises from its mild to its cold value as the
# outside goes from the first to the second of these (°C).
# Fallbacks for the general options of the same name (const.DEFAULT_GENERAL).
FROST_FIRST_TEMP = 12.0
FROST_FIRST_HOURS = 24.0

FROST_FLOW_MILD_OUTSIDE = 0.0
FROST_FLOW_COLD_OUTSIDE = -10.0


def frost_flow_setpoint(boiler: Mapping[str, Any], outside: float | None) -> float:
    """The water temperature while only frost protection needs the boiler.

    Cool water keeps a condensing boiler at its best, and a room held at
    frost level loses little heat: 35 °C still gives a radiator about 45 %
    of its rated output in a 5 °C room. Only in a hard frost does the room
    lose enough to need warmer water, so it rises towards the cold value
    below 0 °C outside. Unknown outside: the cold value, to be safe. Never
    above the normal flow temperature."""
    mild = float(boiler.get("frost_flow_setpoint") or 35.0)
    cold = max(mild, float(boiler.get("frost_flow_setpoint_cold") or mild))
    if outside is None:
        value = cold
    else:
        share = (FROST_FLOW_MILD_OUTSIDE - outside) / (
            FROST_FLOW_MILD_OUTSIDE - FROST_FLOW_COLD_OUTSIDE
        )
        value = mild + (cold - mild) * min(1.0, max(0.0, share))
    normal = boiler.get("flow_setpoint")
    return min(value, float(normal)) if normal is not None else value


def frost_first_hours(room: Mapping[str, Any], general: Mapping[str, Any]) -> float:
    """How long frost protection keeps the room at its first, warmer stage:
    the room's own setting, else the house's."""
    for value in (room.get("frost_first_hours"), general.get("frost_first_hours")):
        if value is not None:
            return max(0.0, float(value))
    return FROST_FIRST_HOURS


def frost_limit(
    standby: float,
    room: Mapping[str, Any],
    general: Mapping[str, Any],
    since: datetime | None,
    now: datetime,
) -> float:
    """The temperature frost protection keeps the room at right now: the
    first stage's `frost_first_temp` until `frost_first_hours` have passed
    since the room went to frost protection (`since`), then `standby`, the
    frost protection temperature. Never below `standby`."""
    first = general.get("frost_first_temp")
    first = FROST_FIRST_TEMP if first is None else float(first)
    hours = frost_first_hours(room, general)
    if since is None or hours <= 0 or first <= standby:
        return standby
    return first if now - since < timedelta(hours=hours) else standby


@dataclass(slots=True)
class FrostWake:
    """A room in frost protection that turned itself on because it got too
    cold, or to join the boiler: it heats to `target` and then goes back to frost protection, with
    the setpoint it had before (`restore`) back on its thermostat."""

    target: float
    restore: float | None
    # Turned on to join the boiler firing for other rooms (radiators only,
    # back once they are done) rather than because it got too cold.
    joined: bool = False
