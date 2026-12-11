"""Making room for the boiler: manual-radiator rooms drop a little before it runs.

A room with a manual radiator (one CozyNomics can't shut) is heated by the
boiler whenever it fires for any other room, until the boiler guard
(guard.py) stops the boiler once that room is above its limit. A room that
only has radiators, such as a bathroom, then gets little boiler time when
the manual room was already warm: its AC had heated it right up to its
target just before.

So, ahead of a time the boiler is known to run for such a room, the manual
room may drop below its target by its `boiler_headroom` (°C, the boiler's
house-wide value, 1 °C by default; rooms can set their own; 0 turns it
off). Its AC then heats less, and the boiler has that much more to give
before the guard stops it. This holds:

* during the `boiler_headroom_minutes` (90 by default) before a schedule
  slot that asks a boiler-only room for more warmth than it has, and
* while the boiler is running for a boiler-only room: the radiators heat the
  manual room anyway, so its AC needn't.

Upcoming slots are read from the schedules that write a room's scheduled
temperature or preset (number.py, select.py). `SlotReader`s know how to read
one kind of schedule; the Scheduler integration (nielsfaber/scheduler-
component) is the one there is now. Others (Home Assistant's own schedule
helper, a calendar) can be added as readers without touching the rest.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Protocol

from homeassistant.core import HomeAssistant, State
from homeassistant.util import dt as dt_util

from .const import DEFAULT_BOILER, DOMAIN


@dataclass(frozen=True, slots=True)
class UpcomingSlot:
    """A schedule slot to come for one room."""

    room_id: str
    starts: datetime
    # The heating target it asks for; None for an off slot.
    target: float | None


class SlotReader(Protocol):
    """Reads the next slot of every room one kind of schedule drives."""

    def upcoming(
        self,
        hass: HomeAssistant,
        room_ids: Iterable[str],
        preset_target: Callable[[str, str], float | None],
    ) -> list[UpcomingSlot]: ...


def scheduled_temperature_entity(room_id: str) -> str:
    return f"number.{DOMAIN}_{room_id}_scheduled_temperature"


def scheduled_preset_entity(room_id: str) -> str:
    return f"select.{DOMAIN}_{room_id}_scheduled_preset"


class SchedulerComponentReader:
    """The Scheduler integration's schedules: switch entities whose
    attributes list the entities they write (`entities`), one action per
    time slot (`actions`), the next slot (`next_slot`) and when it starts
    (`next_trigger`). A schedule switched off doesn't run."""

    def upcoming(
        self,
        hass: HomeAssistant,
        room_ids: Iterable[str],
        preset_target: Callable[[str, str], float | None],
    ) -> list[UpcomingSlot]:
        by_entity: dict[str, tuple[str, str]] = {}
        for room_id in room_ids:
            by_entity[scheduled_temperature_entity(room_id)] = (room_id, "number")
            by_entity[scheduled_preset_entity(room_id)] = (room_id, "select")
        slots: list[UpcomingSlot] = []
        for state in hass.states.async_all("switch"):
            slots.extend(_scheduler_slots(state, by_entity, preset_target))
        return slots


def _scheduler_slots(
    state: State,
    by_entity: dict[str, tuple[str, str]],
    preset_target: Callable[[str, str], float | None],
) -> list[UpcomingSlot]:
    attrs = state.attributes
    if state.state != "on" or not {"entities", "actions", "next_trigger"} <= attrs.keys():
        return []
    starts = dt_util.parse_datetime(str(attrs.get("next_trigger") or ""))
    actions = attrs.get("actions") or []
    index = attrs.get("next_slot")
    if starts is None or not isinstance(index, int) or not 0 <= index < len(actions):
        return []
    action = actions[index] if isinstance(actions[index], dict) else {}
    service = str(action.get("service") or action.get("action") or "")
    data = action.get("data") or {}
    slots = []
    for entity_id in attrs.get("entities") or []:
        if (match := by_entity.get(entity_id)) is None:
            continue
        room_id, domain = match
        # A slot's action applies to the entities of its own domain.
        if domain == "number" and service == "number.set_value":
            target = _as_float(data.get("value"))
            if target is not None:
                slots.append(UpcomingSlot(room_id, starts, target))
        elif domain == "select" and service == "select.select_option" and data.get("option"):
            slots.append(UpcomingSlot(room_id, starts, preset_target(room_id, str(data["option"]))))
    return slots


READERS: tuple[SlotReader, ...] = (SchedulerComponentReader(),)


def boiler_only(room: dict[str, Any]) -> bool:
    """A room only the boiler heats: radiators, and nothing else."""
    return bool(room.get("radiator_entities")) and not (
        room.get("ac_unit_ids") or room.get("heater_entities")
    )


def room_headroom(room: dict[str, Any], boiler: dict[str, Any]) -> float:
    """How far (°C) this manual-radiator room may drop to make room for
    the boiler: its own setting, else the boiler's."""
    value = room.get("boiler_headroom")
    if value is None:
        value = boiler.get("boiler_headroom", DEFAULT_BOILER["boiler_headroom"])
    return max(float(value or 0), 0.0)


@dataclass(frozen=True, slots=True)
class BoilerNeed:
    """Why the boiler is about to run, or is running, for a boiler-only room."""

    room_name: str
    starts: datetime | None  # None: running now

    def describe(self, lowered: float) -> str:
        if self.starts is None:
            when = "while the boiler heats it"
        else:
            local = dt_util.as_local(self.starts)
            when = f"before its {local:%H:%M} slot"
        return f"allowed down to {lowered:g}°C to make room for the {self.room_name} {when}"


def boiler_need(
    hass: HomeAssistant,
    rooms: list[dict[str, Any]],
    boiler: dict[str, Any],
    *,
    now: datetime,
    current: Callable[[dict[str, Any]], float | None],
    preset_target: Callable[[str, str], float | None],
    firing_for: Iterable[str],
    readers: Iterable[SlotReader] = READERS,
) -> BoilerNeed | None:
    """The boiler-only room the boiler runs for now, or will run for within
    the look-ahead, or None."""
    candidates = {r["id"]: r for r in rooms if boiler_only(r)}
    if not candidates:
        return None
    for room_id in firing_for:
        if room := candidates.get(room_id):
            return BoilerNeed(_room_name(room), None)
    minutes = boiler.get("boiler_headroom_minutes")
    if minutes is None:
        minutes = DEFAULT_BOILER["boiler_headroom_minutes"]
    horizon = now + timedelta(minutes=float(minutes))
    best: tuple[datetime, dict[str, Any]] | None = None
    for reader in readers:
        for slot in reader.upcoming(hass, candidates, preset_target):
            room = candidates[slot.room_id]
            if not now <= slot.starts <= horizon or slot.target is None:
                continue
            temperature = current(room)
            if temperature is not None and slot.target <= temperature:
                continue  # already warm enough for it: no boiler needed
            if best is None or slot.starts < best[0]:
                best = (slot.starts, room)
    return BoilerNeed(_room_name(best[1]), best[0]) if best else None


def _room_name(room: dict[str, Any]) -> str:
    return str(room.get("name") or room["id"]).lower()


def _as_float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None
