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

A softer rule covers the radiator base under a heating AC (cost.py), which
is extra warmth, never needed: it may fire the boiler only while every room
with a manual radiator that is on (set above 0 %) still wants warmth
(`assist_hold`). Such a room is warm enough once it is within its comfort
band of what it asks for: its heating target when it is on, what its
schedule asks for when it is off (a schedule slot that is itself off
counts as no schedule), else its `manual_warm_enough` (the
boiler's house-wide value, 19 °C by default). Rooms that only have
radiators still use the boiler as usual.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from homeassistant.core import HomeAssistant

from .const import DEFAULT_BOILER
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


def boiler_reaches(room: dict[str, Any], setting: int | None = None) -> bool:
    """Whether the boiler heats this room whatever CozyNomics asks: it has a
    manual radiator, not set to off. `setting` is what that radiator is set
    to (%), if known."""
    return bool(room.get("manual_radiator")) and (setting is None or setting > 0)


def guard_limit(
    room: dict[str, Any], boiler: dict[str, Any], setting: int | None = None
) -> float | None:
    """The temperature above which this room keeps the boiler off, or None.
    `setting` is what the room's manual radiator is set to (%), if known."""
    if not boiler_reaches(room, setting):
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


def manual_room_wants(
    room: dict[str, Any],
    boiler: dict[str, Any],
    *,
    target: float | None,
    scheduled: float | None,
) -> float:
    """The temperature a room with a manual radiator counts as warm enough
    at: its heating `target` while it is on, else the `scheduled` target its
    schedule asks for now (None in an off slot), else its
    `manual_warm_enough` setting."""
    if target is not None:
        return target
    if scheduled is not None:
        return scheduled
    fallback = room.get("manual_warm_enough")
    if fallback is None:
        fallback = boiler.get("manual_warm_enough")
    return DEFAULT_BOILER["manual_warm_enough"] if fallback is None else fallback


def assist_hold(
    hass: HomeAssistant,
    rooms: list[dict[str, Any]],
    boiler: dict[str, Any],
    manual_settings: Mapping[str, int | None],
    *,
    target: Callable[[dict[str, Any]], float | None],
    scheduled: Callable[[dict[str, Any]], float | None],
    band: Callable[[dict[str, Any]], float],
) -> str | None:
    """Why no room may fire the boiler for a radiator base right now, or
    None. `target`, `scheduled` and `band` give a room's heating target (None
    while it is off), its last scheduled heating target and its comfort
    band. A manual radiator set to off (0 %) is left out: the boiler's heat
    doesn't reach that room."""
    reasons = []
    for room in rooms:
        if not boiler_reaches(room, manual_settings.get(room["id"])):
            continue  # not a manual radiator, or one set to off
        temperature = room_current(hass, room)
        if temperature is None:
            continue
        wants = manual_room_wants(
            room, boiler, target=target(room), scheduled=scheduled(room)
        )
        if temperature >= wants - band(room):
            reasons.append(
                f"{room.get('name') or room['id']} is already {temperature:.1f}°C "
                f"(warm enough at {wants:.1f}°C)"
            )
    return " and ".join(reasons) or None
