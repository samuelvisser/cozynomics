"""Switches: the house's Pause schedules switch and each room's Full blast.

`switch.cozynomics_pause_schedules` holds every schedule back
(schedule_pause.py). A person can switch it, and the flags named in the
general option `schedule_pause_entities` switch it on while they are on; it
can't be switched off then.

`switch.cozynomics_<room>_full_blast` is the button in a car's climate
control: everything the room has, until it is within 1 °C of its setpoint
or past the house's "until" temperature (full_blast.py), whichever comes
first. It switches itself off then, and at the schedule like a change by
hand. Not restored across a restart.
"""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from . import CozyNomicsConfigEntry
from .const import DOMAIN, NAME
from .coordinator import CozyNomicsCoordinator

ATTR_PAUSED_BY_HAND = "paused_by_hand"
ATTR_PAUSED_BY = "paused_by"
# The Away switch of CozyNomics before 0.20: Away is a scene of the house now.
_RETIRED_UNIQUE_IDS = (f"{DOMAIN}_away",)


class CozyNomicsPauseSchedulesSwitch(SwitchEntity, RestoreEntity):
    """On while schedules are paused, by hand or by a flag."""

    _attr_has_entity_name = True
    _attr_translation_key = "pause_schedules"
    _attr_icon = "mdi:calendar-remove-outline"
    _attr_unique_id = f"{DOMAIN}_pause_schedules"
    _attr_should_poll = False
    _attr_device_info = DeviceInfo(
        identifiers={(DOMAIN, "system")}, name=NAME, manufacturer=NAME, model="System"
    )

    def __init__(self, coordinator: CozyNomicsCoordinator) -> None:
        self._coordinator = coordinator
        self._pause = coordinator.schedule_pause

    @property
    def is_on(self) -> bool:
        return self._pause.active

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {ATTR_PAUSED_BY_HAND: self._pause.by_hand, ATTR_PAUSED_BY: self._pause.flags_on}

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._coordinator.add_listener(self._handle_cycle)
        self.async_on_remove(lambda: self._coordinator.remove_listener(self._handle_cycle))
        last = await self.async_get_last_state()
        if last is not None and last.attributes.get(ATTR_PAUSED_BY_HAND):
            # Paused by hand before a restart: still paused.
            self._pause.by_hand = True

    @callback
    def _handle_cycle(self) -> None:
        if self.hass is not None:
            self.async_write_ha_state()

    async def async_turn_on(self, **kwargs: Any) -> None:
        self._pause.set_by_hand(True)
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        self._pause.set_by_hand(False)
        self.async_write_ha_state()


class CozyNomicsFullBlastSwitch(SwitchEntity):
    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "full_blast"
    _attr_icon = "mdi:fan-speed-3"

    def __init__(self, coordinator: CozyNomicsCoordinator, room: dict) -> None:
        self._coordinator = coordinator
        self._room_id = room["id"]
        self.entity_id = f"switch.{DOMAIN}_{self._room_id}_full_blast"
        self._attr_unique_id = f"{DOMAIN}_{self._room_id}_full_blast"
        self._attr_is_on = False
        self.update(room, write_state=False)

    def update(self, room: dict, *, write_state: bool = True) -> None:
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"room_{self._room_id}")},
            name=room.get("name") or "Room",
            manufacturer=NAME,
            model="Room",
        )
        if write_state and self.hass is not None:
            self.async_write_ha_state()

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._coordinator.add_listener(self._handle_cycle)
        self.async_on_remove(lambda: self._coordinator.remove_listener(self._handle_cycle))

    @callback
    def _handle_cycle(self) -> None:
        # On while the room is on full blast, however it started.
        on = self._room_id in self._coordinator.full_blasts
        if on != self._attr_is_on and self.hass is not None:
            self._attr_is_on = on
            self.async_write_ha_state()

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._coordinator.async_set_full_blast(self._room_id, True)
        self._handle_cycle()

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._coordinator.async_set_full_blast(self._room_id, False)
        self._handle_cycle()


class _FullBlastManager:
    def __init__(
        self,
        hass: HomeAssistant,
        coordinator: CozyNomicsCoordinator,
        async_add_entities: AddEntitiesCallback,
    ) -> None:
        self._hass = hass
        self._coordinator = coordinator
        self._async_add_entities = async_add_entities
        self._entities: dict[str, CozyNomicsFullBlastSwitch] = {}

    @callback
    def sync(self, config: dict) -> None:
        rooms = {room["id"]: room for room in config.get("rooms", [])}
        for room_id in set(self._entities) - set(rooms):
            entity = self._entities.pop(room_id)
            self._hass.async_create_task(
                entity.async_remove(force_remove=True), f"cozynomics_remove_full_blast_{room_id}"
            )
        new = []
        for room_id, room in rooms.items():
            if (entity := self._entities.get(room_id)) is not None:
                entity.update(room)
                continue
            entity = CozyNomicsFullBlastSwitch(self._coordinator, room)
            self._entities[room_id] = entity
            new.append(entity)
        if new:
            self._async_add_entities(new)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: CozyNomicsConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data.coordinator
    registry = er.async_get(hass)
    for unique_id in _RETIRED_UNIQUE_IDS:
        if entity_id := registry.async_get_entity_id("switch", DOMAIN, unique_id):
            registry.async_remove(entity_id)
    async_add_entities([CozyNomicsPauseSchedulesSwitch(coordinator)])
    config = entry.runtime_data.config
    manager = _FullBlastManager(hass, coordinator, async_add_entities)
    manager.sync(config.data)
    config.add_listener(manager.sync)
    entry.async_on_unload(lambda: config.remove_listener(manager.sync))
