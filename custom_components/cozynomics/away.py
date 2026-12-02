"""Away: one switch that stops all heating and cooling.

For leaving the house: every room stops (its ACs go off, its radiator valves
go to their idle state, frost standby by default), the boiler isn't asked for
heat, and the boiler's own thermostat (a wall thermostat like a Plugwise
Emma, which heats its own room by itself) goes down to the boiler's
`away_setpoint`. Switching Away off gives that thermostat back the setpoint
it had and the rooms carry on with their own settings. The switch survives a
restart, and so does the setpoint it will give back.
"""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.helpers.start import async_at_started

from . import CozyNomicsConfigEntry
from .const import DOMAIN, NAME
from .coordinator import CozyNomicsCoordinator

ATTR_RESTORE_SETPOINT = "restore_setpoint"


class CozyNomicsAwaySwitch(SwitchEntity, RestoreEntity):
    _attr_has_entity_name = True
    _attr_translation_key = "away"
    _attr_icon = "mdi:home-export-outline"
    _attr_unique_id = f"{DOMAIN}_away"
    _attr_should_poll = False
    _attr_device_info = DeviceInfo(
        identifiers={(DOMAIN, "system")}, name=NAME, manufacturer=NAME, model="System"
    )

    def __init__(self, coordinator: CozyNomicsCoordinator) -> None:
        self._coordinator = coordinator
        self._attr_is_on = False
        self._written_restore: float | None = None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {ATTR_RESTORE_SETPOINT: self._coordinator.away_restore}

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._coordinator.add_listener(self._handle_cycle)
        self.async_on_remove(lambda: self._coordinator.remove_listener(self._handle_cycle))
        last = await self.async_get_last_state()
        if last is not None and last.state == "on":
            # Still away after a restart. The next cycles keep the thermostat
            # down, and lower it if it never was.
            self._attr_is_on = True
            self._coordinator.away = True
            self._coordinator.away_restore = last.attributes.get(ATTR_RESTORE_SETPOINT)
            if self._coordinator.away_restore is None:
                self.async_on_remove(async_at_started(self.hass, self._async_reapply))

    async def _async_reapply(self, _hass: HomeAssistant) -> None:
        if self._attr_is_on and self._coordinator.away_restore is None:
            await self._coordinator.async_set_away(True)
            self.async_write_ha_state()

    @callback
    def _handle_cycle(self) -> None:
        # A schedule raised the thermostat while away: remember its setpoint.
        if self.hass and self._coordinator.away_restore != self._written_restore:
            self._written_restore = self._coordinator.away_restore
            self.async_write_ha_state()

    async def async_turn_on(self, **kwargs: Any) -> None:
        if self._attr_is_on:
            return
        self._attr_is_on = True
        self.async_write_ha_state()
        await self._coordinator.async_set_away(True)
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        if not self._attr_is_on:
            return
        self._attr_is_on = False
        await self._coordinator.async_set_away(False)
        self.async_write_ha_state()


async def async_setup_entry(
    hass: HomeAssistant,
    entry: CozyNomicsConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    async_add_entities([CozyNomicsAwaySwitch(entry.runtime_data.coordinator)])
