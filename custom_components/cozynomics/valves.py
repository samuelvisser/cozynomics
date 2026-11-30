"""Radiator valves that can regulate on the room's temperature instead of their own.

A thermostatic radiator valve measures temperature right next to the hot
radiator, so it reads warm and closes before the room is comfortable. Many
smart valves accept an external reading instead: CozyNomics writes the room's
own temperature sensor to it, and the valve regulates on that.

Each valve family exposes this differently, so the knowledge lives in a small
table of profiles. A profile names the `number` entity that takes the reading
and, when the valve needs to be told to use it, the `select` entity and the
option that switch it over. Both are looked up on the valve's own device, so
nothing has to be configured per valve. Supporting another valve family is
adding a profile to `EXTERNAL_SENSOR_PROFILES`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er


@dataclass(frozen=True, slots=True)
class ExternalSensorProfile:
    """How one valve family takes an external temperature reading."""

    name: str
    # The key the value entity is known by: the end of its entity id or of
    # its unique id, or its translation key.
    input_key: str
    # The select that switches the valve to the external reading, if any.
    selector_key: str | None = None
    selector_option: str | None = None
    # Valves fall back to their own sensor when the external reading goes
    # stale, so it is re-sent at least this often even when unchanged.
    refresh_interval: timedelta = timedelta(minutes=10)


EXTERNAL_SENSOR_PROFILES: tuple[ExternalSensorProfile, ...] = (
    # SONOFF TRVZB in Zigbee2MQTT (and the CozyNomics simulator's valves).
    ExternalSensorProfile(
        name="external_temperature_input",
        input_key="external_temperature_input",
        selector_key="temperature_sensor_select",
        selector_option="external",
    ),
)


@dataclass(frozen=True, slots=True)
class ExternalSensor:
    """The entities one specific valve takes its external reading through."""

    profile: ExternalSensorProfile
    input_entity: str
    selector_entity: str | None


def _matches(entry: er.RegistryEntry, key: str) -> bool:
    return (
        entry.translation_key == key
        or entry.entity_id.endswith(f"_{key}")
        or key in (entry.unique_id or "")
    )


def find_external_sensor(
    hass: HomeAssistant,
    valve_entity_id: str,
    profiles: tuple[ExternalSensorProfile, ...] = EXTERNAL_SENSOR_PROFILES,
) -> ExternalSensor | None:
    """The external temperature input on a valve's own device, if it has one."""
    registry = er.async_get(hass)
    valve = registry.async_get(valve_entity_id)
    if valve is None or valve.device_id is None:
        return None
    siblings = [
        entry
        for entry in er.async_entries_for_device(registry, valve.device_id)
        if entry.disabled_by is None
    ]
    for profile in profiles:
        number = next(
            (e for e in siblings if e.domain == "number" and _matches(e, profile.input_key)),
            None,
        )
        if number is None:
            continue
        selector = (
            next(
                (e for e in siblings if e.domain == "select" and _matches(e, profile.selector_key)),
                None,
            )
            if profile.selector_key
            else None
        )
        return ExternalSensor(
            profile=profile,
            input_entity=number.entity_id,
            selector_entity=selector.entity_id if selector else None,
        )
    return None
