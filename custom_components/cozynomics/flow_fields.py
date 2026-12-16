"""Declarative form fields for the config, options and subentry flows.

Every form CozyNomics shows is a list of `Field`s. The same list builds the
voluptuous schema (with the current values pre-filled, grouped into
collapsible sections) and reads the submitted values back into a flat dict,
so adding a setting is adding one `Field` and its label in strings.json.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import voluptuous as vol
from homeassistant.components.binary_sensor import BinarySensorDeviceClass
from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.data_entry_flow import section
from homeassistant.helpers import selector


@dataclass(frozen=True, slots=True)
class Field:
    """One setting on a form.

    `default` is for fields that always hold a value (toggles, choices);
    fields without one are optional and start empty unless a current or
    suggested value exists.
    """

    key: str
    selector: selector.Selector
    section: str | None = None
    required: bool = False
    default: Any = None


@dataclass(frozen=True, slots=True)
class Section:
    key: str
    collapsed: bool = True


def build_schema(
    fields: Sequence[Field],
    values: Mapping[str, Any],
    sections: Iterable[Section] = (),
) -> vol.Schema:
    """A form for `fields`, pre-filled from `values`."""
    grouped: dict[str | None, dict[vol.Marker, selector.Selector]] = {}
    for field in fields:
        value = values.get(field.key)
        if field.default is not None:
            marker_cls = vol.Required if field.required else vol.Optional
            marker = marker_cls(field.key, default=field.default if value is None else value)
        elif field.required:
            marker = vol.Required(field.key, description={"suggested_value": value})
        else:
            marker = vol.Optional(field.key, description={"suggested_value": value})
        grouped.setdefault(field.section, {})[marker] = field.selector

    schema: dict[vol.Marker, Any] = dict(grouped.pop(None, {}))
    for sec in sections:
        if sec.key in grouped:
            schema[vol.Optional(sec.key)] = section(
                vol.Schema(grouped.pop(sec.key)), {"collapsed": sec.collapsed}
            )
    if grouped:
        raise ValueError(f"Fields reference undeclared sections: {sorted(grouped)}")
    return vol.Schema(schema)


def read_input(fields: Sequence[Field], user_input: Mapping[str, Any]) -> dict[str, Any]:
    """Flatten submitted (possibly sectioned) input. A field the user cleared
    is missing from the input and comes back as None, so clearing works."""
    out: dict[str, Any] = {}
    for field in fields:
        source = user_input.get(field.section, {}) if field.section else user_input
        out[field.key] = source.get(field.key)
    return out


# -- Selectors used across the forms -------------------------------------


def entity(
    domain: str | list[str],
    *,
    device_class: str | list[str] | None = None,
    multiple: bool = False,
) -> selector.EntitySelector:
    config = selector.EntitySelectorConfig(domain=domain, multiple=multiple)
    if device_class is not None:
        config["device_class"] = device_class
    return selector.EntitySelector(config)


def choice(
    options: Sequence[str], translation_key: str, *, multiple: bool = False
) -> selector.SelectSelector:
    return selector.SelectSelector(
        selector.SelectSelectorConfig(
            options=list(options),
            translation_key=translation_key,
            mode=selector.SelectSelectorMode.LIST if multiple else selector.SelectSelectorMode.DROPDOWN,
            multiple=multiple,
        )
    )


def number(
    minimum: float, maximum: float, step: float | str, unit: str | None = None
) -> selector.NumberSelector:
    config = selector.NumberSelectorConfig(
        min=minimum, max=maximum, step=step, mode=selector.NumberSelectorMode.BOX
    )
    if unit:
        config["unit_of_measurement"] = unit
    return selector.NumberSelector(config)


TEMPERATURE_SENSOR = entity("sensor", device_class=SensorDeviceClass.TEMPERATURE)
POWER_SENSOR = entity("sensor", device_class=SensorDeviceClass.POWER)
WINDOW_SENSORS = entity(
    "binary_sensor",
    device_class=[
        BinarySensorDeviceClass.WINDOW,
        BinarySensorDeviceClass.DOOR,
        BinarySensorDeviceClass.OPENING,
        BinarySensorDeviceClass.GARAGE_DOOR,
    ],
    multiple=True,
)
# An AC fan mode: the usual ones, or whatever a unit calls its own; "none"
# leaves the fan alone.
AC_FAN_CHOICE = selector.SelectSelector(
    selector.SelectSelectorConfig(
        options=["none", "quiet", "low", "medium", "middle", "high", "auto"],
        translation_key="ac_fan_choice",
        mode=selector.SelectSelectorMode.DROPDOWN,
        custom_value=True,
    )
)
# An AC night mode (the CN105 boards' Off, Level 1, Level 2), or whatever a
# unit calls its own; "none" leaves it alone.
AC_NIGHT_CHOICE = selector.SelectSelector(
    selector.SelectSelectorConfig(
        options=["none", "off", "level 1", "level 2"],
        translation_key="ac_night_choice",
        mode=selector.SelectSelectorMode.DROPDOWN,
        custom_value=True,
    )
)
# The choice each level setting (auto_level.LEVEL_SETTINGS) offers.
LEVEL_SETTING_CHOICES = {"ac_fan_mode": AC_FAN_CHOICE, "ac_night_mode": AC_NIGHT_CHOICE}
TOGGLE = selector.BooleanSelector()
TEXT = selector.TextSelector()
TEXT_LIST = selector.TextSelector(selector.TextSelectorConfig(multiple=True))
DATE = selector.DateSelector()
TIME = selector.TimeSelector()
AREAS = selector.AreaSelector(selector.AreaSelectorConfig(multiple=True))
