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
* **3, strong** ("fast" before 0.23): still automatic, but it revs up much sooner. While the room
  is behind, the AC (and a smart heater) is set `STRONG_PUSH` past the target
  so it runs harder, and the room's electric heaters join in once it is
  more than `STRONG_HEATERS_BEHIND` behind.

A level can also set some of the room's settings (`LEVEL_SETTINGS`, general
options): by default level 1 puts the AC fan on Quiet, and full blast puts
it on High and switches the AC's night mode off. That goes above the
schedule's setting (scheduled_settings.py); once the level ends the AC gets
the schedule's setting again, or the one it had before (its own, when a
person had set it).

A schedule slot can set the level (`select.cozynomics_<room>_scheduled_auto_level`);
until one does, a room is on 2. A level set by hand is temporary: like a
change by hand it ends at the next schedule change (of the temperatures or
of the level), or the one after if set within the override window before
it (schedule.py), and the room goes back to the schedule's level. Full blast (full_blast.py) is the step past 3.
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
    # Names it had before, still understood (a stored state, a schedule).
    old_names: tuple[str, ...] = ()

    @property
    def option(self) -> str:
        """The option the select and the room thermostat's fan modes show,
        such as "1 gentle". Readable as is, because HomeKit shows a select as
        one switch per option and names each after the raw option."""
        return f"{self.level} {self.name}"

    @property
    def aliases(self) -> tuple[str, ...]:
        """Other spellings that ask for this level: the number alone,
        "1_gentle" as the options were spelled before 0.17, and the options
        under the level's old names ("3 fast" before 0.23)."""
        names = (self.name, *self.old_names)
        return (
            self.option,
            str(self.level),
            *(f"{self.level}{sep}{name}" for name in names for sep in (" ", "_")),
        )


GENTLE_LEAD = 1.0
STRONG_PUSH = 2.0
STRONG_HEATERS_BEHIND = 1.0
LEVELS: dict[int, AutoLevel] = {
    1: AutoLevel(1, "gentle", lead=GENTLE_LEAD, push=0.0, heaters_behind=None),
    2: AutoLevel(2, "normal", lead=None, push=0.0, heaters_behind=None),
    3: AutoLevel(
        3, "strong", lead=None, push=STRONG_PUSH, heaters_behind=STRONG_HEATERS_BEHIND,
        old_names=("fast",),
    ),
}
DEFAULT_LEVEL = 2
# How far behind the room must be before level 3 pushes.
PUSH_BEHIND = 0.5


def level(value: int | None) -> AutoLevel:
    return LEVELS.get(value or DEFAULT_LEVEL, LEVELS[DEFAULT_LEVEL])


OPTIONS: list[str] = [candidate.option for candidate in LEVELS.values()]


def from_option(option: str) -> AutoLevel:
    """The level for an option; a bare number or the old spelling works too."""
    for candidate in LEVELS.values():
        if option in candidate.aliases:
            return candidate
    raise ValueError(f"Not an auto level: {option}")


# Room settings (scheduled_settings.py) a level can ask for, and the general
# option naming the value per step: the AC fan at level 1 is
# `level_ac_fan_mode_1`. "none" (or empty) leaves the setting to the schedule.
LEVEL_SETTINGS: tuple[str, ...] = ("ac_fan_mode", "ac_night_mode")
LEAVE_ALONE = "none"
# Full blast (full_blast.py), the step past 3, asks for its own settings
# too: `level_ac_fan_mode_full_blast`, the AC fan at its highest by default,
# and `level_ac_night_mode_full_blast`, the AC's night mode off.
FULL_BLAST_STEP = "full_blast"
# Every step with settings of its own: the levels, then full blast.
STEPS: tuple[int | str, ...] = (*LEVELS, FULL_BLAST_STEP)


def level_option(key: str, step: int | str) -> str:
    return f"level_{key}_{step}"


# Every such general option, for the options form and the config model.
LEVEL_OPTIONS: tuple[str, ...] = tuple(
    level_option(key, step) for key in LEVEL_SETTINGS for step in STEPS
)


def level_settings(general: dict, step: int | str) -> dict[str, str]:
    """The room settings a level (or full blast, `FULL_BLAST_STEP`) asks
    for, such as {"ac_fan_mode": "quiet"}."""
    wanted: dict[str, str] = {}
    for key in LEVEL_SETTINGS:
        value = general.get(level_option(key, step))
        if value and str(value).strip().casefold() != LEAVE_ALONE:
            wanted[key] = str(value).strip()
    return wanted


def has_levels(room: dict) -> bool:
    """Whether a level changes anything in this room: only its noisy
    sources (AC units, electric heaters) follow it. A radiator-only room
    gets no level control at all, so nobody sets one that does nothing."""
    return bool(room.get("ac_unit_ids") or room.get("heater_entities"))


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
