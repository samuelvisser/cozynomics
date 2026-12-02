"""Auto levels: how hard a room's noisy sources work, as in a car.

The setpoint says what a person wants; the level says how hard the AC and
the electric heaters (the sources you hear) work to get there. Radiators
are gentle by nature, so the boiler and valves always run as normal.

* **1, gentle**: the AC (and a smart heater) is set `GENTLE_LEAD` past the
  temperature it measures itself, creeping up to the target, so its
  inverter and fan stay calm. Its own reading, not the room's, because
  that is what its controller compares the setpoint with: an AC that
  reads warmer than the room (warm air gathers by the ceiling) would
  otherwise see a setpoint below its reading and might not run at all.
  Plug-in heaters can't be gentle; they run as usual.
* **2, normal**: CozyNomics as it always works. The default.
* **3, fast**: still automatic, but it revs up much sooner. While the room
  is behind, the AC (and a smart heater) is set `FAST_PUSH` past the target
  so it runs harder, and the room's electric heaters join in once it is
  more than `FAST_HEATERS_BEHIND` behind.

Levels 1 and 3 are temporary: like a change by hand they end at the next
schedule change, or the one after if set shortly before it (schedule.py),
and the room goes back to 2. Full blast (full_blast.py) is the step past 3.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class AutoLevel:
    level: int
    name: str
    # At most this far past the room's temperature (None: no limit).
    lead: float | None
    # °C past the target while the room is behind.
    push: float
    # Electric heaters help once the room is this far behind (None: never).
    heaters_behind: float | None

    @property
    def option(self) -> str:
        """The select's option, such as "1_gentle". HomeKit shows a select
        as one switch per option, named after it ("1 gentle")."""
        return f"{self.level}_{self.name}"


GENTLE_LEAD = 1.0
FAST_PUSH = 2.0
FAST_HEATERS_BEHIND = 1.0
LEVELS: dict[int, AutoLevel] = {
    1: AutoLevel(1, "gentle", lead=GENTLE_LEAD, push=0.0, heaters_behind=None),
    2: AutoLevel(2, "normal", lead=None, push=0.0, heaters_behind=None),
    3: AutoLevel(3, "fast", lead=None, push=FAST_PUSH, heaters_behind=FAST_HEATERS_BEHIND),
}
DEFAULT_LEVEL = 2
# How far behind the room must be before level 3 pushes.
PUSH_BEHIND = 0.5


def level(value: int | None) -> AutoLevel:
    return LEVELS.get(value or DEFAULT_LEVEL, LEVELS[DEFAULT_LEVEL])


def from_option(option: str) -> AutoLevel:
    """The level for a select option; a bare number works too."""
    for candidate in LEVELS.values():
        if option in (candidate.option, str(candidate.level)):
            return candidate
    raise ValueError(f"Not an auto level: {option}")


def device_setpoint(
    target: float | None,
    current: float | None,
    heating: bool,
    eagerness: AutoLevel,
    own: float | None = None,
) -> float | None:
    """The setpoint for a noisy source (AC, smart heater) on this level.
    `current` is the room's temperature, `own` what the device reads."""
    if target is None or current is None:
        return target
    sign = 1 if heating else -1
    behind = (target - current) * sign
    if eagerness.lead is not None and behind > eagerness.lead:
        base = own if own is not None else current
        gentle = base + sign * eagerness.lead
        return min(gentle, target) if heating else max(gentle, target)
    if eagerness.push and behind > PUSH_BEHIND:
        return target + sign * eagerness.push
    return target
