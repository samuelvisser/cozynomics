"""Readings a device shifts on purpose, and how CozyNomics undoes that.

Some devices read higher than the room on purpose: CozyNomics raises a wall
thermostat's own calibration so it stops calling for heat by itself
(thermostat_hold.py). Everything CozyNomics reads from such a device (the
room's temperature, the sensors shown per room) must be the room's real
temperature, so every reading goes through `READINGS.correct`.

A shift is registered per entity: the amount the device adds now, or None
when that amount is unknown (the reading is then left out rather than
guessed). Just after the amount changes, the device may still report with
the old one for a while; until its reading is known to carry the new one,
the entity reads what it did just before the change (`frozen`).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass


@dataclass(slots=True)
class Shift:
    """What one entity's readings carry on top of the real temperature."""

    # °C the device adds now; None while unknown.
    offset: float | None
    # What to read instead while a change hasn't shown up yet.
    frozen: float | None = None


class ReadingCorrections:
    """The shifts in force, one per entity. One per Home Assistant, like
    OWN_COMMANDS (overrides.py)."""

    def __init__(self) -> None:
        self._shifts: dict[str, Shift] = {}

    def reset(self) -> None:
        self._shifts = {}

    def replace(self, shifts: Mapping[str, Shift]) -> None:
        """The shifts in force from now on; every other entity reads as it is."""
        self._shifts = dict(shifts)

    def shift(self, entity_id: str) -> Shift | None:
        return self._shifts.get(entity_id)

    @property
    def entities(self) -> Iterable[str]:
        return self._shifts.keys()

    def correct(self, entity_id: str, raw: float | None) -> float | None:
        """The real temperature behind `raw`."""
        shift = self._shifts.get(entity_id)
        if shift is None or raw is None:
            return raw
        if shift.frozen is not None:
            return shift.frozen
        if shift.offset is None:
            return None
        return round(raw - shift.offset, 2)


READINGS = ReadingCorrections()
