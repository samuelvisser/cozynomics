"""Virtual thermostats — a climate entity for rooms that don't have one yet.

A room's "thermostat" is normally an entity the user already has: an
input_number, an ESP32 display, a climate entity. Some rooms don't have
anything like that yet, so instead of forcing the user to wait until they've
bought a physical dial, CozyNomics can generate one itself: a normal `climate`
entity that shows up on a dashboard or, via the HomeKit Bridge or Homebridge,
as a real thermostat tile in the Home app.

Nothing here drives real equipment. This entity is the "ask" side: it holds
the target temperature and hvac mode a person set, mirrors the room's
current-temperature sensor if one is wired, and restores its state across
restarts. The decision loop reads it every cycle, and the entity shows back
what the loop is doing for the room as its `hvac_action` (heating, cooling,
idle), so a dashboard or the Home app can show whether the room is heating.

It is deliberately small, so it is safe to share with HomeKit: a mode and a
target temperature, nothing else the Home app shows. A room with noisy
sources (AC, electric heater) offers its auto level (auto_level.py) as fan
modes, so a dashboard can set it straight from the thermostat tile. Those
are named "1 gentle" and so on, never low/medium/high, and the HomeKit
Bridge only builds a fan for those names, so the Home app still has no fan
to switch on (the level reaches HomeKit through its select instead). Fan
speed and vanes stay on the AC units' own entities. The source preset (auto / ac / boiler) is for dashboards and
automations; the Home app doesn't show presets.

The house heat source (select.cozynomics_heat_source) beats the source
preset: while it is AC only or boiler only, every room's preset shows that
source, and a change to it shows for a moment, then goes back. The room's
own choice is kept (attribute `room_preset_mode`, restored after a restart)
and comes back when the house returns to auto. A room that can't use the
house's source (no AC in AC only) keeps showing its own choice, locked the
same way.

Entities are created and torn down dynamically as the config changes — a room
switching its thermostat_source to "virtual" gets one as soon as the room is saved,
switching away or deleting the room removes it — by listening to the config
rather than only running once at startup.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from homeassistant.components.climate import (
    ATTR_HVAC_MODE,
    ATTR_PRESET_MODE,
    ATTR_TARGET_TEMP_HIGH,
    ATTR_TARGET_TEMP_LOW,
    ClimateEntity,
    ClimateEntityFeature,
    HVACAction,
    HVACMode,
)
from homeassistant.const import ATTR_TEMPERATURE
from homeassistant.core import Context, Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_call_later, async_track_state_change_event
from homeassistant.helpers.restore_state import RestoreEntity

from . import CozyNomicsConfigEntry
from .auto_level import OPTIONS as LEVEL_OPTIONS
from .auto_level import from_option, has_levels
from .auto_level import level as auto_level
from .const import (
    ATTR_ROOM_PRESET,
    DIRECTION_COOL,
    DIRECTION_HEAT,
    DOMAIN,
    HEAT_SOURCE_AUTO,
    HOUSE_SOURCE_PRESETS,
    HOUSE_SOURCE_REVERT_SECONDS,
    MODE_AUTO,
    NAME,
    SOURCE_AC,
    SOURCE_BOILER,
    THERMOSTAT_SOURCE_VIRTUAL,
    VIRTUAL_THERMOSTAT_DEFAULT_HIGH,
    VIRTUAL_THERMOSTAT_DEFAULT_LOW,
    VIRTUAL_THERMOSTAT_DEFAULT_TARGET,
    VIRTUAL_THERMOSTAT_MAX_TEMP,
    VIRTUAL_THERMOSTAT_MIN_TEMP,
    VIRTUAL_THERMOSTAT_STEP,
    virtual_thermostat_entity_id,
)
from .coordinator import CozyNomicsCoordinator
from .device_control import DeviceControlManager
from .linked_thermostat import Setpoints, ThermostatLink, available
from .roomtemp import (
    TemperatureSource,
    room_current,
    room_max_age,
    room_sources,
    room_temperature_entities,
)

_LOGGER = logging.getLogger(__name__)



def _hvac_modes_for_room(room: dict) -> list[HVACMode]:
    """What this room's virtual thermostat can be asked to do.

    Derived from what's actually wired to the room rather than a separate
    capability flag, so it keeps matching reality as radiators and AC units
    are added or removed — an AC-only room gets Cool, a radiator-only room
    doesn't, and nothing needs to be kept in sync by hand. Auto is always
    offered: "let CozyNomics decide whether this room needs heat or cool
    right now", which is meaningful even for a heat-only room (it just never
    picks cool).

    A room that can cool has two setpoints instead, like a wall thermostat
    such as the Plugwise Emma: heat up to the low one, cool down to the high
    one (see `_has_range`). Heat only heats, Cool only cools, and Heat/Cool
    does both, which is its Auto (the Home app calls it Auto too).
    """
    if _has_range(room):
        return [HVACMode.OFF, HVACMode.HEAT, HVACMode.COOL, HVACMode.HEAT_COOL]
    return [HVACMode.OFF, HVACMode.HEAT, HVACMode.AUTO]


def _has_range(room: dict) -> bool:
    """Rooms that can cool get a heating and a cooling setpoint; rooms that
    can only heat keep one setpoint, so nobody sets a cooling point that
    nothing can reach."""
    return bool(room.get("ac_unit_ids"))


def _preset_modes_for_room(room: dict) -> list[str]:
    """Which source(s) this room's thermostat can ask for directly — the
    same off/ac/boiler/auto choice as the room's configured mode,
    but settable live from the thermostat itself (physical, via its own
    firmware, or this virtual one) rather than only from the room settings. A room
    is only offered a source it's actually wired for; "auto" (let
    CozyNomics pick) is always available.
    """
    presets = [MODE_AUTO]
    if room.get("ac_unit_ids"):
        presets.append(SOURCE_AC)
    if room.get("radiator_entities") or room.get("manual_radiator"):
        # A manual radiator is heated by the boiler too: radiators only.
        presets.append(SOURCE_BOILER)
    return presets


def house_preset(house: str, own: str, presets: list[str]) -> str:
    """The source preset a room shows while the house heat source is
    `house`: the house's source where the room can use it, otherwise the
    room's own choice."""
    forced = HOUSE_SOURCE_PRESETS.get(house)
    return forced if forced in presets else own


def _closest_mode(mode: HVACMode | None, modes: list[HVACMode]) -> HVACMode:
    """`mode`, or what comes closest to it among `modes` (auto and
    heat_cool both mean "heat or cool as needed")."""
    if mode in modes:
        return mode
    for alias in ((HVACMode.HEAT_COOL, HVACMode.AUTO), (HVACMode.AUTO, HVACMode.HEAT_COOL)):
        if mode == alias[0] and alias[1] in modes:
            return alias[1]
    if mode == HVACMode.COOL or mode in (HVACMode.AUTO, HVACMode.HEAT_COOL):
        return HVACMode.HEAT if HVACMode.HEAT in modes else HVACMode.OFF
    return HVACMode.OFF


class CozyNomicsVirtualThermostat(RestoreEntity, ClimateEntity):
    """A climate entity CozyNomics generates and owns for a single room."""

    _attr_has_entity_name = True
    _attr_name = "Thermostat"
    # For the fan mode (auto level) icons in icons.json; the name stays as set.
    _attr_translation_key = "thermostat"
    _attr_should_poll = False
    _attr_target_temperature_step = VIRTUAL_THERMOSTAT_STEP
    _attr_min_temp = VIRTUAL_THERMOSTAT_MIN_TEMP
    _attr_max_temp = VIRTUAL_THERMOSTAT_MAX_TEMP
    _BASE_FEATURES = (
        ClimateEntityFeature.TURN_ON
        | ClimateEntityFeature.TURN_OFF
        | ClimateEntityFeature.PRESET_MODE
    )

    def __init__(
        self, hass: HomeAssistant, room: dict, coordinator: CozyNomicsCoordinator | None = None
    ) -> None:
        self._room_id: str = room["id"]
        self._coordinator = coordinator
        self.entity_id = virtual_thermostat_entity_id(self._room_id)
        self._attr_unique_id = f"{DOMAIN}_virtual_thermostat_{self._room_id}"
        self._attr_temperature_unit = hass.config.units.temperature_unit
        self._attr_target_temperature = VIRTUAL_THERMOSTAT_DEFAULT_TARGET
        self._attr_target_temperature_low = VIRTUAL_THERMOSTAT_DEFAULT_LOW
        self._attr_target_temperature_high = VIRTUAL_THERMOSTAT_DEFAULT_HIGH
        self._attr_hvac_mode = HVACMode.OFF
        # The room's own source choice; what it shows is `preset_mode`.
        self._own_preset = MODE_AUTO
        self._attr_preset_modes: list[str] = [MODE_AUTO]
        # A change the house heat source doesn't allow, shown until it goes
        # back (see async_set_preset_mode).
        self._refused_preset: str | None = None
        self._cancel_revert = None
        self._sources: list[TemperatureSource] = []
        # Every entity the room may read its temperature from, fallbacks too.
        self._temp_entities: list[str] = []
        self._temp_room: dict = {}
        self._max_age = None
        self._remove_temp_tracker = None
        self._attr_hvac_action = HVACAction.OFF
        self._shown: tuple[HVACAction, HVACMode, str | None, str | None] | None = None
        # A physical thermostat that shows and sets this room's setpoint
        # (linked_thermostat.py).
        self._link_hass = hass
        self._link: ThermostatLink | None = None
        self._remove_link_tracker = None
        self._link_key: tuple[bool, HVACMode] | None = None
        # One send at a time, each with the setpoints of the moment it runs,
        # so the device always ends on the latest.
        self._link_lock = asyncio.Lock()
        self.update_room(room, write_state=False)

    def update_room(self, room: dict, *, write_state: bool = True) -> None:
        """Re-derive name, capability and sensor wiring from fresh room config."""
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"room_{self._room_id}")},
            name=room.get("name") or "Room",
            manufacturer=NAME,
            model="Virtual thermostat",
        )

        # One setpoint, or a heating and a cooling setpoint (never both, so
        # the dashboard and the Home app show exactly one kind of dial).
        self._range = _has_range(room)
        self._attr_supported_features = self._BASE_FEATURES | (
            ClimateEntityFeature.TARGET_TEMPERATURE_RANGE
            if self._range
            else ClimateEntityFeature.TARGET_TEMPERATURE
        )
        # The auto level, for rooms where it changes something.
        self._levels = has_levels(room) and self._coordinator is not None
        if self._levels:
            self._attr_supported_features |= ClimateEntityFeature.FAN_MODE
        self._attr_fan_modes = list(LEVEL_OPTIONS) if self._levels else None
        modes = _hvac_modes_for_room(room)
        self._attr_hvac_modes = modes
        if self._attr_hvac_mode not in modes:
            self._attr_hvac_mode = _closest_mode(self._attr_hvac_mode, modes)

        presets = _preset_modes_for_room(room)
        self._attr_preset_modes = presets
        if self._own_preset not in presets:
            self._own_preset = MODE_AUTO

        self._max_age = room_max_age(room)
        sources = room_sources(room)
        self._temp_room = room
        entities = room_temperature_entities(room)
        if sources != self._sources or entities != self._temp_entities:
            self._sources = sources
            self._temp_entities = entities
            self._subscribe_current_temp()
        self._read_current_temp()

        linked = room.get("linked_thermostat")
        if linked != (self._link.entity_id if self._link else None):
            self._link = ThermostatLink(self._link_hass, linked) if linked else None
            self._subscribe_link()
            if self.hass is not None:
                self.hass.async_create_task(
                    self._async_sync_link(), f"cozynomics_link_{self._room_id}"
                )

        if write_state and self.hass is not None:
            self.async_write_ha_state()

    # -- Linked thermostat (linked_thermostat.py) -------------------------------

    @callback
    def _subscribe_link(self) -> None:
        if self._remove_link_tracker is not None:
            self._remove_link_tracker()
            self._remove_link_tracker = None
        if self.hass is None or self._link is None:
            return
        self._remove_link_tracker = async_track_state_change_event(
            self.hass, [self._link.entity_id], self._handle_link_change
        )

    def _link_paused(self) -> bool:
        """No link, or CozyNomics holds the linked device itself right now
        (the boiler's thermostat during AC only)."""
        return self._link is None or (
            self._coordinator is not None
            and self._coordinator.thermostat_link_paused(self._link.entity_id)
        )

    def _wanted_setpoints(self) -> Setpoints:
        """What the linked thermostat should show: the room's setpoints, or
        the house's standby while the room is off (so a thermostat that heats
        on its own leaves the room alone; its own mode is never touched)."""
        assert self._link is not None
        if self.hvac_mode == HVACMode.OFF:
            standby = (
                self._coordinator.room_standby(self._room_id)
                if self._coordinator is not None
                else VIRTUAL_THERMOSTAT_MIN_TEMP
            )
            return Setpoints(standby)
        if not self._range:
            return Setpoints(self._attr_target_temperature)
        if not self._link.ranged():
            # One setpoint on the wall: the edge the room's mode uses.
            return Setpoints(
                self._attr_target_temperature_high
                if self._attr_hvac_mode == HVACMode.COOL
                else self._attr_target_temperature_low
            )
        return Setpoints(self._attr_target_temperature_low, self._attr_target_temperature_high)

    async def _async_push_link(self) -> None:
        async with self._link_lock:
            if self._link_paused():
                return
            assert self._link is not None
            self._link_key = (False, self.hvac_mode)
            await self._link.async_send(self._wanted_setpoints())

    @callback
    def _schedule_link_push(self) -> None:
        if self._link is not None and self.hass is not None:
            self.hass.async_create_task(
                self._async_push_link(), f"cozynomics_link_push_{self._room_id}"
            )

    async def _async_sync_link(self) -> None:
        """The link (re)starts: at startup, when it is configured, and when the
        device comes back online. While the room is on, a setpoint someone
        put on the device meanwhile (Home Assistant was down, say) becomes
        the room's; otherwise the device gets the room's."""
        if self._link_paused():
            return
        assert self._link is not None
        shown = self._link.read()
        if shown is None:
            return
        if self.hvac_mode != HVACMode.OFF and not shown.same_as(
            self._link.fitted(self._wanted_setpoints())
        ):
            self._adopt(shown, Context())
            return
        await self._async_push_link()

    @callback
    def _handle_link_change(self, event: Event[EventStateChangedData]) -> None:
        """A person turned the linked thermostat to a new setpoint: the
        room takes it. Its mode changing (switched off, say) is ignored."""
        new, old = event.data["new_state"], event.data["old_state"]
        if self._link is None or not available(new):
            return
        if not available(old):
            self.hass.async_create_task(
                self._async_sync_link(), f"cozynomics_link_{self._room_id}"
            )
            return
        if self._link_paused():
            return
        shown = self._link.read(new)
        if shown is None or shown.same_as(self._link.read(old)) or self._link.is_echo(new):
            return
        self._adopt(shown, new.context)

    @callback
    def _adopt(self, shown: Setpoints, context: Context) -> None:
        """Take the linked thermostat's setpoints as the room's. A room that
        was off comes on: turning a wall thermostat up means heat."""
        assert self._link is not None
        if self._attr_hvac_mode == HVACMode.OFF:
            self._attr_hvac_mode = _closest_mode(HVACMode.HEAT, self._attr_hvac_modes)
        clamp = lambda value: max(self.min_temp, min(self.max_temp, float(value)))  # noqa: E731
        if not self._range:
            self._attr_target_temperature = clamp(shown.heat)
        elif not self._link.ranged() and self._attr_hvac_mode == HVACMode.COOL:
            self._attr_target_temperature_high = clamp(shown.heat)
            self._order_range(prefer_low=False)
        else:
            self._attr_target_temperature_low = clamp(shown.heat)
            if shown.cool is not None:
                self._attr_target_temperature_high = clamp(shown.cool)
            self._order_range(prefer_low=True)
        self.async_set_context(context)
        self._thermostat_changed()
        self.async_write_ha_state()
        self._request_decision()
        # Back to the device only where the room couldn't take it as shown.
        self._schedule_link_push()

    @callback
    def _subscribe_current_temp(self) -> None:
        if self._remove_temp_tracker is not None:
            self._remove_temp_tracker()
            self._remove_temp_tracker = None
        if self.hass is None or not self._temp_entities:
            return
        self._remove_temp_tracker = async_track_state_change_event(
            self.hass, self._temp_entities, self._handle_current_temp_change
        )

    @callback
    def _handle_current_temp_change(self, event: Event[EventStateChangedData]) -> None:
        self._read_current_temp()
        self.async_write_ha_state()

    def _read_current_temp(self) -> None:
        """The room's temperature, a stand-in's while its own sensors are
        out (see roomtemp.py)."""
        self._attr_current_temperature = (
            room_current(self.hass, self._temp_room) if self.hass is not None else None
        )

    @property
    def hvac_mode(self) -> HVACMode:
        return self._attr_hvac_mode

    @property
    def hvac_action(self) -> HVACAction:
        """What CozyNomics is doing for this room right now."""
        if self.hvac_mode == HVACMode.OFF:
            return HVACAction.OFF
        decision = (
            self._coordinator.room_decisions.get(self._room_id) if self._coordinator else None
        )
        if (
            decision is not None
            and decision.pinned_device
            and not decision.helper_devices
            and self.hass is not None
        ):
            # Whatever the device someone set by hand is doing. A radiator
            # CozyNomics holds open says idle, so its opening tells.
            opening = self._coordinator.valve_openings.get(decision.pinned_device)
            if opening is not None:
                return HVACAction.HEATING if opening > 0 else HVACAction.IDLE
            device = self.hass.states.get(decision.pinned_device)
            action = device.attributes.get("hvac_action") if device else None
            return HVACAction(action) if action in HVACAction._value2member_map_ else HVACAction.IDLE
        if decision is not None and any(power > 0 for power in decision.valve_power.values()):
            return HVACAction.HEATING  # a radiator's power set by hand
        if decision is None or decision.source is None:
            return HVACAction.IDLE
        if decision.direction == DIRECTION_HEAT:
            return HVACAction.HEATING
        if decision.direction == DIRECTION_COOL:
            return HVACAction.COOLING
        return HVACAction.IDLE

    @property
    def fan_mode(self) -> str | None:
        """The room's auto level; the coordinator holds it, so the select,
        this thermostat and the schedule's reset always agree."""
        if not self._levels or self._coordinator is None:
            return None
        return auto_level(self._coordinator.room_level(self._room_id)).option

    async def async_set_fan_mode(self, fan_mode: str) -> None:
        if not self._levels or self._coordinator is None:
            raise ServiceValidationError(
                "This room has no level: only an AC or an electric heater follows one."
            )
        try:
            chosen = from_option(fan_mode)
        except ValueError as err:
            raise ServiceValidationError(str(err)) from err
        await self._coordinator.async_set_auto_level(self._room_id, chosen.level)
        self.async_write_ha_state()

    @callback
    def _thermostat_changed(self) -> None:
        """A new target or mode from anywhere but CozyNomics itself ends a
        manual device override (see overrides.py)."""
        if self._coordinator is not None:
            self._coordinator.room_thermostat_changed(self._room_id, self._context)

    @callback
    def _request_decision(self) -> None:
        """Re-run the decision loop now, so a change made from the Home app
        or a dashboard reaches the devices within seconds, not the next tick."""
        if self._coordinator is not None and self.hass is not None:
            self.hass.async_create_task(
                self._coordinator.async_run_once(), f"cozynomics_thermostat_{self._room_id}"
            )

    @callback
    def _handle_decisions(self) -> None:
        if self._link is not None:
            # The room switched off or on, or the boiler's thermostat released.
            link_key = (self._link_paused(), self.hvac_mode)
            if link_key != self._link_key:
                self._link_key = link_key
                self._schedule_link_push()
        shown = (self.hvac_action, self.hvac_mode, self.fan_mode, self.preset_mode)
        if self.hass is not None and shown != self._shown:
            self._shown = shown
            self._attr_hvac_action = self.hvac_action
            self.async_write_ha_state()

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if self._coordinator is not None:
            self._coordinator.add_listener(self._handle_decisions)
        self._subscribe_current_temp()
        self._read_current_temp()

        last_state = await self.async_get_last_state()
        if last_state is not None:
            last_mode = last_state.state
            if last_mode in HVACMode._value2member_map_:
                self._attr_hvac_mode = _closest_mode(HVACMode(last_mode), self._attr_hvac_modes)
            for key, attr in (
                (ATTR_TARGET_TEMP_LOW, "_attr_target_temperature_low"),
                (ATTR_TARGET_TEMP_HIGH, "_attr_target_temperature_high"),
            ):
                try:
                    setattr(self, attr, float(last_state.attributes[key]))
                except (KeyError, TypeError, ValueError):
                    pass
            try:
                last_target = float(last_state.attributes[ATTR_TEMPERATURE])
            except (KeyError, TypeError, ValueError):
                last_target = None
            if last_target is not None:
                self._attr_target_temperature = last_target
                if self._range:
                    # Coming from one setpoint: it becomes the edge that
                    # was in use, so the room keeps what it was set to.
                    if last_state.state == HVACMode.COOL:
                        self._attr_target_temperature_high = last_target
                    else:
                        self._attr_target_temperature_low = last_target
                    self._order_range(prefer_low=last_state.state != HVACMode.COOL)
            # The room's own choice; before it was kept apart, the preset
            # shown was always the room's own.
            last_preset = last_state.attributes.get(
                ATTR_ROOM_PRESET, last_state.attributes.get(ATTR_PRESET_MODE)
            )
            if last_preset in self._attr_preset_modes:
                self._own_preset = last_preset

        if self._link is not None:
            self._subscribe_link()
            self._link_key = (self._link_paused(), self.hvac_mode)
            self.hass.async_create_task(
                self._async_sync_link(), f"cozynomics_link_{self._room_id}"
            )

    async def async_will_remove_from_hass(self) -> None:
        if self._coordinator is not None:
            self._coordinator.remove_listener(self._handle_decisions)
        if self._cancel_revert is not None:
            self._cancel_revert()
            self._cancel_revert = None
        if self._remove_temp_tracker is not None:
            self._remove_temp_tracker()
            self._remove_temp_tracker = None
        if self._remove_link_tracker is not None:
            self._remove_link_tracker()
            self._remove_link_tracker = None
        await super().async_will_remove_from_hass()

    async def async_set_temperature(self, **kwargs: Any) -> None:
        if (hvac_mode := kwargs.get(ATTR_HVAC_MODE)) is not None:
            await self.async_set_hvac_mode(HVACMode(hvac_mode))
        clamp = lambda value: max(self.min_temp, min(self.max_temp, float(value)))  # noqa: E731
        temperature = kwargs.get(ATTR_TEMPERATURE)
        low, high = kwargs.get(ATTR_TARGET_TEMP_LOW), kwargs.get(ATTR_TARGET_TEMP_HIGH)
        if temperature is None and low is None and high is None:
            return
        if temperature is not None and self._range:
            # One temperature for a two-setpoint room: the edge its mode uses.
            if self._attr_hvac_mode == HVACMode.COOL:
                high = temperature
            else:
                low = temperature
        elif temperature is not None:
            self._attr_target_temperature = clamp(temperature)
        if low is not None:
            self._attr_target_temperature_low = clamp(low)
        if high is not None:
            self._attr_target_temperature_high = clamp(high)
        self._order_range(prefer_low=low is not None)
        self._thermostat_changed()
        self.async_write_ha_state()
        self._request_decision()
        self._schedule_link_push()

    def _order_range(self, *, prefer_low: bool) -> None:
        """Never a range that asks for heat and cool at once: the edge just
        set wins and the other moves along."""
        if self._attr_target_temperature_low <= self._attr_target_temperature_high:
            return
        if prefer_low:
            self._attr_target_temperature_high = self._attr_target_temperature_low
        else:
            self._attr_target_temperature_low = self._attr_target_temperature_high

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        if hvac_mode not in self._attr_hvac_modes:
            raise ServiceValidationError(
                f"{hvac_mode} isn't available for this room — nothing capable of it"
                " is wired up in CozyNomics room settings."
            )
        if (
            hvac_mode == HVACMode.OFF
            and self._attr_hvac_mode != HVACMode.OFF
            and self._coordinator is not None
        ):
            # Off or frost protection (room_mode.py).
            self._coordinator.room_switched_off(self._room_id)
        self._attr_hvac_mode = hvac_mode
        self._thermostat_changed()
        self.async_write_ha_state()
        self._request_decision()
        self._schedule_link_push()

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        """Which source this room should ask for — off/ac/boiler/auto's
        ac/boiler/auto part, settable straight from the thermostat rather
        than only from the room's configured mode. The coordinator
        reads this ahead of the room's configured mode whenever it's set."""
        if preset_mode not in self._attr_preset_modes:
            raise ServiceValidationError(
                f"{preset_mode} isn't available for this room — nothing capable of it"
                " is wired up in CozyNomics room settings."
            )
        if self._house_source() != HEAT_SOURCE_AUTO:
            # The house heat source decides: show the change, then go back,
            # so a Home app switch or dashboard button visibly flips back
            # (an error alone would leave it showing the new choice).
            if preset_mode != self.preset_mode:
                _LOGGER.info(
                    "%s: source preset %s set aside, the house heat source is %s",
                    self._room_id,
                    preset_mode,
                    self._house_source(),
                )
                self._refused_preset = preset_mode
                self.async_write_ha_state()
                if self._cancel_revert is not None:
                    self._cancel_revert()
                self._cancel_revert = async_call_later(
                    self.hass, HOUSE_SOURCE_REVERT_SECONDS, self._revert_preset
                )
            return
        self._own_preset = preset_mode
        self._thermostat_changed()
        self.async_write_ha_state()
        self._request_decision()

    @callback
    def _revert_preset(self, _now: object = None) -> None:
        self._cancel_revert = None
        self._refused_preset = None
        self._shown = None  # write the state the house heat source asks for
        self.async_write_ha_state()

    def _house_source(self) -> str:
        return self._coordinator.heat_source if self._coordinator else HEAT_SOURCE_AUTO

    @property
    def preset_mode(self) -> str:
        """The source this room asks for: the house heat source's while it
        is AC only or boiler only (house_preset), else the room's own."""
        if self._refused_preset is not None:
            return self._refused_preset
        return house_preset(self._house_source(), self._own_preset, self._attr_preset_modes)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """The room's own source choice, which `preset_mode` goes back to
        once the house heat source is auto again."""
        return {ATTR_ROOM_PRESET: self._own_preset}

    async def async_turn_on(self) -> None:
        target = (
            HVACMode.HEAT if HVACMode.HEAT in self._attr_hvac_modes else self._attr_hvac_modes[-1]
        )
        await self.async_set_hvac_mode(target)

    async def async_turn_off(self) -> None:
        await self.async_set_hvac_mode(HVACMode.OFF)


class _VirtualThermostatManager:
    """Keeps the set of virtual-thermostat entities in sync with the config.

    Runs once at platform setup and again on every config change, so entities
    appear and disappear as rooms switch their thermostat_source or get
    deleted — no restart required.
    """

    def __init__(
        self,
        hass: HomeAssistant,
        async_add_entities: AddEntitiesCallback,
        coordinator: CozyNomicsCoordinator,
    ) -> None:
        self._hass = hass
        self._async_add_entities = async_add_entities
        self._coordinator = coordinator
        self._entities: dict[str, CozyNomicsVirtualThermostat] = {}

    @callback
    def sync(self, config: dict) -> None:
        wanted = {
            room["id"]: room
            for room in config.get("rooms", [])
            if room.get("thermostat_source") == THERMOSTAT_SOURCE_VIRTUAL
        }

        for room_id in list(self._entities):
            if room_id not in wanted:
                entity = self._entities.pop(room_id)
                self._hass.async_create_task(
                    entity.async_remove(force_remove=True),
                    f"cozynomics_remove_virtual_thermostat_{room_id}",
                )

        new_entities: list[CozyNomicsVirtualThermostat] = []
        for room_id, room in wanted.items():
            existing = self._entities.get(room_id)
            if existing is not None:
                existing.update_room(room)
            else:
                entity = CozyNomicsVirtualThermostat(self._hass, room, self._coordinator)
                self._entities[room_id] = entity
                new_entities.append(entity)

        if new_entities:
            self._async_add_entities(new_entities)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: CozyNomicsConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up virtual thermostats for rooms that ask for one, and a device
    control for every device a room uses (see device_control.py)."""
    config = entry.runtime_data.config
    manager = _VirtualThermostatManager(hass, async_add_entities, entry.runtime_data.coordinator)

    devices = DeviceControlManager(hass, async_add_entities, entry.runtime_data.coordinator)

    for sync in (manager.sync, devices.sync):
        sync(config.data)
        config.add_listener(sync)
        entry.async_on_unload(lambda sync=sync: config.remove_listener(sync))
