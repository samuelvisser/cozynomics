"""Drivers: turn each cycle's room decisions into commands for real devices.

There is one driver per kind of device:

  * AC units are held at the room's target while they serve a room, and the
    inverter modulates. They are switched off once, when CozyNomics stops
    using them, and then left alone, so a unit you run by hand keeps running.
    Fan speed and vanes are never touched.
  * Radiator valves get the room's target while the room needs boiler heat
    and a standby setpoint otherwise (never "off", so a valve keeps
    protecting its room if CozyNomics stops). Valves that accept an external
    temperature reading are fed the room's own sensor (see valves.py).
  * The boiler gets the house's demand through a demand strategy
    (`BOILER_DEMAND_DRIVERS`), chosen in the boiler options.

Every command carries the Context of the room decision that caused it, which
is what links it to CozyNomics's reasoning in the Logbook (see logbook.py).
"""

from __future__ import annotations

import logging
import math
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any, Protocol

from homeassistant.components.climate import ClimateEntityFeature
from homeassistant.core import Context, HomeAssistant, State
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import (
    BOILER_DEMAND_FLOW_SETPOINT,
    BOILER_DEMAND_HVAC_MODE,
    BOILER_DEMAND_THERMOSTAT_SETPOINT,
    DEFAULT_GENERAL,
    DIRECTION_COOL,
    DIRECTION_HEAT,
    DOMAIN,
    MODE_OFF,
    SOURCE_AC,
    SOURCE_BOILER,
    SOURCE_HEATER,
    VALVE_IDLE_OFF,
    VALVE_CONTROL_POSITION,
)
from .config_model import with_room_overrides
from .decision import BoilerStatus, RoomDecision, float_attr, float_state
from .ac_running import MAX_RETRY_INTERVAL, OffConfirmation, reports_running
from .alerts import KIND_AC_NOT_OFF, clear_alert, send_alert
from .auto_level import device_setpoint
from .auto_level import level as auto_level
from .full_blast import DEVICE_SETPOINT as FULL_BLAST_SETPOINT
from .night import flow_setpoint as night_flow
from .night import is_night, valve_settings
from .guard import thermostat_calling, thermostat_rooms
from .heaters import heater_available, heater_on, is_switched, set_switched
from .overrides import OWN_COMMANDS, climate_target
from .room_mode import ROOM_MODE_FROST, ROOM_MODE_OFF, frost_flow_setpoint
from .roomtemp import room_current, room_measured, room_sources
from .valves import (
    PositionControl,
    find_external_sensor,
    find_position_control,
    same_device,
)

_LOGGER = logging.getLogger(__name__)


_STORAGE_KEY = f"{DOMAIN}.drivers"
_STORAGE_VERSION = 1
_UNAVAILABLE = (None, "unknown", "unavailable")

# A thermostat_setpoint boiler only fires in these modes. Any other mode (off,
# or cool in summer) is the user's own choice, so CozyNomics leaves it alone
# and treats the boiler as unavailable.
_THERMOSTAT_HEATING_MODES = ("heat", "auto", "heat_cool")


def _ac_alert_id(entity_id: str) -> str:
    return f"{DOMAIN}_ac_not_off_{entity_id}"


# -- Service helpers ----------------------------------------------------------


async def set_hvac_mode(
    hass: HomeAssistant,
    entity_id: str,
    mode: str,
    context: Context | None = None,
    *,
    force: bool = False,
) -> None:
    """Set a climate entity's mode as CozyNomics. Skipped when the entity
    already reports `mode`, unless `force`: the entity's state can be wrong
    (an "off" the unit never took, see ac_running.py)."""
    OWN_COMMANDS.expect(entity_id, mode=mode)
    state = hass.states.get(entity_id)
    if not force and state is not None and state.state == mode:
        return
    await hass.services.async_call(
        "climate",
        "set_hvac_mode",
        {"entity_id": entity_id, "hvac_mode": mode},
        blocking=False,
        context=OWN_COMMANDS.context(context),
    )


def target_data(
    hass: HomeAssistant, entity_id: str, target: float, direction: str | None = None
) -> dict[str, Any] | None:
    """The `climate.set_temperature` data that gives a climate entity
    `target`, or None when it already has it. Entities with a single target
    get `temperature`. Entities that only take a range (a Plugwise Emma in
    Zigbee2MQTT) get the edge that matters for `direction`, the low edge
    when heating, and keep the other edge, widened if needed."""
    state = hass.states.get(entity_id)
    features = int(state.attributes.get("supported_features", 0)) if state else 0
    single = not (features & ClimateEntityFeature.TARGET_TEMPERATURE_RANGE) or (
        features & ClimateEntityFeature.TARGET_TEMPERATURE
    )
    if single:
        current = float_attr(hass, entity_id, "temperature")
        if current is not None and abs(current - target) < 0.05:
            return None
        return {"temperature": target}
    low = float_attr(hass, entity_id, "target_temp_low")
    high = float_attr(hass, entity_id, "target_temp_high")
    step = float_attr(hass, entity_id, "target_temp_step") or 0.5
    if direction == DIRECTION_COOL:
        if high is not None and abs(high - target) < 0.05:
            return None
        high = target
        low = min(low if low is not None else target - step, target - step)
    else:
        if low is not None and abs(low - target) < 0.05:
            return None
        low = target
        high = max(high if high is not None else target + step, target + step)
    return {"target_temp_low": low, "target_temp_high": high}


async def set_target(
    hass: HomeAssistant,
    entity_id: str,
    target: float,
    context: Context | None = None,
    direction: str | None = None,
) -> None:
    """Set a climate entity's target as CozyNomics (see `target_data`)."""
    OWN_COMMANDS.expect(entity_id, target=target)
    if (data := target_data(hass, entity_id, target, direction)) is None:
        return
    await hass.services.async_call(
        "climate",
        "set_temperature",
        {"entity_id": entity_id, **data},
        blocking=False,
        context=OWN_COMMANDS.context(context),
    )


async def set_climate(
    hass: HomeAssistant,
    entity_id: str,
    direction: str | None,
    target: float | None,
    context: Context | None = None,
) -> None:
    """Point a climate entity at what it should be doing: off, or heating or
    cooling toward `target`. Only sends what differs from its current state."""
    await set_hvac_mode(hass, entity_id, direction or "off", context)
    if direction is not None and target is not None:
        await set_target(hass, entity_id, target, context, direction)


def fit_to_device(
    hass: HomeAssistant, entity_id: str, value: float, direction: str | None = None
) -> float:
    """`value` as the device can take it: within its min and max, and on its
    step. Heating rounds up and cooling rounds down, so a unit with whole
    degrees never undershoots the room's target."""
    step = float_attr(hass, entity_id, "target_temp_step")
    if step:
        units = value / step
        if direction == DIRECTION_COOL:
            units = math.floor(units + 1e-9)
        elif direction == DIRECTION_HEAT:
            units = math.ceil(units - 1e-9)
        else:
            units = round(units)
        value = round(units * step, 2)
    if (low := float_attr(hass, entity_id, "min_temp")) is not None:
        value = max(value, low)
    if (high := float_attr(hass, entity_id, "max_temp")) is not None:
        value = min(value, high)
    return value


def _offline(hass: HomeAssistant, entity_id: str) -> bool:
    state = hass.states.get(entity_id)
    return state is None or state.state in ("unavailable", "unknown")


def _room_off(decision: RoomDecision | None) -> bool:
    """The room is switched off: none of its ACs may run, whoever turned
    them on, and whether CozyNomics still knew it had."""
    return decision is not None and decision.mode == MODE_OFF and not decision.pinned_device


def _is_on(hass: HomeAssistant, entity_id: str) -> bool:
    state = hass.states.get(entity_id)
    return state is not None and state.state not in ("off", "unavailable", "unknown")


def boiler_available(hass: HomeAssistant, boiler: dict[str, Any]) -> bool:
    """Whether rooms can be routed to the boiler right now."""
    flow = boiler.get("demand_strategy") == BOILER_DEMAND_FLOW_SETPOINT
    entity_id = boiler.get("flow_entity" if flow else "climate_entity")
    if not (boiler.get("enabled") and entity_id):
        return False
    state = hass.states.get(entity_id)
    if state is None or state.state in _UNAVAILABLE:
        return False
    if boiler.get("demand_strategy") == BOILER_DEMAND_THERMOSTAT_SETPOINT:
        return state.state in _THERMOSTAT_HEATING_MODES
    if flow and (thermostat := boiler.get("climate_entity")):
        # The boiler's own thermostat switched off by hand is a master
        # switch: no boiler heat from CozyNomics either. Rooms use their AC.
        own = hass.states.get(thermostat)
        if own is not None and own.state == "off":
            return False
    return True


# -- Boiler demand strategies ---------------------------------------------------


class BoilerDemandDriver(Protocol):
    async def async_apply(
        self, hass: HomeAssistant, boiler: dict[str, Any], status: BoilerStatus
    ) -> None: ...

    async def async_release(self, hass: HomeAssistant, boiler: dict[str, Any]) -> bool:
        """Hand back whatever this strategy asked of the boiler, once, when
        CozyNomics stops running it (AC only). False while the device can't
        be reached yet (then it is tried again next cycle)."""
        ...


class HvacModeDemand:
    """The boiler's climate entity is a master switch, kept in heat; whatever
    aggregates the radiator valves decides when the flame fires."""

    async def async_apply(
        self, hass: HomeAssistant, boiler: dict[str, Any], status: BoilerStatus
    ) -> None:
        await set_hvac_mode(hass, boiler["climate_entity"], "heat")

    async def async_release(self, hass: HomeAssistant, boiler: dict[str, Any]) -> bool:
        return True  # it only ever kept heat mode on: nothing to give back


class ThermostatSetpointDemand:
    """The boiler's climate entity is a wall thermostat that fires the boiler
    while its own room is below its setpoint (a Plugwise Emma without
    External Control).

    While any room needs boiler heat, its setpoint is raised to
    `demand_offset` above the thermostat's own temperature, so it fires. The
    setpoint only goes up while demand lasts (no Zigbee chatter as the
    temperature wobbles) and never past `max_setpoint`, which bounds how warm
    the thermostat's own room can get. Without demand it goes back to the
    setpoint it had before demand raised it (what the household set), or to
    `standby_setpoint` when one is configured.

    CozyNomics never changes the thermostat's mode. If CozyNomics stops, the
    thermostat keeps the last setpoint and keeps heating on its own.
    """

    def __init__(self) -> None:
        self._held: float | None = None
        # The thermostat's own setpoint from before demand raised it; kept
        # across restarts by `Drivers`.
        self.restore: float | None = None

    async def async_apply(
        self, hass: HomeAssistant, boiler: dict[str, Any], status: BoilerStatus
    ) -> None:
        entity_id = boiler["climate_entity"]
        if not boiler_available(hass, boiler):
            self._held = None
            return

        standby = boiler.get("standby_setpoint")
        if status.firing:
            if self._held is None and self.restore is None:
                # Demand starts: remember where the thermostat was, so it
                # goes back there once demand ends.
                self.restore = climate_target(hass.states.get(entity_id))
            own = float_attr(hass, entity_id, "current_temperature")
            wanted = (own + boiler["demand_offset"]) if own is not None else boiler["max_setpoint"]
            wanted = max(wanted, self._held or wanted, standby or wanted)
            wanted = min(wanted, boiler["max_setpoint"])
            wanted = fit_to_device(hass, entity_id, wanted, DIRECTION_HEAT)
            self._held = wanted
        else:
            self._held = None
            back_to = standby if standby is not None else self.restore
            self.restore = None
            if back_to is None:
                # Nothing to go back to: leave the thermostat as it is.
                status.setpoint = climate_target(hass.states.get(entity_id))
                return
            wanted = fit_to_device(hass, entity_id, back_to)

        status.setpoint = wanted
        await set_target(hass, entity_id, wanted, direction=DIRECTION_HEAT)

    async def async_release(self, hass: HomeAssistant, boiler: dict[str, Any]) -> bool:
        """Demand raised the setpoint: back to the household's (or the
        standby setpoint), as when demand ends. Nothing raised: left alone."""
        if self._held is None and self.restore is None:
            return True
        if not boiler_available(hass, boiler):
            return False
        back_to = boiler.get("standby_setpoint")
        if back_to is None:
            back_to = self.restore
        self._held, self.restore = None, None
        if back_to is not None:
            entity_id = boiler["climate_entity"]
            await set_target(
                hass, entity_id, fit_to_device(hass, entity_id, back_to), direction=DIRECTION_HEAT
            )
        return True


def valve_calling(state: State | None) -> bool:
    """Whether a radiator valve wants heat on its own (e.g. its frost
    standby), so the boiler must fire for it.

    Its `hvac_action` alone isn't enough: a SONOFF TRVZB can keep reporting
    heating long after it closed, at a standby setpoint far below the room.
    That kept the boiler firing for nobody, past the guard for manual
    radiators (guard.py). So a valve that reports its own temperature only
    counts while that is below its setpoint."""
    if state is None or state.attributes.get("hvac_action") != "heating":
        return False
    current = state.attributes.get("current_temperature")
    target = climate_target(state)
    if current is None or target is None:
        return True
    try:
        return float(current) < target
    except (TypeError, ValueError):
        return True


def fit_flow(value: float) -> float:
    """Whole degrees, so a wobbling outside temperature doesn't rewrite the
    boiler's setpoint every cycle."""
    return float(round(value))


def _idle(decision: RoomDecision, standby: float | None) -> float | None:
    """What the room's radiator valves hold while it needs no heat: frost
    protection's temperature for now while in it, else the house's standby."""
    return decision.frost_limit if decision.frost_limit is not None else standby


def at_standby(state: State | None, standby: float | None) -> bool:
    """Whether a radiator valve is set no higher than the frost standby: it
    asks for heat only to keep its room from freezing. In a room CozyNomics
    guards against frost itself (room_mode.py), that call doesn't fire the
    boiler: the room turns on instead and the cheapest source heats it. A
    TRVZB at standby also reports heating long after it closed."""
    target = climate_target(state) if state is not None else None
    return standby is not None and target is not None and target <= standby + 0.25


class FlowSetpointDemand:
    """CozyNomics asks the boiler for a flow temperature through a number
    entity while rooms need heat, and for 0 otherwise.

    0 hands the boiler back to its own thermostat (Plugwise External
    Control), so does a value that isn't refreshed in time, so a stopped
    CozyNomics never leaves the house unheated. While the value is set, the
    thermostat's own anti-cycling is off, so the burner is held on for
    `min_on_minutes` and off for `min_off_minutes` at least.
    """

    def __init__(self) -> None:
        self._on = False
        self._since: datetime | None = None
        self._written: tuple[float, datetime] | None = None

    def _wanted(self, now: datetime, demand: bool, boiler: dict[str, Any]) -> bool:
        if demand == self._on:
            return self._on
        if self._since is not None:
            hold = boiler["min_on_minutes"] if self._on else boiler["min_off_minutes"]
            if (now - self._since).total_seconds() < float(hold) * 60:
                return self._on
        self._on, self._since = demand, now
        return self._on

    async def async_apply(
        self, hass: HomeAssistant, boiler: dict[str, Any], status: BoilerStatus
    ) -> None:
        entity_id = boiler["flow_entity"]
        if not boiler_available(hass, boiler):
            self._written = None
            return
        now = dt_util.utcnow()
        on = self._wanted(now, status.firing, boiler)
        status.firing = on
        if not on:
            value = 0.0
        elif status.frost_only:
            outside = float_state(hass, status.general.get("outside_temp_entity"))
            value = fit_flow(frost_flow_setpoint(boiler, outside))
        else:
            value = night_flow(
                boiler, night=is_night(hass, status.general), full_blast=status.full_blast
            )
        status.setpoint = value
        current = float_state(hass, entity_id)
        stale = (
            self._written is None
            or self._written[0] != value
            or (now - self._written[1]).total_seconds() >= float(boiler["flow_refresh_seconds"])
        )
        # 0 needs no refresh: lapsing hands control back just the same.
        if (value == 0 and current == 0) or (value > 0 and not stale and current == value):
            return
        await self._set(hass, entity_id, value)
        self._written = (value, now)

    async def async_release(self, hass: HomeAssistant, boiler: dict[str, Any]) -> bool:
        """0 hands the boiler back to its own thermostat. Written only if
        CozyNomics' own demand is still on it."""
        entity_id = boiler["flow_entity"]
        state = hass.states.get(entity_id)
        if state is None or state.state in ("unavailable", "unknown"):
            return False
        self._on, self._since = False, None
        if self._written is not None and self._written[0] > 0 and float_state(hass, entity_id):
            await self._set(hass, entity_id, 0.0)
        self._written = None
        return True

    @staticmethod
    async def _set(hass: HomeAssistant, entity_id: str, value: float) -> None:
        domain = entity_id.split(".", 1)[0]
        await hass.services.async_call(
            domain,
            "set_value",
            {"entity_id": entity_id, "value": value},
            blocking=False,
            context=OWN_COMMANDS.context(),
        )


BOILER_DEMAND_DRIVERS: dict[str, Callable[[], BoilerDemandDriver]] = {
    BOILER_DEMAND_HVAC_MODE: HvacModeDemand,
    BOILER_DEMAND_THERMOSTAT_SETPOINT: ThermostatSetpointDemand,
    BOILER_DEMAND_FLOW_SETPOINT: FlowSetpointDemand,
}


# -- Radiator valve opening -----------------------------------------------------

# A valve under position control that should stay open gets this setpoint
# (clamped to what it accepts), so it never stops calling on its own.
VALVE_FORCE_OPEN_SETPOINT = 35.0
# A thermostatic valve giving a radiator base under an AC is set this much
# below the room's target.
ASSIST_VALVE_OFFSET = 1.0


def valve_opening(target: float | None, current: float | None, boiler: dict[str, Any]) -> float:
    """How far a room's valves open (0-100 %) while it calls for boiler heat.

    Proportional to how far the room is below its target: fully open at
    `valve_full_open_below` degrees under it, never less than
    `valve_min_opening` while the room calls (including the last bit of the
    comfort band above the target, where the decision loop still holds the
    room on heat), and never more than `valve_max_opening`. Rounded to 5 % so small temperature wobbles don't make
    the motor hunt. Without a reading, the valve opens fully.
    """
    if target is None:
        return 0.0
    maximum = max_opening(boiler)
    minimum = min(float(boiler.get("valve_min_opening", 20)), maximum)
    if current is None:
        return maximum
    full_below = float(boiler.get("valve_full_open_below", 1.0)) or 1.0
    share = min(1.0, max(0.0, (target - current) / full_below))
    opening = minimum + (maximum - minimum) * share
    return float(min(maximum, max(minimum, 5 * round(opening / 5))))


def max_opening(boiler: dict[str, Any]) -> float:
    """The most a room's valves open in normal operation (the room's own
    `valve_max_opening`, else the boiler's); full blast ignores it."""
    value = boiler.get("valve_max_opening")
    return float(min(100.0, max(5.0, value))) if value is not None else 100.0


def capped_opening(opening: float, boiler: dict[str, Any]) -> float:
    return min(opening, max_opening(boiler))


def spared_opening(opening: float, share: float | None, boiler: dict[str, Any]) -> float:
    """A valve opening cut to `share` of itself while another room's full
    blast makes the water hotter (night.hot_water_share), rounded to 5 % and
    never under `valve_min_opening`."""
    if share is None or opening <= 0:
        return opening
    minimum = min(float(boiler.get("valve_min_opening", 20)), opening)
    return float(max(minimum, 5 * round(opening * share / 5)))


def _noisy_setpoint(
    hass: HomeAssistant, decision: RoomDecision, entity_id: str
) -> float | None:
    """An AC's or smart heater's setpoint on the room's auto level."""
    return device_setpoint(
        decision.target,
        decision.current,
        decision.direction != DIRECTION_COOL,
        auto_level(decision.auto_level),
        float_attr(hass, entity_id, "current_temperature"),
    )


# -- The drivers ----------------------------------------------------------------


class Drivers:
    """Applies a cycle's decisions to the AC units, valves and boiler."""

    def __init__(self, hass: HomeAssistant) -> None:
        self._hass = hass
        self._store: Store[dict[str, Any]] = Store(hass, _STORAGE_VERSION, _STORAGE_KEY)
        # AC units CozyNomics switched on and hasn't released yet. Persisted,
        # so a restart still releases a unit it turned on before.
        self._driven_ac: set[str] = set()
        # AC units that say "off" but whose own sensor says they still run.
        self._off_check = OffConfirmation()
        self._boiler_demand: dict[str, BoilerDemandDriver] = {}
        self._fed: dict[str, tuple[float, datetime]] = {}
        # The boiler thermostat's own setpoint while demand has raised it.
        self._boiler_restore: float | None = None
        self._switched_off: set[str] = set()
        # Electric heaters CozyNomics switched on, released like the ACs.
        self._driven_heaters: set[str] = set()
        # How far (%) CozyNomics holds each radiator valve open, as of the
        # last cycle; None for a valve that regulates itself (no position
        # control, or set by hand to its own setpoint). The radiator's
        # true state: a valve held open reports itself idle.
        self.valve_openings: dict[str, float | None] = {}
        # AC only (hands off): whether what CozyNomics asked of the boiler
        # and the valves has been handed back. Persisted, so a restart in AC
        # only doesn't hand back again (over a boiler run by hand since).
        self._handed_back = False

    async def async_load(self) -> None:
        data = await self._store.async_load() or {}
        self._driven_ac = set(data.get("driven_ac", []))
        self._driven_heaters = set(data.get("driven_heaters", []))
        self._boiler_restore = data.get("boiler_restore")
        self._handed_back = bool(data.get("boiler_handed_back", False))

    def _data(self) -> dict[str, Any]:
        return {
            "driven_ac": sorted(self._driven_ac),
            "driven_heaters": sorted(self._driven_heaters),
            "boiler_restore": self._boiler_restore,
            "boiler_handed_back": self._handed_back,
        }

    def _save(self) -> None:
        self._store.async_delay_save(self._data, 5)

    async def async_drive(
        self,
        config: dict[str, Any],
        decisions: list[RoomDecision],
        contexts: dict[str, Context],
        *,
        hold_off: bool = False,
        boiler_hands_off: bool = False,
    ) -> BoilerStatus:
        """Drive every device. `hold_off` (boiler only) switches off any AC that is
        on, also ones CozyNomics didn't turn on (a schedule or automation).
        `boiler_hands_off` (AC only): the ACs and heaters only; the boiler,
        its thermostat and the radiator valves are left alone, after what
        CozyNomics asked of them is handed back once (`_hand_back`)."""
        await self._drive_ac(config, decisions, contexts, hold_off)
        await self._drive_heaters(decisions, contexts, hold_off)
        if boiler_hands_off:
            if not self._handed_back and await self._hand_back(config, decisions, contexts):
                self._handed_back = True
                # Right away: a restart before a delayed save would hand
                # back again, over whatever a person set since.
                await self._store.async_save(self._data())
            boiler = config.get("boiler", {})
            return BoilerStatus(enabled=bool(boiler.get("enabled")), hands_off=True)
        if self._handed_back:
            self._handed_back = False  # running the boiler again
            self._save()
        await self._drive_valves(config, decisions, contexts)
        return await self._drive_boiler(config, decisions)

    async def _hand_back(
        self,
        config: dict[str, Any],
        decisions: list[RoomDecision],
        contexts: dict[str, Context],
    ) -> bool:
        """AC only starts: give the boiler and the valves back to themselves.

        The boiler demand goes back to what it was without CozyNomics (a flow
        temperature of 0 hands the boiler to its own thermostat). Each
        radiator valve regulates itself again, on its own sensor, at its
        room's heating target (frost protection's temperature for a room in
        it; a room switched fully off keeps its valves off),
        with any opening CozyNomics held let go. So a boiler someone runs by
        hand in AC only heats rooms to their targets, and nothing heats a
        room that is off. After this, CozyNomics sends them nothing until
        the house leaves AC only. False: the boiler couldn't be reached yet.
        """
        hass = self._hass
        boiler = config.get("boiler", {})
        rooms = {room["id"]: room for room in config.get("rooms", [])}
        standby = boiler.get("valve_standby_temp")
        for decision in decisions:
            room = rooms.get(decision.room_id, {})
            ctx = contexts.get(decision.room_id)
            thermostat = hass.states.get(room.get("thermostat_entity") or "")
            room_on = decision.room_mode not in (ROOM_MODE_OFF, ROOM_MODE_FROST) and (
                thermostat is not None and thermostat.state not in ("off", "unavailable", "unknown")
            )
            target = climate_target(thermostat) if room_on else _idle(decision, standby)
            control = room.get("valve_control") or boiler.get("valve_control")
            if decision.room_mode == ROOM_MODE_OFF or target is None:
                continue  # fully off: its valves stay off, as they are
            for valve in decision.radiator_entities:
                position = (
                    find_position_control(hass, valve)
                    if control == VALVE_CONTROL_POSITION
                    else None
                )
                setpoint = fit_to_device(hass, valve, target, DIRECTION_HEAT)
                if position is not None:
                    # Closed at `setpoint`: thermostatic again, fully open
                    # below it and shut above it.
                    await self._position_valve(valve, position, 0.0, setpoint, ctx)
                else:
                    await set_climate(hass, valve, DIRECTION_HEAT, setpoint, ctx)
                await self._unfeed_valve(valve, ctx)
        self.valve_openings = {
            valve: None for decision in decisions for valve in decision.radiator_entities
        }
        flow = boiler.get("demand_strategy") == BOILER_DEMAND_FLOW_SETPOINT
        if not (boiler.get("enabled") and boiler.get("flow_entity" if flow else "climate_entity")):
            return True
        strategy = boiler.get("demand_strategy", BOILER_DEMAND_HVAC_MODE)
        demand = self._boiler_demand.get(strategy)
        if demand is None:
            demand = self._boiler_demand[strategy] = BOILER_DEMAND_DRIVERS[strategy]()
            if hasattr(demand, "restore"):
                demand.restore = self._boiler_restore
        if not await demand.async_release(hass, boiler):
            return False
        if self._boiler_restore is not None and getattr(demand, "restore", None) is None:
            self._boiler_restore = None
            self._save()
        return True

    # -- AC ---------------------------------------------------------------------

    async def _drive_ac(
        self,
        config: dict[str, Any],
        decisions: list[RoomDecision],
        contexts: dict[str, Context],
        hold_off: bool = False,
    ) -> None:
        hass = self._hass
        units = {u["id"]: u.get("climate_entity") for u in config.get("ac_units", [])}
        serving: dict[str, RoomDecision] = {}
        owner: dict[str, RoomDecision] = {}
        # ACs in a room following a device set by hand: off, unless helping.
        quiet: set[str] = set()
        for decision in decisions:
            for unit_id in decision.ac_unit_ids:
                owner.setdefault(unit_id, decision)
                if decision.pinned_device and units.get(unit_id) not in decision.helper_devices:
                    quiet.add(unit_id)
                    continue
                if decision.source == SOURCE_AC and decision.direction is not None:
                    serving.setdefault(unit_id, decision)

        # Left as they are: set by hand (a pin, or during full blast), or in
        # a room held just after startup.
        pinned = {d.pinned_device for d in decisions if d.pinned_device}
        pinned |= {device for d in decisions for device in d.hand_set}
        pinned |= {
            units[unit_id]
            for d in decisions
            if d.holding
            for unit_id in d.ac_unit_ids
            if units.get(unit_id)
        }
        before = set(self._driven_ac)
        for unit in config.get("ac_units", []):
            entity_id = unit.get("climate_entity")
            if not entity_id:
                continue
            if entity_id in pinned:
                # Someone set it by hand: leave it, but take it back (and
                # release it if nothing needs it) once the override ends.
                state = hass.states.get(entity_id)
                if state is not None and state.state not in ("off", "unavailable", "unknown"):
                    self._driven_ac.add(entity_id)
                else:
                    self._driven_ac.discard(entity_id)
                continue
            if decision := serving.get(unit["id"]):
                wanted = (
                    FULL_BLAST_SETPOINT[decision.full_blast]
                    if decision.full_blast
                    else _noisy_setpoint(hass, decision, entity_id)
                )
                target = (
                    fit_to_device(hass, entity_id, wanted, decision.direction)
                    if wanted is not None
                    else None
                )
                await set_climate(
                    hass, entity_id, decision.direction, target, contexts.get(decision.room_id)
                )
                self._driven_ac.add(entity_id)
            elif entity_id in self._driven_ac or (
                (hold_off or unit["id"] in quiet or _room_off(owner.get(unit["id"])))
                and _is_on(hass, entity_id)
            ):
                if _offline(hass, entity_id):
                    # It can't take the command (just after a restart, or
                    # its board rebooting): keep it ours and switch it off
                    # once it's back, or it would run on with nobody
                    # releasing it.
                    continue
                if not _is_on(hass, entity_id):
                    self._driven_ac.discard(entity_id)  # off: released
                    continue
                room = owner.get(unit["id"])
                await set_climate(
                    hass, entity_id, None, None, contexts.get(room.room_id) if room else None
                )
                # Still ours until it reports off: a unit that misses the
                # command (its board rebooting just then) would otherwise
                # run on with nobody to switch it off.

        await self._confirm_ac_off(config, owner, contexts)

        # Units no longer in the config at all are released too.
        configured = {u.get("climate_entity") for u in config.get("ac_units", [])}
        for entity_id in self._driven_ac - configured:
            await set_climate(hass, entity_id, None, None)
        self._driven_ac &= configured
        if self._driven_ac != before:
            self._save()

    async def _confirm_ac_off(
        self,
        config: dict[str, Any],
        owner: dict[str, RoomDecision],
        contexts: dict[str, Context],
    ) -> None:
        """Send "off" again to every AC unit that says it is off while its own
        device says it still runs (see ac_running.py), whoever switched it
        off: its climate entity shows "off", so that is what was asked."""
        hass = self._hass
        seconds = config.get("general", {}).get("ac_off_confirm_seconds")
        if seconds is None:
            seconds = DEFAULT_GENERAL["ac_off_confirm_seconds"]
        checked: set[str] = set()
        names = {r["id"]: r.get("name") for r in config.get("rooms", [])}
        now = dt_util.utcnow()
        for unit in config.get("ac_units", []):
            entity_id = unit.get("climate_entity")
            if not entity_id:
                continue
            checked.add(entity_id)
            state = hass.states.get(entity_id)
            if not seconds or state is None or state.state != "off":
                self._off_check.forget(entity_id)
                continue
            running = reports_running(hass, entity_id)
            if running is None:
                self._off_check.forget(entity_id)
                continue
            if not self._off_check.due(
                entity_id, running, now, timedelta(seconds=float(seconds))
            ):
                continue
            _LOGGER.warning(
                "%s says it is off but its unit still runs: sending off again (try %d)",
                entity_id,
                self._off_check.tries(entity_id),
            )
            room = owner.get(unit["id"])
            await set_hvac_mode(
                hass,
                entity_id,
                "off",
                contexts.get(room.room_id) if room else None,
                force=True,
            )
            if self._off_check.needs_alert(entity_id):
                name = state.attributes.get("friendly_name") or entity_id
                minutes = int(MAX_RETRY_INTERVAL.total_seconds() // 60)
                send_alert(
                    hass,
                    KIND_AC_NOT_OFF,
                    urgent=True,
                    room_id=room.room_id if room else None,
                    room_name=names.get(room.room_id) if room else None,
                    title=f"{name} won't switch off",
                    message=(
                        f"{name} shows as off but is still running after "
                        f"{self._off_check.tries(entity_id)} tries to switch it off, the "
                        f"last after a {minutes}-minute wait. CozyNomics keeps trying every "
                        f"{minutes} minutes. Switch it off with its remote, or check it."
                    ),
                    notification_id=_ac_alert_id(entity_id),
                    entity_id=entity_id,
                    link_text=f"Open {name}",
                )
        self._off_check.keep_only(checked)
        for entity_id in self._off_check.pop_resolved():
            _LOGGER.info("%s has switched off after all", entity_id)
            clear_alert(hass, _ac_alert_id(entity_id))

    # -- Electric heaters ----------------------------------------------------------

    async def _drive_heaters(
        self, decisions: list[RoomDecision], contexts: dict[str, Context], hold_off: bool
    ) -> None:
        """On while the room's decision wants them (the heater source, a
        heater helping a device set by hand, or full blast heating), else
        off if CozyNomics turned them on, or if anything holds them off."""
        hass = self._hass
        before = set(self._driven_heaters)
        for decision in decisions:
            ctx = contexts.get(decision.room_id)
            for heater in decision.heater_entities:
                if decision.holding:
                    continue  # just after startup: left as it is
                if heater == decision.pinned_device or heater in decision.hand_set:
                    # Set by hand: leave it, take it back once that ends.
                    if heater_on(hass, heater):
                        self._driven_heaters.add(heater)
                    else:
                        self._driven_heaters.discard(heater)
                    continue
                blast = decision.full_blast == DIRECTION_HEAT
                wanted = (
                    decision.direction == DIRECTION_HEAT
                    and decision.target is not None
                    and heater_available(hass, heater)
                    and (
                        blast
                        or heater in decision.helper_devices
                        or (decision.source == SOURCE_HEATER and not decision.pinned_device)
                    )
                )
                if wanted:
                    if is_switched(heater):
                        await set_switched(hass, heater, True, ctx)
                    else:
                        target = (
                            FULL_BLAST_SETPOINT[DIRECTION_HEAT]
                            if blast
                            else _noisy_setpoint(hass, decision, heater)
                        )
                        await set_climate(
                            hass, heater, DIRECTION_HEAT,
                            fit_to_device(hass, heater, target, DIRECTION_HEAT), ctx,
                        )
                    self._driven_heaters.add(heater)
                elif heater in self._driven_heaters or (
                    (hold_off or decision.pinned_device) and heater_on(hass, heater)
                ):
                    if _offline(hass, heater):
                        continue  # released once it's back, as for the ACs
                    if is_switched(heater):
                        await set_switched(hass, heater, False, ctx)
                    else:
                        await set_climate(hass, heater, None, None, ctx)
                    self._driven_heaters.discard(heater)
        configured = {h for d in decisions for h in d.heater_entities}
        for heater in self._driven_heaters - configured:
            if is_switched(heater):
                await set_switched(hass, heater, False)
            else:
                await set_climate(hass, heater, None, None)
        self._driven_heaters &= configured
        if self._driven_heaters != before:
            self._save()

    # -- Radiator valves ----------------------------------------------------------

    async def _drive_valves(
        self,
        config: dict[str, Any],
        decisions: list[RoomDecision],
        contexts: dict[str, Context],
    ) -> None:
        hass = self._hass
        boiler = config.get("boiler", {})
        standby = boiler.get("valve_standby_temp")
        rooms = {room["id"]: room for room in config.get("rooms", [])}
        night = is_night(hass, config.get("general", {}))
        openings: dict[str, float | None] = {}
        # The boiler's own thermostat calling for heat fires the boiler
        # whatever CozyNomics wants: its room's radiators open, so the hot
        # water always has somewhere to go and reaches the room that asked.
        forced = (
            thermostat_rooms(list(rooms.values()), boiler)
            if boiler.get("enabled") and thermostat_calling(hass, boiler.get("climate_entity"))
            else set()
        )
        for decision in decisions:
            room = rooms.get(decision.room_id, {})
            ctx = contexts.get(decision.room_id)
            assist = decision.radiator_assist
            wants_heat = decision.target is not None and (
                decision.source == SOURCE_BOILER or assist is not None
            )
            room_temp = room_current(hass, room)
            # Only the room's own sources are fed to its valves, never a
            # stand-in: that could be the valve itself (roomtemp.py).
            fed_temp = room_measured(hass, room)
            measured_by = [s.entity for s in room_sources(room) if s.weight > 0]
            control = room.get("valve_control") or boiler.get("valve_control")
            room_boiler = valve_settings(
                with_room_overrides(boiler, room), night=night
            )
            if not wants_heat:
                opening = 0.0
            elif decision.full_blast == DIRECTION_HEAT:
                opening = 100.0
            elif assist is not None:
                opening = capped_opening(assist, room_boiler)
            else:
                opening = spared_opening(
                    valve_opening(decision.target, room_temp, room_boiler),
                    decision.hot_water_share,
                    room_boiler,
                )
            room_wants_heat, room_opening = wants_heat, opening
            # A valve set by hand, with helpers: under position control the
            # room's radiators still heat to its target by opening.
            valve_leads = (
                decision.pinned_device in decision.radiator_entities
                and _is_on(hass, decision.pinned_device)
                and control == VALVE_CONTROL_POSITION
                and find_position_control(hass, decision.pinned_device) is not None
            )
            if valve_leads:
                room_wants_heat = (
                    decision.target is not None
                    and room_temp is not None
                    and room_temp < decision.target
                )
                room_opening = (
                    valve_opening(decision.target, room_temp, room_boiler) if room_wants_heat else 0.0
                )
            if decision.holding:
                continue  # just after startup: its valves are left as they are
            for valve in decision.radiator_entities:
                # Following a device set by hand: only its helpers heat.
                wants_heat, opening = (
                    (False, 0.0)
                    if decision.pinned_device
                    and not valve_leads
                    and valve not in decision.helper_devices
                    else (room_wants_heat, room_opening)
                )
                held_power = decision.valve_power.get(valve)
                forced_open = decision.room_id in forced and not (
                    (held_power if held_power is not None else opening if wants_heat else 0) > 0
                )
                if forced_open:
                    wants_heat, opening = True, max_opening(room_boiler)
                elif held_power is not None:
                    # Its power was set by hand (fan.py): held there.
                    wants_heat, opening = held_power > 0, held_power
                elif (
                    valve == decision.pinned_device and not valve_leads
                ) or valve in decision.hand_set:
                    # Set by hand: it regulates itself on the setpoint it was
                    # given, so any opening CozyNomics held is let go.
                    if held := find_position_control(hass, valve):
                        await self._set_number(held.opening_entity, 100.0, ctx)
                        if held.closing_entity:
                            await self._set_number(held.closing_entity, 100.0, ctx)
                    continue
                position = (
                    find_position_control(hass, valve)
                    if control == VALVE_CONTROL_POSITION
                    else None
                )
                openings[valve] = (opening if wants_heat else 0.0) if position else None
                if not wants_heat and (
                    decision.room_mode == ROOM_MODE_OFF
                    or (
                        room.get("valve_idle") == VALVE_IDLE_OFF
                        and decision.room_mode != ROOM_MODE_FROST
                    )
                ):
                    # The room is off, or asked for its valves off while it
                    # needs no heat (a room aired all day, say): no frost
                    # standby. Frost protection always keeps it.
                    await set_climate(hass, valve, None, None, ctx)
                    continue
                # Frost protection's own temperature, warmer at first.
                idle = _idle(decision, standby)
                if position is not None:
                    await self._position_valve(valve, position, opening, idle, ctx)
                else:
                    target = decision.target if wants_heat else idle
                    if forced_open or (wants_heat and decision.full_blast == DIRECTION_HEAT):
                        # As high as the valve goes.
                        target = FULL_BLAST_SETPOINT[DIRECTION_HEAT]
                    elif wants_heat and assist is not None and target is not None:
                        # No position control: a valve a degree under the
                        # target heats gently and leaves the rest to the AC.
                        target -= ASSIST_VALVE_OFFSET
                    if target is not None:
                        await set_climate(
                            hass, valve, DIRECTION_HEAT, fit_to_device(hass, valve, target), ctx
                        )
                if (
                    room.get("feed_valve_temperature", False)
                    and fed_temp is not None
                    and not any(same_device(hass, valve, e) for e in measured_by)
                ):
                    await self._feed_valve(valve, fed_temp, ctx)
                else:
                    await self._unfeed_valve(valve, ctx)
        self.valve_openings = openings

    async def _position_valve(
        self,
        valve: str,
        position: PositionControl,
        opening: float,
        standby: float | None,
        context: Context | None,
    ) -> None:
        """Open a valve `opening` percent, or close it to frost protection.

        While open, the valve's own regulation is switched off, its setpoint
        is pushed to the top so it keeps calling, and both its opening and
        closing degree hold the opening CozyNomics chose. Closed, it goes back to the
        standby temperature at full opening: it stays shut above it and
        still protects the room below it. Either way, if CozyNomics stops,
        the valve keeps a safe state on its own.
        """
        hass = self._hass
        if opening > 0:
            setpoint: float | None = fit_to_device(hass, valve, VALVE_FORCE_OPEN_SETPOINT)
            # Held at `opening` whether or not the valve itself is calling.
            degree, closing = opening, 100.0 - opening
        else:
            setpoint = fit_to_device(hass, valve, standby) if standby is not None else None
            # Thermostatic again: fully open below standby, fully closed above.
            degree, closing = 100.0, 100.0
        if position.override_switch:
            await self._switch_off(position.override_switch, context)
        await self._set_number(position.opening_entity, degree, context)
        if position.closing_entity:
            await self._set_number(position.closing_entity, closing, context)
        if setpoint is not None:
            await set_climate(hass, valve, DIRECTION_HEAT, setpoint, context)

    async def _switch_off(self, entity_id: str, context: Context | None) -> None:
        """Turn a switch off, at most once per run: some valve firmware
        refuses the write (a TRVZB answers UNSUPPORTED_ATTRIBUTE), and
        repeating it only floods the radio, even mid-update."""
        state = self._hass.states.get(entity_id)
        if state is None or state.state == "off" or entity_id in self._switched_off:
            return
        self._switched_off.add(entity_id)
        await self._hass.services.async_call(
            "switch", "turn_off", {"entity_id": entity_id}, blocking=False, context=context
        )

    async def _set_number(self, entity_id: str, value: float, context: Context | None) -> None:
        current = float_state(self._hass, entity_id)
        if current is not None and abs(current - value) < 0.5:
            return
        await self._hass.services.async_call(
            "number",
            "set_value",
            {"entity_id": entity_id, "value": value},
            blocking=False,
            context=context,
        )

    async def _unfeed_valve(self, valve: str, context: Context | None) -> None:
        """Put a valve that is no longer fed back on its own sensor, so it
        doesn't keep regulating on the last reading it was sent."""
        hass = self._hass
        sensor = find_external_sensor(hass, valve)
        if sensor is None or not sensor.selector_entity:
            return
        state = hass.states.get(sensor.selector_entity)
        if state is None or state.state not in sensor.profile.selector_options:
            return
        offered = state.attributes.get("options", [])
        option = next((o for o in sensor.profile.local_options if o in offered), None)
        if option is None:
            return
        await hass.services.async_call(
            "select",
            "select_option",
            {"entity_id": sensor.selector_entity, "option": option},
            blocking=False,
            context=context,
        )

    async def _feed_valve(self, valve: str, temperature: float, context: Context | None) -> None:
        hass = self._hass
        sensor = find_external_sensor(hass, valve)
        if sensor is None:
            return

        if sensor.selector_entity and sensor.profile.selector_options:
            state = hass.states.get(sensor.selector_entity)
            offered = state.attributes.get("options", []) if state is not None else []
            option = next((o for o in sensor.profile.selector_options if o in offered), None)
            if state is not None and option is not None and state.state != option:
                await hass.services.async_call(
                    "select",
                    "select_option",
                    {"entity_id": sensor.selector_entity, "option": option},
                    blocking=False,
                    context=context,
                )

        value = round(temperature, 1)
        if (low := float_attr(hass, sensor.input_entity, "min")) is not None:
            value = max(value, low)
        if (high := float_attr(hass, sensor.input_entity, "max")) is not None:
            value = min(value, high)
        now = dt_util.utcnow()
        last = self._fed.get(sensor.input_entity)
        shown = float_state(hass, sensor.input_entity)
        if (
            last is not None
            and abs(last[0] - value) < 0.1
            and shown is not None
            and abs(shown - value) < 0.1
            and now - last[1] < sensor.profile.refresh_interval
        ):
            return
        await hass.services.async_call(
            "number",
            "set_value",
            {"entity_id": sensor.input_entity, "value": value},
            blocking=False,
            context=context,
        )
        self._fed[sensor.input_entity] = (value, now)

    # -- Boiler -------------------------------------------------------------------

    async def _drive_boiler(
        self, config: dict[str, Any], decisions: list[RoomDecision]
    ) -> BoilerStatus:
        hass = self._hass
        boiler = config.get("boiler", {})
        status = BoilerStatus(enabled=bool(boiler.get("enabled")))
        status.room_ids = [
            d.room_id
            for d in decisions
            if d.source == SOURCE_BOILER
            or d.radiator_assist is not None
            or any(power > 0 for power in d.valve_power.values())
        ]
        standby = boiler.get("valve_standby_temp")
        status.valve_entities = [
            valve
            for d in decisions
            for valve in d.radiator_entities
            if valve_calling(state := hass.states.get(valve))
            and not (d.frost_guarded and at_standby(state, _idle(d, standby)))
        ]
        status.full_blast = any(d.full_blast == DIRECTION_HEAT for d in decisions)
        status.general = config.get("general", {})
        by_room = {d.room_id: d for d in decisions}
        status.frost_only = bool(status.room_ids or status.valve_entities) and (
            not status.full_blast  # frost protection's emergency: all it has
        ) and (
            all(by_room[r].frost_wake for r in status.room_ids)
            and all(
                at_standby(hass.states.get(v), _idle(d, standby))
                for d in decisions
                for v in d.radiator_entities
                if v in status.valve_entities
            )
        )
        flow = boiler.get("demand_strategy") == BOILER_DEMAND_FLOW_SETPOINT
        if not (status.enabled and boiler.get("flow_entity" if flow else "climate_entity")):
            return status

        status.firing = bool(status.room_ids or status.valve_entities)
        strategy = boiler.get("demand_strategy", BOILER_DEMAND_HVAC_MODE)
        if (
            strategy != BOILER_DEMAND_THERMOSTAT_SETPOINT
            and self._boiler_restore is not None
            and boiler.get("climate_entity")
        ):
            # Moved away from raising the thermostat's setpoint: give it
            # back the setpoint the household had.
            await set_target(
                hass, boiler["climate_entity"], self._boiler_restore, direction=DIRECTION_HEAT
            )
            self._boiler_demand.pop(BOILER_DEMAND_THERMOSTAT_SETPOINT, None)
            self._boiler_restore = None
            self._save()
        if strategy not in self._boiler_demand:
            self._boiler_demand[strategy] = BOILER_DEMAND_DRIVERS[strategy]()
            if hasattr(self._boiler_demand[strategy], "restore"):
                self._boiler_demand[strategy].restore = self._boiler_restore
        demand = self._boiler_demand[strategy]
        await demand.async_apply(hass, boiler, status)
        restore = getattr(demand, "restore", None)
        if restore != self._boiler_restore:
            self._boiler_restore = restore
            self._save()
        return status
