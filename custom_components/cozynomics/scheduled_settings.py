"""Scheduled room settings: a schedule slot can set more than temperatures.

Besides its temperatures (number.py) and preset (select.py), a schedule slot
can set any setting listed in `SETTINGS` below, by writing the room's
`select.cozynomics_<room>_scheduled_<key>` entity: the AC fan (the bedroom's
night slot picks Quiet, its day slot Auto) and the AC's night mode (a select
on the AC's own device, such as the CN105 boards' "Night mode": Off, Level 1,
Level 2).

Each setting is applied to the room's devices once, when the schedule writes
it. A device that can't take it yet (offline, or switched off for a setting
that only works while running) gets it as soon as it can. A setting the
device forgets when switched off (night mode) is given again each time the
device starts running. Otherwise the device is left alone: a person changing it by hand keeps their choice until
the schedule writes the setting again. These writes are independent of the
temperature schedule: a slot that only sets the fan doesn't end a
temperature set by hand (schedule.py), and Away doesn't hold them back.

Adding a setting means adding a `ScheduledSetting` to `SETTINGS`: which of
the room's devices it applies to, the values they offer, and how to set and
read one. The select entities, the coordinator and the room's status pick
it up from there.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from homeassistant.core import Context, HomeAssistant
from homeassistant.helpers import entity_registry as er

_UNAVAILABLE = (None, "unknown", "unavailable")


@dataclass(frozen=True, slots=True)
class ScheduledSetting:
    """One room setting a schedule slot can set."""

    key: str
    name: str
    icon: str
    # The room's devices it applies to: (config, room) -> entity ids.
    devices: Callable[[dict[str, Any], dict[str, Any]], list[str]]
    # The values one device offers (its own spelling), [] when unknown.
    device_values: Callable[[HomeAssistant, str], list[str]]
    # The value a device has now (its own spelling), None when unknown.
    current: Callable[[HomeAssistant, str], str | None]
    # Set one device to a value (its own spelling).
    apply: Callable[[HomeAssistant, str, str, Context], Awaitable[None]]
    # Only set while the device runs (some units switch on when sent one).
    only_while_on: bool = False
    # The device forgets it when switched off: set it again on each start.
    again_on_start: bool = False
    # Whether a device has the setting at all (None: every device has it).
    has_it: Callable[[HomeAssistant, str], bool] | None = None


def display(value: str) -> str:
    """A device value as the select shows it: "quiet" -> "Quiet"."""
    return value[:1].upper() + value[1:] if value else value


def match(value: str, offered: list[str]) -> str | None:
    """The device's own spelling of `value`, matched ignoring case."""
    wanted = value.strip().casefold()
    return next((option for option in offered if option.casefold() == wanted), None)


# -- The settings ----------------------------------------------------------------


def _room_acs(config: dict[str, Any], room: dict[str, Any]) -> list[str]:
    units = {u["id"]: u.get("climate_entity") for u in config.get("ac_units", [])}
    return [units[u] for u in room.get("ac_unit_ids", []) if units.get(u)]


def _fan_modes(hass: HomeAssistant, entity_id: str) -> list[str]:
    state = hass.states.get(entity_id)
    return list(state.attributes.get("fan_modes") or []) if state is not None else []


def _fan_mode(hass: HomeAssistant, entity_id: str) -> str | None:
    state = hass.states.get(entity_id)
    return state.attributes.get("fan_mode") if state is not None else None


async def _set_fan_mode(hass: HomeAssistant, entity_id: str, value: str, context: Context) -> None:
    await hass.services.async_call(
        "climate",
        "set_fan_mode",
        {"entity_id": entity_id, "fan_mode": value},
        blocking=False,
        context=context,
    )


# Names of an AC's night mode control on its own device ("CLIM3_Night mode"
# on the CN105 boards; Mitsubishi's remote calls it Low noise).
NIGHT_MODE_NAMES = ("night mode", "low noise")


def _night_mode_select(hass: HomeAssistant, ac: str) -> str | None:
    """The night mode select on the AC's own device, if it has one."""
    registry = er.async_get(hass)
    entry = registry.async_get(ac)
    if entry is None or entry.device_id is None:
        return None
    for sibling in er.async_entries_for_device(registry, entry.device_id):
        if sibling.domain != "select" or sibling.disabled_by is not None:
            continue
        names = (sibling.name, sibling.original_name, sibling.entity_id.split(".", 1)[1])
        text = " ".join(n for n in names if n).casefold().replace("_", " ")
        if any(name in text for name in NIGHT_MODE_NAMES):
            return sibling.entity_id
    return None


def _has_night_mode(hass: HomeAssistant, ac: str) -> bool:
    return _night_mode_select(hass, ac) is not None


def _night_modes(hass: HomeAssistant, ac: str) -> list[str]:
    select = _night_mode_select(hass, ac)
    state = hass.states.get(select) if select else None
    return list(state.attributes.get("options") or []) if state is not None else []


def _night_mode(hass: HomeAssistant, ac: str) -> str | None:
    select = _night_mode_select(hass, ac)
    state = hass.states.get(select) if select else None
    return state.state if state is not None else None


async def _set_night_mode(hass: HomeAssistant, ac: str, value: str, context: Context) -> None:
    if (select := _night_mode_select(hass, ac)) is None:
        return
    await hass.services.async_call(
        "select",
        "select_option",
        {"entity_id": select, "option": value},
        blocking=False,
        context=context,
    )


AC_FAN_MODE = ScheduledSetting(
    key="ac_fan_mode",
    name="Scheduled AC fan",
    icon="mdi:fan-clock",
    devices=_room_acs,
    device_values=_fan_modes,
    current=_fan_mode,
    apply=_set_fan_mode,
    only_while_on=True,
)

AC_NIGHT_MODE = ScheduledSetting(
    key="ac_night_mode",
    name="Scheduled AC night mode",
    icon="mdi:weather-night",
    devices=_room_acs,
    device_values=_night_modes,
    current=_night_mode,
    apply=_set_night_mode,
    only_while_on=True,
    again_on_start=True,
    has_it=_has_night_mode,
)

SETTINGS: dict[str, ScheduledSetting] = {s.key: s for s in (AC_FAN_MODE, AC_NIGHT_MODE)}


# -- What the schedule asked, and what still has to reach a device ---------------


@dataclass(slots=True)
class _Scheduled:
    value: str
    # Devices that haven't been given it yet.
    pending: set[str] = field(default_factory=set)


class ScheduledSettings:
    """Each room's scheduled settings, and the devices still to set."""

    def __init__(self) -> None:
        self._values: dict[tuple[str, str], _Scheduled] = {}
        # Whether each device ran at the last look, to catch it starting.
        self._running: dict[str, bool] = {}

    def value(self, room_id: str, key: str) -> str | None:
        scheduled = self._values.get((room_id, key))
        return scheduled.value if scheduled else None

    def restore(self, room_id: str, key: str, value: str) -> None:
        """The value from before a restart. The devices got it then (or a
        person has changed them since), so nothing is pending."""
        self._values.setdefault((room_id, key), _Scheduled(value))

    def schedule(self, config: dict[str, Any], room: dict[str, Any], key: str, value: str) -> None:
        """A schedule set the room's `key` to `value`: every device gets it."""
        devices = SETTINGS[key].devices(config, room)
        self._values[(room["id"], key)] = _Scheduled(value, set(devices))

    def pending(self, room_id: str, key: str) -> set[str]:
        scheduled = self._values.get((room_id, key))
        return set(scheduled.pending) if scheduled else set()

    def forget(self, room_ids: set[str]) -> None:
        for room_key in [k for k in self._values if k[0] not in room_ids or k[1] not in SETTINGS]:
            del self._values[room_key]

    async def async_apply(
        self, hass: HomeAssistant, config: dict[str, Any], context: Context
    ) -> None:
        """Give each pending device its room's scheduled value, where it
        can take it now."""
        rooms = {room["id"]: room for room in config.get("rooms", [])}
        self.forget(set(rooms))
        for (room_id, key), scheduled in self._values.items():
            setting = SETTINGS[key]
            devices = set(setting.devices(config, rooms[room_id]))
            scheduled.pending &= devices
            if setting.again_on_start:
                scheduled.pending |= {d for d in devices if self._started(hass, d)}
            for entity_id in sorted(scheduled.pending):
                state = hass.states.get(entity_id)
                if state is None or state.state in _UNAVAILABLE:
                    continue
                if setting.only_while_on and state.state == "off":
                    continue
                value = match(scheduled.value, setting.device_values(hass, entity_id))
                if value is None:
                    # This device has no such value: nothing to give it.
                    scheduled.pending.discard(entity_id)
                    continue
                if setting.current(hass, entity_id) != value:
                    await setting.apply(hass, entity_id, value, context)
                scheduled.pending.discard(entity_id)
        devices = {
            device
            for room in rooms.values()
            for setting in SETTINGS.values()
            for device in setting.devices(config, room)
        }
        self._running = {device: _running(hass.states.get(device)) for device in devices}

    def _started(self, hass: HomeAssistant, entity_id: str) -> bool:
        """Whether the device went from off to running since the last look."""
        return self._running.get(entity_id) is False and _running(hass.states.get(entity_id))


def _running(state: Any) -> bool:
    return state is not None and state.state not in ("off", *_UNAVAILABLE)


def options(hass: HomeAssistant, setting: ScheduledSetting, devices: list[str]) -> list[str]:
    """The values a select offers: those of any of the room's devices,
    in the order the first device lists them."""
    seen: dict[str, str] = {}
    for entity_id in devices:
        for value in setting.device_values(hass, entity_id):
            seen.setdefault(value.casefold(), display(value))
    return list(seen.values())


def room_settings(
    hass: HomeAssistant, config: dict[str, Any], room: dict[str, Any]
) -> list[ScheduledSetting]:
    """The settings a room's schedule can set: those it has devices for."""
    return [
        setting
        for setting in SETTINGS.values()
        if any(
            setting.has_it is None or setting.has_it(hass, device)
            for device in setting.devices(config, room)
        )
    ]
