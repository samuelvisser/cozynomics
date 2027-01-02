"""Scheduled preset: a schedule picks one of the room's presets.

`select.cozynomics_<room>_scheduled_preset` lists the presets named in the
house settings (Comfort, Eco, ...). Picking one is a schedule change like
writing the room's scheduled temperature (number.py): the room gets that
preset's temperatures, unless a change by hand holds them back (schedule.py).
A schedule slot can pick a preset here, or set a custom temperature there.

Two more options switch the room off from a schedule: Frost protection and
Off (room_mode.py). A scheduled temperature or preset later turns it back on.
The last, No schedule, stops scheduling the room from that slot on: it keeps
its mode and target, as if it had no schedule, until the next slot that sets
something.

Room mode: `select.cozynomics_<room>_room_mode` (off, heat, cool, auto,
frost protection; room_mode.py), for rooms with a climate thermostat.

Auto level: `select.cozynomics_<room>_auto_level` (1 gentle, 2 normal,
3 strong; see auto_level.py), for rooms with an AC or an electric heater. A
schedule sets it through `select.cozynomics_<room>_scheduled_auto_level`
(2 until it does); a level set by hand is temporary and goes back to the
schedule's at the next schedule change, like a change by hand.
The room thermostat offers the same levels as its fan modes.

Scheduled settings: `select.cozynomics_<room>_scheduled_<key>`, one for each
other room setting a schedule slot can set (scheduled_settings.py), such as
the AC fan and night mode, for rooms with a device it applies to.
"""

from __future__ import annotations

from typing import Any

from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from . import CozyNomicsConfigEntry
from .auto_level import OPTIONS, from_option, has_levels
from .auto_level import level as auto_level
from .const import DOMAIN, HEAT_SOURCE_AUTO, HEAT_SOURCES, NAME
from .coordinator import CozyNomicsCoordinator
from .room_mode import (
    OFF_ROOM_MODES,
    ROOM_MODE_OPTIONS,
    SCHEDULE_OFF_PRESETS,
    SCHEDULE_RELEASE_PRESET,
)
from .scheduled_settings import SETTINGS, ScheduledSetting, options, room_settings

ATTR_RESTORE_SETPOINT = "restore_setpoint"

_SETTING = "setting:"


def _schedule_options(presets: list[str]) -> list[str]:
    """The presets, then the ways a schedule can switch the room off, then
    the one that stops scheduling it."""
    extra = [*SCHEDULE_OFF_PRESETS, SCHEDULE_RELEASE_PRESET]
    return [*presets, *(name for name in extra if name not in presets)]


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
        presets = _schedule_options(presets)
        self._attr_options = presets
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
            if last.state == SCHEDULE_RELEASE_PRESET:
                self._coordinator.schedule.unschedule(self._room_id, last.state)
            else:
                state = self._coordinator.schedule.room(self._room_id)
                state.preset = last.state
                # The latest slot switched the room off: known again, without
                # touching the room, so resuming from a pause keeps it off.
                state.scheduled_off = last.state in SCHEDULE_OFF_PRESETS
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


def _room_device(room_id: str, room: dict) -> DeviceInfo:
    return DeviceInfo(
        identifiers={(DOMAIN, f"room_{room_id}")},
        name=room.get("name") or "Room",
        manufacturer=NAME,
        model="Room",
    )


class CozyNomicsAutoLevel(SelectEntity):
    """How hard the room works toward its setpoint: 1, 2 or 3. Not
    restored: a restart, like the schedule, brings it back to the
    schedule's level."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "auto_level"
    _attr_options = OPTIONS

    def __init__(self, coordinator: CozyNomicsCoordinator, room: dict) -> None:
        self._coordinator = coordinator
        self._room_id = room["id"]
        self.entity_id = f"select.{DOMAIN}_{self._room_id}_auto_level"
        self._attr_unique_id = f"{DOMAIN}_{self._room_id}_auto_level"
        self._attr_current_option = auto_level(None).option
        self.update(room, write_state=False)

    def update(self, room: dict, *_: object, write_state: bool = True) -> None:
        self._attr_device_info = _room_device(self._room_id, room)
        if write_state and self.hass is not None:
            self.async_write_ha_state()

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._coordinator.add_listener(self._handle_cycle)
        self.async_on_remove(lambda: self._coordinator.remove_listener(self._handle_cycle))

    @callback
    def _handle_cycle(self) -> None:
        # The schedule may have put it back to its level.
        option = auto_level(self._coordinator.room_level(self._room_id)).option
        if option != self._attr_current_option and self.hass is not None:
            self._attr_current_option = option
            self.async_write_ha_state()

    async def async_select_option(self, option: str) -> None:
        self._attr_current_option = option
        self.async_write_ha_state()
        await self._coordinator.async_set_auto_level(self._room_id, from_option(option).level)


class CozyNomicsScheduledAutoLevel(SelectEntity, RestoreEntity):
    """The auto level a schedule slot sets (1, 2 or 3). A level set by hand
    holds against it like a temperature set by hand (schedule.py), and ends
    back at this one. Restored, so it survives a restart."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "scheduled_auto_level"
    _attr_options = OPTIONS

    def __init__(self, coordinator: CozyNomicsCoordinator, room: dict) -> None:
        self._coordinator = coordinator
        self._room_id = room["id"]
        self.entity_id = f"select.{DOMAIN}_{self._room_id}_scheduled_auto_level"
        self._attr_unique_id = f"{DOMAIN}_{self._room_id}_scheduled_auto_level"
        self._attr_current_option = None
        self.update(room, write_state=False)

    def update(self, room: dict, *_: object, write_state: bool = True) -> None:
        self._attr_device_info = _room_device(self._room_id, room)
        if write_state and self.hass is not None:
            self.async_write_ha_state()

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is not None and last.state in OPTIONS:
            self._attr_current_option = last.state
            self._coordinator.restore_scheduled_level(self._room_id, from_option(last.state).level)

    async def async_select_option(self, option: str) -> None:
        self._attr_current_option = option
        self.async_write_ha_state()
        await self._coordinator.async_scheduled_auto_level(
            self._room_id, from_option(option).level
        )


class CozyNomicsRoomMode(SelectEntity, RestoreEntity):
    """What the room is set to: off, heat, cool, auto or frost protection
    (room_mode.py). Mirrors the room's thermostat, which shows both off
    modes as Off; restored only to tell those two apart."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "room_mode"
    _attr_icon = "mdi:home-thermometer"

    def __init__(self, coordinator: CozyNomicsCoordinator, room: dict) -> None:
        self._coordinator = coordinator
        self._room_id = room["id"]
        self.entity_id = f"select.{DOMAIN}_{self._room_id}_room_mode"
        self._attr_unique_id = f"{DOMAIN}_{self._room_id}_room_mode"
        self._attr_options = list(ROOM_MODE_OPTIONS)
        self._attr_current_option = None
        self.update(room, write_state=False)

    def update(self, room: dict, *_: object, write_state: bool = True) -> None:
        self._attr_device_info = _room_device(self._room_id, room)
        if write_state and self.hass is not None:
            self._handle_cycle()

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is not None and last.state in OFF_ROOM_MODES:
            self._coordinator.off_modes.setdefault(self._room_id, last.state)
        self._coordinator.add_listener(self._handle_cycle)
        self.async_on_remove(lambda: self._coordinator.remove_listener(self._handle_cycle))
        self._handle_cycle()

    @callback
    def _handle_cycle(self) -> None:
        options = self._coordinator.room_mode_options(self._room_id) or list(ROOM_MODE_OPTIONS)
        mode = self._coordinator.room_mode(self._room_id)
        if (options, mode) != (self._attr_options, self._attr_current_option) and self.hass:
            self._attr_options = options
            self._attr_current_option = mode
            self.async_write_ha_state()

    async def async_select_option(self, option: str) -> None:
        await self._coordinator.async_set_room_mode(self._room_id, option, self._context)
        self._handle_cycle()


class CozyNomicsHeatSource(SelectEntity, RestoreEntity):
    """Which source may heat the house: auto (each room chooses), AC only
    or boiler only. For comparing costs on test days, or while a boiler or
    AC is broken. On boiler only, a room colder than the house's
    `heat_source_floor` goes back to auto until it warms up. On AC only
    CozyNomics runs the ACs and leaves the boiler, its thermostat and the
    radiator valves alone (coordinator.boiler_hands_off). The attribute
    keeps a boiler thermostat setpoint that versions up to 0.38 lowered
    during AC only, so it is given back once, also after a restart."""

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
        self._written_restore: float | None = None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {ATTR_RESTORE_SETPOINT: self._coordinator.thermostat_restore}

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._coordinator.add_listener(self._handle_cycle)
        self.async_on_remove(lambda: self._coordinator.remove_listener(self._handle_cycle))
        last = await self.async_get_last_state()
        if last is None:
            return
        self._coordinator.thermostat_restore = last.attributes.get(ATTR_RESTORE_SETPOINT)
        if last.state in HEAT_SOURCES:
            self._attr_current_option = last.state
            self._coordinator.heat_source = last.state

    @callback
    def _handle_cycle(self) -> None:
        # Something raised the lowered thermostat: remember its setpoint.
        if self.hass and self._coordinator.thermostat_restore != self._written_restore:
            self._written_restore = self._coordinator.thermostat_restore
            self.async_write_ha_state()

    async def async_select_option(self, option: str) -> None:
        self._attr_current_option = option
        self.async_write_ha_state()
        await self._coordinator.async_set_heat_source(option)


class CozyNomicsScheduledSetting(SelectEntity, RestoreEntity):
    """A room setting a schedule slot sets, such as the AC fan
    (scheduled_settings.py). Offers the values the room's devices offer;
    restored, so it still shows the last scheduled value after a restart."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(
        self, coordinator: CozyNomicsCoordinator, room: dict, setting: ScheduledSetting
    ) -> None:
        self._coordinator = coordinator
        self._room_id = room["id"]
        self._setting = setting
        self.entity_id = f"select.{DOMAIN}_{self._room_id}_scheduled_{setting.key}"
        self._attr_unique_id = f"{DOMAIN}_{self._room_id}_scheduled_{setting.key}"
        self._attr_name = setting.name
        self._attr_icon = setting.icon
        self._attr_current_option = None
        self._attr_options = []
        self._devices: list[str] = []
        self._pending: set[str] = set()
        self._held = False
        self._level: str | None = None
        self.update(room, write_state=False)

    def update(self, room: dict, *_: object, write_state: bool = True) -> None:
        self._attr_device_info = _room_device(self._room_id, room)
        self._devices = self._setting.devices(self._coordinator.config_data, room)
        if write_state and self.hass is not None:
            self._refresh(force=True)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is not None and last.state not in ("unknown", "unavailable"):
            self._coordinator.scheduled_settings.restore(
                self._room_id, self._setting.key, last.state
            )
        self._coordinator.add_listener(self._refresh)
        self.async_on_remove(lambda: self._coordinator.remove_listener(self._refresh))
        self._refresh(force=True)

    @callback
    def _refresh(self, force: bool = False) -> None:
        """The devices' values may only be known once they report in."""
        if self.hass is None:
            return
        offered = options(self.hass, self._setting, self._devices)
        current = self._coordinator.scheduled_settings.value(self._room_id, self._setting.key)
        if current is not None and current not in offered:
            offered.append(current)
        pending = self._coordinator.scheduled_settings.pending(self._room_id, self._setting.key)
        held = self._coordinator.scheduled_settings.held(self._room_id, self._setting.key)
        level = self._coordinator.scheduled_settings.overriding(self._room_id, self._setting.key)
        shown = (
            self._attr_options, self._attr_current_option, self._pending, self._held, self._level
        )
        if force or (offered, current, pending, held, level) != shown:
            self._attr_options = offered
            self._attr_current_option = current
            self._pending = pending
            self._held = held
            self._level = level
            self.async_write_ha_state()

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Devices that still have to get the scheduled value (offline, or
        off for a setting that is only sent while running), and whether a
        change by hand holds the schedule back (scheduled_settings.py).
        `held_by_level` is true while the room's level or full blast sets
        it instead (auto_level.py), with `level_value` what it asks for:
        automations that also set it (a night mode by time or darkness)
        can leave the room alone meanwhile."""
        return {
            "waiting_for": sorted(self._pending),
            "held_by_hand": self._held,
            "held_by_level": self._level is not None,
            "level_value": self._level,
        }

    async def async_select_option(self, option: str) -> None:
        await self._coordinator.async_scheduled_setting(self._room_id, self._setting.key, option)
        self._refresh(force=True)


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
        self._entities: dict[tuple[str, str], SelectEntity] = {}

    @callback
    def sync(self, config: dict) -> None:
        rooms = {room["id"]: room for room in config.get("rooms", [])}
        presets = config.get("general", {}).get("schedule_presets", [])
        wanted = {
            (room_id, kind)
            for room_id, room in rooms.items()
            if has_levels(room)
            for kind in ("auto_level", "scheduled_auto_level")
        }
        # Every room can be scheduled off, even with no presets named.
        wanted |= {(room_id, "preset") for room_id in rooms}
        wanted |= {
            (room_id, "room_mode")
            for room_id, room in rooms.items()
            if (room.get("thermostat_entity") or "").startswith("climate.")
        }
        wanted |= {
            (room_id, _SETTING + setting.key)
            for room_id, room in rooms.items()
            for setting in room_settings(self._hass, config, room)
        }
        for key in set(self._entities) - wanted:
            entity = self._entities.pop(key)
            self._hass.async_create_task(
                entity.async_remove(force_remove=True), f"cozynomics_remove_select_{key}"
            )
        new = []
        for key in wanted:
            room_id, kind = key
            if (entity := self._entities.get(key)) is not None:
                entity.update(rooms[room_id], presets)
                continue
            if kind == "preset":
                entity = CozyNomicsScheduledPreset(self._coordinator, rooms[room_id], presets)
            elif kind.startswith(_SETTING):
                entity = CozyNomicsScheduledSetting(
                    self._coordinator, rooms[room_id], SETTINGS[kind.removeprefix(_SETTING)]
                )
            elif kind == "room_mode":
                entity = CozyNomicsRoomMode(self._coordinator, rooms[room_id])
            elif kind == "scheduled_auto_level":
                entity = CozyNomicsScheduledAutoLevel(self._coordinator, rooms[room_id])
            else:
                entity = CozyNomicsAutoLevel(self._coordinator, rooms[room_id])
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
    manager = _PresetSelectManager(hass, entry.runtime_data.coordinator, async_add_entities)
    async_add_entities([CozyNomicsHeatSource(entry.runtime_data.coordinator)])
    manager.sync(config.data)
    config.add_listener(manager.sync)
    entry.async_on_unload(lambda: config.remove_listener(manager.sync))
