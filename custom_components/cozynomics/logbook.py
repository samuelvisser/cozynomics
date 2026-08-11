"""Logbook descriptions for CozyNomics's own decision events.

Registers a describer for `cozynomics_decision` — fired by the coordinator
under the same Context as the entities it goes on to command, which is what
surfaces this as the "triggered by" annotation on those entities' own
Logbook entries (see homeassistant.components.logbook.processor's
ContextAugmenter) instead of the generic "Via Climate" fallback. Mirrors how
core integrations like automation/script attach meaning to their own fired
events — see their logbook.py platforms.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from homeassistant.components.logbook import (
    LOGBOOK_ENTRY_CONTEXT_ID,
    LOGBOOK_ENTRY_ENTITY_ID,
    LOGBOOK_ENTRY_MESSAGE,
    LOGBOOK_ENTRY_NAME,
    LazyEventPartialState,
)
from homeassistant.core import HomeAssistant, callback

from .const import DIRECTION_HEAT, DOMAIN, EVENT_DECISION, MODE_OFF, SOURCE_AC, SOURCE_BOILER


def _reason_message(data: dict[str, Any]) -> str:
    """Turn the raw facts a decision was fired with into a sentence.

    Deliberately built from raw facts (source/direction/target/current/note)
    rather than a pre-formatted string from the coordinator, so richer
    reasoning — the cost estimator's projected €/hour comparison, once it
    exists — can extend this one place without changing what gets fired.
    """
    if data.get("mode") == MODE_OFF:
        return "turned off"
    if data.get("window_open"):
        return "paused — a window is open"

    source = data.get("source")
    direction = data.get("direction")
    target = data.get("target")
    current = data.get("current")
    note = data.get("note") or ""

    temps = (
        f" ({current:.1f}°C → {target:.1f}°C)"
        if isinstance(target, (int, float)) and isinstance(current, (int, float))
        else ""
    )

    if source == SOURCE_BOILER:
        message = f"heating via the boiler{temps}"
        if note:
            message = f"{message} — {note}"
    elif source == SOURCE_AC:
        verb = "heating" if direction == DIRECTION_HEAT else "cooling"
        message = f"{verb} via the AC unit{temps}"
        if note:
            message = f"{message} — {note}"
    elif direction is None:
        message = "reached target — comfort satisfied, nothing running"
    else:
        # Nothing is being commanded, but there's a specific reason why
        # (forced to a source that isn't wired up, no capable device at
        # all) — `note` already spells it out, so use it directly rather
        # than a generic fallback.
        message = note or f"wants to {direction} but nothing capable is wired up for this room"

    return message


@callback
def async_describe_events(
    hass: HomeAssistant,
    async_describe_event: Callable[
        [str, str, Callable[[LazyEventPartialState], dict[str, Any]]], None
    ],
) -> None:
    """Describe cozynomics_decision events for the Logbook."""

    @callback
    def describe(event: LazyEventPartialState) -> dict[str, Any]:
        data = event.data
        return {
            LOGBOOK_ENTRY_NAME: "CozyNomics",
            LOGBOOK_ENTRY_MESSAGE: _reason_message(data),
            LOGBOOK_ENTRY_ENTITY_ID: data.get("entity_id"),
            LOGBOOK_ENTRY_CONTEXT_ID: event.context_id,
        }

    async_describe_event(DOMAIN, EVENT_DECISION, describe)
