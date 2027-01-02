"""The configuration model: from a config entry to the dict the coordinator reads.

Configuration lives where Home Assistant keeps it for every other integration:

  * `entry.options` holds the house-wide settings, split into a `general`
    section (prices, outside temperature, defaults) and a `boiler` section.
  * Each room is a config subentry of type `room`.
  * Each group of AC indoor units that share one outdoor unit is a config
    subentry of type `compressor_group`.

`build_config` flattens all of that into one normalised, self-consistent dict
(the same shape the decision loop has always consumed), and `RuntimeConfig`
holds the latest copy and tells listeners when it changes. Adding a new kind
of subentry is adding a builder to `_SUBENTRY_BUILDERS` below; nothing else in
the integration has to know where the config came from.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Mapping
from datetime import date, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.util import dt as dt_util
from homeassistant.util import slugify

from .auto_level import LEVEL_OPTIONS
from .channels import CHANNELS
from .const import (
    BOILER_DEMAND_STRATEGIES,
    BOILER_PROTOCOLS,
    DEFAULT_BOILER,
    DEFAULT_CEILING_HEIGHT,
    DEFAULT_GENERAL,
    MODE_AUTO,
    OPT_BOILER,
    OPT_GENERAL,
    PRICE_SOURCES,
    RADIATOR_HISTORIES,
    RADIATOR_HISTORY_UNKNOWN,
    ROOM_MODES,
    ROOM_VALVE_OVERRIDES,
    SOURCE_ENERGY,
    SOURCE_MANUAL,
    SUBENTRY_COMPRESSOR_GROUP,
    SUBENTRY_ROOM,
    THERMOSTAT_SOURCE_VIRTUAL,
    THERMOSTAT_SOURCES,
    VALVE_CONTROLS,
    FULL_BLAST_MANUAL_RADIATOR,
    VALVE_IDLE_MODES,
    VALVE_IDLE_STANDBY,
    virtual_thermostat_entity_id,
)
from .room_mode import room_off_mode

_LOGGER = logging.getLogger(__name__)

type ConfigListener = Callable[[dict[str, Any]], None]


# -- Value coercion ---------------------------------------------------------


def as_entity(value: Any) -> str | None:
    """Normalise an entity id field. An empty string means 'not configured'."""
    if not isinstance(value, str):
        return None
    return value.strip() or None


def as_entity_list(value: Any) -> list[str]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, Iterable):
        return []
    out: list[str] = []
    for item in value:
        if (entity := as_entity(item)) and entity not in out:
            out.append(entity)
    return out


def _occupancy_entity(raw: dict[str, Any]) -> str | None:
    """The room's occupancy entity. Before 0.21 a room listed its sensors
    and CozyNomics combined them; a list of exactly one still reads as that
    entity, a longer one needs a group made in Home Assistant."""
    if entity := as_entity(raw.get("occupancy_entity")):
        return entity
    legacy = as_entity_list(raw.get("occupancy_entities"))
    return legacy[0] if len(legacy) == 1 else None


def as_float(value: Any, fallback: float | None = None) -> float | None:
    if value is None or value == "":
        return fallback
    try:
        return float(value)
    except (TypeError, ValueError):
        return fallback


def as_date(value: Any) -> str | None:
    """A date as an ISO string, or None when empty or not a date."""
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, str) and value:
        try:
            return date.fromisoformat(value[:10]).isoformat()
        except ValueError:
            return None
    return None


def as_int(value: Any, fallback: int | None = None) -> int | None:
    if value is None or value == "":
        return fallback
    try:
        return int(value)
    except (TypeError, ValueError):
        return fallback


def ac_unit_id(climate_entity: str) -> str:
    """AC units are identified by their climate entity, so the same unit
    referenced from a room and from a compressor group is the same object."""
    return f"ac_{slugify(climate_entity)}"


def room_id_for(subentry: ConfigSubentry) -> str:
    """A room keeps the id it was created with (rooms imported from the old
    panel keep their old id, so their entities keep their entity ids)."""
    return subentry.data.get("room_id") or subentry.subentry_id


# -- Sections ---------------------------------------------------------------


def normalise_general(raw: Mapping[str, Any] | None) -> dict[str, Any]:
    general = dict(DEFAULT_GENERAL)
    raw = raw or {}

    for fuel in ("gas", "electricity"):
        usage_entity = as_entity(raw.get(f"{fuel}_usage_entity"))
        general[f"{fuel}_usage_entity"] = usage_entity
        # No explicit meter means: read it from the Energy dashboard.
        general[f"{fuel}_usage_source"] = SOURCE_MANUAL if usage_entity else SOURCE_ENERGY
        price_source = raw.get(f"{fuel}_price_source")
        general[f"{fuel}_price_source"] = (
            price_source if price_source in PRICE_SOURCES else DEFAULT_GENERAL[f"{fuel}_price_source"]
        )
        general[f"{fuel}_price_entity"] = as_entity(raw.get(f"{fuel}_price_entity"))
        general[f"{fuel}_static_price"] = as_float(raw.get(f"{fuel}_static_price"))

    general["gas_heating_entity"] = as_entity(raw.get("gas_heating_entity"))
    general["outside_temp_entity"] = as_entity(raw.get("outside_temp_entity"))
    general["weather_entity"] = as_entity(raw.get("weather_entity"))
    general["solar_entities"] = as_entity_list(raw.get("solar_entities"))
    general["cloud_cover_entity"] = as_entity(raw.get("cloud_cover_entity"))
    chosen = raw.get("solar_forecast_models")
    general["solar_forecast_models"] = None if chosen is None else [str(m) for m in chosen if m]
    general["default_comfort_band"] = as_float(
        raw.get("default_comfort_band"), DEFAULT_GENERAL["default_comfort_band"]
    )
    general["default_window_override_minutes"] = as_int(
        raw.get("default_window_override_minutes"),
        DEFAULT_GENERAL["default_window_override_minutes"],
    )
    for key in (
        "default_window_open_delay",
        "default_window_close_delay",
        "default_window_drop_rate",
        "default_window_drop_min",
        "default_window_drop_max_minutes",
        "sensor_max_age_minutes",
        "heating_check_minutes",
        "heating_check_rise",
        "ac_hold_release",
        "ac_off_confirm_seconds",
        "override_window_hours",
        "wake_room_min_change",
        "frost_recovery",
        "frost_join_margin",
        "frost_emergency_below",
        "frost_first_temp",
        "frost_first_hours",
        "heat_source_floor",
        "full_blast_heat_above",
        "full_blast_heat_until",
        "full_blast_cool_below",
        "full_blast_cool_until",
    ):
        general[key] = as_float(raw.get(key), DEFAULT_GENERAL[key])
    names = [str(n).strip() for n in raw.get("schedule_presets") or [] if str(n).strip()]
    # Missing or None (a form that never showed the field) follows the
    # defaults; an empty list the user saved means no presets.
    general["schedule_presets"] = (
        list(dict.fromkeys(names))
        if raw.get("schedule_presets") is not None
        else list(DEFAULT_GENERAL["schedule_presets"])
    )
    general["schedule_pause_entities"] = as_entity_list(raw.get("schedule_pause_entities"))
    for key in LEVEL_OPTIONS:
        value = str(raw.get(key) or "").strip()
        general[key] = value or DEFAULT_GENERAL[key]
    general["night_quiet_ac"] = bool(raw.get("night_quiet_ac", DEFAULT_GENERAL["night_quiet_ac"]))
    general["full_blast_device_until"] = bool(
        raw.get("full_blast_device_until", DEFAULT_GENERAL["full_blast_device_until"])
    )
    general["night_quiet_ac_margin"] = as_float(
        raw.get("night_quiet_ac_margin"), DEFAULT_GENERAL["night_quiet_ac_margin"]
    )
    general["night_entity"] = as_entity(raw.get("night_entity"))
    for key in (
        "default_occupancy_setback_heat",
        "default_occupancy_setback_cool",
    ):
        general[key] = as_float(raw.get(key), DEFAULT_GENERAL[key])
    general["data_trusted_from"] = as_date(raw.get("data_trusted_from"))
    general["learning_days"] = as_int(raw.get("learning_days"), DEFAULT_GENERAL["learning_days"])
    # Starting estimates per heat channel (channels.py); None: the textbook.
    for c in CHANNELS:
        value = as_float(raw.get(c.option))
        general[c.option] = value if value and value > 0 else None
    return general


def default_trusted_from(entry: ConfigEntry) -> str:
    """The first local midnight after the entry was created: from then on,
    whatever CozyNomics was set up with has been recorded for whole days."""
    created = dt_util.as_local(getattr(entry, "created_at", None) or dt_util.now())
    return (created.date() + timedelta(days=1)).isoformat()


def normalise_boiler(raw: Mapping[str, Any] | None) -> dict[str, Any]:
    """The house's boiler: a single appliance, protocol-agnostic.

    Every protocol stores the same shape (one control entity plus optional
    telemetry); `protocol` only decides which optional fields are worth
    asking for. A boiler-less (AC-only) home is valid: `enabled` stays False.
    """
    boiler = dict(DEFAULT_BOILER)
    raw = raw or {}
    boiler["enabled"] = bool(raw.get("enabled", False))
    protocol = raw.get("protocol")
    boiler["protocol"] = protocol if protocol in BOILER_PROTOCOLS else DEFAULT_BOILER["protocol"]
    boiler["name"] = (raw.get("name") or "").strip() or DEFAULT_BOILER["name"]
    strategy = raw.get("demand_strategy")
    boiler["demand_strategy"] = (
        strategy if strategy in BOILER_DEMAND_STRATEGIES else DEFAULT_BOILER["demand_strategy"]
    )
    for key in (
        "standby_setpoint",
        "demand_offset",
        "max_setpoint",
        "valve_standby_temp",
        "valve_full_open_below",
        "valve_min_opening",
        "valve_max_opening",
        "valve_coast_minutes",
        "flow_setpoint",
        "night_flow_setpoint",
        "full_blast_flow_setpoint",
        "frost_flow_setpoint",
        "frost_flow_setpoint_cold",
        "min_on_minutes",
        "min_off_minutes",
        "flow_refresh_seconds",
        "boiler_headroom",
        "boiler_headroom_minutes",
        "thermostat_hold_margin",
        "thermostat_hold_max",
    ):
        boiler[key] = as_float(raw.get(key), DEFAULT_BOILER[key])
    boiler["other_radiator_volume"] = as_float(raw.get("other_radiator_volume"), 0.0)
    boiler["boiler_off_above"] = as_float(raw.get("boiler_off_above"))
    boiler["manual_warm_enough"] = as_float(
        raw.get("manual_warm_enough"), DEFAULT_BOILER["manual_warm_enough"]
    )
    boiler["valve_max_opening_night"] = as_float(raw.get("valve_max_opening_night"))
    boiler["full_blast_spare_rooms"] = bool(
        raw.get("full_blast_spare_rooms", DEFAULT_BOILER["full_blast_spare_rooms"])
    )
    manual = raw.get("full_blast_manual_radiator")
    boiler["full_blast_manual_radiator"] = (
        manual if manual in FULL_BLAST_MANUAL_RADIATOR
        else DEFAULT_BOILER["full_blast_manual_radiator"]
    )
    # Called `away_setpoint` before 0.20, when Away lowered it too.
    boiler["lowered_setpoint"] = as_float(raw.get("lowered_setpoint", raw.get("away_setpoint")))
    control = raw.get("valve_control")
    boiler["valve_control"] = control if control in VALVE_CONTROLS else DEFAULT_BOILER["valve_control"]
    for key in (
        "climate_entity",
        "thermostat_calibration_entity",
        "flow_entity",
        "flame_entity",
        "water_temp_entity",
        "return_temp_entity",
        "modulation_entity",
        "dhw_entity",
    ):
        boiler[key] = as_entity(raw.get(key))
    return boiler


# -- Subentries -------------------------------------------------------------


def normalise_room(room_id: str, raw: Mapping[str, Any]) -> dict[str, Any] | None:
    """One room, as stored in a `room` subentry. AC units are referenced by
    their climate entity; `build_config` resolves those to unit ids."""
    name = (raw.get("name") or "").strip()
    if not name:
        return None

    mode = raw.get("mode")
    if mode not in ROOM_MODES:
        mode = MODE_AUTO

    # A room's thermostat is an entity the user already has, or one
    # CozyNomics generates itself. Either way `thermostat_entity` ends up
    # holding the entity_id the rest of the integration reads.
    thermostat_source = raw.get("thermostat_source")
    if thermostat_source not in THERMOSTAT_SOURCES:
        thermostat_source = THERMOSTAT_SOURCE_VIRTUAL
    thermostat_entity = (
        virtual_thermostat_entity_id(room_id)
        if thermostat_source == THERMOSTAT_SOURCE_VIRTUAL
        else as_entity(raw.get("thermostat_entity"))
    )

    return {
        "id": room_id,
        "name": name,
        # A room may span several HA areas (open-plan kitchen/living), or none.
        "areas": [a for a in raw.get("areas", []) if isinstance(a, str) and a],
        "mode": mode,
        "thermostat_source": thermostat_source,
        "thermostat_entity": thermostat_entity,
        # A physical thermostat that shows and sets the setpoint of a room
        # with a virtual thermostat (linked_thermostat.py).
        "linked_thermostat": (
            linked
            if thermostat_source == THERMOSTAT_SOURCE_VIRTUAL
            and (linked := as_entity(raw.get("linked_thermostat"))) != thermostat_entity
            else None
        ),
        **temperature_sources(raw),
        "window_entities": as_entity_list(raw.get("window_entities")),
        "radiator_entities": as_entity_list(raw.get("radiator_entities")),
        # A radiator CozyNomics can't control: a person opens it by hand.
        "manual_radiator": bool(raw.get("manual_radiator", False)),
        # Feed the room's temperature sensor to radiator valves that accept an
        # external reading, so they regulate on the room, not the radiator.
        "feed_valve_temperature": bool(raw.get("feed_valve_temperature", False)),
        # None follows the house-wide `valve_control` of the boiler settings.
        "valve_control": (
            raw.get("valve_control") if raw.get("valve_control") in VALVE_CONTROLS else None
        ),
        # None follows the boiler's `full_blast_manual_radiator`.
        "full_blast_manual_radiator": (
            raw.get("full_blast_manual_radiator")
            if raw.get("full_blast_manual_radiator") in FULL_BLAST_MANUAL_RADIATOR
            else None
        ),
        "ac_entities": as_entity_list(raw.get("ac_entities")),
        # The rooms whose warmth reaches this one (heat_yield.py); none means
        # the rest of the house as a whole.
        "neighbours": [n for n in raw.get("neighbours") or [] if isinstance(n, str) and n],
        # Rooms right above or below it; assumed to pass little warmth.
        "neighbours_above_below": [
            n for n in raw.get("neighbours_above_below") or [] if isinstance(n, str) and n
        ],
        # A sensor that metered this room's AC before CozyNomics did, and
        # what its radiator did then (heat_yield.py).
        "ac_energy_history_entity": as_entity(raw.get("ac_energy_history_entity")),
        "radiator_history": (
            raw.get("radiator_history")
            if raw.get("radiator_history") in RADIATOR_HISTORIES
            else RADIATOR_HISTORY_UNKNOWN
        ),
        # Electric space heaters: climate entities, or switches (heaters.py).
        "heater_entities": as_entity_list(raw.get("heater_entities")),
        # Their combined rated power in W, for the cost model; None = unknown.
        "heater_power": as_float(raw.get("heater_power")),
        # None means "inherit the house-wide default".
        "comfort_band": as_float(raw.get("comfort_band")),
        "window_override_minutes": as_int(raw.get("window_override_minutes")),
        # None follows the house default (see windows.WindowSettings).
        "window_open_delay": as_float(raw.get("window_open_delay")),
        "window_close_delay": as_float(raw.get("window_close_delay")),
        "window_drop_detection": bool(raw.get("window_drop_detection", False)),
        # On while someone is in the room (occupancy.py); the setbacks None
        # follow the house.
        "occupancy_entity": _occupancy_entity(raw),
        "occupancy_setback_heat": as_float(raw.get("occupancy_setback_heat")),
        "occupancy_setback_cool": as_float(raw.get("occupancy_setback_cool")),
        # Sensors that say hot water is warming the room (a shower detected
        # from humidity): a drop then is steam clearing, not a window.
        "hot_water_entities": as_entity_list(raw.get("hot_water_entities")),
        # What Off on the room's thermostat means (room_mode.py).
        "off_mode": room_off_mode(raw),
        "valve_idle": (
            raw.get("valve_idle")
            if raw.get("valve_idle") in VALVE_IDLE_MODES
            else VALVE_IDLE_STANDBY
        ),
        # Manual radiators only; None follows the boiler's `boiler_off_above`.
        "boiler_off_above": as_float(raw.get("boiler_off_above")),
        # Manual radiators only; None follows the boiler's `manual_warm_enough`.
        "manual_warm_enough": as_float(raw.get("manual_warm_enough")),
        # Manual radiators only; None follows the boiler's `boiler_headroom`.
        "boiler_headroom": as_float(raw.get("boiler_headroom")),
        # None follows the house-wide `override_window_hours`.
        "override_window_hours": as_float(raw.get("override_window_hours")),
        # None follows the house-wide `frost_first_hours` (room_mode.py).
        "frost_first_hours": as_float(raw.get("frost_first_hours")),
        # None follows the boiler's setting of the same name.
        **{key: as_float(raw.get(key)) for key in ROOM_VALVE_OVERRIDES},
        **room_size(raw),
    }


def with_room_overrides(boiler: Mapping[str, Any], room: Mapping[str, Any]) -> dict[str, Any]:
    """The boiler settings as one room sees them: its own valve settings
    (`ROOM_VALVE_OVERRIDES`) where it has them, the boiler's otherwise."""
    merged = dict(boiler)
    for key in ROOM_VALVE_OVERRIDES:
        if room.get(key) is not None:
            merged[key] = room[key]
    return merged


def temperature_sources(raw: Mapping[str, Any]) -> dict[str, Any]:
    """Every reading the room's temperature is blended from (see roomtemp.py).

    Rooms from before 0.3.1 had one `current_temp_entity`; it becomes the
    only source. `current_temp_entity` stays as the room's main sensor: the
    first source that counts.
    """
    entities = as_entity_list(raw.get("temperature_entities"))
    if not entities and (single := as_entity(raw.get("current_temp_entity"))):
        entities = [single]
    calibration = raw.get("temperature_calibration") or {}
    sources = [
        {
            "entity": entity_id,
            "weight": as_float((calibration.get(entity_id) or {}).get("weight"), 100.0),
            "offset": as_float((calibration.get(entity_id) or {}).get("offset"), 0.0),
        }
        for entity_id in entities
    ]
    main = next((s["entity"] for s in sources if s["weight"] > 0), None)
    return {"temperature_sources": sources, "current_temp_entity": main}


def room_size(raw: Mapping[str, Any]) -> dict[str, float | None]:
    """How big a room is: what it takes to warm it up or cool it down.

    Floor area is what people know (it's on every floor plan); the volume
    of air is what heating and cooling actually work on. Without a ceiling
    height the volume assumes `DEFAULT_CEILING_HEIGHT`.
    """
    area = as_float(raw.get("floor_area"))
    height = as_float(raw.get("ceiling_height"))
    volume = round(area * (height or DEFAULT_CEILING_HEIGHT), 2) if area else None
    return {"floor_area": area, "ceiling_height": height, "volume": volume}


def normalise_group(group_id: str, raw: Mapping[str, Any]) -> dict[str, Any] | None:
    """AC indoor units that physically share one outdoor unit. Heat/cool
    capability and outdoor power metering belong to the group."""
    name = (raw.get("name") or "").strip()
    if not name:
        return None
    return {
        "id": group_id,
        "name": name,
        "ac_entities": as_entity_list(raw.get("ac_entities")),
        "power_entity": as_entity(raw.get("power_entity")),
        "can_heat": bool(raw.get("can_heat", True)),
        "can_cool": bool(raw.get("can_cool", True)),
        "implicit": False,
    }


def _room_builder(subentry: ConfigSubentry, config: dict[str, Any]) -> None:
    if room := normalise_room(room_id_for(subentry), subentry.data):
        config["rooms"].append(room)


def _group_builder(subentry: ConfigSubentry, config: dict[str, Any]) -> None:
    if group := normalise_group(subentry.subentry_id, subentry.data):
        config["compressor_groups"].append(group)


_SUBENTRY_BUILDERS: dict[str, Callable[[ConfigSubentry, dict[str, Any]], None]] = {
    SUBENTRY_ROOM: _room_builder,
    SUBENTRY_COMPRESSOR_GROUP: _group_builder,
}


def _resolve_ac_units(config: dict[str, Any]) -> None:
    """Derive the AC unit list from the climate entities rooms and groups
    reference. Every unit belongs to exactly one compressor group; a unit no
    group claims gets a private ("implicit") one, so capability always lives
    in one place and nothing downstream has to special-case "no group"."""
    groups: list[dict[str, Any]] = config["compressor_groups"]
    group_for_entity: dict[str, str] = {}
    for group in groups:
        for entity_id in group["ac_entities"]:
            if entity_id in group_for_entity:
                _LOGGER.warning(
                    "%s is in more than one compressor group; using the first", entity_id
                )
                continue
            group_for_entity[entity_id] = group["id"]

    units: dict[str, dict[str, Any]] = {}
    referenced = [e for room in config["rooms"] for e in room["ac_entities"]]
    referenced += [e for group in groups for e in group["ac_entities"]]
    for entity_id in referenced:
        unit_id = ac_unit_id(entity_id)
        if unit_id in units:
            continue
        group_id = group_for_entity.get(entity_id)
        if group_id is None:
            group_id = f"{unit_id}_own"
            groups.append(
                {
                    "id": group_id,
                    "name": f"{entity_id} (own outdoor unit)",
                    "ac_entities": [entity_id],
                    "power_entity": None,
                    "can_heat": True,
                    "can_cool": True,
                    "implicit": True,
                }
            )
        units[unit_id] = {
            "id": unit_id,
            "name": entity_id,
            "climate_entity": entity_id,
            "group_id": group_id,
        }

    config["ac_units"] = list(units.values())
    for room in config["rooms"]:
        room["ac_unit_ids"] = [ac_unit_id(e) for e in room["ac_entities"]]


def build_config(entry: ConfigEntry) -> dict[str, Any]:
    """Flatten a config entry and its subentries into the coordinator's config."""
    config: dict[str, Any] = {
        "general": normalise_general(entry.options.get(OPT_GENERAL)),
        "boiler": normalise_boiler(entry.options.get(OPT_BOILER)),
        "rooms": [],
        "compressor_groups": [],
        "ac_units": [],
    }
    for subentry in entry.subentries.values():
        if builder := _SUBENTRY_BUILDERS.get(subentry.subentry_type):
            builder(subentry, config)
        else:
            _LOGGER.debug("Ignoring unknown subentry type %s", subentry.subentry_type)
    _resolve_ac_units(config)
    for room in config["rooms"]:
        room["sensor_max_age_minutes"] = config["general"]["sensor_max_age_minutes"]
    if config["general"]["data_trusted_from"] is None:
        config["general"]["data_trusted_from"] = default_trusted_from(entry)
    return config


class RuntimeConfig:
    """Holds the latest built config and notifies listeners when it changes."""

    def __init__(self, entry: ConfigEntry) -> None:
        self._data = build_config(entry)
        self._listeners: list[ConfigListener] = []

    @property
    def data(self) -> dict[str, Any]:
        return self._data

    def refresh(self, entry: ConfigEntry) -> None:
        new = build_config(entry)
        if new == self._data:
            return
        self._data = new
        for listener in list(self._listeners):
            try:
                listener(self._data)
            except Exception:  # a bad listener must not block the others
                _LOGGER.exception("Config listener raised")

    def add_listener(self, listener: ConfigListener) -> Callable[[], None]:
        self._listeners.append(listener)
        return lambda: self.remove_listener(listener)

    def remove_listener(self, listener: ConfigListener) -> None:
        if listener in self._listeners:
            self._listeners.remove(listener)

