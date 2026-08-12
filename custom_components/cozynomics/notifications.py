"""Delivering an event to whichever HA people opted in for it.

Home Assistant has no built-in "notify this person" resolution — a `person`
entity only carries a `user_id`. The concrete link to something that can
actually receive a push notification is: `person.user_id` -> the `mobile_app`
config entries registered by that user (each stores the registering user's id)
-> the `notify.*` entities living on those config entries. That's what
`notify_entities_for_person` walks. When a rule's person doesn't resolve to
any device (no mobile app installed yet, or a person with no linked HA user
at all), the message falls back to a `persistent_notification` rather than
being silently dropped.
"""

from __future__ import annotations

import logging

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from .const import DOMAIN
from .store import ConfigStore

_LOGGER = logging.getLogger(__name__)


def notify_entities_for_person(hass: HomeAssistant, person_entity_id: str) -> list[str]:
    """`notify.*` entity ids belonging to devices this person registered."""
    person_state = hass.states.get(person_entity_id)
    user_id = person_state.attributes.get("user_id") if person_state else None
    if not user_id:
        return []

    ent_reg = er.async_get(hass)
    targets: list[str] = []
    for entry in hass.config_entries.async_entries("mobile_app"):
        if entry.data.get("user_id") != user_id:
            continue
        targets.extend(
            e.entity_id
            for e in er.async_entries_for_config_entry(ent_reg, entry.entry_id)
            if e.domain == "notify"
        )
    return targets


async def async_dispatch(
    hass: HomeAssistant,
    store: ConfigStore,
    event_type: str,
    message: str,
    title: str = "CozyNomics",
    key: str | None = None,
) -> None:
    """Notify everyone who opted in to `event_type`; nobody opted in means
    nothing happens — this is a preference, not a mandatory alert.

    `key` disambiguates the persistent-notification fallback (e.g. a room
    id) so two unrelated events of the same type — two different rooms both
    needing their radiator opened — don't collide on one notification_id and
    silently overwrite each other.
    """
    rules = [
        r
        for r in store.data.get("notification_rules", [])
        if r["event_type"] == event_type and r.get("enabled", True)
    ]
    if not rules:
        return

    sent = False
    for rule in rules:
        targets = notify_entities_for_person(hass, rule["person_entity_id"])
        if not targets:
            continue
        try:
            await hass.services.async_call(
                "notify",
                "send_message",
                {"message": message, "title": title},
                target={"entity_id": targets},
                blocking=False,
            )
            sent = True
        except Exception:  # noqa: BLE001 - one bad target must not block the rest
            _LOGGER.exception("Failed to notify %s", rule["person_entity_id"])

    if not sent:
        # At least one person opted in but none resolved to a real device —
        # don't lose the message, surface it where anyone logged into HA
        # will see it.
        try:
            await hass.services.async_call(
                "persistent_notification",
                "create",
                {
                    "title": title,
                    "message": message,
                    "notification_id": f"{DOMAIN}_{event_type}_{key or 'default'}",
                },
                blocking=False,
            )
        except Exception:  # noqa: BLE001 - notification delivery must not crash the coordinator
            _LOGGER.exception("Failed to create fallback persistent notification")
