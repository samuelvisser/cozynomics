"""Full blast: a setpoint past the house's limits asks for all a room can get.

Set a room's thermostat, or one of its devices, past a limit in the house
settings and CozyNomics takes it as "as much as possible, now" rather than
as a target:

* **heating**: a heating setpoint above `full_blast_heat_above` (23 °C)
  runs every heat source in the room at full (the AC at its highest
  setting, the radiator valves wide open, the boiler firing) until the room
  is `full_blast_heat_until` (21 °C) warm;
* **cooling**: a cooling setpoint below `full_blast_cool_below` (17 °C)
  runs the room's AC at its coldest until the room is down to
  `full_blast_cool_until` (18 °C).

The setpoint goes straight back to the limit, so from there the room
carries on to it as normal. Full blast is a flag on the room's decision
(`RoomDecision.full_blast`, the direction) that the rest of CozyNomics can
use: a full-blast room wins a shared outdoor unit, for one.

While a room is on full blast its ACs also get full blast's settings
(auto_level.py, general options): the fan on High and night mode off by
default. When it ends they get back what they had: the schedule's, or a
person's choice. A person switching night mode on during full blast keeps
it, and full blast carries on.

Each direction is one `FullBlastRule`; a new kind (a boost for hot water,
say) is one more rule.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from .const import DIRECTION_COOL, DIRECTION_HEAT, FULL_BLAST_MANUAL_BOILER
from .schedule import EDGE_HIGH, EDGE_LOW

def full_blast_fires_boiler(boiler: dict[str, Any], room: dict[str, Any]) -> bool:
    """Whether full blast heating fires the boiler for this room's manual
    radiator alongside its AC: the room's `full_blast_manual_radiator`, else
    the boiler's (const.FULL_BLAST_MANUAL_RADIATOR)."""
    choice = room.get("full_blast_manual_radiator") or boiler.get(
        "full_blast_manual_radiator", FULL_BLAST_MANUAL_BOILER
    )
    return choice == FULL_BLAST_MANUAL_BOILER


# Devices are set this far during full blast; each takes the most it can.
DEVICE_SETPOINT = {DIRECTION_HEAT: 35.0, DIRECTION_COOL: 10.0}
# Setpoints this close to a limit don't count as past it.
_TOLERANCE = 0.05


@dataclass(frozen=True, slots=True)
class FullBlastRule:
    direction: str
    # The setpoint edge this rule watches, and the general settings keys.
    edge: str
    limit_key: str
    until_key: str

    def limit(self, general: dict[str, Any]) -> float | None:
        return general.get(self.limit_key)

    def until(self, general: dict[str, Any]) -> float | None:
        return general.get(self.until_key)

    def past_limit(self, setpoint: float | None, limit: float) -> bool:
        if setpoint is None:
            return False
        if self.direction == DIRECTION_HEAT:
            return setpoint > limit + _TOLERANCE
        return setpoint < limit - _TOLERANCE

    def reached(self, current: float, until: float) -> bool:
        return current >= until if self.direction == DIRECTION_HEAT else current <= until


RULES: tuple[FullBlastRule, ...] = (
    FullBlastRule(DIRECTION_HEAT, EDGE_LOW, "full_blast_heat_above", "full_blast_heat_until"),
    FullBlastRule(DIRECTION_COOL, EDGE_HIGH, "full_blast_cool_below", "full_blast_cool_until"),
)
RULE_BY_DIRECTION = {rule.direction: rule for rule in RULES}


@dataclass(slots=True)
class FullBlast:
    """One room on full blast."""

    direction: str
    since: datetime
    # Started with the room's Full blast switch: it also ends within 1 °C
    # of the setpoint (MANUAL_MARGIN), and at the schedule.
    manual: bool = False
    # Until this room temperature instead of the house's `until` (frost
    # protection's emergency, room_mode.py).
    until: float | None = None


MANUAL_MARGIN = 1.0
