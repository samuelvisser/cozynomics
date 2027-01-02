"""What the decision loop decides each cycle, shared by the loop, the drivers
that act on it and the entities that show it."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from homeassistant.core import HomeAssistant


@dataclass
class RoomDecision:
    """What the coordinator decided for one room this cycle, and why —
    also the shape the status sensors read from."""

    room_id: str
    name: str
    mode: str
    thermostat_entity: str | None = None
    # What the room is set to (room_mode.py): off, heat, cool, auto or
    # frost protection; None without a thermostat that says.
    room_mode: str | None = None
    # CozyNomics keeps the room from freezing by itself (room_mode.py), so
    # its radiator valves' own frost standby needn't fire the boiler.
    frost_guarded: bool = False
    # Turned on by frost protection because it got too cold (room_mode.py).
    frost_wake: bool = False
    # What frost protection keeps the room at now (room_mode.frost_limit),
    # while it is in frost protection; its radiator valves hold this.
    frost_limit: float | None = None
    target: float | None = None
    current: float | None = None
    window_open: bool = False
    direction: str | None = None  # heat | cool | None, before arbitration
    source: str | None = None  # boiler | ac | None, after arbitration
    ac_unit_ids: list[str] = field(default_factory=list)
    radiator_entities: list[str] = field(default_factory=list)
    manual_radiator: bool = False  # room has a radiator CozyNomics can't control
    # What that manual radiator is set to (%, 0 = off; manual_radiator.py).
    manual_setting: int | None = None
    heater_entities: list[str] = field(default_factory=list)  # electric heaters
    note: str = ""
    # A device someone changed by hand (see overrides.py): it alone serves
    # the room, and the drivers leave it exactly as it was set.
    pinned_device: str | None = None
    # Devices set by hand while the room is on full blast: left as they were
    # set, while full blast keeps every other source at full (full_blast.py).
    hand_set: list[str] = field(default_factory=list)
    # Just after startup, before the room has a reading or a target: its
    # devices are left exactly as they are, rather than switched off, until
    # it can be decided on again (coordinator.STARTUP_HOLD).
    holding: bool = False
    # Devices also set by hand that help the pinned one now (overrides.py):
    # CozyNomics drives these, and only these, besides the pinned device.
    helper_devices: list[str] = field(default_factory=list)
    # Full blast (full_blast.py): heat or cool, every source at full until
    # the room reaches the house's "until" temperature; None otherwise.
    full_blast: str | None = None
    # The room's auto level (auto_level.py): 1 gentle, 2 normal, 3 strong.
    auto_level: int = 2
    # Served by the AC, with the room's radiator valves held at this opening
    # (%) as a base: radiator heat that lingers after the AC stops.
    radiator_assist: float | None = None
    # Another room is on full blast and the water is hotter than this room
    # would get (night.hot_water_share): its valves open only this share of
    # their usual opening.
    hot_water_share: float | None = None
    # Radiator valves whose power (opening, %) was set by hand (fan.py):
    # held there until the schedule moves on, whatever the room needs.
    valve_power: dict[str, float] = field(default_factory=dict)
    # Something a person should look at, e.g. heating that doesn't warm the
    # room (see coordinator.HeatingCheck). Turns the attention sensor on.
    problem: str | None = None
    # Set while nobody is in the room and it is held at its setback
    # temperatures (occupancy.py): the sentence saying so.
    empty_room: str | None = None
    # Set while the room may drop below its target so the boiler can run
    # longer for a room only it heats (boiler_room.py): the sentence saying so.
    making_room: str | None = None
    # Set while every sensor that counts is out and the room reads a
    # stand-in instead (roomtemp.py): the sentence saying so.
    fallback_reading: str | None = None
    # Why the room's target isn't what its schedule asks (see schedule.py).
    schedule_hold: str | None = None
    # The two fields below are derived from everything above, filled in by
    # `_compute_reasoning` once arbitration has had its say — see reasoning.py.
    reason: str = ""  # the human sentence explaining `source`/`note` above
    blocked: bool = False  # room wants a direction but nothing is serving it

    @property
    def manual_radiator_open(self) -> bool:
        """A manual radiator that the boiler's heat reaches (not set to off)."""
        return self.manual_radiator and (self.manual_setting is None or self.manual_setting > 0)

    @property
    def radiator_wired(self) -> bool:
        """Whether the boiler can heat this room: a smart valve, or a manual
        radiator that isn't off."""
        return bool(self.radiator_entities) or self.manual_radiator_open


@dataclass
class BoilerStatus:
    enabled: bool = False
    # True while CozyNomics is asking the boiler for heat.
    firing: bool = False
    # Rooms CozyNomics routed to the boiler this cycle.
    room_ids: list[str] = field(default_factory=list)
    # Valves heating on their own (below their standby setpoint, say), which
    # also count as demand.
    valve_entities: list[str] = field(default_factory=list)
    # The setpoint a thermostat_setpoint strategy gave the boiler's thermostat.
    setpoint: float | None = None
    # Why the boiler is held off (see guard.py), or None.
    guard: str | None = None
    # A room on full blast heating: the boiler gives its full blast water
    # temperature, day or night (night.py).
    full_blast: bool = False
    # The general options, for the night (night.py).
    general: dict[str, Any] = field(default_factory=dict)
    # Only frost protection needs the boiler: rooms it turned on, valves at
    # their frost standby. The water can be cool (room_mode.frost_flow_setpoint).
    frost_only: bool = False
    # AC only: CozyNomics leaves the boiler alone (coordinator.boiler_hands_off).
    hands_off: bool = False


def float_state(hass: HomeAssistant, entity_id: str | None) -> float | None:
    if not entity_id:
        return None
    state = hass.states.get(entity_id)
    if state is None or state.state in (None, "unknown", "unavailable"):
        return None
    try:
        return float(state.state)
    except (TypeError, ValueError):
        return None


def float_attr(hass: HomeAssistant, entity_id: str | None, attribute: str) -> float | None:
    if not entity_id:
        return None
    state = hass.states.get(entity_id)
    if state is None:
        return None
    try:
        value = state.attributes.get(attribute)
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None
