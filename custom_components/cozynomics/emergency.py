"""Emergency notifications: something needs a person now.

Sent to every notify service in the house settings (`notify_services`, such
as notify.mobile_app_phone) as a critical alert, which the Home Assistant
app plays even on silent (iOS) or at high priority (Android), and kept as a
persistent notification in Home Assistant itself.
"""

from __future__ import annotations

import logging

from homeassistant.components import persistent_notification
from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)

# What the Companion apps read as "critical": iOS plays the sound even on
# silent, Android delivers it at once.
CRITICAL_DATA = {
    "push": {"sound": {"name": "default", "critical": 1, "volume": 1.0}},
    "ttl": 0,
    "priority": "high",
}


def send_emergency(
    hass: HomeAssistant,
    services: list[str],
    *,
    title: str,
    message: str,
    notification_id: str,
) -> None:
    persistent_notification.async_create(
        hass, message, title=title, notification_id=notification_id
    )
    for service in services:
        domain, _, name = service.partition(".")
        if domain != "notify" or not name:
            _LOGGER.warning("Not a notify service: %s", service)
            continue
        hass.async_create_task(
            hass.services.async_call(
                "notify", name, {"title": title, "message": message, "data": CRITICAL_DATA}
            ),
            f"cozynomics_emergency_{notification_id}",
        )
