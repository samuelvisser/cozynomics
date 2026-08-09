"""Constants for CozyNomics."""

from __future__ import annotations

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

# Room modes
MODE_OFF = "off"
MODE_AC = "ac"
MODE_BOILER = "boiler"
MODE_AUTO = "auto"
ROOM_MODES = [MODE_OFF, MODE_AC, MODE_BOILER, MODE_AUTO]

# Where a usage entity comes from
SOURCE_ENERGY = "energy"
SOURCE_MANUAL = "manual"

# Where a fuel's price comes from
PRICE_SOURCE_NONE = "none"
PRICE_SOURCE_ENTITY = "entity"
PRICE_SOURCE_STATIC = "static"
PRICE_SOURCES = [PRICE_SOURCE_NONE, PRICE_SOURCE_ENTITY, PRICE_SOURCE_STATIC]

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]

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
}

DEFAULT_CONFIG: dict = {
    "version": STORAGE_VERSION,
    "general": dict(DEFAULT_GENERAL),
    "global_schedule": [],
    "compressor_groups": [],
    "ac_units": [],
    "rooms": [],
}

# Websocket command names
WS_GET_CONFIG = f"{DOMAIN}/config/get"
WS_SAVE_CONFIG = f"{DOMAIN}/config/save"
WS_SUGGESTIONS = f"{DOMAIN}/suggestions"
WS_META = f"{DOMAIN}/meta"
