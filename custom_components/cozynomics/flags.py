"""On/off entities that tell CozyNomics about the house: "it is night",
"someone is in this room".

They are made in Home Assistant, not in CozyNomics: a Schedule helper for
times, a group or template binary sensor (with its own delay) for sensors
combined, a Toggle helper set by an automation. CozyNomics only reads them.
"""

from __future__ import annotations

from datetime import datetime

from homeassistant.const import STATE_OFF, STATE_ON
from homeassistant.core import HomeAssistant

# Domains a flag may come from (the selectors in config_flow.py offer these).
FLAG_DOMAINS = ["schedule", "binary_sensor", "input_boolean", "switch"]


def flag(hass: HomeAssistant, entity_id: str | None) -> bool | None:
    """True while the entity is on, False while it is off, None when there is
    no entity or it has no reading (unavailable, unknown)."""
    if not entity_id or (state := hass.states.get(entity_id)) is None:
        return None
    if state.state == STATE_ON:
        return True
    if state.state == STATE_OFF:
        return False
    return None


def changed_at(hass: HomeAssistant, entity_id: str | None) -> datetime | None:
    """When the entity last changed state."""
    if not entity_id or (state := hass.states.get(entity_id)) is None:
        return None
    return state.last_changed
