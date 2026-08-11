"""CozyNomics — smart comfort without stupid energy bills.

Decides, per room, whether heat should come from the boiler or the AC units,
based on what each actually costs to run right now.

This first version is the configuration foundation: the data model, the entity
discovery, and the panel. The decision loop builds on top of it.
"""

from __future__ import annotations

import logging
from pathlib import Path

from homeassistant.components import frontend, panel_custom
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from . import websocket_api
from .const import (
    DOMAIN,
    PANEL_ICON,
    PANEL_TITLE,
    PANEL_URL_PATH,
    PLATFORMS,
    STATIC_URL_BASE,
    WEBCOMPONENT_NAME,
)
from .coordinator import CozyNomicsCoordinator
from .store import ConfigStore

_LOGGER = logging.getLogger(__name__)


async def _async_register_static(hass: HomeAssistant) -> None:
    """Serve the panel bundle."""
    panel_dir = Path(__file__).parent / "panel"

    try:
        from homeassistant.components.http import StaticPathConfig

        await hass.http.async_register_static_paths(
            [StaticPathConfig(STATIC_URL_BASE, str(panel_dir), False)]
        )
    except ImportError:
        # Older cores
        hass.http.register_static_path(STATIC_URL_BASE, str(panel_dir), False)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up from a config entry."""
    domain_data = hass.data.setdefault(DOMAIN, {})

    if "store" not in domain_data:
        store = ConfigStore(hass)
        await store.async_load()
        domain_data["store"] = store
        websocket_api.async_register(hass)

    if "coordinator" not in domain_data:
        coordinator = CozyNomicsCoordinator(hass, domain_data["store"])
        domain_data["coordinator"] = coordinator
        domain_data["store"].add_listener(
            lambda _config: hass.async_create_task(
                coordinator.async_run_once(), "cozynomics_config_changed"
            )
        )
    domain_data["coordinator"].async_start()

    if not domain_data.get("panel_registered"):
        await _async_register_static(hass)
        await panel_custom.async_register_panel(
            hass,
            frontend_url_path=PANEL_URL_PATH,
            webcomponent_name=WEBCOMPONENT_NAME,
            module_url=f"{STATIC_URL_BASE}/cn-panel.js",
            sidebar_title=PANEL_TITLE,
            sidebar_icon=PANEL_ICON,
            require_admin=True,
            config={},
        )
        domain_data["panel_registered"] = True

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    return True


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Tear down platforms and the panel; the stored config is left untouched."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    domain_data = hass.data.get(DOMAIN, {})
    coordinator = domain_data.get("coordinator")
    if coordinator is not None:
        coordinator.async_stop()
    if domain_data.get("panel_registered"):
        frontend.async_remove_panel(hass, PANEL_URL_PATH)
        domain_data["panel_registered"] = False
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Forget everything when the integration is deleted."""
    hass.data.pop(DOMAIN, None)
