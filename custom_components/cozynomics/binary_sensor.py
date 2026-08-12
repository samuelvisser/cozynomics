"""Attention-needed indicators — the same "blocked" fact the Reasoning
sensors put into words (see sensor.py), exposed as a `problem` binary_sensor
so a plain dashboard tile turns red on its own, no custom styling required.
One per room, plus a house-wide one that's on whenever any room is blocked —
see `RoomDecision.blocked` / reasoning.is_blocked for what "blocked" means.

Entities are kept in sync with the config and the coordinator the same way
the status/reasoning sensors are (see sensor.py).
"""

from __future__ import annotations

import logging

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN, NAME
from .coordinator import CozyNomicsCoordinator, RoomDecision
from .store import ConfigStore

_LOGGER = logging.getLogger(__name__)


class CozyNomicsRoomAttentionBinarySensor(BinarySensorEntity):
    """On when this room can't do anything about its requested setpoint
    right now — nothing automatic left to try, only a person or a config
    change can move it forward."""

    _attr_has_entity_name = True
    _attr_name = "Attention needed"
    _attr_should_poll = False
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, room_id: str, room_name: str) -> None:
        self._room_id = room_id
        self._attr_unique_id = f"{DOMAIN}_room_attention_{room_id}"
        self._attr_is_on = False
        self._attr_extra_state_attributes: dict = {"reason": ""}
        self.update_room(room_name, write_state=False)

    def update_room(self, room_name: str, *, write_state: bool = True) -> None:
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"room_{self._room_id}")},
            name=room_name or "Room",
            manufacturer=NAME,
            model="Room",
        )
        if write_state and self.hass is not None:
            self.async_write_ha_state()

    @callback
    def update_from_decision(self, decision: RoomDecision | None) -> None:
        self._attr_is_on = bool(decision and decision.blocked)
        self._attr_extra_state_attributes = {"reason": decision.reason if decision else ""}
        if self.hass is not None:
            self.async_write_ha_state()


class CozyNomicsSystemAttentionBinarySensor(BinarySensorEntity):
    """On when any room in the house is blocked — the house-wide equivalent
    of the per-room sensor above, for a single glanceable "does anything
    need me right now" tile."""

    _attr_has_entity_name = True
    _attr_name = "Attention needed"
    _attr_should_poll = False
    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_unique_id = f"{DOMAIN}_system_attention"
    _attr_device_info = DeviceInfo(
        identifiers={(DOMAIN, "system")}, name=NAME, manufacturer=NAME, model="System"
    )

    def __init__(self) -> None:
        self._attr_is_on = False
        self._attr_extra_state_attributes: dict = {"blocked_room_ids": []}

    @callback
    def update_from_decisions(self, decisions: list[RoomDecision]) -> None:
        blocked_ids = [d.room_id for d in decisions if d.blocked]
        self._attr_is_on = bool(blocked_ids)
        self._attr_extra_state_attributes = {"blocked_room_ids": blocked_ids}
        if self.hass is not None:
            self.async_write_ha_state()


class _AttentionSensorManager:
    """Keeps attention-needed binary_sensor entities in sync with the store,
    and their state in sync with the coordinator's latest decisions."""

    def __init__(
        self,
        hass: HomeAssistant,
        coordinator: CozyNomicsCoordinator,
        async_add_entities: AddEntitiesCallback,
    ) -> None:
        self._hass = hass
        self._coordinator = coordinator
        self._async_add_entities = async_add_entities
        self._room_entities: dict[str, CozyNomicsRoomAttentionBinarySensor] = {}
        self._system_entity: CozyNomicsSystemAttentionBinarySensor | None = None

    @callback
    def sync_config(self, config: dict) -> None:
        wanted = {room["id"]: room for room in config.get("rooms", [])}

        for room_id in list(self._room_entities):
            if room_id not in wanted:
                entity = self._room_entities.pop(room_id)
                self._hass.async_create_task(
                    entity.async_remove(force_remove=True),
                    f"cozynomics_remove_room_attention_{room_id}",
                )

        new_entities: list[BinarySensorEntity] = []
        for room_id, room in wanted.items():
            existing = self._room_entities.get(room_id)
            if existing is not None:
                existing.update_room(room.get("name", room_id))
            else:
                entity = CozyNomicsRoomAttentionBinarySensor(room_id, room.get("name", room_id))
                self._room_entities[room_id] = entity
                new_entities.append(entity)

        if self._system_entity is None:
            self._system_entity = CozyNomicsSystemAttentionBinarySensor()
            new_entities.append(self._system_entity)

        if new_entities:
            self._async_add_entities(new_entities)

        self.sync_state()

    @callback
    def sync_state(self) -> None:
        for room_id, entity in self._room_entities.items():
            entity.update_from_decision(self._coordinator.room_decisions.get(room_id))
        if self._system_entity is not None:
            self._system_entity.update_from_decisions(list(self._coordinator.room_decisions.values()))


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Set up the attention-needed sensors for every configured room, plus
    the house-wide one."""
    store: ConfigStore = hass.data[DOMAIN]["store"]
    coordinator: CozyNomicsCoordinator = hass.data[DOMAIN]["coordinator"]
    manager = _AttentionSensorManager(hass, coordinator, async_add_entities)

    manager.sync_config(store.data)
    store.add_listener(manager.sync_config)
    coordinator.add_listener(manager.sync_state)

    entry.async_on_unload(lambda: store.remove_listener(manager.sync_config))
    entry.async_on_unload(lambda: coordinator.remove_listener(manager.sync_state))
