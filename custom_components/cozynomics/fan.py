"""Radiator power: how far CozyNomics holds each radiator valve open.

A radiator valve under position control (valves.py) is opened by a
percentage, which is the radiator's power. This shows it as a fan with a
speed, because that is what the Home app can show and set through the
HomeKit Bridge (a rotation speed slider), and a dashboard shows it the same
way. On means the valve is open, the percentage is how far.

Setting it is a change by hand, like setting the radiator's target: the
radiator is held at that opening, whatever the room needs, until the
schedule moves on (the next schedule change, or the one after it when it
comes within the room's override window; schedule.py). Away and switching
the room off end it; an open window pauses it. A percentage above the room's
maximum opening is honoured: the person asked for it. Off holds the radiator
closed; on without a percentage opens it to the room's maximum. Preset
"auto" gives the radiator back to CozyNomics straight away.
"""

from __future__ import annotations

from typing import Any

from homeassistant.components.fan import FanEntity, FanEntityFeature
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import CozyNomicsConfigEntry
from .const import DOMAIN, NAME
from .coordinator import CozyNomicsCoordinator

PRESET_AUTO = "auto"
# The Home app's slider moves in these steps.
POWER_STEP = 5


def radiator_power_entity_id(valve: str) -> str:
    """climate.office_radiator_valve -> fan.cozynomics_office_radiator_valve_power"""
    return f"fan.{DOMAIN}_{valve.split('.', 1)[1]}_power"


def _room_names(hass: HomeAssistant, room: dict) -> list[str]:
    """The room's name, and the name its device shows (renamed by hand, say)."""
    names = [room.get("name") or ""]
    device = dr.async_get(hass).async_get_device(identifiers={(DOMAIN, f"room_{room['id']}")})
    if device is not None:
        names += [device.name_by_user or "", device.name or ""]
    return sorted({n for n in names if n}, key=len, reverse=True)


def _radiator_name(hass: HomeAssistant, valve: str, room: dict) -> str:
    """The name under the room's device: "Office radiator valve" in room
    "Office" -> "radiator power", shown as "Office radiator power"."""
    state = hass.states.get(valve)
    name = (state.attributes.get("friendly_name") if state else None) or valve.split(".", 1)[1]
    name = str(name).replace("_", " ").strip()
    if name.lower().endswith(" valve"):
        name = name[: -len(" valve")]
    for room_name in _room_names(hass, room):
        if name.lower().startswith(f"{room_name.lower()} "):
            name = name[len(room_name) + 1 :]
            break
    return f"{name} power"


class CozyNomicsRadiatorPower(FanEntity):
    """One radiator's opening, shown and set as a fan speed."""

    _attr_should_poll = False
    _attr_has_entity_name = True
    _attr_icon = "mdi:radiator"
    _attr_speed_count = 100 // POWER_STEP
    _attr_preset_modes = [PRESET_AUTO]
    _attr_supported_features = (
        FanEntityFeature.SET_SPEED
        | FanEntityFeature.TURN_ON
        | FanEntityFeature.TURN_OFF
        | FanEntityFeature.PRESET_MODE
    )

    def __init__(
        self, hass: HomeAssistant, coordinator: CozyNomicsCoordinator, room: dict, valve: str
    ) -> None:
        self._coordinator = coordinator
        self._valve = valve
        self.entity_id = radiator_power_entity_id(valve)
        self._attr_unique_id = f"{DOMAIN}_radiator_power_{valve}"
        self._attr_name = _radiator_name(hass, valve, room)
        self._shown: tuple[Any, ...] | None = None
        self.update_room(room, write_state=False)

    def update_room(self, room: dict, *, write_state: bool = True) -> None:
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"room_{room['id']}")},
            name=room.get("name") or "Room",
            manufacturer=NAME,
            model="Room",
        )
        if write_state and self.hass is not None:
            self.async_write_ha_state()

    @property
    def _held(self) -> float | None:
        return self._coordinator.valve_power.get(self._valve)

    @property
    def available(self) -> bool:
        return self.hass is not None and self._coordinator.positions_valve(self._valve)

    @property
    def percentage(self) -> int | None:
        held = self._held
        opening = held if held is not None else self._coordinator.valve_openings.get(self._valve)
        return None if opening is None else round(opening)

    @property
    def is_on(self) -> bool | None:
        percentage = self.percentage
        return None if percentage is None else percentage > 0

    @property
    def preset_mode(self) -> str | None:
        return PRESET_AUTO if self._held is None else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "radiator_entity_id": self._valve,
            "set_by_hand": self._held is not None,
            "max_opening": self._coordinator.valve_max_opening(self._valve),
        }

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._coordinator.add_listener(self._handle_cycle)
        self.async_on_remove(lambda: self._coordinator.remove_listener(self._handle_cycle))

    @callback
    def _handle_cycle(self) -> None:
        shown = (self.percentage, self._held, self.available)
        if shown != self._shown and self.hass is not None:
            self._shown = shown
            self.async_write_ha_state()

    async def async_set_percentage(self, percentage: int) -> None:
        await self._coordinator.async_set_valve_power(self._valve, float(percentage))

    async def async_turn_on(
        self, percentage: int | None = None, preset_mode: str | None = None, **kwargs: Any
    ) -> None:
        if preset_mode is not None:
            await self.async_set_preset_mode(preset_mode)
            if percentage is None:
                return
        if percentage is None:
            percentage = round(self._coordinator.valve_max_opening(self._valve))
        await self.async_set_percentage(percentage)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.async_set_percentage(0)

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        if preset_mode == PRESET_AUTO:
            await self._coordinator.async_set_valve_power(self._valve, None)


class _RadiatorPowerManager:
    """One radiator power per position-controlled valve, as rooms change."""

    def __init__(
        self,
        hass: HomeAssistant,
        async_add_entities: AddEntitiesCallback,
        coordinator: CozyNomicsCoordinator,
    ) -> None:
        self._hass = hass
        self._async_add_entities = async_add_entities
        self._coordinator = coordinator
        self._entities: dict[str, CozyNomicsRadiatorPower] = {}

    @callback
    def sync(self, config: dict) -> None:
        wanted: dict[str, dict] = {}
        for room in config.get("rooms", []):
            for valve in room.get("radiator_entities", []):
                wanted.setdefault(valve, room)
        wanted = {
            valve: room
            for valve, room in wanted.items()
            if self._coordinator.positions_valve(valve)
        }
        for valve in list(self._entities):
            if valve not in wanted:
                entity = self._entities.pop(valve)
                self._hass.async_create_task(
                    entity.async_remove(force_remove=True),
                    f"cozynomics_remove_radiator_power_{valve}",
                )
        new = []
        for valve, room in wanted.items():
            if existing := self._entities.get(valve):
                existing.update_room(room)
            else:
                entity = CozyNomicsRadiatorPower(self._hass, self._coordinator, room, valve)
                self._entities[valve] = entity
                new.append(entity)
        if new:
            self._async_add_entities(new)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: CozyNomicsConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    config = entry.runtime_data.config
    manager = _RadiatorPowerManager(hass, async_add_entities, entry.runtime_data.coordinator)
    manager.sync(config.data)
    config.add_listener(manager.sync)
    entry.async_on_unload(lambda: config.remove_listener(manager.sync))
