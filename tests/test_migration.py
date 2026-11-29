"""Importing the configuration the old sidebar panel stored."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.cozynomics.const import (
    DOMAIN,
    LEGACY_STORAGE_KEY,
    OPT_BOILER,
    OPT_GENERAL,
    SUBENTRY_COMPRESSOR_GROUP,
    SUBENTRY_ROOM,
)
from custom_components.cozynomics.migration import CONFIG_ENTRY_VERSION

LEGACY: dict[str, Any] = {
    "version": 1,
    "general": {"outside_temp_entity": "sensor.outside", "default_comfort_band": 0.6},
    "global_schedule": [{"id": "s1", "start": "07:00", "temp": 20.0}],
    "compressor_groups": [
        {"id": "grp_a", "name": "Group A", "power_entity": "sensor.outdoor", "can_heat": True,
         "can_cool": True, "implicit": False},
        {"id": "grp_own", "name": "Bedroom AC own unit", "power_entity": None, "can_heat": True,
         "can_cool": True, "implicit": True},
    ],
    "ac_units": [
        {"id": "ac_1", "name": "Living AC", "climate_entity": "climate.living_ac", "group_id": "grp_a"},
        {"id": "ac_2", "name": "Office AC", "climate_entity": "climate.office_ac", "group_id": "grp_a"},
        {"id": "ac_3", "name": "Bedroom AC", "climate_entity": "climate.bed_ac", "group_id": "grp_own"},
    ],
    "boiler": {"enabled": True, "protocol": "opentherm", "climate_entity": "climate.otgw"},
    "rooms": [
        {"id": "room_abc", "name": "Living", "mode": "auto", "thermostat_source": "virtual",
         "ac_unit_ids": ["ac_1"], "window_entities": ["binary_sensor.living_window"],
         "manual_radiator": True},
        {"id": "room_def", "name": "Bedroom", "mode": "ac", "thermostat_source": "existing",
         "thermostat_entity": "input_number.bed_target", "ac_unit_ids": ["ac_3"]},
    ],
    "notification_rules": [{"person_entity_id": "person.sam", "event_type": "room_blocked"}],
}


async def test_v1_entry_imports_legacy_store(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    hass_storage[LEGACY_STORAGE_KEY] = {"version": 1, "key": LEGACY_STORAGE_KEY, "data": LEGACY}
    entry = MockConfigEntry(domain=DOMAIN, version=1, unique_id=DOMAIN, data={})
    entry.add_to_hass(hass)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.version == CONFIG_ENTRY_VERSION
    assert entry.options[OPT_GENERAL]["outside_temp_entity"] == "sensor.outside"
    assert entry.options[OPT_BOILER]["climate_entity"] == "climate.otgw"

    rooms = {s.title: s for s in entry.subentries.values() if s.subentry_type == SUBENTRY_ROOM}
    assert rooms["Living"].data["room_id"] == "room_abc"
    assert rooms["Living"].data["ac_entities"] == ["climate.living_ac"]
    assert rooms["Bedroom"].data["thermostat_entity"] == "input_number.bed_target"

    groups = [s for s in entry.subentries.values() if s.subentry_type == SUBENTRY_COMPRESSOR_GROUP]
    assert [g.data["ac_entities"] for g in groups] == [["climate.living_ac", "climate.office_ac"]]

    # The old file is gone, and the room keeps its entity id.
    assert LEGACY_STORAGE_KEY not in hass_storage
    assert hass.states.get("climate.cozynomics_room_abc") is not None
    config = entry.runtime_data.config.data
    assert config["general"]["default_comfort_band"] == 0.6


async def test_v1_entry_without_store(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(domain=DOMAIN, version=1, unique_id=DOMAIN, data={})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.version == CONFIG_ENTRY_VERSION
    assert not entry.subentries
