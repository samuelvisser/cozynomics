"""Keeping the boiler off while some room is already warm enough.

A boiler heats every radiator whose valve is open, not only the ones
CozyNomics controls. Where a room's radiators can't be shut (manual valves),
firing the boiler for one room heats that room too. The guard stops that:
while the guard room's temperature (`guard_entity`) is above `guard_max`,
CozyNomics doesn't ask the boiler for heat, and rooms that still need heat
use their AC.

The boiler's own thermostat still wins: when it calls for heat itself (its
own room is below its own setpoint), the boiler fires anyway, so the guard
lets CozyNomics use it too. Once the guard room has cooled `GUARD_RELEASE`
below the limit, the boiler is available again.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from homeassistant.core import HomeAssistant

from .decision import float_attr, float_state
from .overrides import climate_target

GUARD_RELEASE = 0.3


def thermostat_calling(hass: HomeAssistant, entity_id: str | None) -> bool:
    """Whether the boiler's own thermostat wants heat for its own room.

    Judged from its temperature and setpoint, not its `hvac_action`, which
    also shows heating while CozyNomics drives the boiler through it."""
    if not entity_id:
        return False
    state = hass.states.get(entity_id)
    if state is None or state.state not in ("heat", "auto", "heat_cool"):
        return False
    current = float_attr(hass, entity_id, "current_temperature")
    target = climate_target(state)
    return current is not None and target is not None and current < target


@dataclass
class BoilerGuard:
    active: bool = False

    def check(self, hass: HomeAssistant, boiler: dict[str, Any]) -> str | None:
        """Why the boiler is held off right now, or None."""
        entity_id, limit = boiler.get("guard_entity"), boiler.get("guard_max")
        temperature = float_state(hass, entity_id)
        if not entity_id or limit is None or temperature is None:
            self.active = False
            return None
        if temperature > limit:
            self.active = True
        elif temperature <= limit - GUARD_RELEASE:
            self.active = False
        if not self.active or thermostat_calling(hass, boiler.get("climate_entity")):
            return None
        state = hass.states.get(entity_id)
        name = (state.attributes.get("friendly_name") if state else None) or entity_id
        return f"{name} is {temperature:.1f}°C, above {limit:.1f}°C, so the boiler stays off"
