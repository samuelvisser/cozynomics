"""Scheduled room settings: a schedule slot can set more than temperatures.

Besides its temperatures (number.py) and preset (select.py), a schedule slot
can set any setting listed in `SETTINGS` below, by writing the room's
`select.cozynomics_<room>_scheduled_<key>` entity. The first one is the AC
fan: the bedroom's night slot picks Quiet, its day slot Auto.

Each setting is applied to the room's devices once, when the schedule writes
it. A device that can't take it yet (offline, or switched off for a setting
that only works while running) gets it as soon as it can. After that the
device is left alone.

A person changing it on a device (the remote, the app, a dashboard) keeps
their choice until the schedule writes the setting again, and through that
write too if they made it within the room's override window before it (2
hours by default), as with temperatures (schedule.py): the write after that
applies. A change counts as one by hand when the device's value moves while
it runs, other than by CozyNomics. These writes are independent of the
temperature schedule: a slot that only sets the fan doesn't end a
temperature set by hand, and a temperature change doesn't end a fan set by
hand. Pausing schedules (schedule_pause.py) doesn't hold them back.

Adding a setting means adding a `ScheduledSetting` to `SETTINGS`: which of
the room's devices it applies to, the values they offer, and how to set and
read one. The select entities, the coordinator and the room's status pick
it up from there.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from homeassistant.core import Context, HomeAssistant

from .schedule import ManualHold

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

SETTINGS: dict[str, ScheduledSetting] = {s.key: s for s in (AC_FAN_MODE,)}


# -- What the schedule asked, and what still has to reach a device ---------------


@dataclass(slots=True)
class _Scheduled:
    # The schedule's value; None while it never set one.
    value: str | None
    # Devices that haven't been given what they should have yet.
    pending: set[str] = field(default_factory=set)


@dataclass(slots=True)
class _Seen:
    """A device's value when last looked at, and whether it ran then."""

    value: str | None
    running: bool
    # Set when CozyNomics sent `value`: when, and what the device had before.
    # Until it reports the new value, the old one isn't a change by hand.
    sent_at: datetime | None = None
    before: str | None = None


# How long a device may take to report a value CozyNomics sent it.
SEND_GRACE = timedelta(minutes=2)


def _same(a: str | None, b: str | None) -> bool:
    return (a or "").casefold() == (b or "").casefold()


class ScheduledSettings:
    """Each room's scheduled settings, the devices still to set, and the
    settings a person changed by hand."""

    def __init__(self) -> None:
        self._values: dict[tuple[str, str], _Scheduled] = {}
        # (room, key) -> the hand change holding the schedule back.
        self._holds: dict[tuple[str, str], ManualHold] = {}
        # (room, key, device) -> what it showed last.
        self._seen: dict[tuple[str, str, str], _Seen] = {}
        # (room, key) -> a value CozyNomics itself wants for now (the AC fan
        # of an auto level), above the schedule's.
        self._overrides: dict[tuple[str, str], str] = {}
        # (room, key, device) -> what it had when an override began, given
        # back when it ends if the schedule never set a value.
        self._before: dict[tuple[str, str, str], str | None] = {}

    def value(self, room_id: str, key: str) -> str | None:
        scheduled = self._values.get((room_id, key))
        return scheduled.value if scheduled else None

    def held(self, room_id: str, key: str) -> bool:
        """Whether a change by hand holds the schedule's value back."""
        return (room_id, key) in self._holds

    def restore(self, room_id: str, key: str, value: str) -> None:
        """The value from before a restart. The devices got it then (or a
        person has changed them since), so nothing is pending."""
        self._values.setdefault((room_id, key), _Scheduled(value))

    def schedule(
        self,
        config: dict[str, Any],
        room: dict[str, Any],
        key: str,
        value: str,
        now: datetime,
        window: timedelta,
    ) -> bool:
        """A schedule set the room's `key` to `value`. Returns whether it
        applies: every device gets it, unless a change by hand made within
        `window` before this holds through it."""
        room_key = (room["id"], key)
        hold = self._holds.get(room_key)
        if hold is not None and hold.survives(now, window):
            self._values[room_key] = _Scheduled(value)
            return False
        self._holds.pop(room_key, None)
        if room_key in self._overrides:
            # Kept for when the override ends.
            self._values[room_key] = _Scheduled(value)
            return True
        devices = SETTINGS[key].devices(config, room)
        self._values[room_key] = _Scheduled(value, set(devices))
        return True

    def override(
        self,
        hass: HomeAssistant,
        config: dict[str, Any],
        room: dict[str, Any],
        key: str,
        value: str | None,
    ) -> None:
        """CozyNomics itself wants `value` for the room's `key` for now (the
        AC fan an auto level asks for), above the schedule's; None: no
        longer. A change reaches every device once, like a schedule write,
        and a person changing a device keeps their choice until the next.
        When it ends, the devices get the schedule's value, or the one they
        had before it began."""
        room_key = (room["id"], key)
        if self._overrides.get(room_key) == value:
            return
        setting = SETTINGS[key]
        devices = setting.devices(config, room)
        if room_key not in self._overrides:
            for entity_id in devices:
                self._before[(*room_key, entity_id)] = setting.current(hass, entity_id)
        if value is None:
            self._overrides.pop(room_key, None)
        else:
            self._overrides[room_key] = value
        scheduled = self._values.setdefault(room_key, _Scheduled(None))
        scheduled.pending = set(devices)

    def _target(self, room_id: str, key: str, entity_id: str) -> str | None:
        """What a device of the room should get now."""
        if (value := self._overrides.get((room_id, key))) is not None:
            return value
        scheduled = self._values.get((room_id, key))
        if scheduled is not None and scheduled.value is not None:
            return scheduled.value
        return self._before.get((room_id, key, entity_id))

    def pending(self, room_id: str, key: str) -> set[str]:
        scheduled = self._values.get((room_id, key))
        return set(scheduled.pending) if scheduled else set()

    def forget(self, room_ids: set[str]) -> None:
        for room_key in [k for k in self._values if k[0] not in room_ids or k[1] not in SETTINGS]:
            del self._values[room_key]
        for room_key in [k for k in self._holds if k[0] not in room_ids or k[1] not in SETTINGS]:
            del self._holds[room_key]
        for room_key in [k for k in self._overrides if k[0] not in room_ids or k[1] not in SETTINGS]:
            del self._overrides[room_key]
        for before_key in [k for k in self._before if k[0] not in room_ids or k[1] not in SETTINGS]:
            del self._before[before_key]
        for seen_key in [k for k in self._seen if k[0] not in room_ids or k[1] not in SETTINGS]:
            del self._seen[seen_key]

    def observe(self, hass: HomeAssistant, config: dict[str, Any], now: datetime) -> None:
        """Notice settings a person changed on a device: its value moved
        while it ran, and not to what CozyNomics sent it."""
        for room in config.get("rooms", []):
            for setting in SETTINGS.values():
                for entity_id in setting.devices(config, room):
                    state = hass.states.get(entity_id)
                    if state is None or state.state in _UNAVAILABLE:
                        continue  # no reading: what was seen still stands
                    running = state.state != "off"
                    value = setting.current(hass, entity_id)
                    seen_key = (room["id"], setting.key, entity_id)
                    seen = self._seen.get(seen_key)
                    if seen is not None and seen.sent_at is not None and not _same(value, seen.value):
                        if now - seen.sent_at < SEND_GRACE:
                            continue  # still on its way
                        if _same(value, seen.before):
                            # It never took it: nobody changed anything.
                            self._seen[seen_key] = _Seen(value, running)
                            continue
                    if (
                        seen is not None
                        and seen.running
                        and running
                        and value is not None
                        and seen.value is not None
                        and not _same(value, seen.value)
                    ):
                        self._changed_by_hand(room["id"], setting.key, entity_id, now)
                    self._seen[seen_key] = _Seen(value, running)

    def _changed_by_hand(self, room_id: str, key: str, entity_id: str, now: datetime) -> None:
        self._holds[(room_id, key)] = ManualHold(since=now)
        if (scheduled := self._values.get((room_id, key))) is not None:
            scheduled.pending.discard(entity_id)  # their choice, not the schedule's

    async def async_apply(
        self, hass: HomeAssistant, config: dict[str, Any], context: Context, now: datetime
    ) -> None:
        """Give each pending device its room's scheduled value, where it
        can take it now."""
        rooms = {room["id"]: room for room in config.get("rooms", [])}
        self.forget(set(rooms))
        for (room_id, key), scheduled in self._values.items():
            if not scheduled.pending:
                continue
            setting = SETTINGS[key]
            devices = set(setting.devices(config, rooms[room_id]))
            scheduled.pending &= devices
            for entity_id in sorted(scheduled.pending):
                state = hass.states.get(entity_id)
                if state is None or state.state in _UNAVAILABLE:
                    continue
                if setting.only_while_on and state.state == "off":
                    continue
                target = self._target(room_id, key, entity_id)
                value = (
                    match(target, setting.device_values(hass, entity_id))
                    if target is not None
                    else None
                )
                if value is None:
                    # This device has no such value: nothing to give it.
                    scheduled.pending.discard(entity_id)
                    continue
                before = setting.current(hass, entity_id)
                if before != value:
                    await setting.apply(hass, entity_id, value, context)
                # What it shows from now on is CozyNomics', not a person's.
                self._seen[(room_id, key, entity_id)] = _Seen(
                    value, state.state != "off", sent_at=now, before=before
                )
                scheduled.pending.discard(entity_id)
                if (room_id, key) not in self._overrides:
                    self._before.pop((room_id, key, entity_id), None)


def options(hass: HomeAssistant, setting: ScheduledSetting, devices: list[str]) -> list[str]:
    """The values a select offers: those of any of the room's devices,
    in the order the first device lists them."""
    seen: dict[str, str] = {}
    for entity_id in devices:
        for value in setting.device_values(hass, entity_id):
            seen.setdefault(value.casefold(), display(value))
    return list(seen.values())


def room_settings(config: dict[str, Any], room: dict[str, Any]) -> list[ScheduledSetting]:
    """The settings a room's schedule can set: those it has devices for."""
    return [s for s in SETTINGS.values() if s.devices(config, room)]
