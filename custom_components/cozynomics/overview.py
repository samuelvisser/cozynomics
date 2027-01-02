"""The CozyNomics page in the sidebar: an overview, not a settings editor.

Settings stay in Home Assistant's own dialogs (the integration's options and
its room and compressor-group subentries). This page shows, on one screen,
how the house is set up and what every room is doing and why, with links
into those dialogs. It reads everything over one websocket subscription that
pushes a fresh overview after every decision cycle.
"""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
from typing import Any

import voluptuous as vol
from homeassistant.components import frontend, panel_custom, websocket_api
from homeassistant.components.http import StaticPathConfig
from homeassistant.core import HomeAssistant, callback

from .const import DOMAIN, NAME
from .guard import guard_limit
from .projection import cost_overview, preview
from .tuning import definitions as tuning_definitions

PANEL_URL_PATH = DOMAIN
PANEL_ICON = "mdi:home-thermometer"
PANEL_ELEMENT = "cozynomics-panel"
STATIC_URL = f"/{DOMAIN}_static"
PANEL_DIR = Path(__file__).parent / "panel"
# Busts the browser's cache of the page's script after an update. Read at
# import, which Home Assistant does outside the event loop.
VERSION = int((PANEL_DIR / "cozynomics-panel.js").stat().st_mtime)

_DATA_REGISTERED = f"{DOMAIN}_panel"


def _entry(hass: HomeAssistant):
    entries = hass.config_entries.async_loaded_entries(DOMAIN)
    return entries[0] if entries else None


def build_overview(hass: HomeAssistant, entry) -> dict[str, Any]:
    """Everything the page shows, as plain JSON."""
    config = entry.runtime_data.config.data
    coordinator = entry.runtime_data.coordinator
    decisions = coordinator.room_decisions
    boiler = config.get("boiler", {})
    groups = [g for g in config.get("compressor_groups", []) if not g.get("implicit")]
    group_of = {ac: g["name"] for g in groups for ac in g.get("ac_entities", [])}

    rooms = []
    for room in config.get("rooms", []):
        decision = decisions.get(room["id"])
        manual_setting = coordinator.radiator_advice.current_setting(room["id"])
        rooms.append(
            {
                "id": room["id"],
                "name": room.get("name"),
                "mode": room.get("mode"),
                "thermostat_entity": room.get("thermostat_entity"),
                "ac_entities": [
                    {"entity_id": ac, "outdoor_unit": group_of.get(ac)}
                    for ac in room.get("ac_entities", [])
                ],
                "radiator_entities": room.get("radiator_entities", []),
                "manual_radiator": room.get("manual_radiator", False),
                "manual_radiator_setting": manual_setting,
                "window_entities": room.get("window_entities", []),
                "temperature_sources": room.get("temperature_sources", []),
                "boiler_off_above": guard_limit(room, boiler, manual_setting),
                "decision": asdict(decision) if decision else None,
            }
        )

    status = coordinator.boiler_status
    return {
        "name": NAME,
        "entry_id": entry.entry_id,
        # Cost first: it is what CozyNomics is for (projection.py).
        "costs": cost_overview(
            hass,
            config.get("general", {}),
            coordinator.heat_yield,
            coordinator.forecast,
            ratio=coordinator.ac_cost_ratio,
            basis=coordinator.ac_cost_basis,
            radiator_base=coordinator.radiator_base,
            solar=coordinator.solar,
        ),
        # The preferences the page tunes (tuning.py).
        "tuning": {
            "settings": tuning_definitions(),
            **coordinator.tuning.as_dict(),
            # Rooms a per-room preference matters in: an AC and radiators.
            "rooms": [
                {"id": r["id"], "name": r.get("name") or r["id"]}
                for r in config.get("rooms", [])
                if r.get("ac_entities") and r.get("radiator_entities")
            ],
            "room_values": coordinator.tuning.as_dict()["rooms"],
        },
        "rooms": rooms,
        "compressor_groups": [
            {
                "id": g["id"],
                "name": g["name"],
                "ac_entities": g.get("ac_entities", []),
                "can_heat": g.get("can_heat", True),
                "can_cool": g.get("can_cool", True),
            }
            for g in groups
        ],
        "boiler": {
            "enabled": bool(boiler.get("enabled")),
            "strategy": boiler.get("demand_strategy"),
            "climate_entity": boiler.get("climate_entity"),
            "flow_entity": boiler.get("flow_entity"),
            # Chosen by CozyNomics from the price gap (cost.radiator_base).
            "radiator_base_opening": coordinator.radiator_base,
            "ac_cost_ratio": coordinator.ac_cost_ratio,
            "ac_cost_basis": coordinator.ac_cost_basis,
            "boiler_off_above": boiler.get("boiler_off_above"),
            # The boiler thermostat kept from calling (thermostat_hold.py).
            "thermostat_hold": asdict(coordinator.thermostat_hold.status),
            **asdict(status),
        },
    }


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/overview/subscribe"})
@websocket_api.require_admin
@callback
def ws_subscribe_overview(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    entry = _entry(hass)
    if entry is None:
        connection.send_error(msg["id"], "not_loaded", f"{NAME} isn't loaded")
        return
    coordinator = entry.runtime_data.coordinator

    @callback
    def push() -> None:
        connection.send_message(
            websocket_api.event_message(msg["id"], build_overview(hass, entry))
        )

    coordinator.add_listener(push)
    connection.subscriptions[msg["id"]] = lambda: coordinator.remove_listener(push)
    connection.send_result(msg["id"])
    push()


def _tuning_entry(hass: HomeAssistant, connection, msg) -> Any:
    entry = _entry(hass)
    if entry is None:
        connection.send_error(msg["id"], "not_loaded", f"{NAME} isn't loaded")
    return entry


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/tuning/preview",
        vol.Optional("values", default={}): dict,
        vol.Optional("rooms", default={}): dict,
    }
)
@websocket_api.require_admin
@callback
def ws_tuning_preview(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """The coming day under the current and the proposed preferences."""
    if (entry := _tuning_entry(hass, connection, msg)) is None:
        return
    coordinator = entry.runtime_data.coordinator
    from .tuning import validate, validate_rooms

    tuning = coordinator.tuning
    proposed = {
        "house": validate(msg["values"], tuning.values),
        "rooms": validate_rooms(msg["rooms"], tuning.rooms),
    }
    connection.send_result(
        msg["id"],
        preview(
            hass,
            entry.runtime_data.config.data,
            coordinator.heat_yield,
            coordinator.forecast,
            tuning.as_dict(),
            proposed,
            coordinator.solar,
        ),
    )


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/tuning/save",
        vol.Optional("values"): dict,
        vol.Optional("rooms"): dict,
        vol.Optional("reset", default=False): bool,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_tuning_save(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Keep the proposed preferences (or go back to the defaults), and decide
    again with them straight away."""
    if (entry := _tuning_entry(hass, connection, msg)) is None:
        return
    coordinator = entry.runtime_data.coordinator
    if msg["reset"]:
        values = await coordinator.tuning.async_reset()
    else:
        values = await coordinator.tuning.async_save(msg.get("values"), msg.get("rooms"))
    await coordinator.async_run_once()
    connection.send_result(msg["id"], values)


async def async_register_panel(hass: HomeAssistant) -> None:
    """Add the page to the sidebar. The files and the websocket command are
    registered once per Home Assistant run; the sidebar entry comes and goes
    with the config entry."""
    if not {"frontend", "http", "websocket_api"} <= hass.config.components:
        return  # no frontend (tests, headless setups): nothing to show it in
    data = hass.data.setdefault(_DATA_REGISTERED, {"static": False, "panel": False})
    if not data["static"]:
        for command in (ws_subscribe_overview, ws_tuning_preview, ws_tuning_save):
            websocket_api.async_register_command(hass, command)
        await hass.http.async_register_static_paths(
            [StaticPathConfig(STATIC_URL, str(PANEL_DIR), cache_headers=False)]
        )
        data["static"] = True
    if data["panel"]:
        return
    await panel_custom.async_register_panel(
        hass,
        frontend_url_path=PANEL_URL_PATH,
        webcomponent_name=PANEL_ELEMENT,
        module_url=f"{STATIC_URL}/cozynomics-panel.js?v={VERSION}",
        sidebar_title=NAME,
        sidebar_icon=PANEL_ICON,
        require_admin=True,
        config={},
    )
    data["panel"] = True


@callback
def async_remove_panel(hass: HomeAssistant) -> None:
    """Take the page out of the sidebar."""
    data = hass.data.get(_DATA_REGISTERED)
    if data and data["panel"]:
        frontend.async_remove_panel(hass, PANEL_URL_PATH)
        data["panel"] = False
