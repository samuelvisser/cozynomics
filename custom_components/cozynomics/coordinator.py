"""The decision loop: Comfort Zone Filter, Arbitrator and device drivers.

Runs on a timer. Each cycle it looks at every room's target vs. current
temperature, decides whether the room needs heat or cool, works out which
source should serve that (boiler radiators or an AC unit — following the
room's own mode, or a simple heat-prefers-boiler / cool-needs-ac rule in
"auto" until the cost estimator lands), resolves conflicts between rooms
that share a compressor group, and finally commands the real entities.

No cost estimator yet — see the README's "what comes next". This is the
plumbing it will plug into: the Arbitrator and drivers don't change shape
once cost-aware source selection replaces today's simple heuristic, only
the "which source wins" step does.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from homeassistant.core import Context, HomeAssistant, callback
from homeassistant.helpers.event import async_track_time_interval

from . import notifications, reasoning
from .const import (
    COORDINATOR_UPDATE_INTERVAL_SECONDS,
    DIRECTION_COOL,
    DIRECTION_HEAT,
    EVENT_DECISION,
    MANUAL_RADIATOR_PRIMARY,
    MANUAL_RADIATOR_SUPPLEMENTAL,
    MODE_AC,
    MODE_AUTO,
    MODE_BOILER,
    MODE_OFF,
    NOTIFY_EVENT_MANUAL_RADIATOR,
    NOTIFY_EVENT_ROOM_BLOCKED,
    SOURCE_AC,
    SOURCE_BOILER,
)
from .store import ConfigStore

_LOGGER = logging.getLogger(__name__)


@dataclass
class RoomDecision:
    """What the coordinator decided for one room this cycle, and why —
    also the shape the status sensors read from."""

    room_id: str
    name: str
    mode: str
    thermostat_entity: str | None = None
    target: float | None = None
    current: float | None = None
    window_open: bool = False
    direction: str | None = None  # heat | cool | None, before arbitration
    source: str | None = None  # boiler | ac | None, after arbitration
    ac_unit_ids: list[str] = field(default_factory=list)
    radiator_entities: list[str] = field(default_factory=list)
    manual_radiator: bool = False  # room has a radiator CozyNomics can't control
    manual_radiator_needed: bool = False  # true this cycle: someone should open it by hand
    # "primary": the manual radiator is this room's only heat source this
    # cycle (radiator_entities is empty) — essential. "supplemental": the
    # room also has smart radiator_entities already being commanded, and the
    # manual one is just extra/optional heat — worth mentioning, lower
    # priority. None when manual_radiator_needed is False.
    manual_radiator_priority: str | None = None
    note: str = ""
    # The two fields below are derived from everything above, filled in by
    # `_compute_reasoning` once arbitration has had its say — see reasoning.py.
    reason: str = ""  # the human sentence explaining `source`/`note` above
    blocked: bool = False  # room wants a direction but nothing is serving it


@dataclass
class BoilerStatus:
    enabled: bool = False
    firing: bool = False
    room_ids: list[str] = field(default_factory=list)


def _float_state(hass: HomeAssistant, entity_id: str | None) -> float | None:
    if not entity_id:
        return None
    state = hass.states.get(entity_id)
    if state is None or state.state in (None, "unknown", "unavailable"):
        return None
    try:
        return float(state.state)
    except (TypeError, ValueError):
        return None


def _room_target(hass: HomeAssistant, room: dict) -> float | None:
    """The target temperature a room is asking for, or None if it isn't
    asking for anything right now (thermostat unavailable, or — for a
    climate-domain thermostat — turned off)."""
    entity_id = room.get("thermostat_entity")
    if not entity_id:
        return None
    state = hass.states.get(entity_id)
    if state is None or state.state in (None, "unknown", "unavailable"):
        return None
    if entity_id.startswith("climate."):
        if state.state == "off":
            return None
        temp = state.attributes.get("temperature")
        try:
            return float(temp) if temp is not None else None
        except (TypeError, ValueError):
            return None
    return _float_state(hass, entity_id)


def _room_current(hass: HomeAssistant, room: dict) -> float | None:
    current_entity = room.get("current_temp_entity")
    if current_entity:
        temp = _float_state(hass, current_entity)
        if temp is not None:
            return temp
    thermostat_entity = room.get("thermostat_entity") or ""
    if thermostat_entity.startswith("climate."):
        state = hass.states.get(thermostat_entity)
        if state is not None:
            temp = state.attributes.get("current_temperature")
            try:
                return float(temp) if temp is not None else None
            except (TypeError, ValueError):
                return None
    return None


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
    preset = state.attributes.get("preset_mode")
    return preset if preset in (SOURCE_AC, SOURCE_BOILER, MODE_AUTO) else None


def _window_open(hass: HomeAssistant, room: dict) -> bool:
    for entity_id in room.get("window_entities", []):
        state = hass.states.get(entity_id)
        if state is not None and state.state == "on":
            return True
    return False


class CozyNomicsCoordinator:
    """Owns the room-calling hysteresis state and runs the decision loop."""

    def __init__(self, hass: HomeAssistant, store: ConfigStore) -> None:
        self._hass = hass
        self._store = store
        self._unsub_timer = None
        self._calling: dict[str, str | None] = {}
        self._listeners: list = []
        self.room_decisions: dict[str, RoomDecision] = {}
        self.boiler_status = BoilerStatus()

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
        self._unsub_timer = async_track_time_interval(
            self._hass,
            self._async_tick,
            timedelta(seconds=COORDINATOR_UPDATE_INTERVAL_SECONDS),
        )
        # Run once shortly after startup so the dashboard isn't empty while
        # waiting for the first interval to elapse.
        self._hass.async_create_task(self.async_run_once(), "cozynomics_initial_tick")

    @callback
    def async_stop(self) -> None:
        if self._unsub_timer is not None:
            self._unsub_timer()
            self._unsub_timer = None

    async def _async_tick(self, _now: datetime) -> None:
        await self.async_run_once()

    async def async_run_once(self) -> None:
        config = self._store.data
        previous = self.room_decisions
        decisions = self._compute_decisions(config)
        self._arbitrate(config, decisions)
        self._compute_reasoning(decisions)
        self.room_decisions = {d.room_id: d for d in decisions}
        contexts = self._fire_decision_events(previous, decisions)
        await self._drive_ac(config, decisions, contexts)
        self.boiler_status = await self._drive_boiler(config, decisions, contexts)
        self._notify_listeners()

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
                manual_radiator_needed=decision.manual_radiator_needed,
                manual_radiator_priority=decision.manual_radiator_priority,
            )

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
        ~30s regardless of whether anything actually happened."""
        contexts: dict[str, Context] = {}
        for decision in decisions:
            if decision.note == "no target or current temperature":
                continue  # a data problem, not something worth explaining

            key = (decision.mode, decision.source, decision.direction, decision.window_open)
            prev = previous.get(decision.room_id)
            prev_key = (
                (prev.mode, prev.source, prev.direction, prev.window_open) if prev else None
            )
            prev_manual_needed = prev.manual_radiator_needed if prev else False
            prev_blocked = prev.blocked if prev else False
            if key == prev_key:
                continue

            if decision.blocked != prev_blocked:
                if decision.blocked:
                    message = f"{decision.name} can't reach its target right now — {decision.reason}."
                    title = "CozyNomics (blocked)"
                else:
                    message = f"{decision.name} is back on track: {decision.reason}."
                    title = "CozyNomics"
                self._hass.async_create_task(
                    notifications.async_dispatch(
                        self._hass,
                        self._store,
                        NOTIFY_EVENT_ROOM_BLOCKED,
                        message,
                        title=title,
                        key=decision.room_id,
                    ),
                    f"cozynomics_notify_blocked_{decision.room_id}",
                )

            if decision.manual_radiator_needed != prev_manual_needed:
                supplemental = decision.manual_radiator_priority == MANUAL_RADIATOR_SUPPLEMENTAL
                if decision.manual_radiator_needed:
                    message = (
                        f"{decision.name} could use extra heat from its manual radiator too, if you'd like."
                        if supplemental
                        else f"Open the radiator in {decision.name} by hand — CozyNomics can't control it."
                    )
                else:
                    message = f"You can close the radiator in {decision.name} now."
                title = "CozyNomics (optional)" if supplemental else "CozyNomics"
                self._hass.async_create_task(
                    notifications.async_dispatch(
                        self._hass,
                        self._store,
                        NOTIFY_EVENT_MANUAL_RADIATOR,
                        message,
                        title=title,
                        key=decision.room_id,
                    ),
                    f"cozynomics_notify_{decision.room_id}",
                )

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
                    "manual_radiator_needed": decision.manual_radiator_needed,
                    "manual_radiator_needed_prev": prev_manual_needed,
                    "manual_radiator_priority": decision.manual_radiator_priority,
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
        boiler_available = bool(boiler.get("enabled") and boiler.get("climate_entity"))

        ac_units_by_id = {u["id"]: u for u in config.get("ac_units", [])}
        groups_by_id = {g["id"]: g for g in config.get("compressor_groups", [])}

        decisions: list[RoomDecision] = []
        for room in config.get("rooms", []):
            room_id = room["id"]
            mode = room.get("mode", MODE_AUTO)
            decision = RoomDecision(
                room_id=room_id,
                name=room.get("name", room_id),
                mode=mode,
                thermostat_entity=room.get("thermostat_entity"),
                ac_unit_ids=list(room.get("ac_unit_ids", [])),
                radiator_entities=list(room.get("radiator_entities", [])),
                manual_radiator=bool(room.get("manual_radiator", False)),
            )
            decisions.append(decision)

            if mode == MODE_OFF:
                self._calling[room_id] = None
                decision.note = "room is off"
                continue

            target = _room_target(hass, room)
            current = _room_current(hass, room)
            decision.target = target
            decision.current = current
            if target is None or current is None:
                self._calling[room_id] = None
                decision.note = "no target or current temperature"
                continue

            if _window_open(hass, room):
                decision.window_open = True
                self._calling[room_id] = None
                decision.note = "window open"
                continue

            band = room.get("comfort_band") or default_band
            direction_limit = _room_direction_limit(hass, room)
            direction = self._hysteresis_direction(room_id, target, current, band, direction_limit)
            decision.direction = direction
            if direction is None:
                decision.note = (
                    f"thermostat is set to {direction_limit} only"
                    if direction_limit
                    else "within comfort band"
                )
                continue

            # A manual radiator can still receive heat from the boiler — it
            # just needs a person to open the valve, rather than a service
            # call — so it counts as "has a radiator" the same as a smart one
            # for every routing decision below; only the driver step (which
            # only ever touches radiator_entities) and manual_radiator_needed
            # below know the difference.
            has_radiator = (
                bool(decision.radiator_entities) or decision.manual_radiator
            ) and boiler_available
            has_ac = bool(decision.ac_unit_ids)

            # The thermostat's own preset (physical or virtual) speaks
            # first — it's the live, per-cycle choice; the room's
            # configured mode is only the fallback for thermostats that
            # can't express a preference (a plain number entity has none).
            thermostat_pref = _room_source_preference(hass, room)
            source_pref = thermostat_pref or mode
            decision.mode = source_pref  # the effective mode, for the Arbitrator and sensors
            forced_by = "the thermostat is set to" if thermostat_pref else "this room's mode is set to"

            if source_pref == MODE_AC:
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
                    decision.note = f"{forced_by} the boiler only, but it can't serve this request"
            else:  # auto — heat prefers the boiler, cool can only ever be AC
                if direction == DIRECTION_HEAT:
                    if has_radiator:
                        decision.source = SOURCE_BOILER
                        decision.note = "prefers the boiler for heat when a radiator is available"
                    elif has_ac and self._group_supports(
                        decision.ac_unit_ids, ac_units_by_id, groups_by_id, direction
                    ):
                        decision.source = SOURCE_AC
                        decision.note = "no radiator wired up for this room, so heat comes from the AC instead"
                    else:
                        decision.note = "nothing capable is wired up for this request"
                else:
                    if has_ac and self._group_supports(
                        decision.ac_unit_ids, ac_units_by_id, groups_by_id, direction
                    ):
                        decision.source = SOURCE_AC
                        decision.note = "cooling is always via the AC — the boiler can't cool"
                    else:
                        decision.note = "nothing capable is wired up for this request"

            if decision.source == SOURCE_BOILER and decision.manual_radiator:
                decision.manual_radiator_needed = True
                decision.manual_radiator_priority = (
                    MANUAL_RADIATOR_SUPPLEMENTAL
                    if decision.radiator_entities
                    else MANUAL_RADIATOR_PRIMARY
                )

        return decisions

    def _hysteresis_direction(
        self,
        room_id: str,
        target: float,
        current: float,
        band: float,
        direction_limit: str | None = None,
    ) -> str | None:
        """A dead-band with hysteresis: start calling once outside the band,
        keep calling until back at target, so a room doesn't chatter on and
        off right at the band's edge. `direction_limit` — the thermostat's
        own heat/cool selector, if it has one — rules out the other
        direction entirely rather than just being ignored."""
        previous = self._calling.get(room_id)
        if current <= target - band:
            direction = DIRECTION_HEAT
        elif current >= target + band:
            direction = DIRECTION_COOL
        elif previous == DIRECTION_HEAT and current < target:
            direction = DIRECTION_HEAT
        elif previous == DIRECTION_COOL and current > target:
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
        boiler = config.get("boiler", {})
        boiler_available = bool(boiler.get("enabled") and boiler.get("climate_entity"))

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
            losers = cooling if len(heating) >= len(cooling) else heating
            winners_direction = DIRECTION_HEAT if losers is cooling else DIRECTION_COOL

            for decision in losers:
                decision.source = None
                if (
                    decision.direction == DIRECTION_HEAT
                    and (decision.radiator_entities or decision.manual_radiator)
                    and boiler_available
                    and decision.mode in (MODE_AUTO, MODE_BOILER)
                ):
                    decision.source = SOURCE_BOILER
                    decision.note = "lost the shared AC unit to a room with a conflicting request"
                    if decision.manual_radiator:
                        decision.manual_radiator_needed = True
                        decision.manual_radiator_priority = (
                            MANUAL_RADIATOR_SUPPLEMENTAL
                            if decision.radiator_entities
                            else MANUAL_RADIATOR_PRIMARY
                        )
                else:
                    decision.note = "lost the shared AC unit to a room with a conflicting request, and nothing else is wired up here"
                _LOGGER.info(
                    "Arbitrator: room %s (group %s) %s", decision.name, group_id, decision.note
                )

    # -- Drivers ----------------------------------------------------------------

    async def _drive_ac(
        self, config: dict, decisions: list[RoomDecision], contexts: dict[str, Context]
    ) -> None:
        """Command every room's AC unit(s) — on toward its target if this
        cycle chose AC for it, off otherwise. Visiting every room's own
        `ac_unit_ids` regardless of source (rather than only the ones
        currently using AC) means a room switching *away* from AC still
        gets its unit turned off under that same room's Context, so the
        "why did this turn off" reasoning carries through too."""
        hass = self._hass
        ac_units_by_id = {u["id"]: u for u in config.get("ac_units", [])}
        handled_unit_ids: set[str] = set()

        for decision in decisions:
            ctx = contexts.get(decision.room_id)
            direction = decision.direction if decision.source == SOURCE_AC else None
            target = decision.target if decision.source == SOURCE_AC else None
            for unit_id in decision.ac_unit_ids:
                unit = ac_units_by_id.get(unit_id)
                if not unit or not unit.get("climate_entity"):
                    continue
                handled_unit_ids.add(unit_id)
                await _set_climate(hass, unit["climate_entity"], direction, target, ctx)

        # AC units no room currently references at all (orphaned by a config
        # change) — nothing to attribute this to, so no special Context.
        for unit in config.get("ac_units", []):
            if unit["id"] in handled_unit_ids or not unit.get("climate_entity"):
                continue
            await _set_climate(hass, unit["climate_entity"], None, None)

    async def _drive_boiler(
        self, config: dict, decisions: list[RoomDecision], contexts: dict[str, Context]
    ) -> BoilerStatus:
        """Command every room's radiator(s) the same way — heat toward its
        target if this cycle chose the boiler for it, off otherwise — see
        `_drive_ac` for why every room is visited regardless of source."""
        hass = self._hass
        boiler = config.get("boiler", {})
        status = BoilerStatus(enabled=bool(boiler.get("enabled")))
        boiler_climate = boiler.get("climate_entity")

        serving = [d for d in decisions if d.source == SOURCE_BOILER]
        status.room_ids = [d.room_id for d in serving]
        status.firing = status.enabled and bool(serving)

        for decision in decisions:
            ctx = contexts.get(decision.room_id)
            direction = DIRECTION_HEAT if decision.source == SOURCE_BOILER else None
            target = decision.target if decision.source == SOURCE_BOILER else None
            for entity_id in decision.radiator_entities:
                await _set_climate(hass, entity_id, direction, target, ctx)

        if status.enabled and boiler_climate:
            # A master switch, not a per-cycle on/off: it stays in "heat"
            # whenever CozyNomics manages the boiler at all, and the flame
            # itself is gated on whether any radiator is actually calling
            # (direct water-temperature control is a later driver upgrade).
            # Not tied to one room, so no per-room Context here.
            await _set_hvac_mode(hass, boiler_climate, "heat")

        return status


async def _set_hvac_mode(
    hass: HomeAssistant, entity_id: str, mode: str, context: Context | None = None
) -> None:
    state = hass.states.get(entity_id)
    if state is not None and state.state == mode:
        return
    await hass.services.async_call(
        "climate",
        "set_hvac_mode",
        {"entity_id": entity_id, "hvac_mode": mode},
        blocking=False,
        context=context,
    )


async def _set_climate(
    hass: HomeAssistant,
    entity_id: str,
    direction: str | None,
    target: float | None,
    context: Context | None = None,
) -> None:
    """Point one radiator or AC climate entity at what it should be doing:
    off, or heating/cooling toward `target`. `context` — the room decision's
    Context, when this is driven by one — is what links the resulting state
    change to CozyNomics's reasoning for it in the Logbook (see logbook.py)."""
    mode = "off" if direction is None else direction
    await _set_hvac_mode(hass, entity_id, mode, context)
    if direction is None or target is None:
        return
    state = hass.states.get(entity_id)
    current_target = state.attributes.get("temperature") if state else None
    if current_target is None or abs(float(current_target) - target) >= 0.05:
        await hass.services.async_call(
            "climate",
            "set_temperature",
            {"entity_id": entity_id, "temperature": target},
            blocking=False,
            context=context,
        )
