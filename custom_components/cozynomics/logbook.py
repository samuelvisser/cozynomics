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

from . import reasoning
from .const import DOMAIN, EVENT_DECISION


def _reason_message(data: dict[str, Any]) -> str:
    """Turn the raw facts a decision was fired with into a sentence — the
    Logbook replays this from stored event data (hence keyword args, not a
    live RoomDecision), so the sentence-building itself lives in
    reasoning.py where the room Reasoning sensor can share it."""
    return reasoning.describe(
        mode=data.get("mode"),
        window_open=bool(data.get("window_open")),
        source=data.get("source"),
        direction=data.get("direction"),
        target=data.get("target"),
        current=data.get("current"),
        note=data.get("note"),
        manual_radiator_needed=bool(data.get("manual_radiator_needed")),
        manual_radiator_priority=data.get("manual_radiator_priority"),
        manual_radiator_needed_prev=bool(data.get("manual_radiator_needed_prev")),
    )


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
