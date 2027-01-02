"""Keeping the boiler's own thermostat from calling for heat by itself.

A wall thermostat that drives the boiler (a Plugwise Emma) fires it
whenever its own room is below its setpoint, whatever CozyNomics wants. With
smart valves on every radiator that is pure waste: the boiler runs while
CozyNomics keeps the valves shut, because it heats that room with the AC.

So while CozyNomics doesn't want boiler heat for the thermostat's room, it
raises the thermostat's own temperature calibration just far enough that
the thermostat reads `thermostat_hold_margin` above its setpoint, and gives
it back 0 the moment that room wants the boiler. The setpoint on the wall
and in the Home app stays the room's real target, so turning the dial still
sets the room (linked_thermostat.py). What CozyNomics reads from the
thermostat is corrected back (corrections.py).

The shift never exceeds `thermostat_hold_max`. That bounds what is lost if
Home Assistant stops: the thermostat then heats on its own again, to at
worst that much below its setpoint. A room colder than that lets the
thermostat call; CozyNomics then opens that room's radiators, as it always
does while the thermostat calls (drivers._drive_valves).

The calibration lives on the device, so it carries over a restart as it
is: the thermostat keeps not calling, and after the restart CozyNomics reads
the shift back from the calibration entity. Nothing else needs keeping.

With heat source AC only, CozyNomics leaves the boiler and its thermostat
alone (Samuël's rule): the shift goes back to 0 and stays there, so the
thermostat runs on its own setpoint and real temperature.

Off (nothing changed) without a calibration entity, and with the boiler
demand strategy `thermostat_setpoint`, where raising that thermostat's
setpoint is how CozyNomics fires the boiler.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

from .const import BOILER_DEMAND_THERMOSTAT_SETPOINT, DEFAULT_BOILER
from .corrections import READINGS, Shift
from .guard import thermostat_rooms
from .overrides import OWN_COMMANDS, climate_target
from .roomtemp import raw_reading, room_sources

_LOGGER = logging.getLogger(__name__)

_HEATING_MODES = ("heat", "auto", "heat_cool")
_NO_DATA = (None, "unknown", "unavailable")

# The shift moves in steps this big, so a room temperature wobbling by a
# tenth doesn't rewrite the calibration every cycle...
STEP = 0.5
# ...and stays where it is while it is at most this much more than needed.
SLACK = 1.0
# How long a new shift may take to show up in the thermostat's readings;
# after that its readings count as they are.
SETTLE = timedelta(minutes=10)


def hold_offset(
    applied: float, setpoint: float, real: float, margin: float, maximum: float
) -> float:
    """The shift that keeps a thermostat reading `margin` above `setpoint`
    while the room is at `real`: the one `applied` now while that is enough
    and not much more, otherwise what is needed rounded up to `STEP`, never
    past `maximum` nor below 0."""
    needed = setpoint + margin - real
    if needed <= applied <= max(needed, 0.0) + SLACK and applied <= maximum:
        return applied
    if needed <= 0:
        return 0.0
    return min(maximum, math.ceil(needed / STEP - 1e-9) * STEP)


@dataclass(slots=True)
class HoldStatus:
    """What the hold does now (shown in the panel's overview)."""

    active: bool = False
    # °C the thermostat's calibration is raised by now.
    offset: float = 0.0
    # The room is colder than the largest shift can cover: the thermostat
    # may call anyway.
    short: bool = False
    # A new shift was sent and hasn't shown up in the readings yet.
    settling: bool = False


@dataclass(slots=True)
class _Pending:
    value: float
    since: datetime
    frozen: dict[str, float | None] = field(default_factory=dict)


def corrected_entities(
    hass: HomeAssistant, boiler: dict[str, Any], rooms: list[dict[str, Any]]
) -> set[str]:
    """What carries the thermostat's calibration: its climate entity, and
    every room temperature source on the same device (its temperature
    sensor; never its boiler water or hot water sensors, which no room
    counts)."""
    climate = boiler.get("climate_entity")
    calibration = boiler.get("thermostat_calibration_entity")
    entities = {climate} if climate else set()
    registry = er.async_get(hass)
    devices = {
        entry.device_id
        for entity_id in (calibration, climate)
        if entity_id and (entry := registry.async_get(entity_id)) and entry.device_id
    }
    if not devices:
        return entities
    for room in rooms:
        for source in room_sources(room):
            entry = registry.async_get(source.entity)
            if entry is not None and entry.device_id in devices:
                entities.add(source.entity)
    return entities


def shifted_history(
    hass: HomeAssistant, boiler: dict[str, Any], rooms: list[dict[str, Any]]
) -> dict[str, str]:
    """Each entity whose history carries the thermostat's calibration, with
    the calibration entity, so learning takes it off (history.py)."""
    calibration = boiler.get("thermostat_calibration_entity")
    if not calibration:
        return {}
    return {entity_id: calibration for entity_id in corrected_entities(hass, boiler, rooms)}


def _number(state: State | None) -> float | None:
    if state is None or state.state in _NO_DATA:
        return None
    try:
        return float(state.state)
    except (TypeError, ValueError):
        return None


class ThermostatHold:
    """Drives the boiler thermostat's calibration, once per cycle."""

    def __init__(self) -> None:
        self._pending: _Pending | None = None
        self.status = HoldStatus()

    def observe(
        self, hass: HomeAssistant, boiler: dict[str, Any], rooms: list[dict[str, Any]], now: datetime
    ) -> bool:
        """Register the shift in force, so readings are corrected before
        anything is decided on them (at the start of every cycle, and first
        of all just after a restart, when the thermostat still carries the
        shift from before). False while the hold is off."""
        calibration = boiler.get("thermostat_calibration_entity")
        if (
            not boiler.get("enabled")
            or not calibration
            or not boiler.get("climate_entity")
            or boiler.get("demand_strategy") == BOILER_DEMAND_THERMOSTAT_SETPOINT
        ):
            self._pending = None
            self.status = HoldStatus()
            READINGS.reset()
            return False
        applied = _number(hass.states.get(calibration))
        self._settle(hass, corrected_entities(hass, boiler, rooms), applied, now)
        self.status = HoldStatus(
            active=True, offset=applied or 0.0, settling=self._pending is not None
        )
        return True

    async def async_apply(
        self,
        hass: HomeAssistant,
        boiler: dict[str, Any],
        rooms: list[dict[str, Any]],
        boiler_rooms: set[str],
        holding: set[str],
        now: datetime,
        *,
        hands_off: bool = False,
    ) -> None:
        """Set the shift for this cycle. `boiler_rooms` are the rooms
        CozyNomics wants boiler heat for; `holding` the rooms it leaves
        alone for now (just after a restart). `hands_off`: CozyNomics leaves
        the boiler and its thermostat alone (heat source AC only), so the
        shift goes back to 0 and stays there."""
        if not self.observe(hass, boiler, rooms, now):
            return
        calibration = boiler["thermostat_calibration_entity"]
        applied = _number(hass.states.get(calibration))
        state = hass.states.get(boiler["climate_entity"])
        if applied is None or state is None or state.state in _NO_DATA or self._pending:
            return

        own_rooms = thermostat_rooms(rooms, boiler)
        if hands_off:
            wanted: float | None = 0.0
        elif own_rooms & holding:
            return
        else:
            wanted = self._wanted(
                hass, boiler, state, applied, own_rooms & boiler_rooms, bool(own_rooms)
            )
        if wanted is None:
            return
        wanted = _fit(hass.states.get(calibration), wanted)
        if abs(wanted - applied) < 0.05:
            return
        await self._async_send(hass, calibration, set(READINGS.entities), wanted, now)

    def _wanted(
        self,
        hass: HomeAssistant,
        boiler: dict[str, Any],
        state: State,
        applied: float,
        heat_wanted: set[str],
        has_room: bool,
    ) -> float | None:
        """The shift the thermostat should have; None to leave it."""
        if heat_wanted or not has_room or state.state not in _HEATING_MODES:
            return 0.0
        setpoint = climate_target(state)
        raw = raw_reading(hass, state.entity_id)
        if setpoint is None or raw is None:
            return None
        real = raw - applied
        margin = _setting(boiler, "thermostat_hold_margin")
        maximum = _setting(boiler, "thermostat_hold_max")
        offset = hold_offset(applied, setpoint, real, margin, maximum)
        self.status.short = setpoint + margin - real > maximum
        return offset

    def _settle(
        self, hass: HomeAssistant, entities: set[str], applied: float | None, now: datetime
    ) -> None:
        """Register the shifts in force, ending a change's freeze once the
        thermostat reports with the new shift (or after `SETTLE`)."""
        pending = self._pending
        if pending is not None:
            done = now - pending.since >= SETTLE
            if not done and applied is not None and abs(applied - pending.value) < 0.05:
                for entity_id in list(pending.frozen):
                    if self._shows(hass, entity_id, pending, applied):
                        pending.frozen.pop(entity_id)
                done = not any(v is not None for v in pending.frozen.values())
            if done:
                self._pending = pending = None
        READINGS.replace(
            {
                entity_id: Shift(
                    offset=applied,
                    frozen=pending.frozen.get(entity_id) if pending else None,
                )
                for entity_id in entities
            }
        )

    @staticmethod
    def _shows(hass: HomeAssistant, entity_id: str, pending: _Pending, applied: float) -> bool:
        """Whether an entity reported after the change, with a reading that
        carries the new shift: corrected with it, close to what it read just
        before."""
        state = hass.states.get(entity_id)
        frozen = pending.frozen.get(entity_id)
        if state is None or frozen is None:
            return True
        if state.last_reported < pending.since:
            return False
        raw = raw_reading(hass, entity_id)
        return raw is not None and abs(raw - applied - frozen) <= 0.3

    async def _async_send(
        self,
        hass: HomeAssistant,
        calibration: str,
        entities: set[str],
        value: float,
        now: datetime,
    ) -> None:
        # What every entity reads now, with the old shift, holds until the
        # thermostat reports with the new one.
        frozen = {
            entity_id: READINGS.correct(entity_id, raw_reading(hass, entity_id))
            for entity_id in entities
        }
        try:
            await hass.services.async_call(
                "number",
                "set_value",
                {"entity_id": calibration, "value": value},
                blocking=True,
                context=OWN_COMMANDS.context(),
            )
        except HomeAssistantError as err:
            _LOGGER.warning("Could not set %s to %s: %s", calibration, value, err)
            return
        _LOGGER.debug("Boiler thermostat calibration set to %s", value)
        self._pending = _Pending(value, now, frozen)
        self.status.settling = True
        for entity_id, value_before in frozen.items():
            if (shift := READINGS.shift(entity_id)) is not None:
                shift.frozen = value_before


def _setting(boiler: dict[str, Any], key: str) -> float:
    value = boiler.get(key)
    return float(value if value is not None else DEFAULT_BOILER[key])


def _fit(state: State | None, value: float) -> float:
    """`value` within the calibration entity's own limits and step."""
    if state is None:
        return value
    attrs = state.attributes
    try:
        low = float(attrs.get("min", -math.inf))
        high = float(attrs.get("max", math.inf))
        step = float(attrs.get("step") or 0)
    except (TypeError, ValueError):
        return value
    if step > 0:
        value = round(round(value / step) * step, 4)
    return min(max(value, low), high)
