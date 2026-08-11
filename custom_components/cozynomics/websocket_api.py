"""Websocket commands used by the panel.

Going over the websocket (rather than a REST view) means the panel inherits the
authenticated Home Assistant connection — no tokens to manage in the frontend.
"""

from __future__ import annotations

import voluptuous as vol

from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant, callback

from .const import (
    DOMAIN,
    WS_BOILER_SUGGESTIONS,
    WS_GET_CONFIG,
    WS_META,
    WS_SAVE_CONFIG,
    WS_SUGGESTIONS,
)
from .discovery import (
    area_list,
    async_energy_defaults,
    boiler_suggestions,
    build_suggestions,
    entity_index,
)


def _store(hass: HomeAssistant):
    return hass.data[DOMAIN]["store"]


@websocket_api.websocket_command({vol.Required("type"): WS_GET_CONFIG})
@websocket_api.require_admin
@callback
def ws_get_config(hass: HomeAssistant, connection, msg) -> None:
    """Return the saved configuration."""
    connection.send_result(msg["id"], {"config": _store(hass).data})


@websocket_api.websocket_command(
    {
        vol.Required("type"): WS_SAVE_CONFIG,
        vol.Required("config"): dict,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_save_config(hass: HomeAssistant, connection, msg) -> None:
    """Replace the configuration wholesale, after validation."""
    stored = await _store(hass).async_save(msg["config"])
    connection.send_result(msg["id"], {"config": stored})


@websocket_api.websocket_command(
    {
        vol.Required("type"): WS_SUGGESTIONS,
        vol.Required("room_name"): str,
        vol.Optional("areas", default=list): list,
    }
)
@websocket_api.require_admin
@callback
def ws_suggestions(hass: HomeAssistant, connection, msg) -> None:
    """Quick-fill candidates for a room, by area or by name match."""
    areas = [a for a in msg.get("areas") or [] if isinstance(a, str)]
    connection.send_result(
        msg["id"], {"suggestions": build_suggestions(hass, msg["room_name"], areas)}
    )


@websocket_api.websocket_command({vol.Required("type"): WS_BOILER_SUGGESTIONS})
@websocket_api.require_admin
@callback
def ws_boiler_suggestions(hass: HomeAssistant, connection, msg) -> None:
    """Quick-fill candidates for the boiler — house-wide, not per-room."""
    connection.send_result(msg["id"], {"suggestions": boiler_suggestions(hass)})


@websocket_api.websocket_command({vol.Required("type"): WS_META})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_meta(hass: HomeAssistant, connection, msg) -> None:
    """Everything the panel needs to render pickers: areas, entities, energy."""
    connection.send_result(
        msg["id"],
        {
            "areas": area_list(hass),
            "entities": entity_index(hass),
            "energy": await async_energy_defaults(hass),
        },
    )


@callback
def async_register(hass: HomeAssistant) -> None:
    websocket_api.async_register_command(hass, ws_get_config)
    websocket_api.async_register_command(hass, ws_save_config)
    websocket_api.async_register_command(hass, ws_suggestions)
    websocket_api.async_register_command(hass, ws_boiler_suggestions)
    websocket_api.async_register_command(hass, ws_meta)
