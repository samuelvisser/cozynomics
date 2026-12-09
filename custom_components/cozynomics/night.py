"""The house's night: one period, set in the general options, that anything
can follow (the radiators' water temperature first).

Night runs from `night_start` to `night_end` in local time and may cross
midnight (23:00 to 08:00). Equal times mean no night.
"""

from __future__ import annotations

from datetime import datetime, time
from typing import Any

from homeassistant.util import dt as dt_util


def parse_time(value: Any) -> time | None:
    """"23:00", "23:00:00" or a `time`; None when unreadable."""
    if isinstance(value, time):
        return value
    if not value:
        return None
    try:
        return time.fromisoformat(str(value))
    except ValueError:
        return None


def in_period(
    start: Any, end: Any, now: datetime | None = None, *, whole_day_when_equal: bool = False
) -> bool:
    """Whether local time `now` falls from `start` to `end` (may cross
    midnight). Equal times mean never, or always with `whole_day_when_equal`;
    an unreadable time means never."""
    first, last = parse_time(start), parse_time(end)
    if first is None or last is None:
        return False
    if first == last:
        return whole_day_when_equal
    moment = dt_util.as_local(now or dt_util.now()).time()
    if first < last:
        return first <= moment < last
    return moment >= first or moment < last


def is_night(general: dict[str, Any], now: datetime | None = None) -> bool:
    return in_period(general.get("night_start"), general.get("night_end"), now)


def quiet_ac_waits(
    general: dict[str, Any],
    *,
    short: float,
    current: float,
    other_source: bool,
    now: datetime | None = None,
) -> bool:
    """Quiet nights: whether a room's AC should leave heating to the other
    sources, or wait, so the outdoor unit stays quiet. Not a hard rule: a
    room `night_quiet_ac_margin` or more below its target still gets the
    AC, and so does a room with nothing else to heat it that is below the
    house's `heat_source_floor`. Only automatic heating is quieted: an AC
    set by hand, full blast and cooling aren't."""
    if not general.get("night_quiet_ac") or not is_night(general, now):
        return False
    margin = general.get("night_quiet_ac_margin")
    if margin is not None and short >= margin:
        return False
    floor = general.get("heat_source_floor")
    return other_source or floor is None or current >= floor


def valve_settings(
    valves: dict[str, Any], general: dict[str, Any], now: datetime | None = None
) -> dict[str, Any]:
    """A room's valve settings (boiler settings with the room's own laid
    over them) as they hold now: at night, the night's largest opening
    where one is set."""
    night = valves.get("valve_max_opening_night")
    if night is None or not is_night(general, now):
        return valves
    return {**valves, "valve_max_opening": night}


def flow_setpoint(
    boiler: dict[str, Any], general: dict[str, Any], *, full_blast: bool, now: datetime | None = None
) -> float:
    """The water temperature to ask for: the night one at night (cooler
    radiators to sleep next to), the day one otherwise and on full blast."""
    night = boiler.get("night_flow_setpoint")
    if night is not None and not full_blast and is_night(general, now):
        return float(night)
    return float(boiler["flow_setpoint"])
