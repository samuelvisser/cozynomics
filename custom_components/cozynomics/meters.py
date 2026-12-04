"""Each room's own meters: the fuel each heat channel used for it.

A house usually has one gas meter and one meter per AC outdoor unit, while
CozyNomics wants to know what each *room* costs. So it keeps a meter per
room and channel (channels.py) and splits the house's meters over them as
they run:

  * AC: a compressor group's power, over the indoor units that are heating
    or cooling at that moment, equally (an outdoor unit's own split isn't
    visible). Each share goes to its room's heating or cooling meter.
  * Gas: every rise of the space-heating gas meter, over the radiators that
    were heating since the last rise, by how far their valves were open
    (a manual radiator by its advised setting) times their room's volume.
    Radiators outside the rooms CozyNomics knows (`other_radiator_volume`)
    take their part too, so it isn't billed to the rooms.
  * Electric heaters: their rated power while on.

The totals are kept across restarts and shown as sensors (sensor.py), so
Home Assistant's long-term statistics keep their history for the warmth
fit (heat_yield.py).
"""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .channels import BY_KEY, room_channels, unit_groups
from .const import DIRECTION_COOL, DIRECTION_HEAT, DOMAIN, SOURCE_AC, SOURCE_BOILER, SOURCE_HEATER
from .decision import float_state
from .heaters import heater_on
from .valves import find_position_control

_LOGGER = logging.getLogger(__name__)

_STORAGE_KEY = f"{DOMAIN}.meters"
_STORAGE_VERSION = 1

# Power is integrated over at most this long between two readings, so a
# pause (a restart) isn't billed at the last power seen.
MAX_STEP = timedelta(minutes=5)
# A rise of the gas meter bigger than this (m³) in one go is a meter swap or
# a glitch, not heating.
MAX_GAS_STEP = 5.0
# The share of a group's power one unit takes counts it as running in one
# direction; units that are only on (fan, standby) take none.
_ACTION_DIRECTION = {"heating": DIRECTION_HEAT, "cooling": DIRECTION_COOL}
_MODE_DIRECTION = {"heat": DIRECTION_HEAT, "cool": DIRECTION_COOL, "dry": DIRECTION_COOL}
# The key the radiators outside CozyNomics rooms are counted under.
OTHER = "_other"


def ac_direction(hass: HomeAssistant, entity_id: str) -> str | None:
    """Which way an AC unit is working right now, if it is.

    Its `hvac_action` says so when the device reports it; otherwise its mode
    (heat, cool) stands in, and auto modes count as idle: without an action
    there's no telling which way they run.
    """
    state = hass.states.get(entity_id)
    if state is None or state.state in ("unknown", "unavailable", "off"):
        return None
    action = state.attributes.get("hvac_action")
    if action is not None:
        return _ACTION_DIRECTION.get(str(action))
    return _MODE_DIRECTION.get(state.state)


def ac_shares(
    hass: HomeAssistant, config: Mapping[str, Any]
) -> dict[tuple[str, str], float]:
    """Watts per (room, channel key) right now, from every metered group."""
    rooms_by_unit: dict[str, list[str]] = defaultdict(list)
    for room in config.get("rooms", []):
        for unit_id in room.get("ac_unit_ids", []):
            rooms_by_unit[unit_id].append(room["id"])
    units = config.get("ac_units", [])
    shares: dict[tuple[str, str], float] = defaultdict(float)
    for group in config.get("compressor_groups", []):
        power = float_state(hass, group.get("power_entity"))
        if not power or power <= 0:
            continue
        running = [
            (unit, direction)
            for unit in units
            if unit.get("group_id") == group["id"]
            and (direction := ac_direction(hass, unit["climate_entity"]))
        ]
        if not running:
            continue  # standby: nobody's heat or cold
        each = power / len(running)
        for unit, direction in running:
            rooms = rooms_by_unit.get(unit["id"]) or []
            for room_id in rooms:
                shares[(room_id, f"{SOURCE_AC}_{direction}")] += each / len(rooms)
    return dict(shares)


def heater_watts(hass: HomeAssistant, config: Mapping[str, Any]) -> dict[tuple[str, str], float]:
    """Watts per (room, heater channel) right now."""
    watts: dict[tuple[str, str], float] = {}
    for room in config.get("rooms", []):
        entities = room.get("heater_entities") or []
        power = room.get("heater_power") or 0
        if entities and power and any(heater_on(hass, e) for e in entities):
            on = sum(1 for e in entities if heater_on(hass, e)) / len(entities)
            watts[(room["id"], f"{SOURCE_HEATER}_{DIRECTION_HEAT}")] = power * on
    return watts


def valve_opening(
    hass: HomeAssistant, entity_id: str, held: float | None = None, boiler_firing: bool = False
) -> float:
    """How far (0 to 1) a radiator valve lets heat through right now.

    `held` is the opening (%) CozyNomics holds the valve at, if it does: such
    a valve reports itself idle (its setpoint is pushed out of the way), so
    the opening, while the boiler fires, is what counts. Otherwise the
    valve's own `hvac_action` says whether it lets heat through."""
    if held is not None:
        return max(0.0, min(1.0, held / 100)) if boiler_firing else 0.0
    state = hass.states.get(entity_id)
    if state is None or state.attributes.get("hvac_action") != "heating":
        return 0.0
    if (control := find_position_control(hass, entity_id)) is not None:
        opening = float_state(hass, control.opening_entity)
        if opening is not None:
            return max(0.0, min(1.0, opening / 100))
    return 1.0


def radiator_weights(
    hass: HomeAssistant,
    config: Mapping[str, Any],
    manual_settings: Mapping[str, float],
    boiler_firing: bool,
    valve_openings: Mapping[str, float | None] | None = None,
) -> dict[str, float]:
    """How much of the gas each room's radiators take right now: opening
    times volume. Manual radiators count at their advised setting (0 to 1)
    while the boiler fires; so do radiators outside CozyNomics rooms."""
    weights: dict[str, float] = {}
    for room in config.get("rooms", []):
        volume = float(room.get("volume") or 1.0)
        valves = room.get("radiator_entities") or []
        if valves:
            held = valve_openings or {}
            opening = sum(
                valve_opening(hass, v, held.get(v), boiler_firing) for v in valves
            ) / len(valves)
            if opening > 0:
                weights[room["id"]] = opening * volume
        elif room.get("manual_radiator") and boiler_firing:
            weights[room["id"]] = manual_settings.get(room["id"], 0.5) * volume
    other = float(config.get("boiler", {}).get("other_radiator_volume") or 0)
    if other > 0 and boiler_firing:
        weights[OTHER] = other
    return weights


class RoomMeters:
    """The running totals, per room and channel, kept across restarts."""

    def __init__(self, hass: HomeAssistant) -> None:
        self._hass = hass
        self._store: Store[dict[str, Any]] = Store(hass, _STORAGE_VERSION, _STORAGE_KEY)
        self.totals: dict[str, dict[str, float]] = {}
        self._last: datetime | None = None
        self._last_watts: dict[tuple[str, str], float] = {}
        self._gas_reading: float | None = None
        # Weight-seconds per room since the gas meter last rose.
        self._gas_weights: dict[str, float] = defaultdict(float)

    async def async_load(self) -> None:
        stored = await self._store.async_load() or {}
        self.totals = {
            room: {key: float(v) for key, v in channels.items() if key in BY_KEY}
            for room, channels in (stored.get("totals") or {}).items()
        }
        self._gas_reading = stored.get("gas_reading")

    def _save(self) -> None:
        self._store.async_delay_save(
            lambda: {"totals": self.totals, "gas_reading": self._gas_reading}, 300
        )

    def total(self, room_id: str, key: str) -> float:
        return self.totals.get(room_id, {}).get(key, 0.0)

    def _add(self, room_id: str, key: str, amount: float) -> None:
        if room_id == OTHER or amount <= 0:
            return
        room = self.totals.setdefault(room_id, {})
        room[key] = room.get(key, 0.0) + amount

    def update(
        self,
        config: Mapping[str, Any],
        *,
        manual_settings: Mapping[str, float] | None = None,
        boiler_firing: bool = False,
        valve_openings: Mapping[str, float | None] | None = None,
        now: datetime | None = None,
    ) -> None:
        """Add what was used since the last update. Call every cycle."""
        now = now or dt_util.utcnow()
        step = min(now - self._last, MAX_STEP) if self._last else timedelta(0)
        hours = max(step.total_seconds(), 0.0) / 3600
        # Power: the average of the last and this reading, over the step.
        watts = ac_shares(self._hass, config) | heater_watts(self._hass, config)
        if hours > 0:
            for room_key in set(watts) | set(self._last_watts):
                average = (watts.get(room_key, 0.0) + self._last_watts.get(room_key, 0.0)) / 2
                self._add(*room_key, average * hours / 1000)
        self._last_watts = watts
        # Gas: weigh the radiators over time, split each rise by that.
        weights = radiator_weights(
            self._hass, config, manual_settings or {}, boiler_firing, valve_openings
        )
        for room_id, weight in weights.items():
            self._gas_weights[room_id] += weight * step.total_seconds()
        self._split_gas(config)
        self._last = now
        self._ensure_rooms(config)
        self._save()

    def _split_gas(self, config: Mapping[str, Any]) -> None:
        general = config.get("general", {})
        entity = general.get("gas_heating_entity") or general.get("gas_usage_entity")
        reading = float_state(self._hass, entity)
        if reading is None:
            return
        previous, self._gas_reading = self._gas_reading, reading
        if previous is None:
            return
        rise = reading - previous
        if rise <= 0 or rise > MAX_GAS_STEP:
            return  # no heating, a reset, or a glitch
        total = sum(self._gas_weights.values())
        if total <= 0:
            return  # gas no radiator CozyNomics knows of asked for
        key = f"{SOURCE_BOILER}_{DIRECTION_HEAT}"
        for room_id, weight in self._gas_weights.items():
            self._add(room_id, key, rise * weight / total)
        self._gas_weights.clear()

    def _ensure_rooms(self, config: Mapping[str, Any]) -> None:
        """Every channel of every room has a total (0 to start)."""
        groups = unit_groups(config)
        for room in config.get("rooms", []):
            mine = self.totals.setdefault(room["id"], {})
            for c in room_channels(room, groups):
                mine.setdefault(c.key, 0.0)

