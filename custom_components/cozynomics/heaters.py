"""Electric space heaters: a heat source of their own.

A heater is either a climate entity (a smart heater with its own thermostat)
or something that only switches: a `switch` or `input_boolean`, such as a
smart plug a plain heater is plugged into. CozyNomics drives both the same
way: on, heating toward the room's target, or off.

Heaters turn electricity into heat one to one (a COP of 1), so they are
usually the dearest source (see cost.py): CozyNomics uses them when they
are cheaper than everything else (negative or very low dynamic electricity
prices), when nothing else can heat the room, on full blast, and when a
person turns one on by hand (overrides.py).
"""

from __future__ import annotations

from homeassistant.core import Context, HomeAssistant

from .overrides import OWN_COMMANDS

# Domains a heater can be.
HEATER_DOMAINS = ("climate", "switch", "input_boolean")
_UNAVAILABLE = (None, "unknown", "unavailable")


def heater_available(hass: HomeAssistant, entity_id: str) -> bool:
    state = hass.states.get(entity_id)
    return state is not None and state.state not in _UNAVAILABLE


def heater_on(hass: HomeAssistant, entity_id: str) -> bool:
    state = hass.states.get(entity_id)
    return state is not None and state.state not in ("off", *_UNAVAILABLE)


def is_switched(entity_id: str) -> bool:
    """True for a heater that only switches on and off (a smart plug)."""
    return not entity_id.startswith("climate.")


async def set_switched(
    hass: HomeAssistant, entity_id: str, on: bool, context: Context | None = None
) -> None:
    """Switch a plug-in heater on or off, if it isn't already."""
    wanted = "on" if on else "off"
    OWN_COMMANDS.expect(entity_id, mode=wanted)
    state = hass.states.get(entity_id)
    if state is not None and state.state == wanted:
        return
    domain = entity_id.split(".", 1)[0]
    await hass.services.async_call(
        domain,
        f"turn_{wanted}",
        {"entity_id": entity_id},
        blocking=False,
        context=OWN_COMMANDS.context(context),
    )
