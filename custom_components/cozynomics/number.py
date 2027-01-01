"""Scheduled temperatures and preset temperatures, per room.

Scheduled temperatures are what a schedule writes to move a room's target:
`number.cozynomics_<room>_scheduled_temperature`, and for rooms with a
cooling setpoint `..._scheduled_cooling_temperature`. A schedule (the
Scheduler integration, an automation) sets these, or picks a preset with
`select.cozynomics_<room>_scheduled_preset` (select.py), instead of writing
the room's thermostat; CozyNomics passes the value on to the thermostat
unless a change by hand holds it back (see schedule.py). They show what the
schedule asks for now and keep it across restarts.

Preset temperatures are each room's own value for every preset named in the
house settings (Comfort, Eco, ...): `number.cozynomics_<room>_<preset>_temperature`
and, for rooms that can cool, `..._<preset>_cooling_temperature`. They are
settings (on the room's device page); changing the preset the schedule is on
moves the room along, unless a change by hand holds it.

Rooms with a manual radiator (one only a person can turn) also get
`number.cozynomics_<room>_radiator_set_to`: what that radiator is set to
now, in percent, 0 for off. The person keeps it up to date; CozyNomics uses
it to know where the boiler's heat goes (see manual_radiator.py).
"""

from __future__ import annotations

from homeassistant.components.number import NumberEntity, NumberMode, RestoreNumber
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfTemperature
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import slugify

from . import CozyNomicsConfigEntry
from .const import (
    DOMAIN,
    NAME,
    VIRTUAL_THERMOSTAT_MAX_TEMP,
    VIRTUAL_THERMOSTAT_MIN_TEMP,
    VIRTUAL_THERMOSTAT_STEP,
)
from .coordinator import CozyNomicsCoordinator
from .manual_radiator import setting_unique_id
from .room_mode import SCHEDULE_RELEASE_PRESET
from .schedule import EDGE_HIGH, EDGE_LOW, preset_default

_EDGE_SUFFIX = {EDGE_LOW: "temperature", EDGE_HIGH: "cooling_temperature"}
_EDGE_NAME = {EDGE_LOW: "temperature", EDGE_HIGH: "cooling temperature"}


def room_edges(room: dict) -> list[str]:
    """The setpoints a schedule can set for this room."""
    return [EDGE_LOW, EDGE_HIGH] if room.get("ac_unit_ids") else [EDGE_LOW]


def _room_device(room_id: str, room: dict) -> DeviceInfo:
    return DeviceInfo(
        identifiers={(DOMAIN, f"room_{room_id}")},
        name=room.get("name") or "Room",
        manufacturer=NAME,
        model="Room",
    )


class _RoomTemperatureNumber(RestoreNumber):
    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_mode = NumberMode.BOX
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_native_min_value = VIRTUAL_THERMOSTAT_MIN_TEMP
    _attr_native_max_value = VIRTUAL_THERMOSTAT_MAX_TEMP
    _attr_native_step = VIRTUAL_THERMOSTAT_STEP

    def __init__(
        self, coordinator: CozyNomicsCoordinator, room: dict, edge: str, slug: str, name: str
    ) -> None:
        self._coordinator = coordinator
        self._room_id = room["id"]
        self._edge = edge
        self._attr_name = name
        self.entity_id = f"number.{DOMAIN}_{self._room_id}_{slug}"
        self._attr_unique_id = f"{DOMAIN}_{self._room_id}_{slug}"
        self._attr_native_value = None
        self.update_room(room, write_state=False)

    def update_room(self, room: dict, *, write_state: bool = True) -> None:
        self._attr_device_info = _room_device(self._room_id, room)
        if write_state and self.hass is not None:
            self.async_write_ha_state()

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_number_data()
        self._restored(last.native_value if last is not None else None)

    def _restored(self, value: float | None) -> None:
        self._attr_native_value = value


class CozyNomicsScheduledTemperature(_RoomTemperatureNumber):
    """What the room's schedule asks for now."""

    _attr_icon = "mdi:calendar-clock"

    def __init__(self, coordinator: CozyNomicsCoordinator, room: dict, edge: str) -> None:
        super().__init__(
            coordinator, room, edge,
            f"scheduled_{_EDGE_SUFFIX[edge]}", f"Scheduled {_EDGE_NAME[edge]}",
        )

    def _restored(self, value: float | None) -> None:
        state = self._coordinator.schedule.room(self._room_id)
        if state.preset == SCHEDULE_RELEASE_PRESET:
            value = None  # the schedule had stopped scheduling the room
        super()._restored(value)
        if value is not None:
            # Known again, without moving the thermostat.
            state.targets.setdefault(self._edge, value)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._coordinator.add_listener(self._handle_cycle)
        self.async_on_remove(lambda: self._coordinator.remove_listener(self._handle_cycle))

    @callback
    def _handle_cycle(self) -> None:
        # A preset may have set it, or a "No schedule" slot cleared it.
        state = self._coordinator.schedule.room(self._room_id)
        value = state.targets.get(self._edge)
        if value is None and state.preset != SCHEDULE_RELEASE_PRESET:
            return
        if value != self._attr_native_value and self.hass is not None:
            self._attr_native_value = value
            self.async_write_ha_state()

    async def async_set_native_value(self, value: float) -> None:
        self._attr_native_value = value
        self.async_write_ha_state()
        await self._coordinator.async_scheduled_targets(self._room_id, {self._edge: value})


class CozyNomicsPresetTemperature(_RoomTemperatureNumber):
    """One room's temperature for one preset: a setting."""

    _attr_icon = "mdi:thermostat"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(
        self, coordinator: CozyNomicsCoordinator, room: dict, preset: str, edge: str
    ) -> None:
        self._preset = preset
        super().__init__(
            coordinator, room, edge,
            f"{slugify(preset)}_{_EDGE_SUFFIX[edge]}", f"{preset} {_EDGE_NAME[edge]}",
        )

    def _restored(self, value: float | None) -> None:
        if value is None:
            value = preset_default(self._preset, self._edge)
        super()._restored(value)
        self._coordinator.presets.set(self._room_id, self._preset, self._edge, value)

    async def async_set_native_value(self, value: float) -> None:
        self._attr_native_value = value
        self.async_write_ha_state()
        self._coordinator.presets.set(self._room_id, self._preset, self._edge, value)
        await self._coordinator.async_preset_changed(self._room_id, self._preset)


class CozyNomicsRadiatorSetTo(NumberEntity):
    """What a room's manual radiator is set to now (%, 0 = off). Kept by
    the radiator advisor, which stores it across restarts."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_name = "Radiator set to"
    _attr_icon = "mdi:radiator"
    _attr_mode = NumberMode.SLIDER
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_native_min_value = 0
    _attr_native_max_value = 100
    _attr_native_step = 5

    def __init__(self, coordinator: CozyNomicsCoordinator, room: dict) -> None:
        self._coordinator = coordinator
        self._room_id = room["id"]
        self.entity_id = f"number.{DOMAIN}_{self._room_id}_radiator_set_to"
        self._attr_unique_id = setting_unique_id(self._room_id)
        self.update_room(room, write_state=False)

    def update_room(self, room: dict, *, write_state: bool = True) -> None:
        self._attr_device_info = _room_device(self._room_id, room)
        if write_state and self.hass is not None:
            self.async_write_ha_state()

    @property
    def native_value(self) -> float | None:
        return self._coordinator.radiator_advice.current_setting(self._room_id)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._coordinator.add_listener(self._handle_cycle)
        self.async_on_remove(lambda: self._coordinator.remove_listener(self._handle_cycle))

    @callback
    def _handle_cycle(self) -> None:
        if self.hass is not None:
            self.async_write_ha_state()

    async def async_set_native_value(self, value: float) -> None:
        self._coordinator.radiator_advice.set_current(self._room_id, round(value))
        self.async_write_ha_state()
        await self._coordinator.async_run_once()


class _RoomNumberManager:
    """Keeps the room numbers in step with the rooms and preset names."""

    def __init__(
        self,
        hass: HomeAssistant,
        coordinator: CozyNomicsCoordinator,
        async_add_entities: AddEntitiesCallback,
    ) -> None:
        self._hass = hass
        self._coordinator = coordinator
        self._async_add_entities = async_add_entities
        self._entities: dict[
            tuple[str, ...], _RoomTemperatureNumber | CozyNomicsRadiatorSetTo
        ] = {}

    @callback
    def sync(self, config: dict) -> None:
        rooms = {room["id"]: room for room in config.get("rooms", [])}
        presets = config.get("general", {}).get("schedule_presets", [])
        wanted: dict[tuple[str, ...], tuple[str, str | None, str | None]] = {}
        for room_id, room in rooms.items():
            if room.get("manual_radiator"):
                wanted[("radiator", room_id)] = (room_id, None, None)
            for edge in room_edges(room):
                wanted[("scheduled", room_id, edge)] = (room_id, None, edge)
                for preset in presets:
                    wanted[("preset", room_id, preset, edge)] = (room_id, preset, edge)
        for key in set(self._entities) - set(wanted):
            entity = self._entities.pop(key)
            self._hass.async_create_task(
                entity.async_remove(force_remove=True), f"cozynomics_remove_number_{key}"
            )
        self._coordinator.presets.keep(set(rooms), set(presets))
        new: list[_RoomTemperatureNumber | CozyNomicsRadiatorSetTo] = []
        for key, (room_id, preset, edge) in wanted.items():
            if (entity := self._entities.get(key)) is not None:
                entity.update_room(rooms[room_id])
                continue
            entity = (
                CozyNomicsRadiatorSetTo(self._coordinator, rooms[room_id])
                if edge is None
                else CozyNomicsScheduledTemperature(self._coordinator, rooms[room_id], edge)
                if preset is None
                else CozyNomicsPresetTemperature(self._coordinator, rooms[room_id], preset, edge)
            )
            self._entities[key] = entity
            new.append(entity)
        if new:
            self._async_add_entities(new)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: CozyNomicsConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    config = entry.runtime_data.config
    manager = _RoomNumberManager(hass, entry.runtime_data.coordinator, async_add_entities)
    manager.sync(config.data)
    config.add_listener(manager.sync)
    entry.async_on_unload(lambda: config.remove_listener(manager.sync))
