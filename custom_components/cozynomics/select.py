"""Scheduled preset: a schedule picks one of the room's presets.

`select.cozynomics_<room>_scheduled_preset` lists the presets named in the
house settings (Comfort, Eco, ...). Picking one is a schedule change like
writing the room's scheduled temperature (number.py): the room gets that
preset's temperatures, unless a change by hand holds them back (schedule.py).
A schedule slot can pick a preset here, or set a custom temperature there.
"""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from . import CozyNomicsConfigEntry
from .const import DOMAIN, HEAT_SOURCE_AUTO, HEAT_SOURCES, NAME
from .coordinator import CozyNomicsCoordinator


class CozyNomicsScheduledPreset(SelectEntity, RestoreEntity):
    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_icon = "mdi:calendar-star"
    _attr_name = "Scheduled preset"

    def __init__(self, coordinator: CozyNomicsCoordinator, room: dict, presets: list[str]) -> None:
        self._coordinator = coordinator
        self._room_id = room["id"]
        self.entity_id = f"select.{DOMAIN}_{self._room_id}_scheduled_preset"
        self._attr_unique_id = f"{DOMAIN}_{self._room_id}_scheduled_preset"
        self._attr_current_option = None
        self.update(room, presets, write_state=False)

    def update(self, room: dict, presets: list[str], *, write_state: bool = True) -> None:
        self._attr_options = list(presets)
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"room_{self._room_id}")},
            name=room.get("name") or "Room",
            manufacturer=NAME,
            model="Room",
        )
        if self._attr_current_option not in presets:
            self._attr_current_option = None
        if write_state and self.hass is not None:
            self.async_write_ha_state()

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is not None and last.state in self._attr_options:
            self._attr_current_option = last.state
            self._coordinator.schedule.room(self._room_id).preset = last.state
        self._coordinator.add_listener(self._handle_cycle)
        self.async_on_remove(lambda: self._coordinator.remove_listener(self._handle_cycle))

    @callback
    def _handle_cycle(self) -> None:
        # A custom temperature replaced the preset: show no preset.
        preset = self._coordinator.schedule.room(self._room_id).preset
        if preset != self._attr_current_option and self.hass is not None:
            self._attr_current_option = preset
            self.async_write_ha_state()

    async def async_select_option(self, option: str) -> None:
        self._attr_current_option = option
        self.async_write_ha_state()
        await self._coordinator.async_scheduled_preset(self._room_id, option)


class CozyNomicsHeatSource(SelectEntity, RestoreEntity):
    """Which source may heat the house: auto (each room chooses), AC only
    or boiler only. For comparing costs on test days, or while a boiler or
    AC is broken. Away still beats it; a room colder than the house's
    `heat_source_floor` goes back to auto until it warms up."""

    _attr_has_entity_name = True
    _attr_translation_key = "heat_source"
    _attr_icon = "mdi:fire-circle"
    _attr_unique_id = f"{DOMAIN}_heat_source"
    _attr_should_poll = False
    _attr_options = list(HEAT_SOURCES)
    _attr_device_info = DeviceInfo(
        identifiers={(DOMAIN, "system")}, name=NAME, manufacturer=NAME, model="System"
    )

    def __init__(self, coordinator: CozyNomicsCoordinator) -> None:
        self._coordinator = coordinator
        self._attr_current_option = HEAT_SOURCE_AUTO

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is not None and last.state in HEAT_SOURCES:
            self._attr_current_option = last.state
            self._coordinator.heat_source = last.state

    async def async_select_option(self, option: str) -> None:
        self._attr_current_option = option
        self.async_write_ha_state()
        await self._coordinator.async_set_heat_source(option)


class _PresetSelectManager:
    def __init__(
        self,
        hass: HomeAssistant,
        coordinator: CozyNomicsCoordinator,
        async_add_entities: AddEntitiesCallback,
    ) -> None:
        self._hass = hass
        self._coordinator = coordinator
        self._async_add_entities = async_add_entities
        self._entities: dict[str, CozyNomicsScheduledPreset] = {}

    @callback
    def sync(self, config: dict) -> None:
        rooms = {room["id"]: room for room in config.get("rooms", [])}
        presets = config.get("general", {}).get("schedule_presets", [])
        # No presets named: nothing to pick.
        wanted = set(rooms) if presets else set()
        for room_id in set(self._entities) - wanted:
            entity = self._entities.pop(room_id)
            self._hass.async_create_task(
                entity.async_remove(force_remove=True), f"cozynomics_remove_preset_{room_id}"
            )
        new = []
        for room_id in wanted:
            if (entity := self._entities.get(room_id)) is not None:
                entity.update(rooms[room_id], presets)
                continue
            entity = CozyNomicsScheduledPreset(self._coordinator, rooms[room_id], presets)
            self._entities[room_id] = entity
            new.append(entity)
        if new:
            self._async_add_entities(new)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: CozyNomicsConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    config = entry.runtime_data.config
    manager = _PresetSelectManager(hass, entry.runtime_data.coordinator, async_add_entities)
    async_add_entities([CozyNomicsHeatSource(entry.runtime_data.coordinator)])
    manager.sync(config.data)
    config.add_listener(manager.sync)
    entry.async_on_unload(lambda: config.remove_listener(manager.sync))
