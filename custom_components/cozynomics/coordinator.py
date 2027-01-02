"""The decision loop: Comfort Zone Filter, Arbitrator and device drivers.

Runs on a timer. Each cycle it looks at every room's target vs. current
temperature, decides whether the room needs heat or cool, works out which
source should serve that (boiler radiators or an AC unit — following the
room's own mode, or a simple heat-prefers-boiler / cool-needs-ac rule in
"auto" until the cost estimator lands), resolves conflicts between rooms
that share a compressor group, and finally hands the result to the drivers
(drivers.py), which command the real entities.

No cost estimator yet — see the README's "what comes next". This is the
plumbing it will plug into: the Arbitrator and drivers don't change shape
once cost-aware source selection replaces today's simple heuristic, only
the "which source wins" step does.
"""

from __future__ import annotations

import asyncio
import dataclasses
import logging
from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from homeassistant.components.climate import ClimateEntityFeature
from homeassistant.core import (
    Context,
    Event,
    EventStateChangedData,
    HomeAssistant,
    State,
    callback,
)
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.event import (
    async_track_state_change_event,
    async_track_time_interval,
)
from homeassistant.util import dt as dt_util

from . import occupancy, reasoning
from .config_model import RuntimeConfig, with_room_overrides
from .const import (
    ATTR_ROOM_PRESET,
    DOMAIN,
    DEFAULT_GENERAL,
    BOILER_DEMAND_FLOW_SETPOINT,
    BOILER_DEMAND_THERMOSTAT_SETPOINT,
    DEFAULT_BOILER,
    VALVE_CONTROL_POSITION,
    COORDINATOR_UPDATE_INTERVAL_SECONDS,
    DIRECTION_COOL,
    DIRECTION_HEAT,
    EVENT_DECISION,
    HEAT_SOURCE_AC_ONLY,
    HEAT_SOURCE_AUTO,
    HEAT_SOURCE_BOILER_ONLY,
    MODE_AC,
    MODE_AUTO,
    MODE_BOILER,
    MODE_HEATER,
    MODE_OFF,
    SOURCE_AC,
    SOURCE_BOILER,
    SOURCE_HEATER,
)
from .decision import BoilerStatus, RoomDecision, float_state
from .drivers import Drivers, boiler_available, capped_opening, max_opening, target_data
from .guard import BoilerGuard, assist_hold
from .boiler_room import BoilerNeed, boiler_need, room_headroom
from .auto_level import DEFAULT_LEVEL, FULL_BLAST_STEP, has_levels, level_settings
from .auto_level import level as auto_level
from .cost import (
    ac_cost_ratio,
    cost_comparison,
    cooler_water_gain,
    cheapest,
    fuel_prices,
    prefers_gas,
    room_radiator_base,
    warmth_prices,
)
from .heat_yield import HeatYield, async_measure, heat_inputs, prior_yield
from .meters import RoomMeters
from .history import TrustPolicy
from .night import hot_water_share, is_night, quiet_ac_waits, valve_settings
from .projection import Forecast, async_forecast
from .forecast_record import SOURCE_WEATHER, VAR_CLOUD, ExpectedWeather, ForecastSeries, async_open_meteo, forecast_series
from .solar import SolarOutlook, async_solar
from .tuning import Tuning
from .full_blast import (
    MANUAL_MARGIN,
    RULE_BY_DIRECTION,
    RULES,
    FullBlast,
    full_blast_fires_boiler,
)
from .heaters import heater_available
from .coast import DEFAULT_COAST_MINUTES, RoomTrend, will_coast_to
from .manual_radiator import RadiatorAdvisor
from .overrides import (
    KIND_AC,
    KIND_HEATER,
    KIND_VALVE,
    MANUAL_RADIATOR,
    OWN_COMMANDS,
    ManualOverride,
    climate_target,
    kept_sources,
)
from .valves import find_position_control
from .liveness import DATA_CHECK_INS, CheckIns, describe_silence
from .roomtemp import RoomReading, room_current, room_reading, room_temperature_entities
from .thermostat_hold import ThermostatHold, shifted_history
from .alerts import KIND_AC_ONLY_NO_HEAT, KIND_FROST_EMERGENCY, clear_alert, send_alert
from .room_mode import (
    DEFAULT_OFF_MODE,
    FROST_GUARDED_MODES,
    OFF_ROOM_MODES,
    ROOM_MODE_AUTO,
    ROOM_MODE_FROST,
    ROOM_MODE_HEAT,
    SCHEDULE_OFF_PRESETS,
    SCHEDULE_RELEASE_PRESET,
    FrostWake,
    frost_flow_setpoint,
    frost_limit,
    hvac_for_mode,
    mode_from_hvac,
    mode_options,
    room_off_mode,
)
from .schedule import EDGE_HIGH, EDGE_LOW, Presets, ScheduleHolds
from .schedule_pause import SchedulePause
from .hand_memory import HandMemory
from .scheduled_settings import SETTINGS, ScheduledSettings
from .windows import RoomWindow, WindowSettings, hot_water_in_use, reads_only_ac

_LOGGER = logging.getLogger(__name__)

# Why a room can't be decided on this cycle (shown as its reasoning).
NOTE_NO_TEMPERATURE = (
    "no temperature reading: none of this room's sensors reads anything, so nothing runs"
)
NOTE_NO_TARGET = "no target temperature: the thermostat gives none, so nothing runs"
NOTE_NO_RELIABLE_TEMPERATURE = "no reliable temperature"
# Data problems rather than decisions: not fired as events.
_NO_DATA_NOTES = (NOTE_NO_TEMPERATURE, NOTE_NO_TARGET, NOTE_NO_RELIABLE_TEMPERATURE)

# How often the heat sources are measured again, and how long after startup
# the first measurement waits.
LEARNING_INTERVAL = timedelta(hours=6)
# The weather forecasts are read this often, so what they expected
# (forecast_record.ExpectedWeather) is kept from a forecast made about the
# right time ahead of each hour.
FORECAST_INTERVAL = timedelta(hours=1)
LEARNING_STARTUP_DELAY = 300.0
# Just after startup the sensors come back one by one: a room without a
# reading or a target yet leaves its devices as they are for this long,
# rather than switching off what was running (an AC on full blast, say).
STARTUP_HOLD = timedelta(minutes=10)

# Temporary states that end at the schedule (schedule.py).
TEMP_AUTO_LEVEL = "auto_level"
TEMP_FULL_BLAST = "full_blast"
# How long after a device starts full blast the room's thermostat, still
# following that device, counts as the device's doing.
DEVICE_BLAST_FOLLOW = timedelta(seconds=60)
# A radiator's power set by hand (fan.py), one per valve: "valve_power:<valve>".
TEMP_VALVE_POWER = "valve_power:"
# How a room's reasoning names each source.
_SOURCE_WORDS = {SOURCE_BOILER: "radiator", SOURCE_HEATER: "electric heater", SOURCE_AC: "AC"}


def _available(hass: HomeAssistant, entity_id: str | None) -> bool:
    state = hass.states.get(entity_id) if entity_id else None
    return state is not None and state.state not in ("unknown", "unavailable")


def _as_float(value: Any) -> float | None:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _room_targets(hass: HomeAssistant, room: dict) -> tuple[float | None, float | None]:
    """The temperatures a room heats up to and cools down to, or (None,
    None) if it isn't asking for anything right now (thermostat
    unavailable, or — for a climate-domain thermostat — turned off).

    One setpoint gives the same value twice. A climate thermostat in
    heat_cool mode with a range (`target_temp_low` / `target_temp_high`)
    gives both edges: heat below the low one, cool above the high one,
    nothing in between."""
    entity_id = room.get("thermostat_entity")
    if not entity_id:
        return None, None
    state = hass.states.get(entity_id)
    if state is None or state.state in (None, "unknown", "unavailable"):
        return None, None
    if not entity_id.startswith("climate."):
        target = float_state(hass, entity_id)
        return target, target
    if state.state == "off":
        return None, None
    low = _as_float(state.attributes.get("target_temp_low"))
    high = _as_float(state.attributes.get("target_temp_high"))
    target = _as_float(state.attributes.get("temperature"))
    if low is not None and high is not None and (state.state == "heat_cool" or target is None):
        # A range: heat below the low edge, cool above the high one. In heat
        # or cool mode the thermostat's mode rules out the other edge
        # (see _room_direction_limit), as on a Plugwise Emma.
        return min(low, high), max(low, high)
    if target is None:
        target = low if low is not None else high
    return target, target


def _helper_direction(
    mode: str, low: float | None, high: float | None, current: float | None
) -> str | None:
    """Which way a helping device may work, from the mode it was set to."""
    if current is None:
        return None
    if mode in ("heat", "on"):  # "on": a heater on a smart plug
        return DIRECTION_HEAT if low is not None else None
    if mode == "cool":
        return DIRECTION_COOL if (high if high is not None else low) is not None else None
    if mode in ("auto", "heat_cool"):
        if high is not None and current > high:
            return DIRECTION_COOL
        return DIRECTION_HEAT if low is not None else None
    return None


def _room_target(hass: HomeAssistant, room: dict) -> float | None:
    """The room's heating target (its only target, unless it has a range)."""
    return _room_targets(hass, room)[0]


def _room_current(hass: HomeAssistant, room: dict) -> float | None:
    return room_current(hass, room)


def _describe_fallback(hass: HomeAssistant, measured: RoomReading) -> str:
    """The sentence saying the room runs on a stand-in, and why."""
    names = ", ".join(_friendly_name(hass, entity_id) for entity_id in measured.fallback)
    why = "; ".join(describe_silence(hass, q) for q in measured.quiet)
    return f"temperature from {names}" + (
        f" because {why}" if why else " because the room's own sensors read nothing"
    )


def _temperature_entities(config: dict) -> set[str]:
    """Every sensor a room reads its temperature from (see liveness.py)."""
    entities: set[str] = set()
    for room in config.get("rooms", []):
        entities.update(room_temperature_entities(room))
        thermostat = room.get("thermostat_entity") or ""
        if thermostat.startswith("climate.") and room.get("thermostat_source") != "virtual":
            entities.add(thermostat)
    return entities


def _room_direction_limit(hass: HomeAssistant, room: dict) -> str | None:
    """None means "no constraint" — true for a plain number/input_number
    thermostat, which has no heat/cool concept of its own. A climate-domain
    (virtual) thermostat set to "heat" or "cool" restricts the room to only
    ever calling that direction, same as a real thermostat's mode selector —
    otherwise a thermostat left in "cool" with a high target would happily
    call for heat instead."""
    entity_id = room.get("thermostat_entity") or ""
    if not entity_id.startswith("climate."):
        return None
    state = hass.states.get(entity_id)
    if state is None or state.state not in (DIRECTION_HEAT, DIRECTION_COOL):
        return None
    return state.state


def _house_fallback(
    house: str,
    *,
    current: float,
    floor: float | None,
    radiator_wired: bool,
    boiler_up: bool,
) -> str | None:
    """Why boiler only is set aside for a room, so that it isn't left cold
    (below `floor`, or the boiler unavailable); None when it holds.

    AC only is never set aside: there CozyNomics runs the ACs and nothing
    else, and leaves the boiler alone (user rule 2027-01-02). A room that
    can't be heated by an AC then gets no heat, and says so
    (`_check_ac_only_heat`)."""
    if house != HEAT_SOURCE_BOILER_ONLY:
        return None
    if floor is not None and current < floor:
        return f"it's below {floor:g}°C"
    if radiator_wired and not boiler_up:
        return "the boiler is unavailable"
    return None


def _leave_out(decision: RoomDecision, device: str, ac_units_by_id: dict) -> None:
    """The room decides as if it didn't have `device` (switched off by
    hand): the drivers leave it as it is (`hand_set`) and the room's other
    sources serve it."""
    decision.hand_set = [*decision.hand_set, device]
    decision.ac_unit_ids = [
        unit_id
        for unit_id in decision.ac_unit_ids
        if ac_units_by_id.get(unit_id, {}).get("climate_entity") != device
    ]
    decision.radiator_entities = [v for v in decision.radiator_entities if v != device]
    decision.heater_entities = [h for h in decision.heater_entities if h != device]


def _keep_only(decision: RoomDecision, kept: Collection[str]) -> None:
    """Of the room's heat sources, only `kept` (SOURCE_*) may serve it: the
    others weren't running when a device was switched off by hand, and that
    may not start them (overrides.py). The drivers don't touch a device the
    decision leaves out, and switch off an AC CozyNomics had on."""
    if SOURCE_AC not in kept:
        decision.ac_unit_ids = []
    if SOURCE_BOILER not in kept:
        decision.radiator_entities = []
        decision.manual_radiator = False
    if SOURCE_HEATER not in kept:
        decision.heater_entities = []


def _room_source_preference(hass: HomeAssistant, room: dict) -> str | None:
    """The ac/boiler/auto source preference set live on the thermostat
    itself (its `preset_mode` — physical, via its own firmware, or the
    virtual one, see climate.py), if it has an opinion. None means it
    doesn't — a plain number/input_number thermostat has no such concept,
    and the room's configured mode is what decides instead."""
    entity_id = room.get("thermostat_entity") or ""
    if not entity_id.startswith("climate."):
        return None
    state = hass.states.get(entity_id)
    if state is None:
        return None
    # A CozyNomics thermostat shows the house heat source's preset while it
    # is AC only or boiler only (climate.py); the room's own choice is
    # apart, so a return to auto uses it right away.
    preset = state.attributes.get(ATTR_ROOM_PRESET, state.attributes.get("preset_mode"))
    return preset if preset in (SOURCE_AC, SOURCE_BOILER, MODE_AUTO) else None


def _friendly_name(hass: HomeAssistant, entity_id: str) -> str:
    state = hass.states.get(entity_id)
    return (state.attributes.get("friendly_name") if state else None) or entity_id


@dataclass
class HeatingCheck:
    """Whether heating (or cooling) actually changes a room's temperature.

    While a room is being served, it should get warmer (or cooler) by
    `heating_check_rise` within `heating_check_minutes`. If it doesn't, the
    room is flagged: a valve that doesn't open, a boiler that doesn't fire,
    an AC that has stopped, or a window nobody noticed. Each time the room
    gets there, the clock starts again. Nothing is switched off for it; it
    only asks a person to look.
    """

    direction: str
    since: datetime
    start: float

    def problem(
        self, now: datetime, current: float, minutes: float, rise: float
    ) -> tuple[HeatingCheck | None, str | None]:
        """This check, carried on or restarted, and the problem if any."""
        sign = 1 if self.direction == DIRECTION_HEAT else -1
        if (current - self.start) * sign >= rise:
            return HeatingCheck(self.direction, now, current), None
        elapsed = now - self.since
        if elapsed < timedelta(minutes=minutes):
            return self, None
        verb = "heated" if self.direction == DIRECTION_HEAT else "cooled"
        warmer = "warmer" if self.direction == DIRECTION_HEAT else "cooler"
        return self, (
            f"{verb} for {round(elapsed.total_seconds() / 60)} minutes but not getting "
            f"{warmer} ({self.start:.1f}°C → {current:.1f}°C); check the devices and windows"
        )


class CozyNomicsCoordinator:
    """Owns the room-calling hysteresis state and runs the decision loop."""

    def __init__(self, hass: HomeAssistant, config: RuntimeConfig) -> None:
        self._hass = hass
        self._config = config
        self._unsub_timer = None
        self._unsub_learning = None
        # What each heat channel delivers per unit of fuel in every room,
        # measured from the meters (heat_yield.py); the starting estimates
        # until then, None without a room to measure.
        self.heat_yield: HeatYield | None = None
        # Each room's own fuel meters (meters.py).
        self.meters = RoomMeters(hass)
        # Each room's AC heat cost as a share of its gas heat, and the basis.
        self.room_cost_ratios: dict[str, tuple[float | None, str]] = {}
        # The AC's heat cost as a share of the boiler's over the coming day,
        # and the radiator base that follows from it (cost.py).
        self.ac_cost_ratio: float | None = None
        self.ac_cost_basis = "unknown"
        self.radiator_base = 0.0
        # How the person weighs cost against comfort (tuning.py), set on the
        # CozyNomics page.
        self.tuning = Tuning(hass)
        # How long each temperature sensor may stay unseen (liveness.py).
        self.check_ins = CheckIns(hass)
        # The outside temperature expected over the coming day (projection.py).
        self.forecast: Forecast | None = None
        # What the weather forecasts expected for each hour, and the solar
        # panels' past days and coming day (forecast_record.py, solar.py).
        self.expected_weather = ExpectedWeather(hass)
        self.solar: SolarOutlook | None = None
        self._unsub_forecast = None
        self._calling: dict[str, str | None] = {}
        # Which source served each room last cycle; an AC keeps its room
        # until the room overshoots (see `_hysteresis_direction`).
        self._served_by: dict[str, str | None] = {}
        # How fast each room is warming, for radiator coasting (coast.py).
        self._trends: dict[str, RoomTrend] = {}
        self._listeners: list = []
        self._drivers = Drivers(hass)
        # A thermostat change can ask for a cycle while the timer runs one.
        self._run_lock = asyncio.Lock()
        self.room_decisions: dict[str, RoomDecision] = {}
        self.boiler_status = BoilerStatus()
        self.boiler_need: BoilerNeed | None = None
        # Rooms following a device someone changed by hand (overrides.py).
        self.overrides: dict[str, ManualOverride] = {}
        self._device_rooms: dict[str, str] = {}
        self._unsub_devices = None
        self._windows: dict[str, RoomWindow] = {}
        self._guard = BoilerGuard()
        # Schedules held back while a pause flag is on (schedule_pause.py).
        self.schedule_pause = SchedulePause(
            hass, self._async_schedules_resumed, self._notify_listeners
        )
        # The boiler thermostat's setpoint to give back once it needn't be
        # lowered any more (heat source AC only); kept by select.py.
        self.thermostat_restore: float | None = None
        # Keeps the boiler's own thermostat from calling for heat by itself
        # while CozyNomics wants none for its room (thermostat_hold.py).
        self.thermostat_hold = ThermostatHold()
        # The house heat source (select.py): auto, AC only or boiler only.
        self.heat_source = HEAT_SOURCE_AUTO
        # Schedules versus changes by hand (schedule.py).
        self.schedule = ScheduleHolds()
        self.presets = Presets()
        # Why the boiler is held off this cycle (see guard.py), or None.
        self.boiler_guard: str | None = None
        # Why no room may fire the boiler for a radiator base (guard.py), or None.
        self.assist_hold: str | None = None
        # Rooms whose radiator base under the AC is done: the room reached
        # its target (or the radiator's stored heat will carry it there),
        # until it falls a comfort band short again.
        self._base_done: set[str] = set()
        self._can_use_boiler = False
        # Rooms on full blast (full_blast.py).
        self.full_blasts: dict[str, FullBlast] = {}
        # Devices set by hand during a room's full blast: left as set, the
        # rest at full, until full blast ends (see _handle_device_change).
        self.blast_hand: dict[str, set[str]] = {}
        self._started = dt_util.utcnow()
        # When a device set past a full-blast limit last started one, per room.
        self._blast_by_device: dict[str, datetime] = {}
        # Auto levels set by hand (auto_level.py), temporary like a target
        # set by hand; and the levels the schedule set. Neither: level 2.
        self.auto_levels: dict[str, int] = {}
        # Changes by hand kept across a restart (hand_memory.py).
        self.hand_memory = HandMemory(hass)
        self.scheduled_levels: dict[str, int] = {}
        # Other room settings the schedule set, such as the AC fan
        # (scheduled_settings.py), and the devices still to get them.
        self.scheduled_settings = ScheduledSettings()
        self._heating_checks: dict[str, HeatingCheck] = {}
        # AC only: rooms that want heat but have no AC to give it, since
        # when, and those already told about (`_check_ac_only_heat`).
        self._no_heat_since: dict[str, datetime] = {}
        self._no_heat_told: set[str] = set()
        # One set-and-leave setting per manual radiator (manual_radiator.py).
        self.radiator_advice = RadiatorAdvisor(hass)
        # Radiator valves whose power (opening, %) was set by hand (fan.py),
        # held until the schedule moves on like any change by hand.
        self.valve_power: dict[str, float] = {}
        # Which off each room is in while its thermostat shows Off: off or
        # frost protection (room_mode.py); the room's `off_mode` if unset.
        self.off_modes: dict[str, str] = {}
        # Rooms whose off mode was just picked, while their thermostat goes off.
        self._off_pending: set[str] = set()
        # Rooms in frost protection that turned on because they got too cold.
        self._frost_wakes: dict[str, FrostWake] = {}
        # When each room in frost protection went to it, for its first,
        # warmer stage (room_mode.frost_limit); kept across a restart.
        self.frost_since: dict[str, datetime] = {}

    @property
    def config_data(self) -> dict[str, Any]:
        """The configuration as it is now (config_model.py)."""
        return self._config.data

    # -- Radiators ----------------------------------------------------------------

    @property
    def valve_openings(self) -> dict[str, float | None]:
        """How far (%) CozyNomics holds each radiator valve open now; None for
        a valve that regulates itself. See `Drivers.valve_openings`."""
        return self._drivers.valve_openings

    def valve_room(self, valve: str) -> dict | None:
        """The room a radiator valve heats."""
        return next(
            (
                r
                for r in self._config.data.get("rooms", [])
                if valve in r.get("radiator_entities", [])
            ),
            None,
        )

    def positions_valve(self, valve: str) -> bool:
        """Whether CozyNomics sets this valve's opening (position control)."""
        room = self.valve_room(valve)
        if room is None:
            return False
        control = room.get("valve_control") or self._config.data.get("boiler", {}).get(
            "valve_control"
        )
        return (
            control == VALVE_CONTROL_POSITION
            and find_position_control(self._hass, valve) is not None
        )

    def valve_max_opening(self, valve: str) -> float:
        """The most CozyNomics itself opens this radiator now (the room's
        maximum, day or night)."""
        room = self.valve_room(valve) or {}
        config = self._config.data
        return max_opening(
            valve_settings(
                with_room_overrides(config.get("boiler", {}), room),
                night=is_night(self._hass, config.get("general", {})),
            )
        )

    def room_heat_target(self, room_id: str) -> float | None:
        """The temperature a room heats to now (its heating edge)."""
        room = self._room(room_id)
        return _room_target(self._hass, room) if room is not None else None

    def room_temperature(self, room_id: str) -> float | None:
        room = self._room(room_id)
        return _room_current(self._hass, room) if room is not None else None

    def _radiator_room(self, valve: str) -> dict:
        """The room of a radiator a person changes, if it may be changed now."""
        room = self.valve_room(valve)
        if room is None:
            raise ServiceValidationError(f"{valve} isn't a radiator of a CozyNomics room")
        if room.get("mode") == MODE_OFF and self.heat_source == HEAT_SOURCE_AUTO:
            raise ServiceValidationError(f"{room.get('name', room['id'])} is off")
        return room

    async def async_set_radiator_target(self, valve: str, target: float) -> None:
        """A person set a position-controlled radiator's target (its
        CozyNomics climate entity): the same as turning the valve itself to
        that setpoint. It becomes the room's target, the room heats with its
        radiators only, and CozyNomics still sets how far they open. Ends a
        power set by hand on that radiator."""
        room = self._radiator_room(valve)
        self._release_valve_power(room["id"], valve)
        self._pin_device(room, valve, KIND_VALVE, "heat", target)

    async def async_set_valve_power(self, valve: str, opening: float | None) -> None:
        """A person set a radiator's power (its opening, %): held there,
        whatever the room needs, until the schedule moves on (as a target set
        by hand: the next schedule change, or the one after if it is within
        the override window). Above the room's maximum opening too: that is
        what was asked. None gives the radiator back to CozyNomics."""
        room = self._radiator_room(valve)
        if opening is None:
            self._release_valve_power(room["id"], valve)
        else:
            self.valve_power[valve] = float(min(100.0, max(0.0, round(opening))))
            self.schedule.set_temporary(
                room["id"], f"{TEMP_VALVE_POWER}{valve}", dt_util.utcnow()
            )
        await self.async_run_once()

    def _release_valve_power(self, room_id: str, valve: str) -> None:
        if self.valve_power.pop(valve, None) is not None:
            self.schedule.clear_temporary(room_id, f"{TEMP_VALVE_POWER}{valve}")

    def _drop_room_valve_power(self, room_id: str, valves: list[str]) -> None:
        for valve in valves:
            self._release_valve_power(room_id, valve)

    def _apply_valve_power(self, decisions: list[RoomDecision]) -> None:
        """Hold the radiators whose power was set by hand. A room switched
        off (or Away) ends them; an open window pauses them."""
        for decision in decisions:
            held = {v: self.valve_power[v] for v in decision.radiator_entities if v in self.valve_power}
            if not held:
                continue
            if decision.mode == MODE_OFF:
                self._drop_room_valve_power(decision.room_id, list(held))
                continue
            if decision.window_open:
                continue
            decision.valve_power = held
            hold = self.schedule.room(decision.room_id).temporary
            for valve, power in held.items():
                temp = hold.get(f"{TEMP_VALVE_POWER}{valve}")
                until = (
                    "the schedule after next"
                    if temp is not None and temp.carried
                    else "the next schedule change"
                )
                decision.note = (
                    f"{decision.note}; " if decision.note else ""
                ) + f"{_friendly_name(self._hass, valve)} held at {power:.0f}% by hand until {until}"

    async def async_setup(self) -> None:
        """Load what the drivers remember across restarts."""
        self._started = dt_util.utcnow()
        await self._drivers.async_load()
        await self.radiator_advice.async_load()
        await self.tuning.async_load()
        await self.check_ins.async_load()
        self._hass.data[DATA_CHECK_INS] = self.check_ins
        await self.meters.async_load()
        await self.expected_weather.async_load()
        await self.hand_memory.async_load(self)
        # A schedule replaying its current slot now isn't a new change.
        self.schedule.started = self._started

    def add_listener(self, callback_fn) -> None:
        self._listeners.append(callback_fn)

    def remove_listener(self, callback_fn) -> None:
        if callback_fn in self._listeners:
            self._listeners.remove(callback_fn)

    def _notify_listeners(self) -> None:
        for listener in list(self._listeners):
            try:
                listener()
            except Exception:  # noqa: BLE001 - a bad listener must not break the loop
                _LOGGER.exception("Coordinator listener raised")

    @callback
    def async_start(self) -> None:
        self.schedule_pause.watch(
            self._config.data.get("general", {}).get("schedule_pause_entities", [])
        )
        self._unsub_timer = async_track_time_interval(
            self._hass,
            self._async_tick,
            timedelta(seconds=COORDINATOR_UPDATE_INTERVAL_SECONDS),
        )
        # Run once shortly after startup so the dashboard isn't empty while
        # waiting for the first interval to elapse.
        self._hass.async_create_task(self.async_run_once(), "cozynomics_initial_tick")
        # Measure the heat sources a few minutes after startup, then a few
        # times a day: it reads months of history, and changes slowly.
        self._unsub_learning = async_track_time_interval(
            self._hass, self._async_learn, LEARNING_INTERVAL
        )
        self._hass.async_create_background_task(
            self._async_learn(None, delay=LEARNING_STARTUP_DELAY), "cozynomics_initial_learning"
        )
        self._unsub_forecast = async_track_time_interval(
            self._hass, self._async_refresh_forecast, FORECAST_INTERVAL
        )

    def _min_opening(self, room: dict[str, Any]) -> float:
        """The smallest useful opening of a room's valves (its own, else the
        boiler's)."""
        boiler = with_room_overrides(self._config.data.get("boiler", {}), room)
        return float(boiler.get("valve_min_opening") or 20)

    def _cost_reason(self, room_id: str | None = None) -> str:
        """Why the radiator base is what it is, for a room's reasoning."""
        ratio, basis = self.room_cost_ratios.get(room_id or "", (self.ac_cost_ratio, self.ac_cost_basis))
        if (comparison := cost_comparison(ratio)) is None:
            return " (no prices to weigh)"
        return f" ({comparison} here, {basis})"

    async def _async_refresh_forecast(self, _now: datetime | None = None) -> None:
        """Read the weather forecasts, and keep what they expect per hour."""
        general = self._config.data.get("general", {})
        fetched = dt_util.utcnow()
        try:
            forecast = await async_forecast(self._hass, general.get("weather_entity"))
        except Exception:  # a forecast is a nice-to-have
            _LOGGER.exception("Reading the weather forecast failed")
            forecast = None
        if forecast is not None:
            self.forecast = forecast
            self.expected_weather.record(
                ForecastSeries(SOURCE_WEATHER, VAR_CLOUD), forecast.cloud, forecast.fetched
            )
        try:
            models = await async_open_meteo(self._hass, forecast_series(general))
        except Exception:  # noqa: BLE001 - so is this one
            _LOGGER.exception("Reading the Open-Meteo forecast failed")
            models = {}
        for series, values in models.items():
            self.expected_weather.record(series, values, fetched)
        if _now is not None:
            self._notify_listeners()

    async def _async_learn(self, _now: datetime | None, *, delay: float = 0) -> None:
        """Measure what each heat source delivers per unit of fuel."""
        if delay:
            await asyncio.sleep(delay)
        config = self._config.data
        await self._async_refresh_forecast()
        try:
            await self._async_learn_yield(config)
        finally:
            await self._async_learn_solar(config)
            self._notify_listeners()

    async def _async_learn_solar(self, config: dict[str, Any]) -> None:
        """The solar panels: what they paid for, and the coming day."""
        general = config.get("general", {})
        try:
            self.solar = await async_solar(
                self._hass,
                TrustPolicy.from_general(general),
                general,
                self.heat_yield.hourly if self.heat_yield else {},
                self.expected_weather,
            )
        except Exception:  # learning must never stop heating
            _LOGGER.exception("Learning the solar panels failed")

    async def _async_learn_yield(self, config: dict[str, Any]) -> None:
        inputs = heat_inputs(config)
        if inputs is None:
            self.heat_yield = prior_yield(heat_inputs(config, measuring=False))
            return
        inputs = dataclasses.replace(
            inputs, shifted=shifted_history(self._hass, config.get("boiler", {}), config.get("rooms", []))
        )
        try:
            self.heat_yield = await async_measure(
                self._hass, TrustPolicy.from_general(config.get("general", {})), inputs
            )
        except Exception:  # learning must never stop heating
            _LOGGER.exception("Measuring the heat sources failed")

    @callback
    def async_stop(self) -> None:
        if self._hass.data.get(DATA_CHECK_INS) is self.check_ins:
            del self._hass.data[DATA_CHECK_INS]
        if self._unsub_timer is not None:
            self._unsub_timer()
            self._unsub_timer = None
        if self._unsub_learning is not None:
            self._unsub_learning()
            self._unsub_learning = None
        if self._unsub_forecast is not None:
            self._unsub_forecast()
            self._unsub_forecast = None
        if self._unsub_devices is not None:
            self._unsub_devices()
            self._unsub_devices = None
        self.schedule_pause.stop()

    # -- Manual device changes ------------------------------------------------

    @callback
    def _watch_devices(self, config: dict) -> None:
        """Follow every device a room can use, to notice changes made by hand."""
        rooms: dict[str, str] = {}
        for room in config.get("rooms", []):
            for entity_id in (
                *room.get("ac_entities", []),
                *room.get("radiator_entities", []),
                *room.get("heater_entities", []),
            ):
                rooms.setdefault(entity_id, room["id"])
        if rooms == self._device_rooms and self._unsub_devices is not None:
            return
        if self._unsub_devices is not None:
            self._unsub_devices()
            self._unsub_devices = None
        self._device_rooms = rooms
        self.valve_power = {v: p for v, p in self.valve_power.items() if v in rooms}
        if rooms:
            self._unsub_devices = async_track_state_change_event(
                self._hass, list(rooms), self._handle_device_change
            )
        for room_id, override in list(self.overrides.items()):
            if rooms.get(override.device) != room_id:
                del self.overrides[room_id]
                continue
            override.helpers = [h for h in override.helpers if rooms.get(h.device) == room_id]

    @callback
    def _handle_device_change(self, event: Event[EventStateChangedData]) -> None:
        old, new = event.data["old_state"], event.data["new_state"]
        if not OWN_COMMANDS.is_manual_change(old, new):
            return
        entity_id = event.data["entity_id"]
        room_id = self._device_rooms.get(entity_id)
        room = next(
            (r for r in self._config.data.get("rooms", []) if r["id"] == room_id), None
        )
        if room is None or room.get("mode") == MODE_OFF:
            return
        if self._keeps_room_off(room, old, new):
            _LOGGER.debug("%s changed while its room is off, too little to turn it on", entity_id)
            return
        if entity_id in room.get("ac_entities", []):
            kind = KIND_AC
        elif entity_id in room.get("heater_entities", []):
            kind = KIND_HEATER
        else:
            kind = KIND_VALVE
            # The valve's own setpoint replaces a power set by hand.
            self._release_valve_power(room["id"], entity_id)
        if room["id"] in self.full_blasts and new.state != "off":
            # Full blast keeps every other source at full: only this device
            # follows the person, until full blast ends. Switched off, it
            # stays off for the schedule block like any other (_pin_device).
            self.blast_hand.setdefault(room["id"], set()).add(entity_id)
            _LOGGER.debug("%s changed by hand during full blast: left as set", entity_id)
            self._hass.async_create_task(self.async_run_once(), "cozynomics_blast_hand")
            return
        self._pin_device(room, entity_id, kind, new.state, climate_target(new))

    def _keeps_room_off(self, room: dict, old: State, new: State) -> bool:
        """Whether a hand change leaves a room that is off as it is: the
        device's setpoint is below what the room's thermostat goes down to,
        or it moved less than `wake_room_min_change` without a mode change.
        A pin already running is followed as usual."""
        if room["id"] in self.overrides:
            return False
        thermostat = self._hass.states.get(room.get("thermostat_entity") or "")
        if thermostat is None or thermostat.state != "off":
            return False
        before, after = climate_target(old), climate_target(new)
        floor = _as_float(thermostat.attributes.get("min_temp"))
        if after is not None and floor is not None and after < floor:
            return True
        if old.state != new.state or before is None or after is None:
            return False
        minimum = self._config.data.get("general", {}).get(
            "wake_room_min_change", DEFAULT_GENERAL["wake_room_min_change"]
        )
        return abs(after - before) < minimum

    @callback
    def _pin_device(
        self, room: dict, entity_id: str, kind: str, mode: str, target: float | None
    ) -> None:
        """A person set a device of the room: the room follows it (overrides.py)."""
        now = dt_util.utcnow()
        self.schedule.manual_change(room["id"], now)
        pin = ManualOverride(
            room_id=room["id"], device=entity_id, kind=kind, mode=mode, target=target, since=now
        )
        existing = self.overrides.get(room["id"])
        if existing is not None and existing.mode != "off" and entity_id != existing.device:
            # Another device by hand in the same block: both are wanted.
            # The first keeps the lead (and the room's target); this one
            # helps, or is dropped when switched off.
            existing.helpers = [h for h in existing.helpers if h.device != entity_id]
            if mode != "off":
                existing.helpers.append(pin)
            _LOGGER.debug("%s changed by hand: helps %s", entity_id, existing.device)
            return
        if existing is not None and entity_id == existing.device:
            if mode == "off" and existing.helpers:
                # The leading device off: the first helper leads now.
                pin, *rest = existing.helpers
                pin.helpers = rest
                state = self._hass.states.get(pin.device)
                target = climate_target(state) if state is not None else pin.target
                mode = state.state if state is not None else pin.mode
            else:
                pin.helpers = existing.helpers
        if pin.mode == "off":
            # Switched off: less heat is wanted, never another device
            # instead. What else was running carries on; nothing new starts.
            pin.kept = kept_sources(
                self.room_decisions.get(room["id"]), self._devices_by_source(room), pin.device
            )
        self.overrides[room["id"]] = pin
        _LOGGER.debug("%s changed by hand: %s follows it", pin.device, room["id"])
        self._hass.async_create_task(
            self._async_follow_device(room, mode, target), "cozynomics_follow_device"
        )

    def _devices_by_source(self, room: dict) -> dict[str, list[str]]:
        """The room's devices per heat source (SOURCE_*)."""
        units = {u["id"]: u.get("climate_entity") for u in self._config.data.get("ac_units", [])}
        radiators = list(room.get("radiator_entities", []))
        if room.get("manual_radiator") and (
            (setting := self.radiator_advice.current_setting(room["id"])) is None or setting > 0
        ):
            radiators.append(MANUAL_RADIATOR)
        return {
            SOURCE_AC: [e for u in room.get("ac_unit_ids", []) if (e := units.get(u))],
            SOURCE_BOILER: radiators,
            SOURCE_HEATER: list(room.get("heater_entities", [])),
        }

    async def _async_follow_device(self, room: dict, mode: str, target: float | None) -> None:
        """Show the device's setting on the room's own thermostat."""
        thermostat = room.get("thermostat_entity") or ""
        state = self._hass.states.get(thermostat)
        if thermostat.startswith("climate.") and state is not None and mode != "off":
            modes = state.attributes.get("hvac_modes", [])
            # An AC on auto: the room heats or cools as needed too.
            mode = {"auto": "heat_cool", "heat_cool": "auto"}.get(mode, mode) if mode not in modes else mode
            if mode in modes and state.state != mode:
                await self._hass.services.async_call(
                    "climate", "set_hvac_mode", {"entity_id": thermostat, "hvac_mode": mode},
                    blocking=True, context=OWN_COMMANDS.context(),
                )
            if target is not None:
                # A valve can go lower than the room's thermostat (a knob at
                # 6 °C, the room's floor 7 °C). Unclamped, the room refused
                # the setpoint and kept its old one, so one click on a valve
                # knob turned an off room on at its comfort temperature.
                low_limit = _as_float(state.attributes.get("min_temp"))
                high_limit = _as_float(state.attributes.get("max_temp"))
                if low_limit is not None:
                    target = max(target, low_limit)
                if high_limit is not None:
                    target = min(target, high_limit)
                features = int(state.attributes.get("supported_features") or 0)
                range_only = features & ClimateEntityFeature.TARGET_TEMPERATURE_RANGE and not (
                    features & ClimateEntityFeature.TARGET_TEMPERATURE
                )
                if not range_only:
                    data: dict[str, Any] = {"temperature": target}
                else:
                    # Two setpoints: move the edge the device works on.
                    low = _as_float(state.attributes.get("target_temp_low")) or target
                    high = _as_float(state.attributes.get("target_temp_high")) or target
                    if mode == "cool":
                        high, low = target, min(low, target)
                    else:
                        low, high = target, max(high, target)
                    data = {"target_temp_low": low, "target_temp_high": high}
                await self._hass.services.async_call(
                    "climate", "set_temperature", {"entity_id": thermostat, **data},
                    blocking=True, context=OWN_COMMANDS.context(),
                )
        await self.async_run_once()

    @property
    def schedules_paused(self) -> bool:
        """Whether a pause flag holds every schedule back (schedule_pause.py)."""
        return self.schedule_pause.active

    async def _async_schedules_resumed(self) -> None:
        """The last pause flag went off: every change by hand ends, and each
        room takes what its schedule asks for now, as at a schedule change.
        A room the schedule wants warm comes back on; one it wants off goes
        to that off mode."""
        self.overrides.clear()
        for room_id, targets in self.schedule.release_all().items():
            if (room := self._room(room_id)) is not None and self._schedule_off_mode(room_id) is None:
                self._frost_wakes.pop(room_id, None)
                await self._async_apply_targets(room, targets)
                await self._async_schedule_on(room)
        for room in self._config.data.get("rooms", []):
            if (off := self._schedule_off_mode(room["id"])) is not None:
                await self._async_schedule_off(room, off)
        await self.async_run_once()

    def _schedule_off_mode(self, room_id: str) -> str | None:
        """The off mode the room's schedule asks for now: one picked during
        a pause, or the latest slot's when that was an off mode (picked
        before the pause, or before a restart); None while it asks for
        temperatures."""
        state = self.schedule.room(room_id)
        if state.off is not None:
            return state.off
        if state.scheduled_off:
            return SCHEDULE_OFF_PRESETS.get(state.preset or "", DEFAULT_OFF_MODE)
        return None

    @property
    def boiler_hands_off(self) -> bool:
        """AC only: CozyNomics runs the ACs and nothing else. It neither
        starts nor stops the boiler, and leaves its thermostat and the
        radiator valves as a person or the boiler's own controls set them
        (user rule 2027-01-02). What CozyNomics itself had asked for is
        handed back once when AC only starts (drivers.py)."""
        return self.heat_source == HEAT_SOURCE_AC_ONLY

    def thermostat_link_paused(self, entity_id: str) -> bool:
        """Whether a room's linked thermostat (linked_thermostat.py) must be
        left alone now: it is the boiler's own thermostat, and the house is
        on AC only (hands off, both ways: turning it by hand then runs the
        boiler, not the room's ACs) or CozyNomics raises it to fire the
        boiler."""
        boiler = self._config.data.get("boiler", {})
        if entity_id != boiler.get("climate_entity"):
            return False
        return (
            self.boiler_hands_off
            or boiler.get("demand_strategy") == BOILER_DEMAND_THERMOSTAT_SETPOINT
        )

    @property
    def standby_setpoint(self) -> float:
        """The setpoint a switched-off room leaves on heating devices it
        doesn't control the mode of: the house's frost standby."""
        boiler = self._config.data.get("boiler", {})
        value = boiler.get("valve_standby_temp")
        return float(value if value is not None else DEFAULT_BOILER["valve_standby_temp"])

    def in_frost_protection(self, room_id: str) -> bool:
        """In frost protection, or turned on by it for now."""
        return room_id in self._frost_wakes or self.room_mode(room_id) == ROOM_MODE_FROST

    def frost_limit(self, room_id: str, now: datetime | None = None) -> float:
        """The temperature frost protection keeps the room at now: warmer
        for its first hours, then the frost protection temperature."""
        room = self._room(room_id) or {}
        return frost_limit(
            self.standby_setpoint,
            room,
            self._config.data.get("general", {}),
            self.frost_since.get(room_id),
            now or dt_util.utcnow(),
        )

    def room_standby(self, room_id: str) -> float:
        """What a room's heating devices hold while it needs no heat: its
        frost protection temperature now while in frost protection, the
        house's standby otherwise."""
        if self.in_frost_protection(room_id):
            return self.frost_limit(room_id)
        return self.standby_setpoint

    async def async_set_heat_source(self, source: str) -> None:
        """Which source may heat the house (select.py)."""
        self.heat_source = source
        await self.async_run_once()

    async def _async_release_thermostat(self, boiler: dict) -> None:
        """Give the boiler's thermostat back the setpoint it had before
        versions up to 0.38 lowered it during AC only (kept over restarts by
        the heat source select). Once; CozyNomics no longer lowers it."""
        if self.thermostat_restore is None:
            return
        state = self._hass.states.get(boiler.get("climate_entity") or "")
        if state is None or state.state in ("unavailable", "unknown"):
            return  # given back once it is reachable again
        value, self.thermostat_restore = self.thermostat_restore, None
        await self._async_set_boiler_thermostat(boiler, value)

    async def _async_set_boiler_thermostat(self, boiler: dict, value: float) -> None:
        entity_id = boiler.get("climate_entity")
        if not entity_id or self._hass.states.get(entity_id) is None:
            return
        # A range-only thermostat (the Emma) takes its heating edge.
        data = target_data(self._hass, entity_id, float(value), DIRECTION_HEAT)
        if data is None:
            return
        try:
            await self._hass.services.async_call(
                "climate", "set_temperature", {"entity_id": entity_id, **data},
                blocking=True, context=OWN_COMMANDS.context(),
            )
        except HomeAssistantError as err:
            # Rooms still stop; the thermostat keeps its own setpoint.
            _LOGGER.warning("Could not set %s to %s: %s", entity_id, value, err)

    @callback
    def room_thermostat_changed(self, room_id: str, context: Context | None) -> None:
        """A room's own thermostat was changed. Unless CozyNomics did it
        (following a device), that ends a manual override: a schedule, the
        Home app or a person set a new target, so CozyNomics takes over."""
        if not OWN_COMMANDS.is_own(context):
            self.overrides.pop(room_id, None)
            # A person has the room now: no going back to frost protection
            # or to the mode the schedule switched it off from.
            self._frost_wakes.pop(room_id, None)
            self.schedule.room(room_id).resume = None
            if (blast := self.full_blasts.get(room_id)) and not blast.manual:
                # A new setpoint replaces the one that asked for it; the
                # Full blast switch stays on, as in a car.
                del self.full_blasts[room_id]
            self.schedule.manual_change(room_id, dt_util.utcnow())

    # -- Room modes (room_mode.py) -----------------------------------------------

    def _thermostat_state(self, room: dict) -> State | None:
        entity_id = room.get("thermostat_entity") or ""
        if not entity_id.startswith("climate."):
            return None  # a number or input_number: no modes
        return self._hass.states.get(entity_id)

    def room_mode(self, room_id: str) -> str | None:
        """What the room is set to: off, heat, cool, auto or frost
        protection; None without a climate thermostat that says."""
        room = self._room(room_id)
        state = self._thermostat_state(room) if room is not None else None
        if room is None or state is None:
            return None
        hvac = state.state
        return mode_from_hvac(hvac, self.off_modes.get(room_id) or room_off_mode(room))

    def room_mode_options(self, room_id: str) -> list[str]:
        """The modes the room's thermostat can put it in."""
        room = self._room(room_id)
        state = self._thermostat_state(room) if room is not None else None
        return mode_options(state.attributes.get("hvac_modes", [])) if state is not None else []

    @callback
    def room_switched_off(self, room_id: str) -> None:
        """The room's thermostat went to Off. Unless an off mode was just
        picked for it, the room's own `off_mode` applies."""
        if room_id in self._off_pending or (room := self._room(room_id)) is None:
            return
        self.off_modes[room_id] = room_off_mode(room)

    async def async_set_room_mode(
        self, room_id: str, mode: str, context: Context | None = None
    ) -> None:
        """A person (select.py) put the room in `mode`."""
        room = self._room(room_id)
        if room is None:
            raise ServiceValidationError(f"{room_id} isn't a CozyNomics room")
        if not await self._async_put_room_mode(room, mode, context):
            raise ServiceValidationError(
                f"{room.get('name', room_id)} can't be put in {mode}: its thermostat has no such mode"
            )
        await self.async_run_once()

    async def _async_put_room_mode(
        self, room: dict, mode: str, context: Context | None
    ) -> bool:
        """Put the room's thermostat in the mode that stands for `mode`.
        Returns False if it has none."""
        room_id = room["id"]
        state = self._thermostat_state(room)
        hvac = hvac_for_mode(mode, state.attributes.get("hvac_modes", [])) if state else None
        if state is None or hvac is None:
            return False
        if mode in OFF_ROOM_MODES:
            self.off_modes[room_id] = mode
        if state.state == hvac:
            self._notify_listeners()  # off <-> frost protection: the thermostat stays off
            return True
        self._off_pending.add(room_id)
        try:
            await self._hass.services.async_call(
                "climate", "set_hvac_mode",
                {"entity_id": state.entity_id, "hvac_mode": hvac},
                blocking=True, context=context,
            )
        finally:
            self._off_pending.discard(room_id)
        return True

    async def _async_frost_guard(self, config: dict) -> None:
        """A room in frost protection colder than the frost protection
        temperature turns on and heats to `frost_recovery` above it; once
        there, it goes back to frost protection with its old setpoint.

        While the boiler fires for other rooms, a room in frost protection
        within `frost_join_margin` of that temperature turns on too, on its
        radiators only, so it doesn't fire the boiler on its own a little
        later; it goes back once it is warm enough or the others are done."""
        now = dt_util.utcnow()
        general = config.get("general", {})
        recovery = float(general.get("frost_recovery") or DEFAULT_GENERAL["frost_recovery"])
        join = general.get("frost_join_margin")
        join = float(DEFAULT_GENERAL["frost_join_margin"] if join is None else join)
        emergency = general.get("frost_emergency_below")
        emergency = float(
            DEFAULT_GENERAL["frost_emergency_below"] if emergency is None else emergency
        )
        # One room's frost heating couldn't keep up: every room in frost
        # protection below its recovery target goes full blast with it.
        emergency_on = any(
            (blast := self.full_blasts.get(r)) is not None and blast.until is not None
            for r in self._frost_wakes
        )
        # The boiler fired last cycle for a room other than those joining it.
        others_firing = self.boiler_status.firing and (
            bool(self.boiler_status.valve_entities)
            or any(
                not (wake := self._frost_wakes.get(r)) or not wake.joined
                for r in self.boiler_status.room_ids
            )
        )
        for room in config.get("rooms", []):
            room_id = room["id"]
            mode = self.room_mode(room_id)
            if room.get("mode") != MODE_OFF and (
                mode == ROOM_MODE_FROST or room_id in self._frost_wakes
            ):
                self.frost_since.setdefault(room_id, now)
            else:
                self.frost_since.pop(room_id, None)
            if room.get("mode") == MODE_OFF:
                continue
            limit = self.frost_limit(room_id, now)
            current = _room_current(self._hass, room)
            if (wake := self._frost_wakes.get(room_id)) is not None:
                if mode in OFF_ROOM_MODES or mode is None:
                    del self._frost_wakes[room_id]  # switched off meanwhile
                elif (current is not None and current >= wake.target) or (
                    wake.joined and not others_firing and current is not None
                    and current >= emergency
                ):
                    del self._frost_wakes[room_id]
                    if (blast := self.full_blasts.get(room_id)) and blast.until is not None:
                        del self.full_blasts[room_id]  # its emergency is over
                    _LOGGER.info("%s: back to frost protection", room_id)
                    if wake.restore is not None:
                        await self._async_apply_targets(room, {EDGE_LOW: wake.restore})
                    await self._async_put_room_mode(
                        room, ROOM_MODE_FROST, OWN_COMMANDS.context()
                    )
                elif current is not None and (
                    current < emergency or (emergency_on and current < wake.target)
                ):
                    self._frost_emergency(room_id, current, wake, cause=current < emergency)
                continue
            if mode != ROOM_MODE_FROST or current is None or not self._can_wake(room):
                continue
            if current < limit or (emergency_on and current < limit + recovery):
                joined = False
                _LOGGER.warning(
                    "%s dropped to %.1f °C, below frost protection (%.1f °C): heating it",
                    room_id, current, limit,
                )
            elif (
                others_firing
                and join > 0
                and current < limit + join
                and room.get("radiator_entities")
            ):
                joined = True
                _LOGGER.info("%s joins the boiler for frost protection at %.1f °C", room_id, current)
            else:
                continue
            state = self._thermostat_state(room)
            assert state is not None
            target = limit + recovery
            if (floor := _as_float(state.attributes.get("min_temp"))) is not None:
                target = max(target, floor)
            restore = _as_float(state.attributes.get("temperature"))
            if restore is None:
                restore = _as_float(state.attributes.get("target_temp_low"))
            self._frost_wakes[room_id] = wake = FrostWake(
                target=target, restore=restore, joined=joined
            )
            if current < emergency or emergency_on:
                self._frost_emergency(room_id, current, wake, cause=current < emergency)
            await self._async_put_room_mode(room, ROOM_MODE_HEAT, OWN_COMMANDS.context())
            await self._async_apply_targets(room, {EDGE_LOW: target})

    def _frost_gas_gain(self, config: dict) -> float:
        """How much cheaper gas heat is while the boiler runs on frost
        protection's cooler water (flow temperature boilers only)."""
        boiler = config.get("boiler", {})
        if boiler.get("demand_strategy") != BOILER_DEMAND_FLOW_SETPOINT:
            return 1.0
        outside = float_state(
            self._hass, config.get("general", {}).get("outside_temp_entity")
        )
        return cooler_water_gain(
            boiler.get("flow_setpoint"), frost_flow_setpoint(boiler, outside)
        )

    def _frost_emergency(
        self, room_id: str, current: float, wake: FrostWake, *, cause: bool
    ) -> None:
        """Frost heating can't keep up: every heat source at full until the
        room is back at its frost recovery target. The room that started it
        (`cause`, not one joining it) sends an emergency notification."""
        wake.joined = False  # whatever it takes now, not radiators only
        if room_id in self.full_blasts:
            return
        _LOGGER.warning(
            "%s dropped to %.1f °C in frost protection: full blast to %.1f °C",
            room_id, current, wake.target,
        )
        if cause:
            room = self._room(room_id) or {}
            name = room.get("name", room_id)
            send_alert(
                self._hass,
                KIND_FROST_EMERGENCY,
                urgent=True,
                room_id=room_id,
                room_name=name,
                title=f"Frost emergency: {name}",
                message=(
                    f"{name} dropped to {current:.1f} °C in frost protection: its frost "
                    f"heating isn't keeping up. Every room in frost protection below "
                    f"{wake.target:g} °C now heats at full blast. Check windows and the heating."
                ),
                notification_id=f"{DOMAIN}_frost_emergency_{room_id}",
            )
        self.full_blasts[room_id] = FullBlast(
            DIRECTION_HEAT, dt_util.utcnow(), until=wake.target
        )

    def _can_wake(self, room: dict) -> bool:
        """Whether the frost guard can turn the room on to heat."""
        state = self._thermostat_state(room)
        return state is not None and hvac_for_mode(
            ROOM_MODE_HEAT, state.attributes.get("hvac_modes", [])
        ) is not None

    async def _async_schedule_off(self, room: dict, mode: str) -> None:
        """The schedule switches the room off (or to frost protection); a
        later scheduled temperature turns it back on in the mode it had."""
        state = self.schedule.room(room["id"])
        state.off = None
        before = self.room_mode(room["id"])
        if before is not None and before not in OFF_ROOM_MODES:
            state.resume = before
        self._frost_wakes.pop(room["id"], None)
        await self._async_put_room_mode(room, mode, OWN_COMMANDS.context())

    async def _async_schedule_on(self, room: dict) -> None:
        """A scheduled temperature applied: a room that is off (by the
        schedule, or by hand before this schedule change) comes back on, in
        the mode the schedule switched it off from, or heat. A change by
        hand just before the schedule change already held the schedule back
        (schedule.py), so this doesn't undo it. Nothing to remember across a
        restart: a room left off still comes on at its next slot."""
        state = self.schedule.room(room["id"])
        state.off = None
        resume, state.resume = state.resume, None
        if self.room_mode(room["id"]) not in OFF_ROOM_MODES:
            return
        context = OWN_COMMANDS.context()
        for mode in dict.fromkeys((resume, ROOM_MODE_HEAT, ROOM_MODE_AUTO)):
            if mode is not None and await self._async_put_room_mode(room, mode, context):
                return

    # -- Auto level and the Full blast switch ------------------------------------

    def room_level(self, room_id: str) -> int:
        """The room's auto level now: one set by hand, else the schedule's,
        else 2."""
        return self.auto_levels.get(
            room_id, self.scheduled_levels.get(room_id, DEFAULT_LEVEL)
        )

    async def async_set_auto_level(self, room_id: str, value: int) -> None:
        """A person set the room's auto level (auto_level.py). Another level
        than the schedule's is temporary: it ends at a schedule change."""
        if value == self.scheduled_levels.get(room_id, DEFAULT_LEVEL):
            self.auto_levels.pop(room_id, None)
            self.schedule.clear_temporary(room_id, TEMP_AUTO_LEVEL)
        else:
            self.auto_levels[room_id] = value
            self.schedule.set_temporary(room_id, TEMP_AUTO_LEVEL, dt_util.utcnow())
        await self.async_run_once()

    async def async_scheduled_auto_level(self, room_id: str, value: int) -> None:
        """A schedule set the room's auto level. A level set by hand within
        the override window before it holds through it (schedule.py)."""
        room = self._room(room_id)
        if room is None:
            return
        self.scheduled_levels[room_id] = value
        self.schedule.temporary_scheduled(
            room_id, TEMP_AUTO_LEVEL, dt_util.utcnow(), self._override_window(room)
        )
        self._end_temporaries()
        await self.async_run_once()

    def restore_scheduled_level(self, room_id: str, value: int) -> None:
        """The level the schedule set before a restart."""
        self.scheduled_levels.setdefault(room_id, value)

    async def async_set_full_blast(self, room_id: str, on: bool) -> None:
        """The room's Full blast switch: all it can get, until it is within
        1 °C of its setpoint or past the house's "until" temperature."""
        room = self._room(room_id)
        if not on or room is None:
            self.full_blasts.pop(room_id, None)
            self.schedule.clear_temporary(room_id, TEMP_FULL_BLAST)
        elif (direction := self._full_blast_direction(room)) is not None:
            self.overrides.pop(room_id, None)
            self.full_blasts[room_id] = FullBlast(direction, dt_util.utcnow(), manual=True)
            self.schedule.set_temporary(room_id, TEMP_FULL_BLAST, dt_util.utcnow())
        await self.async_run_once()

    def _end_full_blast(self, room_id: str) -> None:
        """Full blast stops, however it started (switch or setpoint)."""
        if self.full_blasts.pop(room_id, None) is not None:
            self.schedule.clear_temporary(room_id, TEMP_FULL_BLAST)

    def _full_blast_direction(self, room: dict) -> str | None:
        """Which way the room is behind its setpoint by more than the
        margin, or None when it is close enough already."""
        low, high = _room_targets(self._hass, room)
        current = _room_current(self._hass, room)
        only = _room_direction_limit(self._hass, room)
        if current is None:
            return None
        if only != DIRECTION_COOL and low is not None and current < low - MANUAL_MARGIN:
            return DIRECTION_HEAT
        if only != DIRECTION_HEAT and high is not None and current > high + MANUAL_MARGIN:
            return DIRECTION_COOL
        return None

    def _level_settings(self, config: dict) -> None:
        """Room settings an auto level asks for (the AC fan at level 1,
        say; general options). A room on full blast takes full blast's (the
        AC fan at High), and a level a person set takes its own, both above
        the schedule's (scheduled_settings.py). Otherwise (the schedule's
        level, or the default) the schedule's setting wins where it has
        one: ending full blast isn't a level change, so the fan goes back
        to what the schedule says."""
        general = config.get("general", {})
        for room in config.get("rooms", []):
            if not has_levels(room):
                continue
            room_id = room["id"]
            if room_id in self.full_blasts:
                wanted = level_settings(general, FULL_BLAST_STEP)
            else:
                wanted = level_settings(general, self.room_level(room_id))
                if room_id not in self.auto_levels:
                    wanted = {
                        key: value
                        for key, value in wanted.items()
                        if self.scheduled_settings.value(room_id, key) is None
                    }
            for key in SETTINGS:
                self.scheduled_settings.override(
                    self._hass, config, room, key, wanted.get(key)
                )

    def _end_temporaries(self) -> None:
        """Temporary states a schedule change just ended (schedule.py)."""
        for room_id, name in self.schedule.ended:
            if name == TEMP_AUTO_LEVEL:
                self.auto_levels.pop(room_id, None)
            elif name == TEMP_FULL_BLAST:
                self.full_blasts.pop(room_id, None)
            elif name.startswith(TEMP_VALVE_POWER):
                self.valve_power.pop(name.removeprefix(TEMP_VALVE_POWER), None)
        self.schedule.ended.clear()

    async def async_scheduled_preset(self, room_id: str, preset: str) -> None:
        """A schedule picked one of the room's presets (select.py), or one
        that switches it off (room_mode.SCHEDULE_OFF_PRESETS), or "No
        schedule", which stops scheduling it until the next slot that sets
        something (schedule.ScheduleHolds.unschedule)."""
        if preset == SCHEDULE_RELEASE_PRESET:
            self.schedule.unschedule(room_id, preset)
            await self.async_run_once()
            return
        if (off_mode := SCHEDULE_OFF_PRESETS.get(preset)) is not None:
            await self._async_scheduled_off(room_id, off_mode, preset)
            return
        await self.async_scheduled_targets(
            room_id, self.presets.targets(room_id, preset), preset=preset
        )

    async def async_scheduled_setting(self, room_id: str, key: str, value: str) -> None:
        """A schedule set one of the room's other settings, such as its AC
        fan (scheduled_settings.py). Its devices get it now, or as soon as
        they can take it."""
        room = self._room(room_id)
        if room is None:
            return
        self.scheduled_settings.schedule(
            self._config.data, room, key, value, dt_util.utcnow(), self._override_window(room)
        )
        await self.async_run_once()

    async def async_preset_changed(self, room_id: str, preset: str) -> None:
        """A preset's temperature was changed: a room on that preset follows,
        unless a change by hand holds it (it gets it at the next change)."""
        state = self.schedule.room(room_id)
        if state.preset != preset:
            return
        targets = self.presets.targets(room_id, preset)
        state.targets.update(targets)
        room = self._room(room_id)
        if room is not None and not self.schedules_paused and state.hold is None:
            await self._async_apply_targets(room, targets)
            await self.async_run_once()

    async def async_scheduled_targets(
        self, room_id: str, targets: dict[str, float], *, preset: str | None = None
    ) -> None:
        """A schedule set the room's scheduled temperature(s) (number.py, or
        a preset via select.py). They become the room's target unless a
        change by hand holds them back, or schedules are paused (then they
        wait until the pause ends; schedule_pause.py)."""
        room = self._room(room_id)
        if room is None or not targets:
            return
        self.schedule.room(room_id).preset = preset
        self.schedule.room(room_id).scheduled_off = False
        if self.schedules_paused:
            self.schedule.room(room_id).targets.update(targets)
            self.schedule.room(room_id).off = None
            return
        applies = self.schedule.scheduled(
            room_id, targets, dt_util.utcnow(), self._override_window(room)
        )
        self._end_temporaries()
        if not applies:
            _LOGGER.debug("%s: schedule held back by a change by hand", room_id)
            await self.async_run_once()
            return
        self.overrides.pop(room_id, None)
        self._frost_wakes.pop(room_id, None)
        await self._async_apply_targets(room, targets)
        await self._async_schedule_on(room)
        await self.async_run_once()

    async def _async_scheduled_off(self, room_id: str, mode: str, preset: str) -> None:
        """A schedule asked for an off mode: like a schedule change, unless
        a change by hand holds it back, or schedules are paused (then it
        waits until the pause ends)."""
        room = self._room(room_id)
        if room is None:
            return
        state = self.schedule.room(room_id)
        state.preset = preset
        state.scheduled_off = True
        if self.schedules_paused:
            state.off = mode
            return
        applies = self.schedule.scheduled(
            room_id, {}, dt_util.utcnow(), self._override_window(room)
        )
        self._end_temporaries()
        if applies:
            self.overrides.pop(room_id, None)
            await self._async_schedule_off(room, mode)
        else:
            _LOGGER.debug("%s: schedule held back by a change by hand", room_id)
        await self.async_run_once()

    def _scheduled_heat_target(self, room: dict) -> float | None:
        """The heating target the room's schedule asks for now: None without
        a schedule, or while its latest slot is an off mode."""
        state = self.schedule.room(room["id"])
        return None if state.scheduled_off else state.targets.get(EDGE_LOW)

    def _preset_heat_target(self, room_id: str, preset: str) -> float | None:
        """The heating target a preset gives a room; None for one that
        switches it off."""
        if preset in SCHEDULE_OFF_PRESETS or preset == SCHEDULE_RELEASE_PRESET:
            return None
        return self.presets.targets(room_id, preset).get(EDGE_LOW)

    def _room(self, room_id: str) -> dict | None:
        return next((r for r in self._config.data.get("rooms", []) if r["id"] == room_id), None)

    def _override_window(self, room: dict) -> timedelta:
        hours = room.get("override_window_hours")
        if hours is None:
            hours = self._config.data.get("general", {}).get("override_window_hours", 2.0)
        return timedelta(hours=float(hours or 0))

    async def _async_apply_targets(self, room: dict, targets: dict[str, float]) -> None:
        """Put scheduled setpoints on the room's thermostat, as CozyNomics."""
        thermostat = room.get("thermostat_entity") or ""
        state = self._hass.states.get(thermostat)
        if state is None or not targets:
            return
        context = OWN_COMMANDS.context()
        domain = thermostat.split(".", 1)[0]
        if domain in ("number", "input_number"):
            if (value := targets.get(EDGE_LOW, targets.get(EDGE_HIGH))) is not None:
                await self._hass.services.async_call(
                    domain, "set_value", {"entity_id": thermostat, "value": value},
                    blocking=True, context=context,
                )
            return
        if domain != "climate":
            return
        features = int(state.attributes.get("supported_features") or 0)
        if features & ClimateEntityFeature.TARGET_TEMPERATURE_RANGE and not (
            features & ClimateEntityFeature.TARGET_TEMPERATURE
        ):
            low = targets.get(EDGE_LOW, _as_float(state.attributes.get("target_temp_low")))
            high = targets.get(EDGE_HIGH, _as_float(state.attributes.get("target_temp_high")))
            if low is None or high is None:
                return
            if low > high:
                # The edge just scheduled wins.
                low, high = (low, low) if EDGE_LOW in targets else (high, high)
            data: dict[str, Any] = {"target_temp_low": low, "target_temp_high": high}
        elif (value := targets.get(EDGE_LOW, targets.get(EDGE_HIGH))) is not None:
            data = {"temperature": value}
        else:
            return
        await self._hass.services.async_call(
            "climate", "set_temperature", {"entity_id": thermostat, **data},
            blocking=True, context=context,
        )

    async def _async_tick(self, _now: datetime) -> None:
        await self.async_run_once()

    async def async_run_once(self) -> None:
        async with self._run_lock:
            await self._async_run_cycle()

    async def _async_run_cycle(self) -> None:
        config = self._config.data
        self._watch_devices(config)
        self.schedule_pause.watch(config.get("general", {}).get("schedule_pause_entities", []))
        self.check_ins.observe(_temperature_entities(config))
        previous = self.room_decisions
        await self._async_release_thermostat(config.get("boiler", {}))
        # Before anything reads a room temperature: undo the boiler
        # thermostat's raised calibration in what it reports.
        self.thermostat_hold.observe(
            self._hass, config.get("boiler", {}), config.get("rooms", []), dt_util.utcnow()
        )
        await self._async_frost_guard(config)
        decisions = self._compute_decisions(config)
        self._arbitrate(config, decisions)
        self._apply_valve_power(decisions)
        self._check_heating(config, decisions)
        self._check_ac_only_heat(config, decisions)
        self._served_by = {d.room_id: d.source for d in decisions}
        self._compute_reasoning(decisions)
        self.room_decisions = {d.room_id: d for d in decisions}
        contexts = self._fire_decision_events(previous, decisions)
        self.boiler_status = await self._drivers.async_drive(
            config,
            decisions,
            contexts,
            hold_off=self.heat_source == HEAT_SOURCE_BOILER_ONLY,
            boiler_hands_off=self.boiler_hands_off,
        )
        self.boiler_status.guard = self.boiler_guard
        try:
            await self.thermostat_hold.async_apply(
                self._hass,
                config.get("boiler", {}),
                config.get("rooms", []),
                boiler_rooms=set(self.boiler_status.room_ids),
                holding={d.room_id for d in decisions if d.holding},
                now=dt_util.utcnow(),
                hands_off=self.boiler_hands_off,
            )
        except Exception:  # never let it stop heating
            _LOGGER.exception("Holding the boiler thermostat off failed")
        try:
            now = dt_util.utcnow()
            self.scheduled_settings.observe(self._hass, config, now)
            self._level_settings(config)
            await self.scheduled_settings.async_apply(
                self._hass, config, OWN_COMMANDS.context(), now
            )
        except Exception:  # a fan setting must never stop heating
            _LOGGER.exception("Applying scheduled room settings failed")
        self.radiator_advice.update(decisions, self.boiler_status.firing)
        try:
            self.meters.update(
                config,
                manual_settings={
                    room_id: advice.base / 100
                    for room_id, advice in self.radiator_advice.rooms.items()
                },
                boiler_firing=self.boiler_status.firing,
                valve_openings=self.valve_openings,
            )
        except Exception:  # metering must never stop heating
            _LOGGER.exception("Updating the room meters failed")
        self.hand_memory.save(self)
        self._notify_listeners()

    def _check_heating(self, config: dict, decisions: list[RoomDecision]) -> None:
        general = config.get("general", {})
        minutes = float(general.get("heating_check_minutes") or 0)
        rise = float(general.get("heating_check_rise") or 0.3)
        now = dt_util.utcnow()
        for decision in decisions:
            served = (
                minutes > 0
                and decision.source is not None
                and decision.direction is not None
                and decision.current is not None
            )
            check = self._heating_checks.get(decision.room_id)
            if not served:
                self._heating_checks.pop(decision.room_id, None)
                continue
            if (
                check is None
                or check.direction != decision.direction
                or self._ac_holding(config, decision)
            ):
                self._heating_checks[decision.room_id] = HeatingCheck(
                    decision.direction, now, decision.current
                )
                continue
            check, decision.problem = check.problem(now, decision.current, minutes, rise)
            self._heating_checks[decision.room_id] = check

    def _check_ac_only_heat(self, config: dict, decisions: list[RoomDecision]) -> None:
        """AC only never falls back on the boiler, so a room whose AC is
        offline, or that has none, gets no heat at all. Say so in the room
        (its reasoning and Attention needed), and once it has lasted
        `ac_only_no_heat_alert_minutes`, in an alert (0: no alert)."""
        general = config.get("general", {})
        minutes = general.get("ac_only_no_heat_alert_minutes")
        minutes = float(
            DEFAULT_GENERAL["ac_only_no_heat_alert_minutes"] if minutes is None else minutes
        )
        now = dt_util.utcnow()
        units = {u["id"]: u.get("climate_entity") for u in config.get("ac_units", [])}
        cold: set[str] = set()
        for decision in decisions:
            if not (
                self.heat_source == HEAT_SOURCE_AC_ONLY
                and decision.direction == DIRECTION_HEAT
                and decision.source is None
                and decision.pinned_device is None
            ):
                continue
            cold.add(decision.room_id)
            room = self._room(decision.room_id) or {}
            listed = room.get("ac_unit_ids") or []
            why = (
                "its AC is unavailable"
                if listed and not any(_available(self._hass, units.get(u)) for u in listed)
                else "its AC can't heat right now"
                if listed
                else "it has no AC"
            )
            decision.problem = decision.problem or (
                f"no heat: the house is on AC only and {why}; the boiler is left alone"
            )
            since = self._no_heat_since.setdefault(decision.room_id, now)
            if (
                minutes > 0
                and decision.room_id not in self._no_heat_told
                and now - since >= timedelta(minutes=minutes)
            ):
                self._no_heat_told.add(decision.room_id)
                name = decision.name
                send_alert(
                    self._hass,
                    KIND_AC_ONLY_NO_HEAT,
                    room_id=decision.room_id,
                    room_name=name,
                    title=f"No heat in {name}",
                    message=(
                        f"{name} wants heat ({decision.current:g} °C, target "
                        f"{decision.target:g} °C), but the house heat source is AC only "
                        f"and {why}. CozyNomics leaves the boiler alone on AC only, so "
                        "nothing heats this room. Fix the AC, or switch the heat source "
                        "back to Auto."
                    )
                    if decision.current is not None and decision.target is not None
                    else (
                        f"{name} wants heat, but the house heat source is AC only and "
                        f"{why}. Nothing heats this room."
                    ),
                    notification_id=f"{DOMAIN}_ac_only_no_heat_{decision.room_id}",
                )
        for room_id in set(self._no_heat_since) - cold:
            del self._no_heat_since[room_id]
            if room_id in self._no_heat_told:
                self._no_heat_told.discard(room_id)
                clear_alert(self._hass, f"{DOMAIN}_ac_only_no_heat_{room_id}")

    def _ac_holding(self, config: dict, decision: RoomDecision) -> bool:
        """An AC that stays on at its room's target (`_hysteresis_direction`)
        and has got there: the room at its target, or the unit itself
        satisfied by its own reading. It modulates down or rests, so the
        room not getting warmer is no fault."""
        if decision.source != SOURCE_AC:
            return False
        sign = 1 if decision.direction == DIRECTION_HEAT else -1
        if decision.target is not None and (decision.current - decision.target) * sign >= 0:
            return True
        units = {u["id"]: u.get("climate_entity") for u in config.get("ac_units", [])}
        for unit_id in decision.ac_unit_ids:
            state = self._hass.states.get(units.get(unit_id) or "")
            if (
                state is not None
                and state.state not in ("off", "unavailable", "unknown")
                and state.attributes.get("hvac_action") in ("idle", "off")
            ):
                return True
        return False

    # -- Reasoning ------------------------------------------------------------

    def _compute_reasoning(self, decisions: list[RoomDecision]) -> None:
        """Fill in `reason`/`blocked` for every room now that arbitration has
        had its say — this is what the Reasoning and Attention-needed
        entities (sensor.py/binary_sensor.py) read every cycle, steady
        state, independent of whether anything changed since last time (see
        `_fire_decision_events` below for the edge-triggered Logbook/
        notification side of the same facts)."""
        for decision in decisions:
            decision.blocked = reasoning.is_blocked(decision.direction, decision.source)
            decision.reason = reasoning.describe(
                mode=decision.mode,
                window_open=decision.window_open,
                source=decision.source,
                direction=decision.direction,
                target=decision.target,
                current=decision.current,
                note=decision.note,
                pinned_device=decision.pinned_device,
            )
            for device in decision.hand_set:
                state = self._hass.states.get(device)
                what = (
                    "switched off by hand, left off"
                    if state is not None and state.state == "off"
                    else "set by hand, left as it is"
                )
                decision.reason = f"{decision.reason} — {_friendly_name(self._hass, device)} {what}"
            if decision.empty_room and decision.mode != MODE_OFF and not decision.window_open:
                decision.reason = f"{decision.reason} — {decision.empty_room}"
            if decision.making_room and decision.mode != MODE_OFF and not decision.window_open:
                decision.reason = f"{decision.reason} — {decision.making_room}"
            if decision.fallback_reading and decision.current is not None:
                decision.reason = f"{decision.reason} — {decision.fallback_reading}"
            if decision.problem:
                decision.blocked = True
                decision.reason = f"{decision.reason} — {decision.problem}"

    # -- Logbook reasoning --------------------------------------------------

    def _fire_decision_events(
        self, previous: dict[str, RoomDecision], decisions: list[RoomDecision]
    ) -> dict[str, Context]:
        """Fire a `cozynomics_decision` event for every room whose decision
        meaningfully changed since last cycle, each under its own Context.
        The drivers below reuse that same Context for the service calls it
        causes, which is what makes it show up as the "triggered by
        CozyNomics" reasoning on those entities' own Logbook entries — see
        logbook.py. Skipped when nothing changed, so this doesn't fire every
        ~30s regardless of whether anything actually happened.

        CozyNomics doesn't send notifications itself: automations trigger on
        this event (or on the room's attention binary_sensor) and notify
        whoever should know, the same way as any other HA alert."""
        contexts: dict[str, Context] = {}
        for decision in decisions:
            if decision.note is not None and decision.note.startswith(_NO_DATA_NOTES):
                continue  # a data problem, not something worth explaining

            key = (decision.mode, decision.source, decision.direction, decision.window_open)
            prev = previous.get(decision.room_id)
            prev_key = (
                (prev.mode, prev.source, prev.direction, prev.window_open) if prev else None
            )
            if key == prev_key:
                continue

            ctx = Context()
            contexts[decision.room_id] = ctx
            self._hass.bus.async_fire(
                EVENT_DECISION,
                {
                    "room_id": decision.room_id,
                    "room_name": decision.name,
                    "entity_id": decision.thermostat_entity,
                    "mode": decision.mode,
                    "source": decision.source,
                    "direction": decision.direction,
                    "target": decision.target,
                    "current": decision.current,
                    "window_open": decision.window_open,
                    "note": decision.note,
                    "blocked": decision.blocked,
                    "reason": decision.reason,
                },
                context=ctx,
            )
        return contexts

    # -- Comfort Zone Filter -------------------------------------------------

    def _compute_decisions(self, config: dict) -> list[RoomDecision]:
        hass = self._hass
        general = config.get("general", {})
        default_band = general.get("default_comfort_band") or 0.4
        boiler = config.get("boiler", {})
        house = self.heat_source
        boiler_up = boiler_available(hass, boiler)
        # AC only: CozyNomics runs the ACs and leaves the boiler alone, so
        # nothing below may count on it (no fallback, frost protection,
        # full blast or radiator base).
        can_use_boiler = boiler_up and house != HEAT_SOURCE_AC_ONLY
        # Boiler only: the radiators are all there is, so the guard for
        # manual radiators doesn't hand rooms to their ACs.
        self.boiler_guard = (
            self._guard.check(
                hass,
                config.get("rooms", []),
                boiler,
                {
                    r["id"]: self.radiator_advice.current_setting(r["id"])
                    for r in config.get("rooms", [])
                },
            )
            if can_use_boiler and house != HEAT_SOURCE_BOILER_ONLY
            else None
        )
        can_use_boiler = can_use_boiler and self.boiler_guard is None
        self._can_use_boiler = can_use_boiler
        floor = general.get("heat_source_floor")
        # What each fuel costs now; per room, that per degree-hour (cost.py).
        prices = fuel_prices(hass, general)
        if self.heat_yield is None or set(self.heat_yield.rooms) != {
            r["id"] for r in config.get("rooms", [])
        }:
            # Not measured yet, or the rooms changed: the starting estimates.
            self.heat_yield = prior_yield(heat_inputs(config, measuring=False))
        # The radiator base under a heating AC follows the price gap over
        # the coming day (cost.radiator_base).
        self.ac_cost_ratio, self.ac_cost_basis = ac_cost_ratio(hass, general, self.heat_yield)
        # The house's base; each room weighs it with its own value below.
        self.radiator_base = room_radiator_base(
            self.ac_cost_ratio, self.tuning.value, self._min_opening({})
        )
        self.room_cost_ratios = {}
        # The radiator base is extra warmth: it may not fire the boiler
        # while a room it would also heat through a manual radiator is
        # already warm enough (guard.assist_hold).
        self.assist_hold = assist_hold(
            hass,
            config.get("rooms", []),
            boiler,
            {
                r["id"]: self.radiator_advice.current_setting(r["id"])
                for r in config.get("rooms", [])
            },
            target=lambda r: None if r.get("mode") == MODE_OFF else _room_target(hass, r),
            scheduled=self._scheduled_heat_target,
            band=lambda r: r.get("comfort_band") or default_band,
        )
        guarded = f"{self.boiler_guard}, " if self.boiler_guard else ""
        # Rooms with a manual radiator drop a little ahead of (and while)
        # the boiler runs for a room only it heats (boiler_room.py).
        self.boiler_need = (
            boiler_need(
                hass,
                config.get("rooms", []),
                boiler,
                now=dt_util.utcnow(),
                current=lambda r: _room_current(hass, r),
                preset_target=self._preset_heat_target,
                firing_for=self.boiler_status.room_ids if self.boiler_status.firing else (),
            )
            if boiler_up and house != HEAT_SOURCE_AC_ONLY
            else None
        )

        ac_units_by_id = {u["id"]: u for u in config.get("ac_units", [])}
        groups_by_id = {g["id"]: g for g in config.get("compressor_groups", [])}

        decisions: list[RoomDecision] = []
        for room in config.get("rooms", []):
            room_id = room["id"]
            if room_id not in self.full_blasts:
                self.blast_hand.pop(room_id, None)  # full blast over: back to normal
            mode = room.get("mode", MODE_AUTO)
            decision = RoomDecision(
                room_id=room_id,
                name=room.get("name", room_id),
                mode=mode,
                thermostat_entity=room.get("thermostat_entity"),
                ac_unit_ids=list(room.get("ac_unit_ids", [])),
                radiator_entities=list(room.get("radiator_entities", [])),
                manual_radiator=bool(room.get("manual_radiator", False)),
                manual_setting=self.radiator_advice.current_setting(room_id),
                heater_entities=list(room.get("heater_entities", [])),
                room_mode=self.room_mode(room_id),
                frost_wake=room_id in self._frost_wakes,
            )
            if self.in_frost_protection(room_id):
                decision.frost_limit = self.frost_limit(room_id)
            # CozyNomics keeps this room from freezing itself (_async_frost_guard,
            # or heating to a target above it), so a radiator valve's own
            # frost standby needn't fire the boiler.
            decision.frost_guarded = (
                mode != MODE_OFF
                and decision.room_mode in FROST_GUARDED_MODES
                and _room_current(hass, room) is not None
                and (decision.room_mode != ROOM_MODE_FROST or self._can_wake(room))
            )
            decisions.append(decision)
            if room_id not in self._frost_wakes and (
                mode == MODE_OFF or decision.room_mode in OFF_ROOM_MODES
            ):
                # Switching the room off ends its full blast too, the
                # switch included: it doesn't wait to come back on. Frost
                # protection's own emergency full blast is left alone.
                self._end_full_blast(room_id)
            decision.schedule_hold = self.schedule.describe(room_id)
            decision.auto_level = self.room_level(room_id)
            eagerness = auto_level(decision.auto_level)

            if mode == MODE_OFF and house == HEAT_SOURCE_AUTO:
                self._calling[room_id] = None
                self.overrides.pop(room_id, None)
                decision.mode = MODE_OFF
                decision.note = "room is off"
                continue

            self._check_full_blast(room, general)

            override = self.overrides.get(room_id)
            if override is not None and override.mode == "off" and not override.helpers:
                # A device switched off by hand stays off until the schedule
                # moves on, and starts nothing else: the room's sources that
                # were running then carry on (full blast included); with
                # none, nothing heats or cools it (below). Frost protection
                # may still use every other source. (The full blast switch
                # ends every change by hand: then all sources are wanted.)
                if override.kept or decision.frost_wake:
                    _leave_out(decision, override.device, ac_units_by_id)
                    if not decision.frost_wake:
                        _keep_only(decision, override.kept or ())
                    override = None
            # A radiator valve set by hand under position control: its
            # setpoint became the room's, and CozyNomics heats the room with
            # its radiators only, still setting how far the valves open.
            radiator_pin = (
                override is not None
                and override.kind == KIND_VALVE
                and override.mode != "off"
                and not override.helpers
                and (room.get("valve_control") or boiler.get("valve_control"))
                == VALVE_CONTROL_POSITION
                and find_position_control(hass, override.device) is not None
            )
            if override is not None and not radiator_pin:
                self._calling[room_id] = None
                decision.target = _room_target(hass, room)
                decision.current = _room_current(hass, room)
                decision.pinned_device = override.device
                name = _friendly_name(hass, override.device)
                if override.mode == "off":
                    note = f"{name} was switched off by hand, so nothing heats or cools this room"
                elif override.helpers:
                    note = f"{name} was set by hand and leads; " + self._run_helpers(
                        room,
                        override,
                        decision,
                        room.get("comfort_band") or default_band,
                        ac_units_by_id,
                    )
                else:
                    note = f"{name} was set by hand, so it alone serves this room"
                decision.note = note + (
                    " until the schedule after next"
                    if (hold := self.schedule.hold(room_id)) and hold.carried
                    else " until the next schedule change"
                )
                continue

            low, high = _room_targets(hass, room)
            measured = room_reading(hass, room)
            current = measured.value
            decision.target = low
            decision.current = current
            if measured.fallback:
                decision.fallback_reading = _describe_fallback(hass, measured)
            if low is None or high is None or current is None:
                self._calling[room_id] = None
                thermostat = hass.states.get(room.get("thermostat_entity") or "")
                if thermostat is not None and thermostat.state == "off":
                    decision.mode = MODE_OFF
                    decision.note = (
                        f"frost protection: it turns on below {self.frost_limit(room_id):g}°C"
                        if decision.room_mode == ROOM_MODE_FROST
                        else "the thermostat is off"
                    )
                elif current is None:
                    quiet = room_reading(hass, room).quiet
                    decision.note = (
                        f"{NOTE_NO_RELIABLE_TEMPERATURE}: "
                        + "; ".join(describe_silence(hass, q) for q in quiet)
                        + ", so nothing runs"
                        if quiet
                        else NOTE_NO_TEMPERATURE
                    )
                else:
                    decision.note = NOTE_NO_TARGET
                if decision.mode != MODE_OFF and dt_util.utcnow() - self._started < STARTUP_HOLD:
                    # Just restarted: leave what runs running until it reads.
                    decision.holding = True
                continue

            if empty := occupancy.setback(hass, room, general, low, high):
                # Nobody here for a while: hold the room at its setback
                # temperatures; its own targets return once someone is seen.
                low, high = empty.low, empty.high
                decision.target = low
                decision.empty_room = occupancy.describe(
                    empty, heating=self._calling.get(room_id) != DIRECTION_COOL
                )

            if (
                self.boiler_need is not None
                and decision.manual_radiator_open
                and (headroom := room_headroom(room, boiler)) > 0
            ):
                # Leave the boiler room to heat this room for another one.
                low = low - headroom
                decision.target = low
                decision.making_room = self.boiler_need.describe(low)

            window = self._windows.setdefault(room_id, RoomWindow())
            now = dt_util.utcnow()
            window.add_sample(now, current)
            settings = WindowSettings.for_room(room, config.get("general", {}))
            if settings.drop_detection and reads_only_ac(hass, room):
                settings.drop_detection = False
            cause = window.update(
                hass,
                room.get("window_entities", []),
                now,
                settings,
                cooling=self._calling.get(room_id) == DIRECTION_COOL,
                hot_water=hot_water_in_use(hass, room.get("hot_water_entities", []), now),
            )
            if cause is not None:
                self.full_blasts.pop(room_id, None)
                decision.window_open = True
                self._calling[room_id] = None
                decision.note = (
                    "a window is open"
                    if cause == "sensor"
                    else "the temperature dropped suddenly, so a window is probably open"
                )
                continue

            if blast := self.full_blasts.get(room_id):
                until = (
                    blast.until
                    if blast.until is not None
                    else RULE_BY_DIRECTION[blast.direction].until(general)
                )
                if blast.manual:
                    # The switch: also within 1 °C of the setpoint, whichever first.
                    heat = blast.direction == DIRECTION_HEAT
                    near = low - MANUAL_MARGIN if heat else high + MANUAL_MARGIN
                    until = near if until is None else (min if heat else max)(until, near)
                if until is None or RULE_BY_DIRECTION[blast.direction].reached(current, until):
                    if blast.manual:
                        self.schedule.clear_temporary(room_id, TEMP_FULL_BLAST)
                    self.full_blasts.pop(room_id, None)  # reached: on as normal
                else:
                    if blast.direction == DIRECTION_COOL:
                        decision.target = high
                    # Full blast beats the room's own source choice, but
                    # never counts on the boiler while the house is on AC
                    # only (`can_use_boiler` is off there).
                    self._fill_full_blast(
                        decision, blast.direction, until, can_use_boiler,
                        ac_units_by_id, groups_by_id,
                        manual_fires_boiler=full_blast_fires_boiler(boiler, room),
                        boiler_held_by=(
                            "the house heat source is set to AC only"
                            if house == HEAT_SOURCE_AC_ONLY
                            else None
                        ),
                    )
                    if hand := self.blast_hand.get(room_id):
                        decision.hand_set = sorted({*decision.hand_set, *hand})
                    continue

            band = room.get("comfort_band") or default_band
            direction_limit = _room_direction_limit(hass, room)
            direction = self._hysteresis_direction(
                room_id,
                (low, high),
                current,
                band,
                direction_limit,
                hold=self._served_by.get(room_id) == SOURCE_AC,
                release=float(
                    general.get("ac_hold_release") or DEFAULT_GENERAL["ac_hold_release"]
                ),
            )
            trend = self._trends.setdefault(room_id, RoomTrend())
            trend.add(dt_util.utcnow(), current)
            coast_minutes = float(
                with_room_overrides(boiler, room).get("valve_coast_minutes", DEFAULT_COAST_MINUTES)
                or 0
            )
            coasting = (
                direction == DIRECTION_HEAT
                and self._served_by.get(room_id) != SOURCE_AC
                and decision.radiator_wired
                and will_coast_to(low, current, trend.rate(), coast_minutes)
            )
            if coasting:
                # The radiators' stored heat carries the room the rest of
                # the way; heating on would overshoot.
                direction = None
                self._calling[room_id] = None
            decision.direction = direction
            # The edge of the range the room is heading for.
            decision.target = high if direction == DIRECTION_COOL else low
            if direction is None:
                # Past the far edge of a heat/cool range, but the thermostat
                # only goes the other way. One setpoint has no far edge: a
                # heat-only room above it is simply warm enough.
                ruled_out = low != high and (
                    (direction_limit == DIRECTION_HEAT and current >= high + band)
                    or (direction_limit == DIRECTION_COOL and current <= low - band)
                )
                decision.note = (
                    "the radiators' stored heat carries the room to its target"
                    if coasting
                    else f"thermostat is set to {direction_limit} only"
                    if ruled_out
                    else None  # within the comfort band: reasoning.py says so
                )
                continue

            # A manual radiator gets heat from the boiler at the setting a
            # person left it on (manual_radiator.py advises which), so it
            # counts as "has a radiator" the same as a smart one for every
            # routing decision below, unless it is set to off; only the
            # drivers (which only ever touch radiator_entities) know the
            # difference.
            radiator_wired = decision.radiator_wired
            # An AC that is offline can't heat: the room falls back to its
            # radiator rather than going cold.
            has_ac = any(
                _available(hass, ac_units_by_id.get(unit_id, {}).get("climate_entity"))
                for unit_id in decision.ac_unit_ids
            )

            # The thermostat's own preset (physical or virtual) speaks
            # first — it's the live, per-cycle choice; the room's
            # configured mode is only the fallback for thermostats that
            # can't express a preference (a plain number entity has none).
            thermostat_pref = _room_source_preference(hass, room)
            source_pref = thermostat_pref or mode
            forced_by = "the thermostat is set to" if thermostat_pref else "this room's mode is set to"
            if source_pref == MODE_OFF:
                source_pref = MODE_AUTO  # only reached with a house heat source

            # The house heat source beats the room's own choice, except
            # where that would leave the room cold.
            room_can_use_boiler = can_use_boiler and house != HEAT_SOURCE_AC_ONLY
            fallback = _house_fallback(
                house,
                current=current,
                floor=floor,
                radiator_wired=radiator_wired,
                boiler_up=boiler_up,
            )
            if house != HEAT_SOURCE_AUTO:
                if fallback is None:
                    source_pref = MODE_AC if house == HEAT_SOURCE_AC_ONLY else MODE_BOILER
                    forced_by = "the house heat source is set to"
                else:
                    source_pref = MODE_AUTO
                    room_can_use_boiler = can_use_boiler
                    _LOGGER.info(
                        "%s: house heat source %s set aside, %s", room_id, house, fallback
                    )
            if (wake := self._frost_wakes.get(room_id)) is not None and wake.joined:
                source_pref = MODE_BOILER
                forced_by = "it joined the boiler for frost protection, so heat comes from"
            if radiator_pin and house != HEAT_SOURCE_AC_ONLY:
                # (In AC only the valves are left alone: the AC serves it.)
                source_pref = MODE_BOILER
                forced_by = (
                    f"{_friendly_name(hass, override.device)} was set by hand, "
                    "so heat comes from"
                )
            has_radiator = radiator_wired and room_can_use_boiler
            decision.mode = source_pref  # the effective mode, for the Arbitrator and sensors

            has_heater = direction == DIRECTION_HEAT and any(
                heater_available(hass, e) for e in decision.heater_entities
            )
            if source_pref == MODE_HEATER:
                if has_heater:
                    decision.source = SOURCE_HEATER
                    decision.note = f"{forced_by} electric heaters only"
                else:
                    decision.note = (
                        f"{forced_by} electric heaters only, but none can serve this request"
                    )
            elif source_pref == MODE_AC:
                if has_ac and self._group_supports(
                    decision.ac_unit_ids, ac_units_by_id, groups_by_id, direction
                ):
                    decision.source = SOURCE_AC
                    decision.note = f"{forced_by} AC only"
                else:
                    decision.note = f"{forced_by} AC only, but nothing capable is wired up for this room"
            elif source_pref == MODE_BOILER:
                if direction == DIRECTION_HEAT and has_radiator:
                    decision.source = SOURCE_BOILER
                    decision.note = f"{forced_by} the boiler only"
                else:
                    decision.note = (
                        f"{forced_by} the boiler only, but {guarded}it can't serve this request"
                    )
            else:  # auto — heat: the AC first, with a radiator base; cool: the AC
                if direction == DIRECTION_HEAT:
                    ac_ok = has_ac and self._group_supports(
                        decision.ac_unit_ids, ac_units_by_id, groups_by_id, direction
                    )
                    quiet = ac_ok and quiet_ac_waits(
                        general,
                        night=is_night(hass, general),
                        short=low - current,
                        current=current,
                        other_source=has_radiator or has_heater,
                    )
                    if quiet:
                        # Quiet night: the outdoor unit stays off (night.py).
                        ac_ok = False
                    # This room's own euros per degree-hour (cost.py).
                    room_prices = warmth_prices(prices, self.heat_yield, room_id)
                    room_ratio, room_basis = ac_cost_ratio(hass, general, self.heat_yield, room_id)
                    if room_ratio is None:
                        room_ratio, room_basis = self.ac_cost_ratio, self.ac_cost_basis
                    if decision.frost_wake and room_ratio is not None:
                        # Frost protection runs the boiler on cooler water,
                        # which gets more heat out of the gas (room_mode.py).
                        room_ratio *= self._frost_gas_gain(config)
                    self.room_cost_ratios[room_id] = (room_ratio, room_basis)
                    gas_first = prefers_gas(room_ratio)
                    # The base is warmth on the way up: it ends once the room
                    # reaches its target, or the radiator's stored heat will
                    # carry it there, even while the AC holds on above it.
                    if current >= low or will_coast_to(
                        low, current, trend.rate(), coast_minutes
                    ):
                        self._base_done.add(room_id)
                    elif current <= low - band:
                        self._base_done.discard(room_id)
                    base_done = room_id in self._base_done
                    base = 0.0 if decision.frost_wake else capped_opening(
                        room_radiator_base(
                            room_ratio,
                            lambda key: self.tuning.value(key, room_id),
                            self._min_opening(room),
                        ),
                        valve_settings(
                            with_room_overrides(config.get("boiler", {}), room),
                            night=is_night(hass, general),
                        ),
                    )  # no radiator base for comfort in frost protection
                    candidates = [
                        source
                        for source, usable in (
                            (SOURCE_AC, ac_ok),
                            (SOURCE_BOILER, has_radiator),
                            (SOURCE_HEATER, has_heater),
                        )
                        if usable
                    ]
                    if (
                        has_heater
                        and len(candidates) > 1
                        and cheapest(room_prices, candidates) == SOURCE_HEATER
                    ):
                        # Cheap (or negative) electricity: resistive heat wins.
                        decision.source = SOURCE_HEATER
                        decision.note = "electricity is so cheap now that the electric heater is the cheapest heat"
                    elif gas_first and ac_ok and has_radiator and room_can_use_boiler:
                        # Gas heat, with radiator warmth valued as the person
                        # set it, costs no more than the AC's: radiators only.
                        decision.source = SOURCE_BOILER
                        decision.note = "heat comes from the radiator" + self._cost_reason(room_id)
                    elif (
                        ac_ok
                        and decision.radiator_entities
                        and room_can_use_boiler
                        and base > 0
                        and self.assist_hold is None
                        and not base_done
                    ):
                        # Radiator heat lingers and feels better; the AC is
                        # cheaper and fast. The valve gives a base, the AC
                        # heats to the target.
                        decision.source = SOURCE_AC
                        decision.radiator_assist = float(base)
                        decision.note = (
                            f"the AC heats to the target, the radiator adds a {base:.0f}% base"
                            + self._cost_reason(room_id)
                        )
                    elif (
                        ac_ok
                        and decision.radiator_entities
                        and room_can_use_boiler
                        and base > 0
                        and base_done
                    ):
                        decision.source = SOURCE_AC
                        decision.note = (
                            "heat comes from the AC, the radiator base is done: "
                            "the room has reached its target or the radiator's heat will carry it there"
                        )
                    elif ac_ok and decision.radiator_entities and room_can_use_boiler and base > 0:
                        # The radiator base would heat a warm manual-radiator room too.
                        decision.source = SOURCE_AC
                        decision.note = (
                            f"heat comes from the AC, no radiator base: {self.assist_hold}"
                        )
                    elif ac_ok:
                        decision.source = SOURCE_AC
                        decision.note = (
                            f"{guarded}heat comes from the AC"
                            if radiator_wired and not room_can_use_boiler
                            else "heat comes from the AC, the cheapest source here"
                            if not has_radiator
                            or cheapest(room_prices, [SOURCE_AC, SOURCE_BOILER]) != SOURCE_BOILER
                            else "heat comes from the AC"
                        )
                    elif has_radiator:
                        decision.source = SOURCE_BOILER
                        decision.note = (
                            "the AC can't heat right now, so heat comes from the radiator"
                            if has_ac
                            else "heat comes from the radiator"
                        )
                    elif has_heater:
                        decision.source = SOURCE_HEATER
                        decision.note = (
                            "nothing else can heat right now, so heat comes from the electric heater"
                            if has_ac or radiator_wired
                            else "heat comes from the electric heater"
                        )
                    elif quiet:
                        decision.note = (
                            "quiet night: the AC waits unless the room falls "
                            f"{general.get('night_quiet_ac_margin'):g}°C below its target"
                        )
                    else:
                        decision.note = f"{guarded}nothing capable is wired up for this request"
                    if quiet and decision.source is not None:
                        decision.note = (
                            f"quiet night: heat comes from the {_SOURCE_WORDS[decision.source]}, "
                            "the AC stays off"
                        )
                else:
                    if has_ac and self._group_supports(
                        decision.ac_unit_ids, ac_units_by_id, groups_by_id, direction
                    ):
                        decision.source = SOURCE_AC
                        decision.note = "cooling is always via the AC — the boiler can't cool"
                    else:
                        decision.note = "nothing capable is wired up for this request"

            if (
                eagerness.heaters_behind is not None
                and direction == DIRECTION_HEAT
                and has_heater
                and decision.source != SOURCE_HEATER
                and low - current > eagerness.heaters_behind
            ):
                # Auto level 3: the electric heaters help while far behind.
                decision.helper_devices = [
                    e for e in decision.heater_entities if heater_available(hass, e)
                ]
                if decision.source is None:
                    decision.source = SOURCE_HEATER
                decision.note = f"{decision.note}; auto level 3, so the electric heaters help"

            if fallback is not None:
                label = house.replace("_", " ").replace("ac", "AC")
                decision.note = f"{label} is set aside because {fallback}; {decision.note}"

        self._spare_hot_water(config, decisions, ac_units_by_id, groups_by_id)
        return decisions

    def _spare_hot_water(
        self,
        config: dict,
        decisions: list[RoomDecision],
        ac_units_by_id: dict,
        groups_by_id: dict,
    ) -> None:
        """While a room is on full blast, the other rooms heating with their
        smart valves spare the boiler's heat
        (`full_blast_spare_rooms`): a room that may and can heat with its AC
        does that and keeps its radiators closed; a radiator-only room opens
        its valves less, by as much as the water is hotter than it would be
        otherwise (night.hot_water_share), so not at all while full blast
        water is no hotter. Rooms set by hand are left as they are."""
        boiler = config.get("boiler", {})
        if not boiler.get("full_blast_spare_rooms", True) or not any(
            d.full_blast == DIRECTION_HEAT for d in decisions
        ):
            return
        hass = self._hass
        general = config.get("general", {})
        night = is_night(hass, general)
        for decision in decisions:
            if (
                decision.full_blast is not None
                or decision.direction != DIRECTION_HEAT
                or not decision.radiator_entities
                or decision.pinned_device
                or decision.frost_wake
                or not (
                    decision.source == SOURCE_BOILER or decision.radiator_assist is not None
                )
            ):
                continue
            ac_ok = (
                decision.mode == MODE_AUTO
                and decision.source in (SOURCE_BOILER, SOURCE_AC)
                and any(
                    _available(hass, ac_units_by_id.get(u, {}).get("climate_entity"))
                    for u in decision.ac_unit_ids
                )
                and self._group_supports(
                    decision.ac_unit_ids, ac_units_by_id, groups_by_id, DIRECTION_HEAT
                )
                and not (
                    decision.current is not None
                    and quiet_ac_waits(
                        general,
                        night=night,
                        short=decision.target - decision.current,
                        current=decision.current,
                        other_source=True,
                    )
                )
            )
            if ac_ok:
                decision.source = SOURCE_AC
                decision.radiator_assist = None
                decision.note = (
                    "heat comes from the AC: another room is on full blast, "
                    "so this room leaves the boiler's heat to it"
                )
                continue
            share = hot_water_share(boiler, night=night, target=decision.target)
            if share is not None and decision.source == SOURCE_BOILER:
                decision.hot_water_share = share
                decision.note = (
                    f"{decision.note}; another room is on full blast, so the valves "
                    f"open {share:.0%} as far for the hotter water"
                )

    def _check_full_blast(self, room: dict, general: dict) -> None:
        """A setpoint past a full-blast limit, on the room's thermostat or a
        device set by hand, asks for all the room can get (full_blast.py):
        the room goes full blast until its `until` temperature, its
        thermostat goes back to the limit (to `until` when a device asked,
        see `full_blast_device_until`), and the device is CozyNomics'
        again."""
        hass = self._hass
        room_id = room["id"]
        low, high = _room_targets(hass, room)
        only = _room_direction_limit(hass, room)
        override = self.overrides.get(room_id)
        for rule in RULES:
            limit = rule.limit(general)
            if limit is None:
                continue
            asked: list[float | None] = []
            if rule.direction == DIRECTION_HEAT and only != DIRECTION_COOL:
                asked.append(low)
            elif rule.direction == DIRECTION_COOL and only != DIRECTION_HEAT and (
                only == DIRECTION_COOL or low != high
            ):
                # A cooling setpoint: cool mode, or the top of a range.
                asked.append(high)
            if override is not None and override.mode in (rule.direction, "auto", "heat_cool"):
                asked.append(override.target)
            if not any(rule.past_limit(value, limit) for value in asked):
                continue
            # Set past the limit on a device (an AC's remote, a valve's
            # knob) rather than on the room's thermostat: the device's old
            # setting more often than a wish for the limit itself, so the
            # room settles at `until` (setting full_blast_device_until).
            now = dt_util.utcnow()
            by_device = override is not None and rule.past_limit(override.target, limit)
            if by_device:
                self._blast_by_device[room_id] = now
            elif (since := self._blast_by_device.get(room_id)) is not None:
                # The room's thermostat following that device lands after
                # the check that already ran: still the device's doing.
                by_device = now - since < DEVICE_BLAST_FOLLOW
            self.overrides.pop(room_id, None)
            until = rule.until(general)
            settle = (
                until
                if by_device and until is not None and general.get(
                    "full_blast_device_until", DEFAULT_GENERAL["full_blast_device_until"]
                )
                else limit
            )
            current = _room_current(hass, room)
            if until is not None and current is not None and not rule.reached(current, until):
                self.full_blasts[room_id] = FullBlast(rule.direction, now)
                _LOGGER.info("%s: full blast %s until %s°C", room_id, rule.direction, until)
            self._hass.async_create_task(
                self._async_apply_targets(room, {rule.edge: float(settle)}),
                f"cozynomics_full_blast_{room_id}",
            )
            return

    def _fill_full_blast(
        self,
        decision: RoomDecision,
        direction: str,
        until: float,
        can_use_boiler: bool,
        ac_units_by_id: dict,
        groups_by_id: dict,
        *,
        manual_fires_boiler: bool = True,
        boiler_held_by: str | None = None,
    ) -> None:
        """Every source in the room at full for `direction`: heating, the AC
        at its highest setting and the radiator valves wide open; cooling,
        the AC at its coldest. Beats the room's own source choice; the boiler
        guard, Away and the house on AC only (`can_use_boiler`, with
        `boiler_held_by` saying why) still hold. A manual radiator heats along with a working AC
        only if `manual_fires_boiler` (full_blast_manual_radiator)."""
        hass = self._hass
        self._calling[decision.room_id] = direction
        decision.full_blast = direction
        decision.direction = direction
        ac_ok = any(
            _available(hass, ac_units_by_id.get(unit_id, {}).get("climate_entity"))
            for unit_id in decision.ac_unit_ids
        ) and self._group_supports(decision.ac_unit_ids, ac_units_by_id, groups_by_id, direction)
        radiators = (
            direction == DIRECTION_HEAT
            and decision.radiator_wired
            and can_use_boiler
        )
        if ac_ok:
            decision.source = SOURCE_AC
            if radiators and (decision.radiator_entities or manual_fires_boiler):
                # The radiators too: smart valves wide open, or the boiler
                # fired for a manual radiator where the setting says so.
                decision.radiator_assist = 100.0
        elif radiators:
            decision.source = SOURCE_BOILER
        elif direction == DIRECTION_HEAT and any(
            heater_available(hass, e) for e in decision.heater_entities
        ):
            decision.source = SOURCE_HEATER
        # Heaters run on full blast heating whatever the source (drivers.py).
        verb = "heating" if direction == DIRECTION_HEAT else "cooling"
        decision.note = (
            (
                f"full blast {verb}: every heat source at full until {until:g}°C"
                if direction == DIRECTION_HEAT
                else f"full blast {verb}: the AC at its coldest until {until:g}°C"
            )
            if decision.source
            else f"full blast {verb} asked, but nothing here can do it right now"
        )
        if boiler_held_by and direction == DIRECTION_HEAT and decision.radiator_wired:
            decision.note += f"; the radiators stay out of it: {boiler_held_by}"

    def _run_helpers(
        self,
        room: dict,
        override: ManualOverride,
        decision: RoomDecision,
        band: float,
        ac_units_by_id: dict[str, dict],
    ) -> str:
        """Run the devices that help a device set by hand, where needed.
        Fills in the decision's source, direction and helper devices, and
        says what the helpers do."""
        hass = self._hass
        low, high = _room_targets(hass, room)
        current = decision.current
        helping: list[ManualOverride] = []
        for helper in override.helpers:
            direction = _helper_direction(helper.mode, low, high, current)
            if helper.kind == KIND_AC:
                usable = _available(hass, helper.device)
            elif helper.kind == KIND_HEATER:
                usable = heater_available(hass, helper.device) and direction == DIRECTION_HEAT
            else:
                usable = self._can_use_boiler and direction == DIRECTION_HEAT
            if direction is None or current is None or not usable:
                helper.helping = False
                continue
            edge = high if direction == DIRECTION_COOL else low
            short = edge - current if direction == DIRECTION_HEAT else current - edge
            # On from when it was turned on (or once the room falls more
            # than the band short) until the room reaches its target.
            helper.helping = short > 0 if helper.helping else short > band
            if helper.helping:
                helping.append(helper)
                decision.direction = direction
                decision.target = edge
        names = ", ".join(_friendly_name(hass, h.device) for h in override.helpers)
        if not helping:
            return f"{names} help when the room falls behind"
        decision.helper_devices = [h.device for h in helping]
        # Heaters among the helpers run whatever the source (drivers.py).
        if any(h.kind == KIND_AC for h in helping):
            decision.source = SOURCE_AC
            if any(h.kind == KIND_VALVE for h in helping):
                decision.radiator_assist = 100.0
        elif any(h.kind == KIND_VALVE for h in helping):
            decision.source = SOURCE_BOILER
        else:
            decision.source = SOURCE_HEATER
        return f"{', '.join(_friendly_name(hass, h.device) for h in helping)} helping now"

    def _hysteresis_direction(
        self,
        room_id: str,
        target: float | tuple[float, float],
        current: float,
        band: float,
        direction_limit: str | None = None,
        *,
        hold: bool = False,
        release: float = 0.0,
    ) -> str | None:
        """A dead-band with hysteresis: start calling once outside the band,
        keep calling until back at target, so a room doesn't chatter on and
        off right at the band's edge. `direction_limit` — the thermostat's
        own heat/cool selector, if it has one — rules out the other
        direction entirely rather than just being ignored.

        `hold` is for a room an AC is serving. An inverter AC holds a room
        at its setpoint by modulating down, which costs less than stopping
        and starting it again, and its heat is gone the moment it switches
        off. So it stays on at the room's target and lets its own control
        do the rest; the room only lets go once it overshoots its target by
        `release` (at least the band): sun, or a much lower new target.

        `target` is one setpoint, or a (heat, cool) range: heat toward the
        low edge, cool toward the high one, nothing in between."""
        low, high = target if isinstance(target, tuple) else (target, target)
        previous = self._calling.get(room_id)
        release = max(band, release) if hold else 0.0
        heat_until, cool_until = low + release, high - release
        if hold and high > low:
            # A heat/cool range: don't heat on past the cooling setpoint, nor
            # cool past the heating one (but always across the band).
            heat_until = max(min(heat_until, high), low + band)
            cool_until = min(max(cool_until, low), high - band)
        if current <= low - band and not (hold and previous == DIRECTION_COOL):
            direction = DIRECTION_HEAT
        elif current >= high + band and not (hold and previous == DIRECTION_HEAT):
            direction = DIRECTION_COOL
        elif previous == DIRECTION_HEAT and current < heat_until:
            direction = DIRECTION_HEAT
        elif previous == DIRECTION_COOL and current > cool_until:
            direction = DIRECTION_COOL
        else:
            direction = None
        if direction_limit is not None and direction is not None and direction != direction_limit:
            direction = None
        self._calling[room_id] = direction
        return direction

    @staticmethod
    def _group_supports(
        ac_unit_ids: list[str],
        ac_units_by_id: dict[str, dict],
        groups_by_id: dict[str, dict],
        direction: str,
    ) -> bool:
        """True if at least one of the room's AC units sits in a group that
        can actually do what's being asked (a cool-only outdoor unit can't
        serve a heat request, and vice versa)."""
        capability = "can_heat" if direction == DIRECTION_HEAT else "can_cool"
        for unit_id in ac_unit_ids:
            unit = ac_units_by_id.get(unit_id)
            if not unit:
                continue
            group = groups_by_id.get(unit["group_id"])
            if group and group.get(capability, True):
                return True
        return False

    # -- Arbitrator -----------------------------------------------------------

    def _arbitrate(self, config: dict, decisions: list[RoomDecision]) -> None:
        """Resolve conflicts *within* each compressor group: if two rooms
        sharing an outdoor unit disagree on heat vs. cool, the direction with
        fewer rooms behind it loses, and each losing room is pushed to the
        boiler instead — or, if it has no radiator to fall back on, idled."""
        ac_units_by_id = {u["id"]: u for u in config.get("ac_units", [])}
        can_use_boiler = self._can_use_boiler

        by_group: dict[str, dict[str, list[RoomDecision]]] = {}
        for decision in decisions:
            if decision.source != SOURCE_AC or decision.direction is None:
                continue
            for unit_id in decision.ac_unit_ids:
                unit = ac_units_by_id.get(unit_id)
                if not unit:
                    continue
                group_rooms = by_group.setdefault(unit["group_id"], {DIRECTION_HEAT: [], DIRECTION_COOL: []})
                if decision not in group_rooms[decision.direction]:
                    group_rooms[decision.direction].append(decision)

        for group_id, by_direction in by_group.items():
            heating = by_direction[DIRECTION_HEAT]
            cooling = by_direction[DIRECTION_COOL]
            if not heating or not cooling:
                continue  # no conflict in this group

            # Fewer rooms lose; a tie favours heat (arbitrary but stable).
            heat_blast = any(d.full_blast for d in heating)
            cool_blast = any(d.full_blast for d in cooling)
            if heat_blast != cool_blast:
                # A room on full blast wins the unit.
                losers = cooling if heat_blast else heating
            else:
                losers = cooling if len(heating) >= len(cooling) else heating
            winners_direction = DIRECTION_HEAT if losers is cooling else DIRECTION_COOL

            for decision in losers:
                decision.source = None
                decision.radiator_assist = None
                if (
                    decision.direction == DIRECTION_HEAT
                    and decision.radiator_wired
                    and can_use_boiler
                    and decision.mode in (MODE_AUTO, MODE_BOILER)
                ):
                    decision.source = SOURCE_BOILER
                    decision.note = "lost the shared AC unit to a room with a conflicting request"
                elif decision.direction == DIRECTION_HEAT and any(
                    heater_available(self._hass, e) for e in decision.heater_entities
                ):
                    decision.source = SOURCE_HEATER
                    decision.note = (
                        "lost the shared AC unit to a room with a conflicting request, "
                        "so heat comes from the electric heater"
                    )
                else:
                    decision.note = "lost the shared AC unit to a room with a conflicting request, and nothing else is wired up here"
                _LOGGER.info(
                    "Arbitrator: room %s (group %s) %s", decision.name, group_id, decision.note
                )
