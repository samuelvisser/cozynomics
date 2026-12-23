"""Alerts: something a person should know about, told to Home Assistant.

CozyNomics only tells; Home Assistant decides who hears it and how. Every
alert is

  * a persistent notification in Home Assistant itself (replaced by the next
    alert with the same `notification_id`), and
  * a `cozynomics_alert` event, for automations: a push to a phone, a
    critical alert, a light that flashes. Its data:

      kind             what happened ("frost_emergency", "radiator_advice", ...)
      urgent           whether a person is needed now (an emergency)
      room_id, room_name
      title, message   ready to show as they are

Sending pushes is left to an automation on that event, so phones, sounds
and quiet hours are set where the rest of the house's notifications are.
"""

from __future__ import annotations

from homeassistant.components import persistent_notification
from homeassistant.core import HomeAssistant

from .const import DOMAIN

EVENT_ALERT = f"{DOMAIN}_alert"

KIND_FROST_EMERGENCY = "frost_emergency"
KIND_RADIATOR_ADVICE = "radiator_advice"
KIND_AC_NOT_OFF = "ac_not_off"


def send_alert(
    hass: HomeAssistant,
    kind: str,
    *,
    title: str,
    message: str,
    notification_id: str,
    urgent: bool = False,
    room_id: str | None = None,
    room_name: str | None = None,
) -> None:
    """Tell Home Assistant (see the module docstring)."""
    persistent_notification.async_create(
        hass, message, title=title, notification_id=notification_id
    )
    hass.bus.async_fire(
        EVENT_ALERT,
        {
            "kind": kind,
            "urgent": urgent,
            "room_id": room_id,
            "room_name": room_name,
            "title": title,
            "message": message,
        },
    )


def clear_alert(hass: HomeAssistant, notification_id: str) -> None:
    """Take down an alert's notification once what it warned about is over."""
    persistent_notification.async_dismiss(hass, notification_id)
