"""What smart radiator valves can do beyond being a thermostat.

Two capabilities, each found on the valve's own device through a small table
of profiles, so nothing has to be configured per valve:

  * External sensor: the valve regulates on the room's temperature sensor
    instead of its own reading next to the hot radiator.
  * Position: the valve can be told how far to open, so CozyNomics decides
    which radiators get hot water and how much, room by room.

External sensor
---------------

A thermostatic radiator valve measures temperature right next to the hot
radiator, so it reads warm and closes before the room is comfortable. Many
smart valves accept an external reading instead: CozyNomics writes the room's
own temperature sensor to it, and the valve regulates on that. A profile names
the `number` entity that takes the reading and, when the valve needs to be
told to use it, the `select` entity and the option that switch it over.

Supporting another valve family is adding a profile to
`EXTERNAL_SENSOR_PROFILES` or `POSITION_PROFILES`.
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
    # The options that mean "use the external reading", by what different
    # firmware and Zigbee2MQTT versions call it; the first one the select
    # offers is used.
    selector_options: tuple[str, ...] = ()
    # The options that mean "use your own sensor", to switch back to when
    # a room stops feeding its valves.
    local_options: tuple[str, ...] = ()
    # Valves fall back to their own sensor when the external reading goes
    # stale, so it is re-sent at least this often even when unchanged.
    refresh_interval: timedelta = timedelta(minutes=10)


EXTERNAL_SENSOR_PROFILES: tuple[ExternalSensorProfile, ...] = (
    # SONOFF TRVZB in Zigbee2MQTT (and the CozyNomics simulator's valves).
    ExternalSensorProfile(
        name="external_temperature_input",
        input_key="external_temperature_input",
        selector_key="temperature_sensor_select",
        selector_options=("remote_temperature", "external"),
        local_options=("local_temperature", "internal"),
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


@dataclass(frozen=True, slots=True)
class PositionProfile:
    """How one valve family takes an opening percentage.

    `opening_key` is the `number` that sets how far the valve opens while it
    calls for heat; `closing_key`, if any, how far it stays open while it
    doesn't, counted the other way round: 100 is fully closed. To hold a valve
    X % open, set opening X and closing 100 - X. Both are percentages.
    """

    name: str
    opening_key: str
    closing_key: str | None = None
    # A `switch` that must be off for the opening to apply (the valve's own
    # PID regulation), if the family has one.
    override_switch_key: str | None = None


POSITION_PROFILES: tuple[PositionProfile, ...] = (
    # SONOFF TRVZB in Zigbee2MQTT.
    PositionProfile(
        name="valve_opening_degree",
        opening_key="valve_opening_degree",
        closing_key="valve_closing_degree",
        override_switch_key="smart_temperature_control",
    ),
)


@dataclass(frozen=True, slots=True)
class PositionControl:
    """The entities one specific valve takes its opening through."""

    profile: PositionProfile
    opening_entity: str
    closing_entity: str | None
    override_switch: str | None = None


def _siblings(hass: HomeAssistant, entity_id: str) -> list[er.RegistryEntry] | None:
    registry = er.async_get(hass)
    entry = registry.async_get(entity_id)
    if entry is None or entry.device_id is None:
        return None
    return [
        e for e in er.async_entries_for_device(registry, entry.device_id) if e.disabled_by is None
    ]


def _find(siblings: list[er.RegistryEntry], domain: str, key: str | None) -> str | None:
    if key is None:
        return None
    return next(
        (e.entity_id for e in siblings if e.domain == domain and _matches(e, key)), None
    )


def find_position_control(
    hass: HomeAssistant,
    valve_entity_id: str,
    profiles: tuple[PositionProfile, ...] = POSITION_PROFILES,
) -> PositionControl | None:
    """The opening control on a valve's own device, if it has one."""
    if (siblings := _siblings(hass, valve_entity_id)) is None:
        return None
    for profile in profiles:
        if opening := _find(siblings, "number", profile.opening_key):
            return PositionControl(
                profile=profile,
                opening_entity=opening,
                closing_entity=_find(siblings, "number", profile.closing_key),
                override_switch=_find(siblings, "switch", profile.override_switch_key),
            )
    return None


def same_device(hass: HomeAssistant, entity_a: str | None, entity_b: str | None) -> bool:
    """Whether two entities belong to one device (a room measured by its own
    valve: feeding that reading back to the valve would only echo it)."""
    if not entity_a or not entity_b:
        return False
    registry = er.async_get(hass)
    a, b = registry.async_get(entity_a), registry.async_get(entity_b)
    return bool(a and b and a.device_id and a.device_id == b.device_id)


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
