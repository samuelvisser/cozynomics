"""Constants for CozyNomics."""

from __future__ import annotations

from homeassistant.const import Platform

DOMAIN = "cozynomics"
NAME = "CozyNomics"
TAGLINE = "Smart comfort without stupid energy bills."

# How long data from before an install's trusted-from moment keeps helping
# (see history.py and the backfill package): its weight fades to nothing over
# this many days. Settable per install in the options.
DEFAULT_LEARNING_DAYS = 182

# A room's volume, when only its floor area is known, assumes this ceiling
# height in metres (a typical Dutch home is 2.4 to 2.6 m).
DEFAULT_CEILING_HEIGHT = 2.5

# Where configuration lives: house-wide settings in the entry's options,
# rooms and compressor groups as config subentries (see config_model.py).
OPT_GENERAL = "general"
OPT_BOILER = "boiler"
SUBENTRY_ROOM = "room"
SUBENTRY_COMPRESSOR_GROUP = "compressor_group"

# What a room's radiator valves do while the room needs no heat (off, or
# simply warm enough): hold the boiler's frost standby temperature, or
# switch off entirely.
VALVE_IDLE_STANDBY = "standby"
VALVE_IDLE_OFF = "off"
VALVE_IDLE_MODES = [VALVE_IDLE_STANDBY, VALVE_IDLE_OFF]

# Before configuration moved into the config entry, the old sidebar panel kept
# it in this `.storage` file. It is imported once (see migration.py) and then
# removed.
LEGACY_STORAGE_KEY = f"{DOMAIN}.config"
LEGACY_STORAGE_VERSION = 1

# Entity platforms this integration provides
PLATFORMS: list[Platform] = [
    Platform.CLIMATE,
    Platform.SENSOR,
    Platform.BINARY_SENSOR,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SWITCH,
    Platform.FAN,
]

# House-wide heat source (select.cozynomics_heat_source): which source may
# heat the rooms. Auto lets each room choose; the others are for comparing
# costs (test days) or a broken boiler or AC.
HEAT_SOURCE_AUTO = "auto"
HEAT_SOURCE_AC_ONLY = "ac_only"
HEAT_SOURCE_BOILER_ONLY = "boiler_only"
HEAT_SOURCES = [HEAT_SOURCE_AUTO, HEAT_SOURCE_AC_ONLY, HEAT_SOURCE_BOILER_ONLY]
# How long a room's preset shows a change the house heat source doesn't
# allow before it goes back, so the Home app and dashboards see it go back.
HOUSE_SOURCE_REVERT_SECONDS = 1.5
# The room thermostat attribute with the room's own source preset, the one
# it goes back to when the house heat source returns to auto.
ATTR_ROOM_PRESET = "room_preset_mode"

# Room modes
MODE_OFF = "off"
MODE_AC = "ac"
MODE_BOILER = "boiler"
MODE_HEATER = "heater"
MODE_AUTO = "auto"
ROOM_MODES = [MODE_OFF, MODE_AC, MODE_BOILER, MODE_HEATER, MODE_AUTO]

# A room's thermostat can be an entity the user already has (a physical
# display, an input_number, a climate entity) or one CozyNomics generates and
# manages itself, for rooms that don't have a physical thermostat yet.
THERMOSTAT_SOURCE_EXISTING = "existing"
THERMOSTAT_SOURCE_VIRTUAL = "virtual"
THERMOSTAT_SOURCES = [THERMOSTAT_SOURCE_EXISTING, THERMOSTAT_SOURCE_VIRTUAL]

# Generated thermostats get a deterministic entity_id derived from the room's
# own id, so it survives renames and round-trips through the config without
# needing to be looked up anywhere.
VIRTUAL_THERMOSTAT_ID_PREFIX = "cozynomics_"
VIRTUAL_THERMOSTAT_MIN_TEMP = 7.0
VIRTUAL_THERMOSTAT_MAX_TEMP = 35.0
VIRTUAL_THERMOSTAT_STEP = 0.5
VIRTUAL_THERMOSTAT_DEFAULT_TARGET = 20.0
# The heat/cool range a thermostat starts with in heat_cool mode.
VIRTUAL_THERMOSTAT_DEFAULT_LOW = 19.0
VIRTUAL_THERMOSTAT_DEFAULT_HIGH = 25.0


def virtual_thermostat_entity_id(room_id: str) -> str:
    """The deterministic entity_id CozyNomics generates a room's thermostat under."""
    return f"climate.{VIRTUAL_THERMOSTAT_ID_PREFIX}{room_id}"


# The boiler is a single, house-wide appliance (unlike AC units, there's only
# ever one — it and its radiators are one shared piece of equipment). What
# varies is the protocol CozyNomics speaks to it, which decides what optional
# telemetry is worth asking for. Adding a new protocol is adding an id here;
# the stored shape (a control entity plus a handful of optional sensor
# entities) doesn't change, so nothing downstream has to special-case it.
BOILER_PROTOCOL_OPENTHERM = "opentherm"
BOILER_PROTOCOL_GENERIC = "generic"
BOILER_PROTOCOLS = [BOILER_PROTOCOL_OPENTHERM, BOILER_PROTOCOL_GENERIC]

# How CozyNomics turns room demand into the boiler firing. Each strategy is a
# driver in drivers.py (`BOILER_DEMAND_DRIVERS`); adding one is adding an id
# here and a driver there.
#   * hvac_mode: the boiler's climate entity is a master switch kept in
#     "heat"; something else (a gateway aggregating radiator valves) decides
#     when the flame actually fires.
#   * thermostat_setpoint: the boiler's climate entity is a wall thermostat
#     that fires the boiler when its own room is below its setpoint (a
#     Plugwise Emma or Anna without external control). CozyNomics raises
#     that setpoint while any room needs boiler heat and drops it to a
#     standby setpoint otherwise. If CozyNomics stops, the thermostat keeps
#     its last setpoint and keeps the house heated on its own.
#   * flow_setpoint: CozyNomics asks the boiler for a flow temperature
#     through a number entity (a Plugwise Emma or Anna with External Control:
#     `number.*_external_heat_demand`, or an OpenTherm gateway's control
#     setpoint) while rooms need heat, and 0 otherwise, which hands the
#     boiler back to its own thermostat. The value is rewritten well within
#     the device's timeout, so if CozyNomics stops, the thermostat takes over.
BOILER_DEMAND_HVAC_MODE = "hvac_mode"
BOILER_DEMAND_THERMOSTAT_SETPOINT = "thermostat_setpoint"
BOILER_DEMAND_FLOW_SETPOINT = "flow_setpoint"
BOILER_DEMAND_STRATEGIES = [
    BOILER_DEMAND_HVAC_MODE,
    BOILER_DEMAND_THERMOSTAT_SETPOINT,
    BOILER_DEMAND_FLOW_SETPOINT,
]

# How CozyNomics drives smart radiator valves.
#   thermostatic: the valve gets the room's target and regulates itself.
#   position: CozyNomics sets how far each valve opens (0-100 %), so it
#     decides which radiators get hot water. Valves that can't take a
#     position (see valves.POSITION_PROFILES) fall back to thermostatic.
VALVE_CONTROL_THERMOSTATIC = "thermostatic"
VALVE_CONTROL_POSITION = "position"
VALVE_CONTROLS = [VALVE_CONTROL_THERMOSTATIC, VALVE_CONTROL_POSITION]
# A room's setting may also defer to the house-wide one.
VALVE_CONTROL_INHERIT = "inherit"

# What a room with a manual radiator (one CozyNomics can't shut) does on full
# blast heating: also fire the boiler, so its radiator heats along with the
# AC, or leave the boiler to the AC. The boiler's heat reaches every open
# manual radiator in the house, so firing it warms those rooms too. Without
# a working AC the radiator is all such a room has, so the boiler fires
# either way. A room's setting may defer to the boiler's (VALVE_CONTROL_INHERIT).
FULL_BLAST_MANUAL_BOILER = "boiler"
FULL_BLAST_MANUAL_AC = "ac"
FULL_BLAST_MANUAL_RADIATOR = [FULL_BLAST_MANUAL_BOILER, FULL_BLAST_MANUAL_AC]

DEFAULT_BOILER: dict = {
    "enabled": False,
    "protocol": BOILER_PROTOCOL_OPENTHERM,
    "name": "Boiler",
    "demand_strategy": BOILER_DEMAND_HVAC_MODE,
    # thermostat_setpoint only: the setpoint while no room needs boiler heat
    # (None: back to whatever the household had set), how far above the
    # thermostat's own temperature to set it while one does, and a ceiling
    # so the thermostat's own room can't run away.
    "standby_setpoint": None,
    "demand_offset": 1.5,
    "max_setpoint": 23.0,
    # What a smart radiator valve is set to while its room doesn't need
    # boiler heat. Not "off": a valve left at a standby setpoint still
    # protects its room if CozyNomics stops.
    "valve_standby_temp": 12.0,
    "valve_control": VALVE_CONTROL_THERMOSTATIC,
    # Position control: a valve opens fully this far below the room's target,
    # and never opens less than `valve_min_opening` while the room calls.
    "valve_full_open_below": 2.0,
    "valve_min_opening": 20,
    # And never more than this in normal operation (full blast excepted):
    # a cap for a radiator that gets too hot to sit next to.
    "valve_max_opening": 100,
    # The same at night (general night_entity, night.py); None follows the
    # day value.
    "valve_max_opening_night": None,
    # Radiators stay hot after the heat stops: a room warming fast enough
    # to reach its target on that stored heat stops calling (coast.py).
    "valve_coast_minutes": 10,
    # flow_setpoint only: the number entity that takes the flow temperature,
    # the flow temperature asked for while rooms need heat, how long the
    # burner stays on or off at least (External Control switches off the
    # thermostat's own anti-cycling), and how often the value is rewritten
    # (well within the device's timeout; Plugwise's default is 900 s).
    "flow_entity": None,
    "flow_setpoint": 55.0,
    # At night (general `night_entity`) the radiators get this
    # cooler water instead (equal to flow_setpoint: no difference). See night.py.
    "night_flow_setpoint": 40.0,
    # While any room is on full blast (full_blast.py), day or night, the
    # radiators get this water instead. See night.py.
    "full_blast_flow_setpoint": 55.0,
    # While a room is on full blast, rooms not on it spare the boiler's heat:
    # one that can heat with its AC leaves its radiators closed; a
    # radiator-only room opens its valves less, by as much as the water is
    # hotter than usual (night.hot_water_share), so not at all while it
    # isn't. See coordinator._spare_hot_water.
    "full_blast_spare_rooms": True,
    # A room with a manual radiator on full blast heating: fire the boiler
    # too, or AC only (FULL_BLAST_MANUAL_RADIATOR). Rooms can set their own.
    "full_blast_manual_radiator": FULL_BLAST_MANUAL_BOILER,
    # While only frost protection needs the boiler (room_mode.py): cool
    # water, at its most efficient, rising to the cold value as the outside
    # drops from 0 to -10 °C (room_mode.frost_flow_setpoint).
    "frost_flow_setpoint": 35.0,
    "frost_flow_setpoint_cold": 45.0,
    "min_on_minutes": 10.0,
    "min_off_minutes": 10.0,
    "flow_refresh_seconds": 300.0,
    # The boiler guard (guard.py): while a room with a manual radiator is
    # above this (°C), CozyNomics doesn't ask the boiler for heat. Rooms can
    # set their own. None = no limit.
    "boiler_off_above": None,
    # The radiator base under a heating AC fires the boiler only while every
    # room with a manual radiator still wants warmth (guard.assist_hold). A
    # room that is off and has no schedule counts as warm enough at this
    # (°C). Rooms can set their own.
    "manual_warm_enough": 19.0,
    # Making room for the boiler (boiler_room.py): within this many minutes
    # before a schedule slot asks a radiator-only room for more warmth (and
    # while the boiler heats such a room), a room with a manual radiator may
    # drop this far (°C) below its target. Rooms can set their own; 0 = off.
    "boiler_headroom": 1.0,
    "boiler_headroom_minutes": 90.0,
    # While heat source AC only holds it lowered, the boiler's own thermostat
    # is set to this (°C), and back to what it had afterwards. None = left
    # alone.
    # Keeping the boiler's own thermostat from calling by itself
    # (thermostat_hold.py): its temperature calibration entity (a number;
    # None = off), how far above its setpoint it is made to read while
    # CozyNomics wants no boiler heat for its room, and the most the
    # calibration is raised by. That most is also how far below its
    # setpoint the thermostat heats on its own if Home Assistant stops.
    "thermostat_calibration_entity": None,
    "thermostat_hold_margin": 0.5,
    "thermostat_hold_max": 3.0,
    # The one entity every protocol needs: what CozyNomics will eventually
    # turn heat on/off through and send a setpoint to (an OpenTherm Gateway
    # or Plugwise Emma/Anna climate entity in external-control mode, a plain
    # thermostat, or even just a switch for a dumb on/off boiler).
    "climate_entity": None,
    # Optional telemetry — populated only when the protocol/hardware exposes
    # it. A "generic" on/off boiler will simply leave these unset.
    "flame_entity": None,
    "water_temp_entity": None,
    "return_temp_entity": None,
    "modulation_entity": None,
    "dhw_entity": None,
    # Space (m³) heated by radiators outside CozyNomics rooms (a hallway, a
    # kitchen): their part of the gas isn't billed to the rooms (meters.py).
    "other_radiator_volume": 0.0,
}

# Boiler valve settings a room can set for itself; a room's empty value
# follows the boiler's (see config_model.with_room_overrides).
ROOM_VALVE_OVERRIDES: tuple[str, ...] = (
    "valve_full_open_below",
    "valve_min_opening",
    "valve_max_opening",
    "valve_max_opening_night",
    "valve_coast_minutes",
)

# What a room's radiator did before CozyNomics metered it (heat_yield.py):
# unknown (older days don't count for the room), off (no gas), or on (its
# share of the house's gas by volume).
RADIATOR_HISTORY_UNKNOWN = "unknown"
RADIATOR_HISTORY_OFF = "off"
RADIATOR_HISTORY_ON = "on"
RADIATOR_HISTORIES = [RADIATOR_HISTORY_UNKNOWN, RADIATOR_HISTORY_OFF, RADIATOR_HISTORY_ON]

# Where a usage entity comes from
SOURCE_ENERGY = "energy"
SOURCE_MANUAL = "manual"

# Where a fuel's price comes from
PRICE_SOURCE_NONE = "none"
PRICE_SOURCE_ENTITY = "entity"
PRICE_SOURCE_STATIC = "static"
PRICE_SOURCES = [PRICE_SOURCE_NONE, PRICE_SOURCE_ENTITY, PRICE_SOURCE_STATIC]

DEFAULT_GENERAL: dict = {
    # Gas
    "gas_usage_source": SOURCE_ENERGY,
    "gas_usage_entity": None,
    "gas_price_source": PRICE_SOURCE_NONE,
    "gas_price_entity": None,
    "gas_static_price": None,
    # The part of the gas used for space heating (a Utility Meter tariff),
    # for measuring the boiler (heat_yield.py); None uses the gas meter.
    "gas_heating_entity": None,
    # Electricity
    "electricity_usage_source": SOURCE_ENERGY,
    "electricity_usage_entity": None,
    "electricity_price_source": PRICE_SOURCE_NONE,
    "electricity_price_entity": None,
    "electricity_static_price": None,
    # Outside conditions — no reliable auto-detection yet, user picks them.
    "outside_temp_entity": None,
    "weather_entity": None,
    # Solar panels (solar.py): their power or energy sensors; empty reads
    # them from the Energy dashboard. cloud_cover_entity: an earlier record
    # of the forecast's cloud cover (%), from before CozyNomics kept its own.
    "solar_entities": [],
    "cloud_cover_entity": None,
    # Open-Meteo weather models to learn the panels from (forecast_record.py);
    # None follows its defaults, an empty list asks none.
    "solar_forecast_models": None,
    # Behavioural defaults, inherited by rooms unless overridden
    "default_comfort_band": 0.4,
    # An AC that heats (or cools) a room stays on and modulates by itself at
    # the room's target; CozyNomics only switches it off once the room is
    # this far past the target (see coordinator._hysteresis_direction).
    "ac_hold_release": 2.0,
    # An AC that says "off" while its own device says it still runs is sent
    # "off" again after this many seconds, until it stops (ac_running.py).
    # 0 trusts the climate entity's "off".
    "ac_off_confirm_seconds": 60,
    "default_window_override_minutes": 120,
    # Open windows (see windows.py).
    "default_window_open_delay": 30,
    "default_window_close_delay": 60,
    "default_window_drop_rate": 3.0,
    "default_window_drop_min": 1.0,
    "default_window_drop_max_minutes": 30,
    # How long a temperature sensor may stay unseen until its own limit is
    # learned (0 = never ignored). See liveness.py.
    "sensor_max_age_minutes": 180,
    # Heating that doesn't warm the room (see coordinator.HeatingCheck).
    "heating_check_minutes": 60,
    "heating_check_rise": 0.3,
    # A target set by hand this close before a schedule change also holds
    # through the next block (see schedule.py).
    "override_window_hours": 2.0,
    # A device's setpoint changed by hand turns a room that is off on only
    # when it moved at least this far: a one-step blip on a valve at standby
    # (a firmware glitch or a bump) is ignored, and so is any setpoint below
    # the room's minimum. Switching a device on counts too (see
    # coordinator._keeps_room_off).
    "wake_room_min_change": 3.0,
    # A room in frost protection that drops below the frost protection
    # temperature (the boiler's `valve_standby_temp`) turns on and heats to
    # this far above it, then goes back to frost protection (room_mode.py).
    "frost_recovery": 2.0,
    # While the boiler fires anyway, a room in frost protection within this
    # of its frost protection temperature opens its radiator valves too, so
    # it doesn't call for the boiler on its own a little later (room_mode.py).
    "frost_join_margin": 1.0,
    # A room in frost protection colder than this, its frost heating not
    # keeping up, goes full blast until it is back at frost_recovery above
    # the frost protection temperature (room_mode.py).
    "frost_emergency_below": 2.0,
    # Frost protection in two stages (room_mode.frost_limit): for this many
    # hours after a room goes to frost protection (Away, mostly), it is kept
    # at `frost_first_temp`, so coming home soon finds the house only a bit
    # cool; after that, the frost protection temperature itself. 0 hours
    # goes straight to the frost protection temperature. Rooms can set
    # their own hours.
    "frost_first_temp": 12.0,
    "frost_first_hours": 24.0,
    # With the house heat source on boiler only, a room colder than this goes
    # back to choosing its own source (coordinator._house_fallback). AC only
    # never falls back on the boiler.
    "heat_source_floor": 16.0,
    # AC only: minutes a room may want heat with no AC to give it before an
    # alert (coordinator._check_ac_only_heat); 0 = no alert.
    "ac_only_no_heat_alert_minutes": 10,
    # Named targets a schedule can pick per room (see presets in number.py).
    "schedule_presets": ["Comfort", "Eco", "Sleep"],
    # The AC fan each auto level asks for (auto_level.LEVEL_SETTINGS);
    # "none" leaves it to the schedule.
    "level_ac_fan_mode_1": "quiet",
    "level_ac_fan_mode_2": "none",
    "level_ac_fan_mode_3": "none",
    # And the AC fan while a room is on full blast (full_blast.py).
    "level_ac_fan_mode_full_blast": "high",
    # The AC's night mode per level, and on full blast: off, so the unit can
    # run flat out; it gets the schedule's (or its own) back afterwards.
    "level_ac_night_mode_1": "none",
    "level_ac_night_mode_2": "none",
    "level_ac_night_mode_3": "none",
    "level_ac_night_mode_full_blast": "off",
    # On/off entities that pause every schedule while on (schedule_pause.py).
    "schedule_pause_entities": [],
    # The house's night (night.py): on while it is night, such as a
    # Schedule helper. None: no night.
    "night_entity": None,
    # Empty rooms (occupancy.py): a room whose occupancy entity is off is
    # held at the setback temperatures. Rooms can set their own.
    "default_occupancy_setback_heat": 17.0,
    "default_occupancy_setback_cool": 28.0,
    # Quiet nights (night.py): no AC heating at night, so the outdoor unit
    # stays quiet, unless a room falls this far (°C) below its target.
    "night_quiet_ac": False,
    "night_quiet_ac_margin": 2.0,
    # Full blast (full_blast.py): a heating setpoint above heat_above, or a
    # cooling one below cool_below, runs everything at full until the room
    # reaches the "until" temperature; the setpoint goes back to the limit.
    # 35 and 10 (the ends of the range) turn it off.
    "full_blast_heat_above": 23.0,
    "full_blast_heat_until": 21.0,
    "full_blast_cool_below": 17.0,
    "full_blast_cool_until": 18.0,
    # A device set past a limit (an AC's remote, a valve's knob) leaves the
    # room at the "until" temperature afterwards instead of the limit: a
    # remote that still holds 25 °C shouldn't keep a room at 23 all day.
    "full_blast_device_until": True,
    # History: from when recorded data counts fully (an ISO date; empty means
    # the first midnight after CozyNomics was added), and how long older data
    # keeps helping. See history.TrustPolicy.
    "data_trusted_from": None,
    "learning_days": DEFAULT_LEARNING_DAYS,
}

# Decision loop
COORDINATOR_UPDATE_INTERVAL_SECONDS = 30

# Fired whenever a room's decision meaningfully changes, carrying the
# reasoning behind it; described for the Logbook by logbook.py so it shows
# up as the "triggered by" annotation on the state changes it causes.
EVENT_DECISION = f"{DOMAIN}_decision"

SOURCE_BOILER = "boiler"
SOURCE_AC = "ac"

# The room thermostat's source preset each house heat source stands for:
# while the house is on one of these, every room's preset shows it, and a
# change to a room's preset goes back (climate.py). A house heat source not
# listed here (auto) leaves each room its own choice.
HOUSE_SOURCE_PRESETS = {HEAT_SOURCE_AC_ONLY: SOURCE_AC, HEAT_SOURCE_BOILER_ONLY: SOURCE_BOILER}

# An electric space heater (heaters.py).
SOURCE_HEATER = "heater"

DIRECTION_HEAT = "heat"
DIRECTION_COOL = "cool"

# Room status sensor states — what the coordinator is doing for a room right
# now. SOURCE_BOILER / SOURCE_AC (above) double as two of these states.
STATUS_OFF = "off"
STATUS_WINDOW_OPEN = "window_open"
STATUS_UNAVAILABLE = "unavailable"
STATUS_IDLE = "idle"
ROOM_STATUS_OPTIONS = [
    STATUS_OFF,
    STATUS_WINDOW_OPEN,
    STATUS_UNAVAILABLE,
    STATUS_IDLE,
    SOURCE_BOILER,
    SOURCE_AC,
    SOURCE_HEATER,
]

# Boiler status sensor states
BOILER_STATUS_DISABLED = "disabled"
BOILER_STATUS_IDLE = "idle"
BOILER_STATUS_FIRING = "firing"
# AC only: CozyNomics leaves the boiler alone, whatever it does.
BOILER_STATUS_HANDS_OFF = "hands_off"
BOILER_STATUS_OPTIONS = [
    BOILER_STATUS_DISABLED,
    BOILER_STATUS_IDLE,
    BOILER_STATUS_FIRING,
    BOILER_STATUS_HANDS_OFF,
]

# A manual radiator's urgency: the room's only heat source (primary,
# essential) vs alongside already-commanded smart radiators (supplemental,
# optional extra heat).

# Room settings naming a room's neighbours, and how each is connected
# (heat_yield.py): beside it (a wall, a door, an open stairwell), or right
# above or below it (a floor or ceiling).
CONNECTION_BESIDE = "beside"
CONNECTION_ABOVE_BELOW = "above_below"
NEIGHBOUR_OPTIONS: dict[str, str] = {
    "neighbours": CONNECTION_BESIDE,
    "neighbours_above_below": CONNECTION_ABOVE_BELOW,
}
