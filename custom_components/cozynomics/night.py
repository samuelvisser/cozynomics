"""The house's night: one on/off entity, set in the general options
(`night_entity`), that anything can follow (the radiators' water temperature
first).

It is night while that entity is on. Make it in Home Assistant: a Schedule
helper with the night's hours (different per weekday if you like), or a
toggle an automation sets. No entity, or no reading from it, means day.
"""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant

from .const import BOILER_DEMAND_FLOW_SETPOINT
from .flags import flag


def is_night(hass: HomeAssistant, general: dict[str, Any]) -> bool:
    return flag(hass, general.get("night_entity")) is True


def quiet_ac_waits(
    general: dict[str, Any],
    *,
    night: bool,
    short: float,
    current: float,
    other_source: bool,
) -> bool:
    """Quiet nights: whether a room's AC should leave heating to the other
    sources, or wait, so the outdoor unit stays quiet. Not a hard rule: a
    room `night_quiet_ac_margin` or more below its target still gets the
    AC, and so does a room with nothing else to heat it that is below the
    house's `heat_source_floor`. Only automatic heating is quieted: an AC
    set by hand, full blast and cooling aren't."""
    if not general.get("night_quiet_ac") or not night:
        return False
    margin = general.get("night_quiet_ac_margin")
    if margin is not None and short >= margin:
        return False
    floor = general.get("heat_source_floor")
    return other_source or floor is None or current >= floor


def valve_settings(valves: dict[str, Any], *, night: bool) -> dict[str, Any]:
    """A room's valve settings (boiler settings with the room's own laid
    over them) as they hold now: at night, the night's largest opening
    where one is set."""
    largest = valves.get("valve_max_opening_night")
    if largest is None or not night:
        return valves
    return {**valves, "valve_max_opening": largest}


def flow_setpoint(boiler: dict[str, Any], *, night: bool, full_blast: bool) -> float:
    """The water temperature to ask for: the full blast one while any room
    is on full blast (day or night), the night one at night (cooler
    radiators to sleep next to), the day one otherwise."""
    if full_blast:
        return float(boiler.get("full_blast_flow_setpoint") or boiler["flow_setpoint"])
    cooler = boiler.get("night_flow_setpoint")
    if cooler is not None and night:
        return float(cooler)
    return float(boiler["flow_setpoint"])


def hot_water_share(
    boiler: dict[str, Any], *, night: bool, target: float | None
) -> float | None:
    """While a room on full blast has the boiler send hotter water than
    usual: the share of its usual valve opening that gives a room heating
    to `target` about the heat it would get from the usual water. A
    radiator gives off heat roughly in step with how much warmer its water
    is than the room. None while the water isn't hotter than usual, when
    CozyNomics doesn't set the water temperature, or with
    `full_blast_spare_rooms` off."""
    if (
        target is None
        or not boiler.get("full_blast_spare_rooms", True)
        or boiler.get("demand_strategy") != BOILER_DEMAND_FLOW_SETPOINT
    ):
        return None
    usual = flow_setpoint(boiler, night=night, full_blast=False)
    hot = flow_setpoint(boiler, night=night, full_blast=True)
    if hot <= usual or usual <= target:
        return None
    return (usual - target) / (hot - target)
