"""Config flow. There is only ever one coordinator per Home Assistant."""

from __future__ import annotations

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult

from .const import DOMAIN, NAME


class CostlyClimateCoordinatorConfigFlow(ConfigFlow, domain=DOMAIN):
    """Add the coordinator. All real configuration happens in the panel."""

    VERSION = 1

    async def async_step_user(self, user_input=None) -> ConfigFlowResult:
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()

        if user_input is None:
            return self.async_show_form(step_id="user")

        return self.async_create_entry(title=NAME, data={})
