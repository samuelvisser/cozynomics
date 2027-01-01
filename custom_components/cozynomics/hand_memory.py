"""What people set by hand, kept across a restart.

A change by hand holds until the next schedule change (schedule.py): a
device switched off with its remote, a device that leads the room
(overrides.py), a room target, an auto level, full blast. These live in memory, so a
restart used to forget them, and CozyNomics then took the room over again
at once: an AC switched off by hand at 09:19 came back on after a restart
at 09:26, with no schedule change in between.

`HandMemory` stores them in `.storage/cozynomics.hand_changes` and gives
them back at startup. Each kind is one `Kept` entry: how to read it from
the coordinator and how to put it back, so keeping another one is one more
entry in `KEPT`. A change by hand still ends as before (a schedule change,
the room's thermostat set by hand, the room switched off); what ended
while Home Assistant was down (a schedule change it missed) ends at the
next one.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .full_blast import RULE_BY_DIRECTION, FullBlast
from .overrides import ManualOverride
from .schedule import ManualHold

if TYPE_CHECKING:
    from .coordinator import CozyNomicsCoordinator

_LOGGER = logging.getLogger(__name__)

_STORAGE_KEY = f"{DOMAIN}.hand_changes"
_STORAGE_VERSION = 1
# Written this long after the last change, so a burst is one write.
_SAVE_DELAY = 5


# -- (De)serialising ---------------------------------------------------------------


def _time(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _parse_time(value: Any) -> datetime | None:
    return dt_util.parse_datetime(value) if isinstance(value, str) else None


def hold_to_dict(hold: ManualHold) -> dict[str, Any]:
    return {"since": _time(hold.since), "carried": hold.carried, "carried_at": _time(hold.carried_at)}


def hold_from_dict(data: dict[str, Any]) -> ManualHold | None:
    since = _parse_time(data.get("since"))
    if since is None:
        return None
    return ManualHold(
        since=since,
        carried=bool(data.get("carried")),
        carried_at=_parse_time(data.get("carried_at")),
    )


def override_to_dict(override: ManualOverride) -> dict[str, Any]:
    return {
        "room_id": override.room_id,
        "device": override.device,
        "kind": override.kind,
        "mode": override.mode,
        "target": override.target,
        "since": _time(override.since),
        "helping": override.helping,
        "helpers": [override_to_dict(h) for h in override.helpers],
        "kept": override.kept,
    }


def override_from_dict(data: dict[str, Any]) -> ManualOverride | None:
    since = _parse_time(data.get("since"))
    if since is None or not data.get("device") or not data.get("room_id"):
        return None
    helpers = [h for h in map(override_from_dict, data.get("helpers") or []) if h is not None]
    return ManualOverride(
        room_id=data["room_id"],
        device=data["device"],
        kind=data.get("kind") or "",
        mode=data.get("mode") or "",
        target=data.get("target"),
        since=since,
        helpers=helpers,
        helping=bool(data.get("helping", True)),
        kept=[k for k in kept if isinstance(k, str)] if isinstance(kept := data.get("kept"), list) else None,
    )


# -- What is kept ------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Kept:
    """One kind of change by hand kept across a restart."""

    key: str
    # The coordinator's current value, as JSON-able data.
    dump: Callable[[CozyNomicsCoordinator], Any]
    # Put stored data back on the coordinator (at startup).
    load: Callable[[CozyNomicsCoordinator, Any], None]


def _dump_overrides(coordinator: CozyNomicsCoordinator) -> dict[str, Any]:
    return {room_id: override_to_dict(o) for room_id, o in coordinator.overrides.items()}


def _load_overrides(coordinator: CozyNomicsCoordinator, data: Any) -> None:
    for room_id, raw in (data or {}).items():
        if isinstance(raw, dict) and (override := override_from_dict(raw)) is not None:
            coordinator.overrides.setdefault(room_id, override)


def _dump_holds(coordinator: CozyNomicsCoordinator) -> dict[str, Any]:
    """Each room's hold on the schedule, and its temporary states'."""
    rooms: dict[str, Any] = {}
    for room_id in coordinator.schedule.room_ids():
        state = coordinator.schedule.room(room_id)
        entry: dict[str, Any] = {}
        if state.hold is not None:
            entry["hold"] = hold_to_dict(state.hold)
        if state.temporary:
            entry["temporary"] = {name: hold_to_dict(h) for name, h in state.temporary.items()}
        if state.last_change is not None:
            # What the schedule last wrote, so its replay after a restart
            # isn't taken for a new change (schedule.REPLAY_WINDOW).
            entry["targets"] = dict(state.targets)
            entry["last_change"] = _time(state.last_change)
            entry["last_applied"] = state.last_applied
        if entry:
            rooms[room_id] = entry
    return rooms


def _load_holds(coordinator: CozyNomicsCoordinator, data: Any) -> None:
    for room_id, entry in (data or {}).items():
        if not isinstance(entry, dict):
            continue
        state = coordinator.schedule.room(room_id)
        if state.hold is None and isinstance(entry.get("hold"), dict):
            state.hold = hold_from_dict(entry["hold"])
        if state.last_change is None and (last := _parse_time(entry.get("last_change"))):
            state.last_change = last
            state.last_applied = bool(entry.get("last_applied", True))
            for edge, value in (entry.get("targets") or {}).items():
                if isinstance(value, (int, float)):
                    state.targets.setdefault(edge, float(value))
        for name, raw in (entry.get("temporary") or {}).items():
            if (
                isinstance(raw, dict)
                and name not in state.temporary
                and (hold := hold_from_dict(raw)) is not None
            ):
                state.temporary[name] = hold


def _dump_levels(coordinator: CozyNomicsCoordinator) -> dict[str, int]:
    return dict(coordinator.auto_levels)


def _load_levels(coordinator: CozyNomicsCoordinator, data: Any) -> None:
    for room_id, value in (data or {}).items():
        if isinstance(value, int):
            coordinator.auto_levels.setdefault(room_id, value)


def full_blast_to_dict(blast: FullBlast) -> dict[str, Any]:
    return {
        "direction": blast.direction,
        "since": _time(blast.since),
        "manual": blast.manual,
        "until": blast.until,
    }


def full_blast_from_dict(data: dict[str, Any]) -> FullBlast | None:
    since = _parse_time(data.get("since"))
    direction = data.get("direction")
    if since is None or direction not in RULE_BY_DIRECTION:
        return None
    until = data.get("until")
    return FullBlast(
        direction=direction,
        since=since,
        manual=bool(data.get("manual")),
        until=float(until) if isinstance(until, (int, float)) else None,
    )


def _dump_full_blasts(coordinator: CozyNomicsCoordinator) -> dict[str, Any]:
    return {room_id: full_blast_to_dict(b) for room_id, b in coordinator.full_blasts.items()}


def _load_full_blasts(coordinator: CozyNomicsCoordinator, data: Any) -> None:
    for room_id, raw in (data or {}).items():
        if isinstance(raw, dict) and (blast := full_blast_from_dict(raw)) is not None:
            coordinator.full_blasts.setdefault(room_id, blast)


def _dump_blast_hand(coordinator: CozyNomicsCoordinator) -> dict[str, list[str]]:
    return {room_id: sorted(devices) for room_id, devices in coordinator.blast_hand.items()}


def _load_blast_hand(coordinator: CozyNomicsCoordinator, data: Any) -> None:
    """Devices set by hand during a room's full blast (coordinator)."""
    for room_id, devices in (data or {}).items():
        if isinstance(devices, list):
            coordinator.blast_hand.setdefault(room_id, set()).update(
                d for d in devices if isinstance(d, str)
            )


def _dump_valve_power(coordinator: CozyNomicsCoordinator) -> dict[str, float]:
    return dict(coordinator.valve_power)


def _load_valve_power(coordinator: CozyNomicsCoordinator, data: Any) -> None:
    """Radiator power set by hand (fan.py); it ends with its schedule hold."""
    for valve, power in (data or {}).items():
        if isinstance(power, (int, float)):
            coordinator.valve_power.setdefault(valve, float(power))


def _dump_frost_since(coordinator: CozyNomicsCoordinator) -> dict[str, str | None]:
    return {room_id: _time(since) for room_id, since in coordinator.frost_since.items()}


def _load_frost_since(coordinator: CozyNomicsCoordinator, data: Any) -> None:
    """When rooms went to frost protection, so its first, warmer stage
    doesn't start over at every restart (room_mode.frost_limit)."""
    for room_id, raw in (data or {}).items():
        if (since := _parse_time(raw)) is not None:
            coordinator.frost_since.setdefault(room_id, since)


KEPT: tuple[Kept, ...] = (
    Kept("overrides", _dump_overrides, _load_overrides),
    Kept("schedule_holds", _dump_holds, _load_holds),
    Kept("auto_levels", _dump_levels, _load_levels),
    Kept("full_blasts", _dump_full_blasts, _load_full_blasts),
    Kept("frost_since", _dump_frost_since, _load_frost_since),
    Kept("blast_hand", _dump_blast_hand, _load_blast_hand),
    Kept("valve_power", _dump_valve_power, _load_valve_power),
)


class HandMemory:
    """Stores the changes by hand in `KEPT` and gives them back at startup."""

    def __init__(self, hass: HomeAssistant) -> None:
        self._store: Store[dict[str, Any]] = Store(hass, _STORAGE_VERSION, _STORAGE_KEY)
        self._last: dict[str, Any] | None = None

    async def async_load(self, coordinator: CozyNomicsCoordinator) -> None:
        data = await self._store.async_load() or {}
        for kept in KEPT:
            try:
                kept.load(coordinator, data.get(kept.key))
            except (TypeError, ValueError, KeyError):  # a damaged file: start clean
                _LOGGER.warning("Could not restore %s set by hand", kept.key)
        self._last = self.snapshot(coordinator)

    @staticmethod
    def snapshot(coordinator: CozyNomicsCoordinator) -> dict[str, Any]:
        return {kept.key: kept.dump(coordinator) for kept in KEPT}

    def save(self, coordinator: CozyNomicsCoordinator) -> None:
        """Store the changes by hand, if they changed since the last time."""
        data = self.snapshot(coordinator)
        if data == self._last:
            return
        self._last = data
        self._store.async_delay_save(lambda: data, _SAVE_DELAY)
