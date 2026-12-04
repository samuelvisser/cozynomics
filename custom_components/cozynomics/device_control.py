"""Device controls: a plain thermostat for each AC and radiator valve.

Each room has one thermostat, and CozyNomics picks the devices. People still
want to reach a single device now and then, from a dashboard or the Home app.
A device's own climate entity is risky to share with HomeKit (an AC exposes
its fan, and a tap in the Home app can blast it), so every device a room uses
gets a stand-in here: a climate entity with a mode and a target temperature
and nothing else, that shows the device's own state.

A change made through it goes to the device under the caller's context, so
CozyNomics sees it as a change made by hand (see overrides.py): the room's
thermostat takes the device's mode and target, and that device alone serves
the room until the room's thermostat gets its next target.

A radiator valve under position control is different: CozyNomics pushes its
own setpoint out of the way and sets how far it opens, so the valve itself
says "35 °C, idle" while its radiator heats. Its control shows the radiator
as it really is instead: the room's heating target and temperature, heating
whenever CozyNomics holds the valve open, idle when it is closed, and off
when the room is off. Setting its target is setting the valve's target by
hand (see `CozyNomicsCoordinator.async_set_radiator_target`). How far it is
open is shown and set on the radiator's power (fan.py).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.components.climate import (
    ClimateEntity,
    ClimateEntityFeature,
    HVACAction,
    HVACMode,
)
from homeassistant.const import ATTR_TEMPERATURE
from homeassistant.core import (
    Event,
    EventStateChangedData,
    HomeAssistant,
    State,
    callback,
)
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.event import async_track_state_change_event

from .const import DIRECTION_COOL, DIRECTION_HEAT, DOMAIN, MODE_OFF, NAME
from .drivers import target_data
from .overrides import climate_target

if TYPE_CHECKING:
    from .coordinator import CozyNomicsCoordinator

# The modes a device control offers, when its device has them. Fan-only and
# dry stay on the device's own entity.
CONTROL_MODES = (HVACMode.OFF, HVACMode.HEAT, HVACMode.COOL, HVACMode.HEAT_COOL, HVACMode.AUTO)

_NO_DATA = (None, "unknown", "unavailable")


def device_control_entity_id(device: str) -> str:
    """climate.office_ac -> climate.cozynomics_office_ac"""
    return f"climate.{DOMAIN}_{device.split('.', 1)[1]}"


def room_devices(room: dict) -> list[str]:
    """Every climate device a room uses, ACs first."""
    return [
        entity_id
        for entity_id in dict.fromkeys(
            [*room.get("ac_entities", []), *room.get("radiator_entities", [])]
        )
        if entity_id.startswith("climate.")
    ]


class CozyNomicsDeviceControl(ClimateEntity):
    """Mode and target of one device, nothing else."""

    _attr_should_poll = False
    _attr_has_entity_name = False

    def __init__(
        self,
        hass: HomeAssistant,
        room: dict,
        device: str,
        coordinator: CozyNomicsCoordinator | None = None,
    ) -> None:
        self._device = device
        self._coordinator = coordinator
        self._room_id: str = room["id"]
        self._radiator = device in room.get("radiator_entities", [])
        self.entity_id = device_control_entity_id(device)
        self._attr_unique_id = f"{DOMAIN}_device_control_{device}"
        self._attr_temperature_unit = hass.config.units.temperature_unit
        self._attr_extra_state_attributes = {"device_entity_id": device}
        self._unsub = None
        self._attr_name = device
        self._attr_hvac_modes = [HVACMode.OFF]
        self._attr_hvac_mode = None
        self._attr_supported_features = ClimateEntityFeature(0)
        self.update_room(room, write_state=False)
        self._mirror(hass.states.get(device))

    def update_room(self, room: dict, *, write_state: bool = True) -> None:
        self._room_id = room["id"]
        self._radiator = self._device in room.get("radiator_entities", [])
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"room_{room['id']}")},
            name=room.get("name") or "Room",
            manufacturer=NAME,
            model="Room",
        )
        if write_state and self.hass is not None:
            self._mirror(self.hass.states.get(self._device))
            self.async_write_ha_state()

    @property
    def _positioned(self) -> bool:
        """A radiator valve whose opening CozyNomics sets."""
        return (
            self._radiator
            and self._coordinator is not None
            and self.hass is not None
            and self._coordinator.positions_valve(self._device)
        )

    @callback
    def _mirror(self, state: State | None) -> None:
        """Take the device's mode, target, temperature and action."""
        self._attr_extra_state_attributes = {"device_entity_id": self._device}
        self._attr_available = state is not None and state.state not in _NO_DATA
        if not self._attr_available:
            return
        attrs = state.attributes
        self._attr_name = attrs.get("friendly_name") or self._device
        modes = [m for m in CONTROL_MODES if m.value in attrs.get("hvac_modes", [])]
        self._attr_hvac_modes = modes or [HVACMode.OFF]
        self._attr_hvac_mode = (
            HVACMode(state.state) if state.state in HVACMode._value2member_map_ else None
        )
        self._attr_target_temperature = climate_target(state)
        self._attr_current_temperature = attrs.get("current_temperature")
        action = attrs.get("hvac_action")
        self._attr_hvac_action = (
            HVACAction(action) if action in HVACAction._value2member_map_ else None
        )
        self._attr_min_temp = attrs.get("min_temp", 7)
        self._attr_max_temp = attrs.get("max_temp", 35)
        self._attr_target_temperature_step = attrs.get("target_temp_step") or 0.5
        features = ClimateEntityFeature.TARGET_TEMPERATURE
        if HVACMode.OFF in modes:
            features |= ClimateEntityFeature.TURN_OFF
        if len(modes) > 1:
            features |= ClimateEntityFeature.TURN_ON
        self._attr_supported_features = features
        if self._positioned:
            self._show_radiator(state)

    @callback
    def _show_radiator(self, state: State) -> None:
        """The radiator as it is, not the valve's pushed-away setpoint."""
        coordinator = self._coordinator
        assert coordinator is not None
        decision = coordinator.room_decisions.get(self._room_id)
        room_off = coordinator.away or (decision is not None and decision.mode == MODE_OFF)
        off = state.state == HVACMode.OFF or room_off
        self._attr_hvac_modes = [HVACMode.OFF, HVACMode.HEAT]
        self._attr_hvac_mode = HVACMode.OFF if off else HVACMode.HEAT
        if (target := coordinator.room_heat_target(self._room_id)) is not None:
            self._attr_target_temperature = target
        if (current := coordinator.room_temperature(self._room_id)) is not None:
            self._attr_current_temperature = current
        opening = coordinator.valve_openings.get(self._device)
        if off:
            self._attr_hvac_action = HVACAction.OFF
        elif opening is not None:
            self._attr_hvac_action = HVACAction.HEATING if opening > 0 else HVACAction.IDLE
        self._attr_extra_state_attributes = {
            "device_entity_id": self._device,
            "opening": opening,
        }

    @callback
    def _decisions_changed(self) -> None:
        if self.hass is None:
            return
        self._mirror(self.hass.states.get(self._device))
        self.async_write_ha_state()

    @callback
    def _device_changed(self, event: Event[EventStateChangedData]) -> None:
        self._mirror(event.data["new_state"])
        self.async_write_ha_state()

    async def async_added_to_hass(self) -> None:
        self._unsub = async_track_state_change_event(
            self.hass, [self._device], self._device_changed
        )
        if self._coordinator is not None:
            self._coordinator.add_listener(self._decisions_changed)
        self._mirror(self.hass.states.get(self._device))

    async def async_will_remove_from_hass(self) -> None:
        if self._coordinator is not None:
            self._coordinator.remove_listener(self._decisions_changed)
        if self._unsub is not None:
            self._unsub()
            self._unsub = None

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        if hvac_mode not in self.hvac_modes:
            raise ServiceValidationError(f"{self._device} can't do {hvac_mode}")
        await self.hass.services.async_call(
            "climate",
            "set_hvac_mode",
            {"entity_id": self._device, "hvac_mode": hvac_mode},
            blocking=True,
            context=self._context,
        )

    async def async_set_temperature(self, **kwargs: Any) -> None:
        if (mode := kwargs.get("hvac_mode")) is not None:
            await self.async_set_hvac_mode(HVACMode(mode))
        if (target := kwargs.get(ATTR_TEMPERATURE)) is None:
            return
        if self._positioned:
            # Its target is the room's: the valve's own setpoint stays
            # where CozyNomics keeps it.
            assert self._coordinator is not None
            await self._coordinator.async_set_radiator_target(self._device, float(target))
            return
        direction = DIRECTION_COOL if self.hvac_mode == HVACMode.COOL else DIRECTION_HEAT
        data = target_data(self.hass, self._device, float(target), direction)
        if data is None:
            return
        await self.hass.services.async_call(
            "climate",
            "set_temperature",
            {"entity_id": self._device, **data},
            blocking=True,
            context=self._context,
        )

    async def async_turn_on(self) -> None:
        on = [m for m in self.hvac_modes if m != HVACMode.OFF]
        preferred = next((m for m in (HVACMode.HEAT, HVACMode.AUTO) if m in on), on[0])
        await self.async_set_hvac_mode(preferred)

    async def async_turn_off(self) -> None:
        await self.async_set_hvac_mode(HVACMode.OFF)


class DeviceControlManager:
    """Keeps one device control per room device, as rooms change."""

    def __init__(
        self,
        hass: HomeAssistant,
        async_add_entities,
        coordinator: CozyNomicsCoordinator | None = None,
    ) -> None:
        self._hass = hass
        self._async_add_entities = async_add_entities
        self._coordinator = coordinator
        self._entities: dict[str, CozyNomicsDeviceControl] = {}

    @callback
    def sync(self, config: dict) -> None:
        wanted: dict[str, dict] = {}
        for room in config.get("rooms", []):
            for device in room_devices(room):
                wanted.setdefault(device, room)
        for device in list(self._entities):
            if device not in wanted:
                entity = self._entities.pop(device)
                self._hass.async_create_task(
                    entity.async_remove(force_remove=True),
                    f"cozynomics_remove_device_control_{device}",
                )
        new = []
        for device, room in wanted.items():
            if existing := self._entities.get(device):
                existing.update_room(room)
            else:
                entity = CozyNomicsDeviceControl(self._hass, room, device, self._coordinator)
                self._entities[device] = entity
                new.append(entity)
        if new:
            self._async_add_entities(new)
