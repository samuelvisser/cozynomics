"""Alerts: something a person should know about, told to Home Assistant.

CozyNomics only tells; Home Assistant decides who hears it and how. Every
alert is

  * a persistent notification in Home Assistant itself (replaced by the next
    alert with the same `notification_id`), with a link to the page where
    the person acts on it, and
  * a `cozynomics_alert` event, for automations: a push to a phone, a
    critical alert, a light that flashes. Its data:

      kind             what happened ("frost_emergency", "radiator_advice", ...)
      urgent           whether a person is needed now (an emergency)
      room_id, room_name
      title, message   ready to show as they are
      entity_id        the entity to act on (a setting, a device), or None
      url              a Home Assistant page to open for it (relative, such
                       as "/config/devices/device/<id>"), or None

Sending pushes is left to an automation on that event, so phones, sounds
and quiet hours are set where the rest of the house's notifications are;
`url` is what such a push opens when tapped.
"""

from __future__ import annotations

from urllib.parse import quote

from homeassistant.components import persistent_notification
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from .const import DOMAIN

EVENT_ALERT = f"{DOMAIN}_alert"

KIND_FROST_EMERGENCY = "frost_emergency"
KIND_RADIATOR_ADVICE = "radiator_advice"
KIND_AC_NOT_OFF = "ac_not_off"
KIND_AC_ONLY_NO_HEAT = "ac_only_no_heat"


def entity_id_for(hass: HomeAssistant, domain: str, unique_id: str) -> str | None:
    """The current entity id of one of CozyNomics' own entities (a person may rename it)."""
    return er.async_get(hass).async_get_entity_id(domain, DOMAIN, unique_id)


def alert_link(
    hass: HomeAssistant, *, entity_id: str | None = None, room_id: str | None = None
) -> str | None:
    """The page to act on an alert: the device of `entity_id`, else the room's.

    A device page shows every control of that device, the setting to change
    included, and works in every house without a dashboard of its own. An
    entity without a device falls back to its history page.
    """
    if entity_id:
        entry = er.async_get(hass).async_get(entity_id)
        if entry is not None and entry.device_id:
            return f"/config/devices/device/{entry.device_id}"
        return f"/history?entity_id={quote(entity_id)}"
    if room_id:
        device = dr.async_get(hass).async_get_device(identifiers={(DOMAIN, f"room_{room_id}")})
        if device is not None:
            return f"/config/devices/device/{device.id}"
    return None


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
    entity_id: str | None = None,
    link_text: str | None = None,
) -> None:
    """Tell Home Assistant (see the module docstring).

    `entity_id` is what to act on; the alert links to it (else to its room).
    `link_text` names that link in the notification.
    """
    url = alert_link(hass, entity_id=entity_id, room_id=room_id)
    shown = message
    if url:
        shown += f"\n\n[{link_text or 'Open'}]({url})"
    persistent_notification.async_create(
        hass, shown, title=title, notification_id=notification_id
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
            "entity_id": entity_id,
            "url": url,
        },
    )


def clear_alert(hass: HomeAssistant, notification_id: str) -> None:
    """Take down an alert's notification once what it warned about is over."""
    persistent_notification.async_dismiss(hass, notification_id)
