"""Persistent configuration store for CozyNomics.

Everything the coordinator needs lives here. Nothing is hardcoded: entity IDs,
room composition, compressor grouping and schedules are all user-supplied and
persisted to `.storage`, so the same code runs unchanged in any home.
"""

from __future__ import annotations

import copy
import logging
import uuid
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import (
    BOILER_PROTOCOLS,
    DAYS,
    DEFAULT_BOILER,
    DEFAULT_CONFIG,
    DEFAULT_GENERAL,
    MODE_AUTO,
    NOTIFICATION_EVENT_TYPES,
    PRICE_SOURCES,
    ROOM_MODES,
    SCHEDULE_SLOT_MODE_AUTO,
    SCHEDULE_SLOT_MODES,
    SOURCE_ENERGY,
    SOURCE_MANUAL,
    STORAGE_KEY,
    STORAGE_VERSION,
    THERMOSTAT_SOURCE_EXISTING,
    THERMOSTAT_SOURCE_VIRTUAL,
    THERMOSTAT_SOURCES,
    virtual_thermostat_entity_id,
)

_LOGGER = logging.getLogger(__name__)


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:8]}"


def _as_entity(value: Any) -> str | None:
    """Normalise an entity id field. Empty string means 'not configured'."""
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value or None


def _as_entity_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    out: list[str] = []
    for item in value:
        entity = _as_entity(item)
        if entity and entity not in out:
            out.append(entity)
    return out


def _as_float(value: Any, fallback: float | None) -> float | None:
    try:
        if value is None or value == "":
            return fallback
        return float(value)
    except (TypeError, ValueError):
        return fallback


def _as_int(value: Any, fallback: int | None) -> int | None:
    try:
        if value is None or value == "":
            return fallback
        return int(value)
    except (TypeError, ValueError):
        return fallback


def _as_optional_float(raw: dict, key: str, default: float | None) -> float | None:
    """Like `_as_float`, but distinguishes a key that's simply missing (use
    `default`) from one that's present but empty — the user explicitly
    cleared it, which is preserved as None rather than snapping back."""
    if key not in raw:
        return default
    return _as_float(raw[key], None)


def _as_time(value: Any) -> str | None:
    """Normalise a HH:MM string."""
    if not isinstance(value, str):
        return None
    parts = value.strip().split(":")
    if len(parts) < 2:
        return None
    try:
        hour = int(parts[0])
        minute = int(parts[1])
    except ValueError:
        return None
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    return f"{hour:02d}:{minute:02d}"


def _normalise_slot(raw: Any) -> dict | None:
    """A schedule slot: a start time, a target temp, and the days it applies."""
    if not isinstance(raw, dict):
        return None
    start = _as_time(raw.get("start"))
    temp = _as_float(raw.get("temp"), None)
    if start is None or temp is None:
        return None
    days = [d for d in raw.get("days", DAYS) if d in DAYS]
    if not days:
        days = list(DAYS)
    mode = raw.get("mode")
    if mode not in SCHEDULE_SLOT_MODES:
        mode = SCHEDULE_SLOT_MODE_AUTO
    slot = {
        "id": raw.get("id") or _new_id("slot"),
        "start": start,
        "temp": round(temp, 1),
        "days": days,
        "mode": mode,
        # Per-slot grace period; None inherits the general default.
        "grace_minutes": _as_int(raw.get("grace_minutes"), None),
    }
    return slot


def _normalise_schedule(raw: Any) -> list[dict]:
    if not isinstance(raw, list):
        return []
    slots = [s for s in (_normalise_slot(item) for item in raw) if s]
    slots.sort(key=lambda s: s["start"])
    return slots


def _normalise_group(raw: Any, *, name: str | None = None) -> dict | None:
    """A compressor group: AC units that physically share one outdoor unit.

    Every AC unit belongs to exactly one of these — units that don't
    physically share an outdoor unit with anything else just get a private
    ("implicit") one of their own. That way heat/cool capability and outdoor
    power metering always live in exactly one place, and nothing downstream
    ever has to special-case "this unit has no group".
    """
    if not isinstance(raw, dict):
        raw = {}
    resolved_name = name if name is not None else (raw.get("name") or "").strip()
    if not resolved_name:
        return None
    return {
        "id": raw.get("id") or _new_id("grp"),
        "name": resolved_name,
        "power_entity": _as_entity(raw.get("power_entity")),
        "notes": (raw.get("notes") or "").strip(),
        # Grouped units share one outdoor unit, so heat/cool capability and
        # outdoor metering are properties of the group, not the individual
        # indoor units.
        "can_heat": bool(raw.get("can_heat", True)),
        "can_cool": bool(raw.get("can_cool", True)),
        # True for the auto-generated "this unit's own outdoor unit" groups
        # created below. These are never shown in the compressor-groups list
        # — they're an implementation detail that lets an AC unit's own
        # settings live in the same shape as a shared group's.
        "implicit": bool(raw.get("implicit", False)),
    }


def _normalise_ac_unit(
    raw: Any, groups_by_id: dict[str, dict], groups: list[dict]
) -> dict | None:
    """An AC unit is a first-class object so we can hang data off it later.

    `groups_by_id`/`groups` are mutated in place: a unit that doesn't
    reference a real group (independent, or a stale/missing group_id) gets a
    fresh implicit one created for it here, carrying over any legacy
    unit-level can_heat/can_cool from before groups existed.
    """
    if not isinstance(raw, dict):
        return None
    name = (raw.get("name") or "").strip()
    if not name:
        return None

    group_id = raw.get("group_id") or None
    if group_id not in groups_by_id:
        group = _normalise_group(
            {
                "power_entity": raw.get("outdoor_power_entity"),
                "can_heat": raw.get("can_heat", True),
                "can_cool": raw.get("can_cool", True),
                "implicit": True,
            },
            name=f"{name} — own unit",
        )
        groups.append(group)
        groups_by_id[group["id"]] = group
        group_id = group["id"]

    return {
        "id": raw.get("id") or _new_id("ac"),
        "name": name,
        "climate_entity": _as_entity(raw.get("climate_entity")),
        "power_entity": _as_entity(raw.get("power_entity")),
        "group_id": group_id,
    }


def _normalise_room(raw: Any, ac_unit_ids: set[str]) -> dict | None:
    if not isinstance(raw, dict):
        return None
    name = (raw.get("name") or "").strip()
    if not name:
        return None

    mode = raw.get("mode")
    if mode not in ROOM_MODES:
        mode = MODE_AUTO

    areas = [a for a in raw.get("areas", []) if isinstance(a, str) and a]
    units = [u for u in raw.get("ac_unit_ids", []) if u in ac_unit_ids]

    room_id = raw.get("id") or _new_id("room")

    # A room's thermostat is either an entity the user already has, or one
    # CozyNomics generates and manages itself (the climate platform reads
    # this same field to know which rooms to create an entity for). Either
    # way `thermostat_entity` ends up holding the entity_id the rest of the
    # config can just read — generated ones get a deterministic id derived
    # from the room's own id, so nothing needs to look it up after creation.
    thermostat_source = raw.get("thermostat_source")
    if thermostat_source not in THERMOSTAT_SOURCES:
        thermostat_source = THERMOSTAT_SOURCE_EXISTING
    thermostat_entity = (
        virtual_thermostat_entity_id(room_id)
        if thermostat_source == THERMOSTAT_SOURCE_VIRTUAL
        else _as_entity(raw.get("thermostat_entity"))
    )

    return {
        "id": room_id,
        "name": name,
        # Optional. A room may span several HA areas (open-plan kitchen/living),
        # or none at all, in which case suggestions fall back to name matching.
        "areas": areas,
        "mode": mode,
        # Entity wiring — all optional, a room with only some of these is valid.
        "thermostat_source": thermostat_source,
        "thermostat_entity": thermostat_entity,
        "current_temp_entity": _as_entity(raw.get("current_temp_entity")),
        "window_entities": _as_entity_list(raw.get("window_entities")),
        "radiator_entities": _as_entity_list(raw.get("radiator_entities")),
        # True when the room has a radiator CozyNomics can't control (no
        # smart TRV/valve) — a human has to open/close it by hand. Independent
        # of radiator_entities; the coordinator only falls back to this when
        # that list is empty, so having both set is harmless, not ambiguous.
        "manual_radiator": bool(raw.get("manual_radiator", False)),
        "ac_unit_ids": units,
        # None on any of these means "inherit the global default".
        "comfort_band": _as_float(raw.get("comfort_band"), None),
        "window_override_minutes": _as_int(raw.get("window_override_minutes"), None),
        # Floor temperature for this room's own "off" slots; None inherits
        # general.default_min_temp.
        "min_temp": _as_float(raw.get("min_temp"), None),
        # Schedule: follow the global one, or define room-specific slots.
        "use_global_schedule": bool(raw.get("use_global_schedule", True)),
        "schedule": _normalise_schedule(raw.get("schedule")),
    }


def _normalise_general(raw: Any) -> dict:
    general = dict(DEFAULT_GENERAL)
    if not isinstance(raw, dict):
        return general

    for key in ("gas_usage_source", "electricity_usage_source"):
        value = raw.get(key)
        if value in (SOURCE_ENERGY, SOURCE_MANUAL):
            general[key] = value

    for key in ("gas_price_source", "electricity_price_source"):
        value = raw.get(key)
        if value in PRICE_SOURCES:
            general[key] = value

    for key in (
        "gas_usage_entity",
        "gas_price_entity",
        "electricity_usage_entity",
        "electricity_price_entity",
        "outside_temp_entity",
    ):
        general[key] = _as_entity(raw.get(key))

    general["gas_static_price"] = _as_float(raw.get("gas_static_price"), None)
    general["electricity_static_price"] = _as_float(
        raw.get("electricity_static_price"), None
    )

    general["default_comfort_band"] = _as_float(
        raw.get("default_comfort_band"), DEFAULT_GENERAL["default_comfort_band"]
    )
    general["default_grace_minutes"] = _as_int(
        raw.get("default_grace_minutes"), DEFAULT_GENERAL["default_grace_minutes"]
    )
    general["default_window_override_minutes"] = _as_int(
        raw.get("default_window_override_minutes"),
        DEFAULT_GENERAL["default_window_override_minutes"],
    )
    general["default_min_temp"] = _as_optional_float(
        raw, "default_min_temp", DEFAULT_GENERAL["default_min_temp"]
    )
    return general


def _normalise_boiler(raw: Any) -> dict:
    """The house's boiler — a single appliance, protocol-agnostic.

    Every protocol stores the same shape (one control entity plus a handful
    of optional telemetry entities); it's `protocol` alone that tells the
    panel which of the optional fields are worth asking for. A boiler-less
    (AC-only) home is valid — `enabled` stays False and everything else is
    left blank rather than validated away.
    """
    boiler = dict(DEFAULT_BOILER)
    if not isinstance(raw, dict):
        return boiler

    boiler["enabled"] = bool(raw.get("enabled", False))

    protocol = raw.get("protocol")
    boiler["protocol"] = protocol if protocol in BOILER_PROTOCOLS else DEFAULT_BOILER["protocol"]

    name = (raw.get("name") or "").strip()
    boiler["name"] = name or DEFAULT_BOILER["name"]

    for key in (
        "climate_entity",
        "flame_entity",
        "water_temp_entity",
        "return_temp_entity",
        "modulation_entity",
        "dhw_entity",
    ):
        boiler[key] = _as_entity(raw.get(key))

    return boiler


def _normalise_notification_rule(raw: Any) -> dict | None:
    """One 'notify this person about this kind of event' rule."""
    if not isinstance(raw, dict):
        return None
    person = _as_entity(raw.get("person_entity_id"))
    event_type = raw.get("event_type")
    if not person or event_type not in NOTIFICATION_EVENT_TYPES:
        return None
    return {
        "id": raw.get("id") or _new_id("notif"),
        "person_entity_id": person,
        "event_type": event_type,
        "enabled": bool(raw.get("enabled", True)),
    }


def normalise_config(raw: Any) -> dict:
    """Coerce arbitrary incoming data into a valid, self-consistent config."""
    if not isinstance(raw, dict):
        raw = {}

    groups = [g for g in (_normalise_group(g) for g in raw.get("compressor_groups", [])) if g]
    groups_by_id = {g["id"]: g for g in groups}

    # `groups`/`groups_by_id` are mutated as we go: any unit without a valid
    # group gets a fresh implicit one appended here.
    ac_units = [
        u
        for u in (
            _normalise_ac_unit(u, groups_by_id, groups) for u in raw.get("ac_units", [])
        )
        if u
    ]
    ac_unit_ids = {u["id"] for u in ac_units}

    # Drop implicit groups nothing points to any more (their unit was removed
    # or moved into a shared group). Explicit groups are kept even if
    # temporarily unused — the user made those on purpose.
    used_group_ids = {u["group_id"] for u in ac_units}
    groups = [g for g in groups if not g["implicit"] or g["id"] in used_group_ids]

    rooms = [r for r in (_normalise_room(r, ac_unit_ids) for r in raw.get("rooms", [])) if r]

    notification_rules = [
        r
        for r in (
            _normalise_notification_rule(r) for r in raw.get("notification_rules", [])
        )
        if r
    ]

    return {
        "version": STORAGE_VERSION,
        "general": _normalise_general(raw.get("general")),
        "global_schedule": _normalise_schedule(raw.get("global_schedule")),
        "compressor_groups": groups,
        "ac_units": ac_units,
        "boiler": _normalise_boiler(raw.get("boiler")),
        "rooms": rooms,
        "notification_rules": notification_rules,
    }


class ConfigStore:
    """Loads, holds and saves the coordinator configuration."""

    def __init__(self, hass: HomeAssistant) -> None:
        self._hass = hass
        self._store: Store = Store(hass, STORAGE_VERSION, STORAGE_KEY)
        self._data: dict = copy.deepcopy(DEFAULT_CONFIG)
        self._listeners: list = []

    @property
    def data(self) -> dict:
        return self._data

    async def async_load(self) -> dict:
        stored = await self._store.async_load()
        self._data = normalise_config(stored or copy.deepcopy(DEFAULT_CONFIG))
        return self._data

    async def async_save(self, raw: Any) -> dict:
        """Validate then persist. Returns the stored (normalised) config."""
        self._data = normalise_config(raw)
        await self._store.async_save(self._data)
        for listener in list(self._listeners):
            try:
                listener(self._data)
            except Exception:  # noqa: BLE001 - a bad listener must not block saving
                _LOGGER.exception("Config listener raised")
        return self._data

    def add_listener(self, callback) -> None:
        self._listeners.append(callback)

    def remove_listener(self, callback) -> None:
        if callback in self._listeners:
            self._listeners.remove(callback)
