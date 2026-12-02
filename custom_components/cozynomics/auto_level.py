"""Auto levels: how hard a room works toward its setpoint, as in a car.

The setpoint says what a person wants; the level says how eager CozyNomics
is to get there:

* **1, gentle**: works toward the setpoint slowly. The room calls a bit
  later (a wider comfort band), radiator valves open more gradually, and
  the AC is set to the target as it is, so its inverter stays calm.
* **2, normal**: CozyNomics as it always works. The default.
* **3, fast**: still automatic, but it revs up much sooner. The room calls
  earlier (a narrower band), valves open fully closer to the target, the
  radiator base under the AC doubles, and while the room is behind the AC
  is set a couple of degrees past the target so its inverter runs harder.

Levels 1 and 3 are temporary: like a change by hand they end at the next
schedule change, or the one after if set shortly before it (schedule.py),
and the room goes back to 2. Full blast (full_blast.py) is the step past 3.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class AutoLevel:
    level: int
    # How far off the room may drift before it calls, times the comfort band.
    band_factor: float
    # Times the boiler's `valve_full_open_below`: how gradually valves open.
    valve_factor: float
    # Times the radiator base under the AC.
    base_factor: float
    # °C past the target the AC is set to while the room is behind.
    ac_push: float
    # Round the AC's setpoint toward more effort (up for heating).
    round_toward_effort: bool


LEVELS: dict[int, AutoLevel] = {
    1: AutoLevel(1, band_factor=1.5, valve_factor=2.0, base_factor=1.0, ac_push=0.0,
                 round_toward_effort=False),
    2: AutoLevel(2, band_factor=1.0, valve_factor=1.0, base_factor=1.0, ac_push=0.0,
                 round_toward_effort=True),
    3: AutoLevel(3, band_factor=0.5, valve_factor=0.5, base_factor=2.0, ac_push=2.0,
                 round_toward_effort=True),
}
DEFAULT_LEVEL = 2
# How far behind the room must be before level 3 pushes the AC.
PUSH_BEHIND = 0.5


def level(value: int | None) -> AutoLevel:
    return LEVELS.get(value or DEFAULT_LEVEL, LEVELS[DEFAULT_LEVEL])
