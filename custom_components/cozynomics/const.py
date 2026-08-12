"""Constants for CozyNomics."""

from __future__ import annotations

from homeassistant.const import Platform

DOMAIN = "cozynomics"
NAME = "CozyNomics"
TAGLINE = "Smart comfort without stupid energy bills."

# Frontend
PANEL_URL_PATH = "cn"
PANEL_TITLE = "CozyNomics"
PANEL_ICON = "mdi:home-thermometer"
STATIC_URL_BASE = "/cn_static"
WEBCOMPONENT_NAME = "cn-panel"

# Storage
STORAGE_KEY = f"{DOMAIN}.config"
STORAGE_VERSION = 1

# Entity platforms this integration provides
PLATFORMS: list[Platform] = [Platform.CLIMATE, Platform.SENSOR, Platform.BINARY_SENSOR]

# Room modes
MODE_OFF = "off"
MODE_AC = "ac"
MODE_BOILER = "boiler"
MODE_AUTO = "auto"
ROOM_MODES = [MODE_OFF, MODE_AC, MODE_BOILER, MODE_AUTO]

# A room's thermostat can be an entity the user already has (a physical
# display, an input_number, a climate entity) or one CozyNomics generates and
# manages itself, for rooms that don't have a physical thermostat yet.
THERMOSTAT_SOURCE_EXISTING = "existing"
THERMOSTAT_SOURCE_VIRTUAL = "virtual"
THERMOSTAT_SOURCES = [THERMOSTAT_SOURCE_EXISTING, THERMOSTAT_SOURCE_VIRTUAL]

# Generated thermostats get a deterministic entity_id derived from the room's
# own id, so it survives renames and round-trips through the store without
# needing to be looked up anywhere.
VIRTUAL_THERMOSTAT_ID_PREFIX = "cozynomics_"
VIRTUAL_THERMOSTAT_MIN_TEMP = 7.0
VIRTUAL_THERMOSTAT_MAX_TEMP = 35.0
VIRTUAL_THERMOSTAT_STEP = 0.5
VIRTUAL_THERMOSTAT_DEFAULT_TARGET = 20.0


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

DEFAULT_BOILER: dict = {
    "enabled": False,
    "protocol": BOILER_PROTOCOL_OPENTHERM,
    "name": "Boiler",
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
}

# Where a usage entity comes from
SOURCE_ENERGY = "energy"
SOURCE_MANUAL = "manual"

# Where a fuel's price comes from
PRICE_SOURCE_NONE = "none"
PRICE_SOURCE_ENTITY = "entity"
PRICE_SOURCE_STATIC = "static"
PRICE_SOURCES = [PRICE_SOURCE_NONE, PRICE_SOURCE_ENTITY, PRICE_SOURCE_STATIC]

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]

# A schedule slot either asks for a normal target temperature, or switches
# climate control off for its window (e.g. while the home is expected to be
# empty). Adding a new slot behaviour later is adding an id here.
SCHEDULE_SLOT_MODE_AUTO = "auto"
SCHEDULE_SLOT_MODE_OFF = "off"
SCHEDULE_SLOT_MODES = [SCHEDULE_SLOT_MODE_AUTO, SCHEDULE_SLOT_MODE_OFF]

DEFAULT_GENERAL: dict = {
    # Gas
    "gas_usage_source": SOURCE_ENERGY,
    "gas_usage_entity": None,
    "gas_price_source": PRICE_SOURCE_NONE,
    "gas_price_entity": None,
    "gas_static_price": None,
    # Electricity
    "electricity_usage_source": SOURCE_ENERGY,
    "electricity_usage_entity": None,
    "electricity_price_source": PRICE_SOURCE_NONE,
    "electricity_price_entity": None,
    "electricity_static_price": None,
    # Outside temperature — no reliable auto-detection yet, user picks it.
    "outside_temp_entity": None,
    # Behavioural defaults, inherited by rooms unless overridden
    "default_comfort_band": 0.4,
    "default_grace_minutes": 120,
    "default_window_override_minutes": 120,
    # Floor temperature kept while a schedule slot is set to "off" — guards
    # against frozen pipes and against the home getting so cold that heating
    # it back up is expensive. None disables the floor entirely.
    "default_min_temp": 5.0,
}

DEFAULT_CONFIG: dict = {
    "version": STORAGE_VERSION,
    "general": dict(DEFAULT_GENERAL),
    "global_schedule": [],
    "compressor_groups": [],
    "ac_units": [],
    "boiler": dict(DEFAULT_BOILER),
    "rooms": [],
    "notification_rules": [],
}

# Decision loop
COORDINATOR_UPDATE_INTERVAL_SECONDS = 30

# Fired whenever a room's decision meaningfully changes, carrying the
# reasoning behind it; described for the Logbook by logbook.py so it shows
# up as the "triggered by" annotation on the state changes it causes.
EVENT_DECISION = f"{DOMAIN}_decision"

SOURCE_BOILER = "boiler"
SOURCE_AC = "ac"

DIRECTION_HEAT = "heat"
DIRECTION_COOL = "cool"

# Room status sensor states — what the coordinator is doing for a room right
# now. SOURCE_BOILER / SOURCE_AC (above) double as two of these states.
STATUS_OFF = "off"
STATUS_WINDOW_OPEN = "window_open"
STATUS_UNAVAILABLE = "unavailable"
STATUS_IDLE = "idle"
ROOM_STATUS_OPTIONS = [STATUS_OFF, STATUS_WINDOW_OPEN, STATUS_UNAVAILABLE, STATUS_IDLE, SOURCE_BOILER, SOURCE_AC]

# Boiler status sensor states
BOILER_STATUS_DISABLED = "disabled"
BOILER_STATUS_IDLE = "idle"
BOILER_STATUS_FIRING = "firing"
BOILER_STATUS_OPTIONS = [BOILER_STATUS_DISABLED, BOILER_STATUS_IDLE, BOILER_STATUS_FIRING]

# A manual radiator's urgency: the room's only heat source (primary,
# essential) vs alongside already-commanded smart radiators (supplemental,
# optional extra heat).
MANUAL_RADIATOR_PRIMARY = "primary"
MANUAL_RADIATOR_SUPPLEMENTAL = "supplemental"

# Notification event types — a room's mode/source doesn't change how a
# person is told about it, so this list is deliberately separate from
# ROOM_MODES/STATUS_*; adding a new kind of thing to notify about is adding
# an id here, not a new delivery path.
NOTIFY_EVENT_MANUAL_RADIATOR = "manual_radiator_action"
NOTIFY_EVENT_ROOM_BLOCKED = "room_blocked"
NOTIFICATION_EVENT_TYPES = [NOTIFY_EVENT_MANUAL_RADIATOR, NOTIFY_EVENT_ROOM_BLOCKED]

# Websocket command names
WS_GET_CONFIG = f"{DOMAIN}/config/get"
WS_SAVE_CONFIG = f"{DOMAIN}/config/save"
WS_SUGGESTIONS = f"{DOMAIN}/suggestions"
WS_BOILER_SUGGESTIONS = f"{DOMAIN}/boiler_suggestions"
WS_META = f"{DOMAIN}/meta"
WS_STATUS = f"{DOMAIN}/status"
