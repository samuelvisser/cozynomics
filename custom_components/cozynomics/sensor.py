"""Status sensors — what the coordinator is doing, for monitoring.

One sensor per room (its current source: boiler / ac / idle / window_open /
off / unavailable, plus target/current/direction as attributes) and one for
the boiler overall (disabled / idle / firing). Purely observational: nothing
reads these back, they exist so a dashboard can show what the Arbitrator
decided without digging through logs.

Entities are kept in sync with the config the same way the virtual
thermostats are (see climate.py): synced on every config save, and grouped
under the same per-room HA device so a room's thermostat and its status
sensor show up together.
"""

from __future__ import annotations

import logging

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import (
    PERCENTAGE,
    EntityCategory,
    UnitOfEnergy,
    UnitOfIrradiance,
    UnitOfTemperature,
    UnitOfVolume,
)
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_track_state_change_event, async_track_time_change
from homeassistant.util import dt as dt_util

from . import CozyNomicsConfigEntry
from .backfill import MAX_BACKFILL_WEIGHT
from .const import (
    BOILER_STATUS_DISABLED,
    BOILER_STATUS_FIRING,
    BOILER_STATUS_HANDS_OFF,
    BOILER_STATUS_IDLE,
    BOILER_STATUS_OPTIONS,
    DOMAIN,
    NAME,
    ROOM_STATUS_OPTIONS,
    STATUS_IDLE,
    STATUS_OFF,
    STATUS_UNAVAILABLE,
    STATUS_WINDOW_OPEN,
)
from .coordinator import BoilerStatus, CozyNomicsCoordinator, RoomDecision
from .channels import FUEL_GAS, Channel, meter_entity_id, room_channels, unit_groups
from .cost import fuel_prices
from .projection import warmth_overview
from .history import TrustPolicy
from .forecast_record import VAR_CLOUD, ForecastSeries, forecast_series
from .roomtemp import (
    reading,
    room_max_age,
    room_reading,
    room_sources,
    room_temperature,
    room_temperature_entities,
)

_LOGGER = logging.getLogger(__name__)

# HA rejects a sensor state longer than this; reasoning sentences are
# normally well under it, but nothing stops a very verbose `note` (or, once
# it exists, a cost-estimator comparison) from crossing it one day.
_MAX_STATE_LENGTH = 255


def _truncated(message: str) -> str:
    if len(message) <= _MAX_STATE_LENGTH:
        return message
    return message[: _MAX_STATE_LENGTH - 1] + "…"


def _room_status(decision: RoomDecision | None) -> str:
    if decision is None:
        return STATUS_UNAVAILABLE
    if decision.mode == "off":
        return STATUS_OFF
    if decision.window_open:
        return STATUS_WINDOW_OPEN
    if decision.target is None or decision.current is None:
        return STATUS_UNAVAILABLE
    return decision.source or STATUS_IDLE


class CozyNomicsRoomStatusSensor(SensorEntity):
    """What the coordinator decided for one room, refreshed every cycle."""

    _attr_has_entity_name = True
    _attr_name = "Status"
    _attr_should_poll = False
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = ROOM_STATUS_OPTIONS
    _attr_icon = "mdi:home-thermometer-outline"

    def __init__(self, room_id: str, room_name: str) -> None:
        self._room_id = room_id
        self._attr_unique_id = f"{DOMAIN}_room_status_{room_id}"
        self._attr_native_value = STATUS_UNAVAILABLE
        self._attr_extra_state_attributes: dict = {}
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
        self._attr_native_value = _room_status(decision)
        self._attr_extra_state_attributes = {
            "mode": decision.mode if decision else None,
            "target_temperature": decision.target if decision else None,
            "current_temperature": decision.current if decision else None,
            "direction": decision.direction if decision else None,
            "window_open": decision.window_open if decision else False,
            # Held lower while nobody is there (occupancy.py).
            "empty_room": bool(decision.empty_room) if decision else False,
            "note": decision.note if decision else "",
            # "heat" or "cool" while the room is on full blast.
            "full_blast": decision.full_blast if decision else None,
        }
        if self.hass is not None:
            self.async_write_ha_state()


class CozyNomicsRoomReasoningSensor(SensorEntity):
    """The latest human-readable explanation for what this room's decision
    is and why — the same sentence the Logbook shows (see reasoning.py), but
    always reflecting what's true right now rather than a point-in-time
    event a person has to go dig up. Meant to be dropped straight onto a
    dashboard, and later read by an ESP32-based thermostat over the same
    state it already exposes to everything else."""

    _attr_has_entity_name = True
    _attr_name = "Reasoning"
    _attr_should_poll = False
    _attr_icon = "mdi:message-text-outline"

    def __init__(self, room_id: str, room_name: str) -> None:
        self._room_id = room_id
        self._attr_unique_id = f"{DOMAIN}_room_reasoning_{room_id}"
        self._attr_native_value: str | None = None
        self._attr_extra_state_attributes: dict = {}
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
        self._attr_native_value = _truncated(decision.reason if decision else "unavailable")
        self._attr_extra_state_attributes = {
            # High priority: this room can't do anything about its requested
            # setpoint right now — see `binary_sensor.*_attention_needed`
            # for the same fact as a colour-coded HA entity.
            "priority": "high" if decision and decision.blocked else "normal",
            "blocked": decision.blocked if decision else False,
            "source": decision.source if decision else None,
            "direction": decision.direction if decision else None,
        }
        if self.hass is not None:
            self.async_write_ha_state()


class CozyNomicsSystemReasoningSensor(SensorEntity):
    """One place to see whether anything in the house needs a person's
    attention, without opening every room individually — the equivalent of
    the per-room Reasoning sensor above, but for whatever's true across all
    of them at once (see `binary_sensor.cozynomics_system_attention_needed`
    for the colour-coded version)."""

    _attr_has_entity_name = True
    _attr_name = "Reasoning"
    _attr_should_poll = False
    _attr_icon = "mdi:home-alert-outline"
    _attr_unique_id = f"{DOMAIN}_system_reasoning"
    _attr_device_info = DeviceInfo(
        identifiers={(DOMAIN, "system")}, name=NAME, manufacturer=NAME, model="System"
    )

    def __init__(self) -> None:
        self._attr_native_value = "Starting up…"
        self._attr_extra_state_attributes: dict = {"blocked_room_ids": []}

    @callback
    def update_from_decisions(self, decisions: list[RoomDecision]) -> None:
        blocked = [d for d in decisions if d.blocked]
        if not decisions:
            message = "No rooms configured yet."
        elif not blocked:
            message = "All rooms are being served as requested."
        elif len(blocked) == 1:
            message = f"{blocked[0].name} needs attention — {blocked[0].reason}."
        else:
            names = ", ".join(d.name for d in blocked)
            message = f"{len(blocked)} rooms need attention: {names}."
        self._attr_native_value = _truncated(message)
        self._attr_extra_state_attributes = {"blocked_room_ids": [d.room_id for d in blocked]}
        if self.hass is not None:
            self.async_write_ha_state()


class CozyNomicsBoilerStatusSensor(SensorEntity):
    """The boiler's overall state this cycle, and which rooms it's serving."""

    _attr_has_entity_name = True
    _attr_name = "Status"
    _attr_should_poll = False
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = BOILER_STATUS_OPTIONS
    _attr_icon = "mdi:radiator"
    _attr_unique_id = f"{DOMAIN}_boiler_status"
    _attr_device_info = DeviceInfo(
        identifiers={(DOMAIN, "boiler")}, name="Boiler", manufacturer=NAME, model="Boiler"
    )

    def __init__(self) -> None:
        self._attr_native_value = BOILER_STATUS_DISABLED
        self._attr_extra_state_attributes: dict = {"room_ids": []}

    @callback
    def update_from_status(self, status: BoilerStatus) -> None:
        if not status.enabled:
            self._attr_native_value = BOILER_STATUS_DISABLED
        elif status.hands_off:
            self._attr_native_value = BOILER_STATUS_HANDS_OFF
        else:
            self._attr_native_value = BOILER_STATUS_FIRING if status.firing else BOILER_STATUS_IDLE
        self._attr_extra_state_attributes = {
            "room_ids": status.room_ids,
            "valve_entities": status.valve_entities,
            "setpoint": status.setpoint,
            "guard": status.guard,
        }
        if self.hass is not None:
            self.async_write_ha_state()


class CozyNomicsRoomTemperatureSensor(SensorEntity):
    """The room's temperature: the weighted, calibrated blend of every
    sensor in it (see roomtemp.py), kept in long-term statistics. Only the
    sources that count: while they are all out it is empty, and the
    stand-in reading the room runs on is in its attributes. Whatever copies
    this sensor into a device then stops, so no device is fed its own
    reading back."""

    _attr_has_entity_name = True
    _attr_name = "Temperature"
    _attr_should_poll = False
    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_suggested_display_precision = 1

    def __init__(self, room: dict) -> None:
        self._room_id = room["id"]
        self.entity_id = f"sensor.{DOMAIN}_{self._room_id}_temperature"
        self._attr_unique_id = f"{DOMAIN}_room_temperature_{self._room_id}"
        self._room = room
        self._unsub = None
        self.update_room(room, write_state=False)

    def update_room(self, room: dict, *, write_state: bool = True) -> None:
        self._room = room
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"room_{self._room_id}")},
            name=room.get("name") or "Room",
            manufacturer=NAME,
            model="Room",
        )
        if self.hass is not None:
            self._subscribe()
        self._refresh(write_state=write_state)

    @callback
    def _subscribe(self) -> None:
        if self._unsub is not None:
            self._unsub()
            self._unsub = None
        entities = room_temperature_entities(self._room)
        if entities:
            self._unsub = async_track_state_change_event(
                self.hass, entities, self._source_changed
            )

    @callback
    def _source_changed(self, _event: Event) -> None:
        self._refresh()

    @callback
    def _refresh(self, *, write_state: bool = True) -> None:
        if self.hass is None:
            return
        sources = room_sources(self._room)
        self._attr_native_value = room_temperature(self.hass, sources, room_max_age(self._room))
        self._attr_extra_state_attributes = {
            "sources": [
                {
                    "entity_id": s.entity,
                    "reading": reading(self.hass, s.entity),
                    "weight": s.weight,
                    "offset": s.offset,
                }
                for s in sources
            ]
        }
        if self._attr_native_value is None:
            stand_in = room_reading(self.hass, self._room)
            if stand_in.fallback:
                self._attr_extra_state_attributes["fallback_temperature"] = stand_in.value
                self._attr_extra_state_attributes["fallback_sources"] = list(stand_in.fallback)
        if write_state:
            self.async_write_ha_state()

    async def async_added_to_hass(self) -> None:
        self._subscribe()
        self._refresh(write_state=False)

    async def async_will_remove_from_hass(self) -> None:
        if self._unsub is not None:
            self._unsub()
            self._unsub = None


class CozyNomicsHeatCostSensor(SensorEntity):
    """What the AC's heat costs next to the boiler's, in %: from the euros
    per degree-hour of the house's rooms (heat_yield.py, cost.py), the
    starting estimates until measured. Below 100 % the AC is cheaper."""

    _attr_has_entity_name = True
    _attr_name = "AC heat cost vs gas"
    _attr_should_poll = False
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:scale-balance"
    _attr_unique_id = f"{DOMAIN}_ac_heat_cost_vs_gas"
    _attr_device_info = DeviceInfo(
        identifiers={(DOMAIN, "system")}, name=NAME, manufacturer=NAME, model="System"
    )

    @callback
    def update_from_yield(
        self, coordinator: CozyNomicsCoordinator, general: dict
    ) -> None:
        if self.hass is None:
            return
        heat_yield = coordinator.heat_yield
        ratio = coordinator.ac_cost_ratio
        # Over the coming day, as the radiator base uses it.
        self._attr_native_value = round(100 * ratio, 1) if ratio is not None else None
        attributes: dict = {
            "basis": coordinator.ac_cost_basis,
            # The radiator opening under a heating AC that follows from the
            # coming day's prices (cost.radiator_base).
            "radiator_base": coordinator.radiator_base,
            "per_degree_hour": warmth_overview(
                heat_yield, fuel_prices(self.hass, general, outlook=True)
            ),
            "room_ratios": {
                room_id: _round(room_ratio, 3)
                for room_id, (room_ratio, _) in coordinator.room_cost_ratios.items()
            },
        }
        if heat_yield is not None:
            attributes |= {
                "degree_hours_per_unit": {k: round(v, 2) for k, v in heat_yield.per_unit.items()},
                "free_degree_hours_per_day": _round(heat_yield.free, 1),
                "heating_days": round(heat_yield.days, 1),
                "trusted_days": heat_yield.trusted_days,
                "days_used": {k: round(v, 1) for k, v in heat_yield.days_used.items()},
                "not_measured_because": heat_yield.reason,
                "measured_at": heat_yield.updated.isoformat() if heat_yield.updated else None,
                # How much of each neighbour's warmth reaches a room (heating).
                "coupling": {
                    room_id: {name: round(k, 2) for name, k in fits["heat"].coupling.items()}
                    for room_id, fits in heat_yield.rooms.items()
                    if "heat" in fits
                },
            }
        self._attr_extra_state_attributes = attributes
        self.async_write_ha_state()


def _round(value: float | None, digits: int) -> float | None:
    return None if value is None else round(value, digits)


class CozyNomicsExpectedWeatherSensor(SensorEntity):
    """What one weather forecast expected for this hour (cloud cover or
    sunlight), as forecast about a day ahead (forecast_record.py). Its
    long-term statistics are what the solar model learns from: what the
    panels made under each forecast, so a forecast that tends to be off is
    learned along with it."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_device_info = DeviceInfo(
        identifiers={(DOMAIN, "system")}, name=NAME, manufacturer=NAME, model="System"
    )

    def __init__(self, coordinator: CozyNomicsCoordinator, series: ForecastSeries) -> None:
        self._coordinator = coordinator
        self._series = series
        self._attr_unique_id = series.unique_id
        self._attr_name = f"Expected {series.label}"
        self._attr_native_unit_of_measurement = (
            PERCENTAGE if series.variable == VAR_CLOUD else UnitOfIrradiance.WATTS_PER_SQUARE_METER
        )
        if series.variable != VAR_CLOUD:
            self._attr_device_class = SensorDeviceClass.IRRADIANCE
        self._attr_icon = "mdi:weather-cloudy-clock" if series.variable == VAR_CLOUD else "mdi:weather-sunny-alert"
        self._attr_native_value: float | None = None
        self._attr_extra_state_attributes: dict = {}
        # Whether the values above reached Home Assistant.
        self._written = False

    @callback
    def refresh(self) -> None:
        kept = self._coordinator.expected_weather.at(self._series, dt_util.utcnow())
        value = None if kept is None else round(kept[1], 1)
        attributes = {"forecast_hours_ahead": None if kept is None else round(kept[0], 1)}
        if (
            value == self._attr_native_value
            and attributes == self._attr_extra_state_attributes
            and self._written
        ):
            return
        self._attr_native_value = value
        self._attr_extra_state_attributes = attributes
        if self.hass is not None:
            self.async_write_ha_state()
            self._written = True

    @callback
    def _hour_started(self, _now) -> None:
        self.refresh()

    async def async_added_to_hass(self) -> None:
        self.refresh()
        # A new hour starts on the hour, not on the next coordinator cycle.
        # (A @callback, so it runs in the event loop: a plain lambda would
        # run in a worker thread, where writing the state is refused.)
        self.async_on_remove(
            async_track_time_change(self.hass, self._hour_started, minute=0, second=1)
        )


class CozyNomicsLearningProgressSensor(SensorEntity):
    """How far CozyNomics is through its learning period: 0 % on the day its
    data starts counting, 100 % once older data from Home Assistant no longer
    counts at all (see history.TrustPolicy)."""

    _attr_has_entity_name = True
    _attr_name = "Learning progress"
    _attr_should_poll = False
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:school-outline"
    _attr_unique_id = f"{DOMAIN}_learning_progress"
    _attr_device_info = DeviceInfo(
        identifiers={(DOMAIN, "system")}, name=NAME, manufacturer=NAME, model="System"
    )

    @callback
    def update_from_config(self, config: dict) -> None:
        policy = TrustPolicy.from_general(config.get("general", {}))
        progress = policy.progress()
        self._attr_native_value = round(progress * 100, 1)
        self._attr_extra_state_attributes = {
            "trusted_from": policy.trusted_from.date().isoformat(),
            "learning_days": policy.learning_period.days,
            # What the best backfilled sample counts for right now.
            "backfill_weight": round(MAX_BACKFILL_WEIGHT * (1 - progress), 3),
        }
        if self.hass is not None:
            self.async_write_ha_state()


class CozyNomicsRadiatorSettingSensor(SensorEntity):
    """Where to leave a room's manual radiator valve (manual_radiator.py).
    Changes rarely: at most once a week, or in an emergency. Equal to what
    the radiator is set to, except while a new advice awaits the person."""

    _attr_has_entity_name = True
    _attr_name = "Radiator setting"
    _attr_should_poll = False
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_icon = "mdi:radiator"

    def __init__(self, coordinator: CozyNomicsCoordinator, room_id: str, room_name: str) -> None:
        self._coordinator = coordinator
        self._room_id = room_id
        self._attr_unique_id = f"{DOMAIN}_radiator_setting_{room_id}"
        self._attr_native_value: int | None = None
        self._attr_extra_state_attributes: dict = {}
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
    def update_from_advisor(self) -> None:
        advice = self._coordinator.radiator_advice.rooms.get(self._room_id)
        value = advice.setting if advice else None
        attributes = (
            {
                # What the radiator is really at (number.*_radiator_set_to).
                "set_to": advice.base,
                "reason": advice.reason,
                "since": advice.since,
                "next_review": advice.next_review.isoformat() if advice.next_review else None,
            }
            if advice
            else {}
        )
        if (value, attributes) == (self._attr_native_value, self._attr_extra_state_attributes):
            return
        self._attr_native_value = value
        self._attr_extra_state_attributes = attributes
        if self.hass is not None:
            self.async_write_ha_state()


class CozyNomicsRoomMeterSensor(SensorEntity):
    """The fuel one heat channel used for one room, as a growing total
    (meters.py). Its long-term statistics are what the warmth fit reads."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: CozyNomicsCoordinator, room: dict, channel: Channel) -> None:
        self._coordinator = coordinator
        self._room_id = room["id"]
        self._key = channel.key
        gas = channel.fuel == FUEL_GAS
        self.entity_id = meter_entity_id(DOMAIN, self._room_id, channel)
        self._attr_unique_id = f"{DOMAIN}_meter_{self._room_id}_{channel.key}"
        self._attr_name = f"{channel.label} {'gas' if gas else 'energy'}"
        self._attr_device_class = SensorDeviceClass.GAS if gas else SensorDeviceClass.ENERGY
        self._attr_native_unit_of_measurement = (
            UnitOfVolume.CUBIC_METERS if gas else UnitOfEnergy.KILO_WATT_HOUR
        )
        self._attr_suggested_display_precision = 3 if gas else 2
        self.update_room(room, write_state=False)

    def update_room(self, room: dict, *, write_state: bool = True) -> None:
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"room_{self._room_id}")},
            name=room.get("name") or "Room",
            manufacturer=NAME,
            model="Room",
        )
        if write_state and self.hass is not None:
            self.async_write_ha_state()

    @property
    def native_value(self) -> float:
        return round(self._coordinator.meters.total(self._room_id, self._key), 4)

    @callback
    def refresh(self) -> None:
        if self.hass is not None:
            self.async_write_ha_state()


class _StatusSensorManager:
    """Keeps status-sensor entities in sync with the config, and their state
    in sync with the coordinator's latest decisions."""

    def __init__(
        self,
        hass: HomeAssistant,
        coordinator: CozyNomicsCoordinator,
        async_add_entities: AddEntitiesCallback,
    ) -> None:
        self._hass = hass
        self._coordinator = coordinator
        self._async_add_entities = async_add_entities
        self._room_entities: dict[str, CozyNomicsRoomStatusSensor] = {}
        self._room_reasoning_entities: dict[str, CozyNomicsRoomReasoningSensor] = {}
        self._room_temperature_entities: dict[str, CozyNomicsRoomTemperatureSensor] = {}
        self._radiator_entities: dict[str, CozyNomicsRadiatorSettingSensor] = {}
        self._meter_entities: dict[tuple[str, str], CozyNomicsRoomMeterSensor] = {}
        self._boiler_entity: CozyNomicsBoilerStatusSensor | None = None
        self._system_reasoning_entity: CozyNomicsSystemReasoningSensor | None = None
        self._learning_entity: CozyNomicsLearningProgressSensor | None = None
        self._heat_cost_entity: CozyNomicsHeatCostSensor | None = None
        self._expected_entities: dict[str, CozyNomicsExpectedWeatherSensor] = {}
        self._config: dict = {}

    @callback
    def sync_config(self, config: dict) -> None:
        self._config = config
        wanted = {room["id"]: room for room in config.get("rooms", [])}

        for room_id in list(self._room_entities):
            if room_id not in wanted:
                entity = self._room_entities.pop(room_id)
                self._hass.async_create_task(
                    entity.async_remove(force_remove=True),
                    f"cozynomics_remove_room_status_{room_id}",
                )
                reasoning_entity = self._room_reasoning_entities.pop(room_id)
                self._hass.async_create_task(
                    reasoning_entity.async_remove(force_remove=True),
                    f"cozynomics_remove_room_reasoning_{room_id}",
                )
                if temperature_entity := self._room_temperature_entities.pop(room_id, None):
                    self._hass.async_create_task(
                        temperature_entity.async_remove(force_remove=True),
                        f"cozynomics_remove_room_temperature_{room_id}",
                    )

        new_entities: list[SensorEntity] = []
        for room_id, room in wanted.items():
            existing = self._room_entities.get(room_id)
            if existing is not None:
                existing.update_room(room.get("name", room_id))
                self._room_reasoning_entities[room_id].update_room(room.get("name", room_id))
                self._room_temperature_entities[room_id].update_room(room)
            else:
                entity = CozyNomicsRoomStatusSensor(room_id, room.get("name", room_id))
                self._room_entities[room_id] = entity
                new_entities.append(entity)
                reasoning_entity = CozyNomicsRoomReasoningSensor(room_id, room.get("name", room_id))
                self._room_reasoning_entities[room_id] = reasoning_entity
                new_entities.append(reasoning_entity)
                temperature_entity = CozyNomicsRoomTemperatureSensor(room)
                self._room_temperature_entities[room_id] = temperature_entity
                new_entities.append(temperature_entity)

        manual = {
            room_id: room for room_id, room in wanted.items() if room.get("manual_radiator")
        }
        for room_id in set(self._radiator_entities) - set(manual):
            stale_radiator = self._radiator_entities.pop(room_id)
            self._hass.async_create_task(
                stale_radiator.async_remove(force_remove=True),
                f"cozynomics_remove_radiator_setting_{room_id}",
            )
        for room_id, room in manual.items():
            if (radiator := self._radiator_entities.get(room_id)) is not None:
                radiator.update_room(room.get("name", room_id))
                continue
            radiator = CozyNomicsRadiatorSettingSensor(
                self._coordinator, room_id, room.get("name", room_id)
            )
            self._radiator_entities[room_id] = radiator
            new_entities.append(radiator)

        groups = unit_groups(config)
        wanted_meters = {
            (room_id, c.key): (room, c)
            for room_id, room in wanted.items()
            for c in room_channels(room, groups)
        }
        for meter_key in set(self._meter_entities) - set(wanted_meters):
            stale_meter = self._meter_entities.pop(meter_key)
            self._hass.async_create_task(
                stale_meter.async_remove(force_remove=True),
                f"cozynomics_remove_meter_{meter_key[0]}_{meter_key[1]}",
            )
        for meter_key, (room, c) in wanted_meters.items():
            if (meter := self._meter_entities.get(meter_key)) is not None:
                meter.update_room(room)
                continue
            meter = CozyNomicsRoomMeterSensor(self._coordinator, room, c)
            self._meter_entities[meter_key] = meter
            new_entities.append(meter)

        boiler_enabled = bool(config.get("boiler", {}).get("enabled"))
        if boiler_enabled and self._boiler_entity is None:
            self._boiler_entity = CozyNomicsBoilerStatusSensor()
            new_entities.append(self._boiler_entity)
        elif not boiler_enabled and self._boiler_entity is not None:
            stale = self._boiler_entity
            self._boiler_entity = None
            self._hass.async_create_task(
                stale.async_remove(force_remove=True), "cozynomics_remove_boiler_status"
            )

        if self._system_reasoning_entity is None:
            self._system_reasoning_entity = CozyNomicsSystemReasoningSensor()
            new_entities.append(self._system_reasoning_entity)

        if self._learning_entity is None:
            self._learning_entity = CozyNomicsLearningProgressSensor()
            new_entities.append(self._learning_entity)

        if self._heat_cost_entity is None:
            self._heat_cost_entity = CozyNomicsHeatCostSensor()
            new_entities.append(self._heat_cost_entity)

        wanted_series = {s.key: s for s in forecast_series(config.get("general", {}))}
        for key in set(self._expected_entities) - set(wanted_series):
            stale_expected = self._expected_entities.pop(key)
            self._hass.async_create_task(
                stale_expected.async_remove(force_remove=True), f"cozynomics_remove_expected_{key}"
            )
        for key, series in wanted_series.items():
            if key not in self._expected_entities:
                expected = CozyNomicsExpectedWeatherSensor(self._coordinator, series)
                self._expected_entities[key] = expected
                new_entities.append(expected)

        if new_entities:
            self._async_add_entities(new_entities)

        self.sync_state()

    @callback
    def sync_state(self) -> None:
        for room_id, entity in self._room_entities.items():
            decision = self._coordinator.room_decisions.get(room_id)
            entity.update_from_decision(decision)
            self._room_reasoning_entities[room_id].update_from_decision(decision)
        for radiator in self._radiator_entities.values():
            radiator.update_from_advisor()
        for meter in self._meter_entities.values():
            meter.refresh()
        if self._boiler_entity is not None:
            self._boiler_entity.update_from_status(self._coordinator.boiler_status)
        if self._system_reasoning_entity is not None:
            self._system_reasoning_entity.update_from_decisions(
                list(self._coordinator.room_decisions.values())
            )
        if self._learning_entity is not None:
            self._learning_entity.update_from_config(self._config)
        for expected in self._expected_entities.values():
            expected.refresh()
        if self._heat_cost_entity is not None:
            self._heat_cost_entity.update_from_yield(
                self._coordinator, self._config.get("general", {})
            )


async def async_setup_entry(
    hass: HomeAssistant,
    entry: CozyNomicsConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the status sensors for every configured room, plus the boiler."""
    config = entry.runtime_data.config
    coordinator = entry.runtime_data.coordinator
    manager = _StatusSensorManager(hass, coordinator, async_add_entities)

    manager.sync_config(config.data)
    config.add_listener(manager.sync_config)
    coordinator.add_listener(manager.sync_state)

    entry.async_on_unload(lambda: config.remove_listener(manager.sync_config))
    entry.async_on_unload(lambda: coordinator.remove_listener(manager.sync_state))
