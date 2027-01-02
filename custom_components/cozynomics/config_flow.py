"""Config, options and subentry flows.

  * The config flow adds CozyNomics once and asks for the house-wide basics.
  * The options flow edits house-wide settings: energy and prices, and the boiler.
  * Rooms and compressor groups are config subentries, added and edited from
    the integration's page under Settings > Devices & services.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentryFlow,
    OptionsFlow,
    SubentryFlowResult,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.data_entry_flow import section
from homeassistant.helpers import selector
from homeassistant.util import slugify

from .auto_level import LEVEL_SETTINGS, STEPS, level_option
from . import discovery, roomtemp
from .channels import CHANNELS
from .config_model import room_id_for
from .const import (
    BOILER_DEMAND_FLOW_SETPOINT,
    BOILER_DEMAND_STRATEGIES,
    BOILER_PROTOCOLS,
    DEFAULT_BOILER,
    DEFAULT_GENERAL,
    DOMAIN,
    MODE_AUTO,
    NAME,
    NEIGHBOUR_OPTIONS,
    OPT_BOILER,
    OPT_GENERAL,
    PRICE_SOURCE_ENTITY,
    PRICE_SOURCE_NONE,
    PRICE_SOURCE_STATIC,
    PRICE_SOURCES,
    RADIATOR_HISTORIES,
    RADIATOR_HISTORY_UNKNOWN,
    ROOM_MODES,
    SUBENTRY_COMPRESSOR_GROUP,
    SUBENTRY_ROOM,
    THERMOSTAT_SOURCE_EXISTING,
    THERMOSTAT_SOURCE_VIRTUAL,
    THERMOSTAT_SOURCES,
    VALVE_CONTROL_INHERIT,
    VALVE_CONTROLS,
    FULL_BLAST_MANUAL_RADIATOR,
    VALVE_IDLE_MODES,
    VALVE_IDLE_STANDBY,
)
from .flags import FLAG_DOMAINS
from .flow_fields import (
    AREAS,
    DATE,
    LEVEL_SETTING_CHOICES,
    POWER_SENSOR,
    TEMPERATURE_SENSOR,
    TEXT,
    TEXT_LIST,
    TOGGLE,
    WINDOW_SENSORS,
    Field,
    Section,
    build_schema,
    choice,
    entity,
    number,
    read_input,
)
from .forecast_record import DEFAULT_MODELS as DEFAULT_FORECAST_MODELS
from .forecast_record import OPEN_METEO_MODELS
from .migration import CONFIG_ENTRY_VERSION
from .room_mode import DEFAULT_OFF_MODE, OFF_ROOM_MODES

# Suggestions below this score are too much of a guess to pre-fill.
_SUGGESTION_MIN_SCORE = 80

# -- House-wide settings ----------------------------------------------------

_FUELS = ("gas", "electricity")
_FUEL_USAGE_SELECTORS = {
    "gas": entity("sensor", device_class="gas"),
    "electricity": entity("sensor", device_class="energy"),
}

GENERAL_SECTIONS = (
    Section("gas", collapsed=False),
    Section("electricity", collapsed=False),
    Section("defaults"),
    Section("windows"),
    Section("night"),
    Section("occupancy"),
    Section("solar"),
    Section("history"),
    Section("estimates"),
)
GENERAL_FIELDS: tuple[Field, ...] = (
    Field("outside_temp_entity", TEMPERATURE_SENSOR),
    Field("weather_entity", entity("weather")),
    *(
        field
        for fuel in _FUELS
        for field in (
            Field(f"{fuel}_usage_entity", _FUEL_USAGE_SELECTORS[fuel], section=fuel),
            Field(
                f"{fuel}_price_source",
                choice(PRICE_SOURCES, "price_source"),
                section=fuel,
                required=True,
                default=PRICE_SOURCE_NONE,
            ),
            Field(f"{fuel}_price_entity", entity(["sensor", "input_number", "number"]), section=fuel),
            Field(f"{fuel}_static_price", number(0, 100, "any"), section=fuel),
        )
    ),
    Field("gas_heating_entity", _FUEL_USAGE_SELECTORS["gas"], section="gas"),
    Field("default_comfort_band", number(0.1, 3, 0.1, "°C"), section="defaults",
          default=DEFAULT_GENERAL["default_comfort_band"]),
    Field("ac_hold_release", number(0.5, 5, 0.5, "°C"), section="defaults",
          default=DEFAULT_GENERAL["ac_hold_release"]),
    Field("ac_off_confirm_seconds", number(0, 600, 10, "s"), section="defaults",
          default=DEFAULT_GENERAL["ac_off_confirm_seconds"]),
    Field("default_window_override_minutes", number(0, 1440, 1, "min"), section="defaults",
          default=DEFAULT_GENERAL["default_window_override_minutes"]),
    Field("sensor_max_age_minutes", number(0, 1440, 5, "min"), section="defaults",
          default=DEFAULT_GENERAL["sensor_max_age_minutes"]),
    Field("heating_check_minutes", number(0, 480, 5, "min"), section="defaults",
          default=DEFAULT_GENERAL["heating_check_minutes"]),
    Field("heating_check_rise", number(0.1, 3, 0.1, "°C"), section="defaults",
          default=DEFAULT_GENERAL["heating_check_rise"]),
    Field("override_window_hours", number(0, 24, 0.25, "h"), section="defaults",
          default=DEFAULT_GENERAL["override_window_hours"]),
    Field("wake_room_min_change", number(0, 10, 0.5, "°C"), section="defaults",
          default=DEFAULT_GENERAL["wake_room_min_change"]),
    Field("frost_recovery", number(0.5, 10, 0.5, "°C"), section="defaults",
          default=DEFAULT_GENERAL["frost_recovery"]),
    Field("frost_join_margin", number(0, 5, 0.5, "°C"), section="defaults",
          default=DEFAULT_GENERAL["frost_join_margin"]),
    Field("frost_emergency_below", number(-10, 10, 0.5, "°C"), section="defaults",
          default=DEFAULT_GENERAL["frost_emergency_below"]),
    Field("frost_first_temp", number(4, 20, 0.5, "°C"), section="defaults",
          default=DEFAULT_GENERAL["frost_first_temp"]),
    Field("frost_first_hours", number(0, 336, 1, "h"), section="defaults",
          default=DEFAULT_GENERAL["frost_first_hours"]),
    Field("heat_source_floor", number(5, 25, 0.5, "°C"), section="defaults",
          default=DEFAULT_GENERAL["heat_source_floor"]),
    Field("ac_only_no_heat_alert_minutes", number(0, 240, 5, "min"), section="defaults",
          default=DEFAULT_GENERAL["ac_only_no_heat_alert_minutes"]),
    Field("schedule_presets", TEXT_LIST, section="defaults",
          default=DEFAULT_GENERAL["schedule_presets"]),
    *(
        Field(key, number(10, 35, 0.5, "°C"), section="defaults", default=DEFAULT_GENERAL[key])
        for key in (
            "full_blast_heat_above",
            "full_blast_heat_until",
            "full_blast_cool_below",
            "full_blast_cool_until",
        )
    ),
    Field("full_blast_device_until", TOGGLE, section="defaults", required=True,
          default=DEFAULT_GENERAL["full_blast_device_until"]),
    Field("schedule_pause_entities", entity(FLAG_DOMAINS, multiple=True), section="defaults"),
    *(
        Field(
            level_option(key, step),
            LEVEL_SETTING_CHOICES[key],
            section="defaults",
            required=True,
            default=DEFAULT_GENERAL[level_option(key, step)],
        )
        for key in LEVEL_SETTINGS
        for step in STEPS
    ),
    Field("default_window_open_delay", number(0, 3600, 5, "s"), section="windows",
          default=DEFAULT_GENERAL["default_window_open_delay"]),
    Field("default_window_close_delay", number(0, 3600, 5, "s"), section="windows",
          default=DEFAULT_GENERAL["default_window_close_delay"]),
    Field("default_window_drop_rate", number(0.5, 20, 0.5, "°C/h"), section="windows",
          default=DEFAULT_GENERAL["default_window_drop_rate"]),
    Field("default_window_drop_min", number(0.2, 5, 0.1, "°C"), section="windows",
          default=DEFAULT_GENERAL["default_window_drop_min"]),
    Field("default_window_drop_max_minutes", number(5, 240, 5, "min"), section="windows",
          default=DEFAULT_GENERAL["default_window_drop_max_minutes"]),
    Field("night_entity", entity(FLAG_DOMAINS), section="night"),
    Field("night_quiet_ac", TOGGLE, section="night", required=True,
          default=DEFAULT_GENERAL["night_quiet_ac"]),
    Field("night_quiet_ac_margin", number(0.5, 5, 0.5, "°C"), section="night",
          default=DEFAULT_GENERAL["night_quiet_ac_margin"]),
    Field("default_occupancy_setback_heat", number(5, 30, 0.5, "°C"), section="occupancy",
          default=DEFAULT_GENERAL["default_occupancy_setback_heat"]),
    Field("default_occupancy_setback_cool", number(16, 35, 0.5, "°C"), section="occupancy",
          default=DEFAULT_GENERAL["default_occupancy_setback_cool"]),
    Field("solar_entities", entity("sensor", device_class=["power", "energy"], multiple=True), section="solar"),
    Field("solar_forecast_models", choice(list(OPEN_METEO_MODELS), "solar_forecast_model", multiple=True),
          section="solar", default=DEFAULT_FORECAST_MODELS),
    Field("cloud_cover_entity", entity("sensor"), section="solar"),
    Field("data_trusted_from", DATE, section="history"),
    Field("learning_days", number(0, 1095, 1, "d"), section="history",
          default=DEFAULT_GENERAL["learning_days"]),
    # Starting estimates, one per heat channel (channels.py); empty uses the
    # textbook value shown in the description.
    *(
        Field(c.option, number(0.1, 1000, 0.1, f"°C·h/{c.unit}"), section="estimates")
        for c in CHANNELS
    ),
)

BOILER_SECTIONS = (Section("demand"), Section("telemetry"))
BOILER_FIELDS: tuple[Field, ...] = (
    Field("enabled", TOGGLE, required=True, default=False),
    Field("name", TEXT, default=DEFAULT_BOILER["name"]),
    Field("protocol", choice(BOILER_PROTOCOLS, "boiler_protocol"), required=True,
          default=DEFAULT_BOILER["protocol"]),
    Field("climate_entity", entity("climate")),
    Field("demand_strategy", choice(BOILER_DEMAND_STRATEGIES, "boiler_demand_strategy"),
          required=True, default=DEFAULT_BOILER["demand_strategy"]),
    Field("standby_setpoint", number(5, 30, 0.5, "°C"), section="demand"),
    *(
        Field(key, number(*limits, "°C"), section="demand", required=True,
              default=DEFAULT_BOILER[key])
        for key, limits in (
            ("demand_offset", (0.5, 5, 0.5)),
            ("max_setpoint", (10, 30, 0.5)),
            ("valve_standby_temp", (4, 25, 0.5)),
        )
    ),
    Field("valve_control", choice(VALVE_CONTROLS, "valve_control"), section="demand",
          required=True, default=DEFAULT_BOILER["valve_control"]),
    Field("valve_full_open_below", number(0.2, 5, 0.1, "°C"), section="demand",
          required=True, default=DEFAULT_BOILER["valve_full_open_below"]),
    Field("valve_min_opening", number(0, 100, 5, "%"), section="demand",
          required=True, default=DEFAULT_BOILER["valve_min_opening"]),
    Field("valve_max_opening", number(5, 100, 5, "%"), section="demand",
          required=True, default=DEFAULT_BOILER["valve_max_opening"]),
    Field("valve_max_opening_night", number(5, 100, 5, "%"), section="demand"),
    Field("valve_coast_minutes", number(0, 120, 5, "min"), section="demand",
          required=True, default=DEFAULT_BOILER["valve_coast_minutes"]),
    Field("other_radiator_volume", number(0, 2000, 1, "m³"), section="demand"),
    Field("flow_entity", entity(["number", "input_number"]), section="demand"),
    Field("flow_setpoint", number(20, 90, 1, "°C"), section="demand", required=True,
          default=DEFAULT_BOILER["flow_setpoint"]),
    Field("night_flow_setpoint", number(20, 90, 1, "°C"), section="demand", required=True,
          default=DEFAULT_BOILER["night_flow_setpoint"]),
    Field("full_blast_flow_setpoint", number(20, 90, 1, "°C"), section="demand", required=True,
          default=DEFAULT_BOILER["full_blast_flow_setpoint"]),
    Field("full_blast_spare_rooms", TOGGLE, section="demand", required=True,
          default=DEFAULT_BOILER["full_blast_spare_rooms"]),
    Field("full_blast_manual_radiator",
          choice(FULL_BLAST_MANUAL_RADIATOR, "full_blast_manual_radiator"), section="demand",
          required=True, default=DEFAULT_BOILER["full_blast_manual_radiator"]),
    Field("frost_flow_setpoint", number(20, 90, 1, "°C"), section="demand", required=True,
          default=DEFAULT_BOILER["frost_flow_setpoint"]),
    Field("frost_flow_setpoint_cold", number(20, 90, 1, "°C"), section="demand", required=True,
          default=DEFAULT_BOILER["frost_flow_setpoint_cold"]),
    Field("min_on_minutes", number(0, 60, 1, "min"), section="demand", required=True,
          default=DEFAULT_BOILER["min_on_minutes"]),
    Field("min_off_minutes", number(0, 60, 1, "min"), section="demand", required=True,
          default=DEFAULT_BOILER["min_off_minutes"]),
    Field("flow_refresh_seconds", number(30, 3600, 30, "s"), section="demand", required=True,
          default=DEFAULT_BOILER["flow_refresh_seconds"]),
    Field("boiler_off_above", number(10, 30, 0.5, "°C"), section="demand"),
    Field("manual_warm_enough", number(10, 30, 0.5, "°C"), section="demand", required=True,
          default=DEFAULT_BOILER["manual_warm_enough"]),
    Field("boiler_headroom", number(0, 5, 0.5, "°C"), section="demand", required=True,
          default=DEFAULT_BOILER["boiler_headroom"]),
    Field("boiler_headroom_minutes", number(0, 360, 15, "min"), section="demand", required=True,
          default=DEFAULT_BOILER["boiler_headroom_minutes"]),
    Field("thermostat_calibration_entity", entity(["number", "input_number"]), section="demand"),
    Field("thermostat_hold_margin", number(0.1, 3, 0.1, "°C"), section="demand", required=True,
          default=DEFAULT_BOILER["thermostat_hold_margin"]),
    Field("thermostat_hold_max", number(0.5, 10, 0.5, "°C"), section="demand", required=True,
          default=DEFAULT_BOILER["thermostat_hold_max"]),
    Field("flame_entity", entity("binary_sensor"), section="telemetry"),
    Field("water_temp_entity", TEMPERATURE_SENSOR, section="telemetry"),
    Field("return_temp_entity", TEMPERATURE_SENSOR, section="telemetry"),
    Field("modulation_entity", entity(["sensor", "number"]), section="telemetry"),
    Field("dhw_entity", entity(["water_heater", "sensor", "binary_sensor"]), section="telemetry"),
)

_BOILER_SUGGESTION_ROLES = {
    "climate_entity": discovery.ROLE_BOILER_CLIMATE,
    "flame_entity": discovery.ROLE_BOILER_FLAME,
    "water_temp_entity": discovery.ROLE_BOILER_WATER_TEMP,
    "return_temp_entity": discovery.ROLE_BOILER_RETURN_TEMP,
    "modulation_entity": discovery.ROLE_BOILER_MODULATION,
    "dhw_entity": discovery.ROLE_BOILER_DHW,
}


def _validate_general(values: Mapping[str, Any]) -> dict[str, str]:
    errors: dict[str, str] = {}
    for fuel in _FUELS:
        source = values.get(f"{fuel}_price_source")
        if source == PRICE_SOURCE_ENTITY and not values.get(f"{fuel}_price_entity"):
            errors[fuel] = "price_entity_required"
        elif source == PRICE_SOURCE_STATIC and values.get(f"{fuel}_static_price") is None:
            errors[fuel] = "price_value_required"
    return errors


def _validate_boiler(values: Mapping[str, Any]) -> dict[str, str]:
    if not values.get("enabled"):
        return {}
    if values.get("demand_strategy") == BOILER_DEMAND_FLOW_SETPOINT:
        if not values.get("flow_entity"):
            return {"demand": "flow_entity_required"}
    elif not values.get("climate_entity"):
        return {"climate_entity": "boiler_entity_required"}
    return {}


async def _general_suggestions(hass: HomeAssistant) -> dict[str, Any]:
    """Pre-fill a fresh install from the Energy dashboard and the first weather entity."""
    energy = await discovery.async_energy_defaults(hass)
    values: dict[str, Any] = {}
    for fuel in _FUELS:
        if energy.get(fuel):
            values[f"{fuel}_usage_entity"] = energy[fuel][0]
        if energy.get(f"{fuel}_price_entity"):
            values[f"{fuel}_price_source"] = PRICE_SOURCE_ENTITY
            values[f"{fuel}_price_entity"] = energy[f"{fuel}_price_entity"][0]
        elif energy.get(f"{fuel}_static_price") is not None:
            values[f"{fuel}_price_source"] = PRICE_SOURCE_STATIC
            values[f"{fuel}_static_price"] = energy[f"{fuel}_static_price"]
    if weather := hass.states.async_entity_ids("weather"):
        values["weather_entity"] = sorted(weather)[0]
    return values


def _boiler_suggestions(hass: HomeAssistant) -> dict[str, Any]:
    found = discovery.boiler_suggestions(hass)
    return {
        key: candidates[0]["entity_id"]
        for key, role in _BOILER_SUGGESTION_ROLES.items()
        if (candidates := found.get(role)) and candidates[0]["score"] >= _SUGGESTION_MIN_SCORE
    }


class CozyNomicsConfigFlow(ConfigFlow, domain=DOMAIN):
    """Add CozyNomics. There is one per Home Assistant."""

    VERSION = CONFIG_ENTRY_VERSION

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()

        errors: dict[str, str] = {}
        if user_input is not None:
            values = read_input(GENERAL_FIELDS, user_input)
            if not (errors := _validate_general(values)):
                return self.async_create_entry(
                    title=NAME,
                    data={},
                    options={OPT_GENERAL: values, OPT_BOILER: dict(DEFAULT_BOILER)},
                )
        else:
            values = await _general_suggestions(self.hass)

        return self.async_show_form(
            step_id="user",
            data_schema=build_schema(GENERAL_FIELDS, values, GENERAL_SECTIONS),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return CozyNomicsOptionsFlow()

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls, config_entry: ConfigEntry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        return {
            SUBENTRY_ROOM: RoomSubentryFlow,
            SUBENTRY_COMPRESSOR_GROUP: CompressorGroupSubentryFlow,
        }


class CozyNomicsOptionsFlow(OptionsFlow):
    """House-wide settings, one menu item per options section."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return self.async_show_menu(step_id="init", menu_options=[OPT_GENERAL, OPT_BOILER])

    async def async_step_general(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return await self._async_section_step(
            OPT_GENERAL, GENERAL_FIELDS, GENERAL_SECTIONS, _validate_general, user_input
        )

    async def async_step_boiler(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return await self._async_section_step(
            OPT_BOILER, BOILER_FIELDS, BOILER_SECTIONS, _validate_boiler, user_input
        )

    async def _async_section_step(
        self,
        key: str,
        fields: tuple[Field, ...],
        sections: tuple[Section, ...],
        validate,
        user_input: dict[str, Any] | None,
    ) -> ConfigFlowResult:
        current = dict(self.config_entry.options.get(key) or {})
        errors: dict[str, str] = {}
        if user_input is not None:
            values = read_input(fields, user_input)
            if not (errors := validate(values)):
                return self.async_create_entry(data={**self.config_entry.options, key: values})
        else:
            values = current
            if key == OPT_BOILER and not current.get("climate_entity"):
                values = {**_boiler_suggestions(self.hass), **current}

        return self.async_show_form(
            step_id=key, data_schema=build_schema(fields, values, sections), errors=errors
        )


# -- Subentries -------------------------------------------------------------


class _SubentryFlow(ConfigSubentryFlow):
    """Shared plumbing: one create path and one reconfigure path, both
    collecting into `self._data` over one or more steps."""

    def __init__(self) -> None:
        self._data: dict[str, Any] = {}

    @property
    def _is_reconfigure(self) -> bool:
        return self.source == "reconfigure"

    def _siblings(self) -> list[Any]:
        """Other subentries of the same type (not the one being edited)."""
        own = self._get_reconfigure_subentry().subentry_id if self._is_reconfigure else None
        return [
            sub
            for sub in self._get_entry().subentries.values()
            if sub.subentry_type == self._subentry_type and sub.subentry_id != own
        ]

    def _finish(self, title: str, unique_id: str | None = None) -> SubentryFlowResult:
        data = {key: value for key, value in self._data.items() if value not in (None, "", [])}
        if self._is_reconfigure:
            return self.async_update_and_abort(
                self._get_entry(), self._get_reconfigure_subentry(), title=title, data=data
            )
        return self.async_create_entry(title=title, data=data, unique_id=unique_id)


ROOM_FIELDS: tuple[Field, ...] = (
    Field("name", TEXT, required=True),
    Field("areas", AREAS),
)
ROOM_DEVICE_FIELDS: tuple[Field, ...] = (
    Field("thermostat_source", choice(THERMOSTAT_SOURCES, "thermostat_source"), required=True,
          default=THERMOSTAT_SOURCE_VIRTUAL),
    Field("thermostat_entity", entity(["climate", "number", "input_number"])),
    Field("linked_thermostat", entity("climate")),
    Field("temperature_entities", entity(["sensor", "climate"], multiple=True)),
    Field("window_entities", WINDOW_SENSORS),
    Field("window_drop_detection", TOGGLE, required=True, default=False),
    Field("hot_water_entities", entity("binary_sensor", multiple=True)),
    Field("occupancy_entity", entity(FLAG_DOMAINS)),
    Field("ac_entities", entity("climate", multiple=True)),
    Field("radiator_entities", entity("climate", multiple=True)),
    Field("manual_radiator", TOGGLE, required=True, default=False),
    Field("heater_entities", entity(["climate", "switch", "input_boolean"], multiple=True)),
    Field("mode", choice(ROOM_MODES, "room_mode"), required=True, default=MODE_AUTO),
)
# The room's settings, on a step of their own (open, not tucked away).
ROOM_SETTINGS_SECTIONS = (
    Section("size", collapsed=False),
    Section("advanced", collapsed=False),
    Section("warmth", collapsed=False),
)
ROOM_SETTINGS_FIELDS: tuple[Field, ...] = (
    Field("floor_area", number(1, 500, 0.1, "m²"), section="size"),
    Field("ceiling_height", number(1, 10, 0.01, "m"), section="size"),
    Field("heater_power", number(0, 10000, 50, "W"), section="advanced"),
    Field("comfort_band", number(0.1, 3, 0.1, "°C"), section="advanced"),
    Field("window_override_minutes", number(0, 1440, 1, "min"), section="advanced"),
    Field("window_open_delay", number(0, 3600, 5, "s"), section="advanced"),
    Field("window_close_delay", number(0, 3600, 5, "s"), section="advanced"),
    Field("feed_valve_temperature", TOGGLE, section="advanced", required=True, default=False),
    Field("valve_control", choice([VALVE_CONTROL_INHERIT, *VALVE_CONTROLS], "room_valve_control"),
          section="advanced", required=True, default=VALVE_CONTROL_INHERIT),
    Field("valve_full_open_below", number(0.2, 5, 0.1, "°C"), section="advanced"),
    Field("valve_min_opening", number(0, 100, 5, "%"), section="advanced"),
    Field("valve_max_opening", number(5, 100, 5, "%"), section="advanced"),
    Field("valve_max_opening_night", number(5, 100, 5, "%"), section="advanced"),
    Field("valve_coast_minutes", number(0, 120, 5, "min"), section="advanced"),
    Field("off_mode", choice(list(OFF_ROOM_MODES), "off_mode"), section="advanced",
          required=True, default=DEFAULT_OFF_MODE),
    Field("valve_idle", choice(VALVE_IDLE_MODES, "valve_idle"), section="advanced",
          required=True, default=VALVE_IDLE_STANDBY),
    Field("boiler_off_above", number(10, 30, 0.5, "°C"), section="advanced"),
    Field("manual_warm_enough", number(10, 30, 0.5, "°C"), section="advanced"),
    Field("boiler_headroom", number(0, 5, 0.5, "°C"), section="advanced"),
    Field("full_blast_manual_radiator",
          choice([VALVE_CONTROL_INHERIT, *FULL_BLAST_MANUAL_RADIATOR],
                 "room_full_blast_manual_radiator"),
          section="advanced", required=True, default=VALVE_CONTROL_INHERIT),
    Field("override_window_hours", number(0, 24, 0.25, "h"), section="advanced"),
    Field("frost_first_hours", number(0, 336, 1, "h"), section="advanced"),
    Field("occupancy_setback_heat", number(5, 30, 0.5, "°C"), section="advanced"),
    Field("occupancy_setback_cool", number(16, 35, 0.5, "°C"), section="advanced"),
    Field("ac_energy_history_entity", entity("sensor", device_class="energy"), section="warmth"),
    Field("radiator_history", choice(RADIATOR_HISTORIES, "radiator_history"), section="warmth",
          required=True, default=RADIATOR_HISTORY_UNKNOWN),
)

# Which discovery role pre-fills which room field, and whether it takes
# every confident match or only the best one.
_ROOM_SUGGESTION_ROLES: dict[str, tuple[str, bool]] = {
    "temperature_entities": (discovery.ROLE_CURRENT_TEMP, True),
    "window_entities": (discovery.ROLE_WINDOW, True),
    "ac_entities": (discovery.ROLE_AC, True),
    "radiator_entities": (discovery.ROLE_RADIATOR, True),
}


def _room_suggestions(hass: HomeAssistant, name: str, areas: list[str]) -> dict[str, Any]:
    found = discovery.build_suggestions(hass, name, areas)
    values: dict[str, Any] = {}
    for key, (role, multiple) in _ROOM_SUGGESTION_ROLES.items():
        confident = [
            c["entity_id"]
            for c in found.get(role, [])
            if isinstance(c, dict) and c["score"] >= _SUGGESTION_MIN_SCORE
        ]
        if confident:
            values[key] = confident if multiple else confident[0]
    # An AC is a heat source, not a radiator, even when its name says "heater".
    if values.get("radiator_entities") and values.get("ac_entities"):
        values["radiator_entities"] = [
            e for e in values["radiator_entities"] if e not in values["ac_entities"]
        ]
    return values


class RoomSubentryFlow(_SubentryFlow):
    """Add a room step by step (name and areas, devices pre-filled from those
    areas, sensor weights, settings), or edit one: a menu goes straight to
    the part to change, and saving it is done."""

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        return await self.async_step_room(user_input)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        if not self._data:
            subentry = self._get_reconfigure_subentry()
            self._data = {**subentry.data, "room_id": room_id_for(subentry)}
            # Rooms from before 0.3.1 had a single temperature sensor.
            if not self._data.get("temperature_entities") and self._data.get("current_temp_entity"):
                self._data["temperature_entities"] = [self._data["current_temp_entity"]]
        options = ["room", "devices", "settings"]
        if self._data.get("temperature_entities"):
            options.insert(2, "calibration")
        return self.async_show_menu(
            step_id="reconfigure",
            menu_options=options,
            description_placeholders={"room": self._data.get("name", "")},
        )

    def _next(self) -> bool:
        """Whether this step leads on to another (adding a room) rather than
        saving (editing one part of it)."""
        return not self._is_reconfigure

    async def async_step_room(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            values = read_input(ROOM_FIELDS, user_input)
            values["name"] = (values.get("name") or "").strip()
            taken = {sub.title.casefold() for sub in self._siblings()}
            if not values["name"]:
                errors["name"] = "name_required"
            elif values["name"].casefold() in taken:
                errors["name"] = "name_taken"
            else:
                areas_changed = values.get("areas") != self._data.get("areas")
                self._data.update(values)
                if not self._is_reconfigure or areas_changed:
                    suggestions = _room_suggestions(
                        self.hass, values["name"], values.get("areas") or []
                    )
                    # Never overwrite what the user already picked.
                    for key, value in suggestions.items():
                        self._data.setdefault(key, value)
                return await self.async_step_devices() if self._next() else self._finish_room()

        return self.async_show_form(
            step_id="room",
            data_schema=build_schema(ROOM_FIELDS, user_input or self._data),
            errors=errors,
            last_step=not self._next(),
        )

    async def async_step_devices(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            values = read_input(ROOM_DEVICE_FIELDS, user_input)
            if values["thermostat_source"] == THERMOSTAT_SOURCE_EXISTING and not values.get(
                "thermostat_entity"
            ):
                errors["thermostat_entity"] = "thermostat_required"
            else:
                self._data.update(values)
                self._data.pop("current_temp_entity", None)
                if not self._next():
                    return self._finish_room()
                if self._data.get("temperature_entities"):
                    return await self.async_step_calibration()
                return await self.async_step_settings()

        return self.async_show_form(
            step_id="devices",
            data_schema=build_schema(ROOM_DEVICE_FIELDS, self._data),
            errors=errors,
            description_placeholders={"room": self._data.get("name", "")},
            last_step=not self._next(),
        )

    async def async_step_calibration(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """A weight and an offset for each of the room's temperature sources,
        one section per source (see roomtemp.py)."""
        entities: list[str] = self._data.get("temperature_entities") or []
        current: dict[str, dict[str, float]] = self._data.get("temperature_calibration") or {}
        if user_input is not None:
            self._data["temperature_calibration"] = {
                entity_id: {
                    "weight": float((user_input.get(entity_id) or {}).get("weight", 100)),
                    "offset": float((user_input.get(entity_id) or {}).get("offset", 0)),
                    "fallback": bool((user_input.get(entity_id) or {}).get("fallback", True)),
                }
                for entity_id in entities
            }
            return await self.async_step_settings() if self._next() else self._finish_room()

        schema: dict[vol.Marker, Any] = {}
        readings = []
        for entity_id in entities:
            cal = current.get(entity_id) or {}
            schema[vol.Required(entity_id)] = section(
                vol.Schema(
                    {
                        vol.Required("weight", default=cal.get("weight", 100.0)): number(
                            0, 100, 5, "%"
                        ),
                        vol.Required("offset", default=cal.get("offset", 0.0)): number(
                            -10, 10, 0.1, "°C"
                        ),
                        vol.Required("fallback", default=cal.get("fallback", True)): TOGGLE,
                    }
                ),
                {"collapsed": False},
            )
            value = roomtemp.reading(self.hass, entity_id)
            readings.append(f"{entity_id}: {value if value is not None else '-'} °C")
        return self.async_show_form(
            step_id="calibration",
            data_schema=vol.Schema(schema),
            description_placeholders={
                "room": self._data.get("name", ""),
                "readings": "\n".join(readings),
            },
            last_step=not self._next(),
        )

    async def async_step_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Room size and how the room behaves; empty fields follow the
        house settings."""
        fields = self._settings_fields()
        if user_input is not None:
            values = read_input(fields, user_input)
            for option in NEIGHBOUR_OPTIONS:
                values[option] = values.get(option) or []
            self._data.update(values)
            return self._finish_room()
        return self.async_show_form(
            step_id="settings",
            data_schema=build_schema(fields, self._data, ROOM_SETTINGS_SECTIONS),
            description_placeholders={"room": self._data.get("name", "")},
        )

    def _settings_fields(self) -> tuple[Field, ...]:
        """The settings, with the other rooms to pick neighbours from."""
        own = self._data.get("room_id")
        others = [
            selector.SelectOptionDict(value=room_id_for(sub), label=sub.title)
            for sub in self._get_entry().subentries.values()
            if sub.subentry_type == SUBENTRY_ROOM and room_id_for(sub) != own
        ]
        neighbours = tuple(
            Field(
                option,
                selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=others, multiple=True, mode=selector.SelectSelectorMode.LIST
                    )
                ),
                section="warmth",
            )
            for option in NEIGHBOUR_OPTIONS
        )
        return (*ROOM_SETTINGS_FIELDS, *neighbours)

    def _finish_room(self) -> SubentryFlowResult:
        if not self._data.get("room_id"):
            self._data["room_id"] = self._new_room_id(self._data["name"])
        return self._finish(self._data["name"], unique_id=self._data["room_id"])

    def _new_room_id(self, name: str) -> str:
        """A readable, stable id (it becomes part of the room's entity ids)."""
        taken = {room_id_for(sub) for sub in self._get_entry().subentries.values()}
        base = slugify(name) or "room"
        room_id, n = base, 2
        while room_id in taken:
            room_id, n = f"{base}_{n}", n + 1
        return room_id


GROUP_FIELDS: tuple[Field, ...] = (
    Field("name", TEXT, required=True),
    Field("ac_entities", entity("climate", multiple=True), required=True),
    Field("power_entity", POWER_SENSOR),
    Field("can_heat", TOGGLE, required=True, default=True),
    Field("can_cool", TOGGLE, required=True, default=True),
)


class CompressorGroupSubentryFlow(_SubentryFlow):
    """AC indoor units that share one outdoor unit (a multi-split)."""

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        return await self.async_step_group(user_input)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        if not self._data:
            self._data = dict(self._get_reconfigure_subentry().data)
        return await self.async_step_group(user_input)

    async def async_step_group(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        errors: dict[str, str] = {}
        placeholders = {"entity": ""}
        if user_input is not None:
            values = read_input(GROUP_FIELDS, user_input)
            values["name"] = (values.get("name") or "").strip()
            claimed = {
                e: sub.title
                for sub in self._siblings()
                for e in sub.data.get("ac_entities", [])
            }
            clash = next((e for e in values.get("ac_entities") or [] if e in claimed), None)
            if not values["name"]:
                errors["name"] = "name_required"
            elif not values.get("ac_entities"):
                errors["ac_entities"] = "ac_required"
            elif clash:
                errors["ac_entities"] = "ac_in_other_group"
                placeholders = {"entity": f"{clash} ({claimed[clash]})"}
            else:
                self._data.update(values)
                return self._finish(values["name"])

        return self.async_show_form(
            step_id="group",
            data_schema=build_schema(GROUP_FIELDS, user_input or self._data),
            errors=errors,
            description_placeholders=placeholders,
        )

