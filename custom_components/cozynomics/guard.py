"""Keeping the boiler off while a room with manual radiators is warm enough.

A boiler heats every radiator whose valve is open, not only the ones
CozyNomics controls. A room whose radiators can't be shut yet (manual
valves, `manual_radiator`) is heated whenever the boiler fires for any other
room. The guard stops that from overheating it: while such a room is above
its limit, CozyNomics doesn't ask the boiler for heat, and rooms that still
need heat use their AC.

The limit is the room's `boiler_off_above`, or the boiler's house-wide
`boiler_off_above` for every room with a manual radiator; empty means no
limit. It stops applying by itself once a room's radiators are controlled
(its manual radiator switched off), and for a manual radiator set to off
(0 %), which the boiler's heat doesn't reach. Once the room has cooled
`GUARD_RELEASE` below the limit, the boiler is available again.

The boiler's own thermostat still wins: when it calls for heat itself (its
own room is below its own setpoint), the boiler fires anyway, so the guard
lets CozyNomics use it too.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from homeassistant.core import HomeAssistant

from .decision import float_attr
from .overrides import climate_target
from .roomtemp import room_current

GUARD_RELEASE = 0.3


def thermostat_calling(hass: HomeAssistant, entity_id: str | None) -> bool:
    """Whether the boiler's own thermostat wants heat for its own room.

    Judged from its temperature and setpoint, not its `hvac_action`, which
    also shows heating while CozyNomics drives the boiler through it."""
    if not entity_id:
        return False
    state = hass.states.get(entity_id)
    if state is None or state.state not in ("heat", "auto", "heat_cool"):
        return False
    current = float_attr(hass, entity_id, "current_temperature")
    target = climate_target(state)
    return current is not None and target is not None and current < target


def thermostat_rooms(rooms: list[dict[str, Any]], boiler: dict[str, Any]) -> set[str]:
    """The rooms the boiler's own thermostat stands in: their thermostat, or
    the wall thermostat linked to it (linked_thermostat.py), is that one.
    When it calls for heat it fires the boiler itself, whatever CozyNomics
    asks, and these are the rooms that heat must reach."""
    entity_id = boiler.get("climate_entity")
    if not entity_id:
        return set()
    return {
        room["id"]
        for room in rooms
        if entity_id in (room.get("thermostat_entity"), room.get("linked_thermostat"))
    }


def guard_limit(
    room: dict[str, Any], boiler: dict[str, Any], setting: int | None = None
) -> float | None:
    """The temperature above which this room keeps the boiler off, or None.
    `setting` is what the room's manual radiator is set to (%), if known."""
    if not room.get("manual_radiator") or (setting is not None and setting <= 0):
        return None
    limit = room.get("boiler_off_above")
    return boiler.get("boiler_off_above") if limit is None else limit


@dataclass
class BoilerGuard:
    # Rooms holding the boiler off, kept across cycles for the hysteresis.
    active: set[str] = field(default_factory=set)

    def check(
        self,
        hass: HomeAssistant,
        rooms: list[dict[str, Any]],
        boiler: dict[str, Any],
        manual_settings: Mapping[str, int | None] | None = None,
    ) -> str | None:
        """Why the boiler is held off right now, or None. `manual_settings`
        maps rooms to what their manual radiator is set to (%)."""
        reasons = []
        settings = manual_settings or {}
        for room in rooms:
            limit = guard_limit(room, boiler, settings.get(room["id"]))
            temperature = room_current(hass, room) if limit is not None else None
            if temperature is None:
                self.active.discard(room["id"])
                continue
            if temperature > limit:
                self.active.add(room["id"])
            elif temperature <= limit - GUARD_RELEASE:
                self.active.discard(room["id"])
            if room["id"] in self.active:
                reasons.append(
                    f"{room.get('name') or room['id']} is {temperature:.1f}°C, above {limit:.1f}°C"
                )
        if not reasons or thermostat_calling(hass, boiler.get("climate_entity")):
            return None
        return f"{' and '.join(reasons)}, so the boiler stays off"
