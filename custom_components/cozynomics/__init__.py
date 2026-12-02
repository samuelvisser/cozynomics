"""CozyNomics — smart comfort without stupid energy bills.

Decides, per room, whether heat should come from the boiler or the AC units,
based on what each actually costs to run right now.

Configuration lives in the config entry: house-wide settings in its options,
rooms and compressor groups as subentries (see config_model.py). Changing any
of them re-runs the decision loop straight away; no reload needed.
"""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .config_model import RuntimeConfig
from .const import PLATFORMS
from .coordinator import CozyNomicsCoordinator
from .migration import async_migrate_entry
from .overview import async_register_panel, async_remove_panel

__all__ = ["CozyNomicsConfigEntry", "CozyNomicsData", "async_migrate_entry"]


@dataclass(slots=True)
class CozyNomicsData:
    """What a loaded entry holds: its built config and the decision loop."""

    config: RuntimeConfig
    coordinator: CozyNomicsCoordinator


type CozyNomicsConfigEntry = ConfigEntry[CozyNomicsData]


async def async_setup_entry(hass: HomeAssistant, entry: CozyNomicsConfigEntry) -> bool:
    """Set up from a config entry."""
    config = RuntimeConfig(entry)
    coordinator = CozyNomicsCoordinator(hass, config)
    await coordinator.async_setup()
    entry.runtime_data = CozyNomicsData(config=config, coordinator=coordinator)

    entry.async_on_unload(
        config.add_listener(
            lambda _config: hass.async_create_task(
                coordinator.async_run_once(), "cozynomics_config_changed"
            )
        )
    )
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    coordinator.async_start()
    entry.async_on_unload(coordinator.async_stop)

    await async_register_panel(hass)
    entry.async_on_unload(lambda: async_remove_panel(hass))
    return True


async def _async_update_listener(hass: HomeAssistant, entry: CozyNomicsConfigEntry) -> None:
    """Options or subentries changed: rebuild the config in place. Platforms
    add, update and remove their entities from the config listeners."""
    entry.runtime_data.config.refresh(entry)


async def async_unload_entry(hass: HomeAssistant, entry: CozyNomicsConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
