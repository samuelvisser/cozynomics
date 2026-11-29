"""One-time import of the configuration the old sidebar panel stored.

Before 0.2, CozyNomics kept all its configuration in its own `.storage` file,
edited through a custom panel. It now lives in the config entry (options and
subentries, see config_model.py). Config entry version 1 is the old layout;
migrating it to version 2 reads that file, turns it into options and
subentries, and deletes it.

Settings that no longer exist are dropped with a warning in the log:
schedules and "off" slots (use a `schedule` helper or an automation that sets
the room thermostat), notification rules (use an automation on the
`cozynomics_decision` event or a room's attention sensor), and per-indoor-unit
power sensors.
"""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .config_model import as_entity, as_entity_list
from .const import (
    LEGACY_STORAGE_KEY,
    LEGACY_STORAGE_VERSION,
    OPT_BOILER,
    OPT_GENERAL,
    SUBENTRY_COMPRESSOR_GROUP,
    SUBENTRY_ROOM,
)

_LOGGER = logging.getLogger(__name__)

CONFIG_ENTRY_VERSION = 2

_ROOM_KEYS = (
    "name",
    "areas",
    "mode",
    "thermostat_source",
    "thermostat_entity",
    "current_temp_entity",
    "window_entities",
    "radiator_entities",
    "manual_radiator",
    "comfort_band",
    "window_override_minutes",
)


def _legacy_room(raw: dict[str, Any], climate_by_unit: dict[str, str]) -> dict[str, Any]:
    data = {key: raw[key] for key in _ROOM_KEYS if raw.get(key) not in (None, "", [])}
    data["room_id"] = raw["id"]
    data["ac_entities"] = [
        climate_by_unit[unit_id]
        for unit_id in raw.get("ac_unit_ids", [])
        if unit_id in climate_by_unit
    ]
    return data


def _legacy_groups(legacy: dict[str, Any]) -> list[dict[str, Any]]:
    """Compressor groups worth keeping. An auto-generated "own outdoor unit"
    group is only kept when it carries something (outdoor power metering or
    a heat/cool restriction); otherwise it is regenerated implicitly."""
    members: dict[str, list[str]] = {}
    for unit in legacy.get("ac_units", []):
        if climate := as_entity(unit.get("climate_entity")):
            members.setdefault(unit.get("group_id"), []).append(climate)

    groups = []
    for group in legacy.get("compressor_groups", []):
        ac_entities = members.get(group.get("id"), [])
        power = as_entity(group.get("power_entity"))
        can_heat = bool(group.get("can_heat", True))
        can_cool = bool(group.get("can_cool", True))
        if group.get("implicit") and not (power or not can_heat or not can_cool):
            continue
        if group.get("implicit") and not ac_entities:
            continue
        groups.append(
            {
                "name": group.get("name") or "Compressor group",
                "ac_entities": ac_entities,
                "power_entity": power,
                "can_heat": can_heat,
                "can_cool": can_cool,
            }
        )
    return groups


def _log_dropped(legacy: dict[str, Any]) -> None:
    dropped = []
    if legacy.get("global_schedule") or any(
        r.get("schedule") for r in legacy.get("rooms", [])
    ):
        dropped.append("schedules (use a schedule helper or an automation instead)")
    if legacy.get("notification_rules"):
        dropped.append(
            "notification rules (use an automation on the cozynomics_decision event instead)"
        )
    if any(u.get("power_entity") for u in legacy.get("ac_units", [])):
        dropped.append("per-AC-unit power sensors")
    if dropped:
        _LOGGER.warning(
            "Imported the old CozyNomics configuration; these settings no longer exist and were dropped: %s",
            "; ".join(dropped),
        )


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Move a version 1 entry (config in `.storage`) to version 2 (options + subentries)."""
    if entry.version > CONFIG_ENTRY_VERSION:
        return False  # a downgrade: refuse rather than guess
    if entry.version == CONFIG_ENTRY_VERSION:
        return True

    store: Store[dict[str, Any]] = Store(hass, LEGACY_STORAGE_VERSION, LEGACY_STORAGE_KEY)
    legacy = await store.async_load() or {}

    options = {
        OPT_GENERAL: {
            key: value
            for key, value in (legacy.get("general") or {}).items()
            if value is not None
        },
        OPT_BOILER: dict(legacy.get("boiler") or {}),
    }
    hass.config_entries.async_update_entry(entry, options=options, version=CONFIG_ENTRY_VERSION)

    climate_by_unit = {
        unit["id"]: climate
        for unit in legacy.get("ac_units", [])
        if (climate := as_entity(unit.get("climate_entity")))
    }
    for raw_room in legacy.get("rooms", []):
        if not raw_room.get("id") or not raw_room.get("name"):
            continue
        hass.config_entries.async_add_subentry(
            entry,
            ConfigSubentry(
                data=_legacy_room(raw_room, climate_by_unit),
                subentry_type=SUBENTRY_ROOM,
                title=raw_room["name"],
                unique_id=raw_room["id"],
            ),
        )
    for group in _legacy_groups(legacy):
        group["ac_entities"] = as_entity_list(group["ac_entities"])
        hass.config_entries.async_add_subentry(
            entry,
            ConfigSubentry(
                data=group,
                subentry_type=SUBENTRY_COMPRESSOR_GROUP,
                title=group["name"],
                unique_id=None,
            ),
        )

    if legacy:
        _log_dropped(legacy)
        await store.async_remove()
    _LOGGER.info("Migrated CozyNomics config entry to version %s", CONFIG_ENTRY_VERSION)
    return True
