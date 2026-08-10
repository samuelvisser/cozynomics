"""Shared helpers for turning elapsed simulation time into a repeating
day/night cycle. Anything that varies with time of day — outside temp,
solar production, and whatever gets added later — reads from here so they
all agree on when "noon" is.
"""

from __future__ import annotations

import math


def day_fraction(now: float, day_length_minutes: float) -> float:
    """Position within the simulated day, as a 0..1 fraction — 0/1 is
    midnight, 0.5 is solar noon. The same cycle `day_phase` uses in radians,
    just in units that read naturally against a wall-clock schedule time."""
    day_seconds = day_length_minutes * 60
    return (now % day_seconds) / day_seconds


def day_phase(now: float, day_length_minutes: float) -> float:
    """Position within the simulated day, in radians: 0/2π is midnight, π is
    solar noon."""
    return day_fraction(now, day_length_minutes) * 2 * math.pi


def sun_factor(phase: float) -> float:
    """0 at night, ramping up to 1 at solar noon and back to 0 — a simple
    rectified half-sine "how much sun is out" curve used by anything
    solar-driven."""
    return max(0.0, math.sin(phase - math.pi / 2))


def hhmm_to_fraction(value: str) -> float:
    """Parse a wall-clock "HH:MM" time into a 0..1 fraction of a day, the
    same units `day_fraction` returns — so a schedule expressed as clock
    times can be compared against it directly."""
    hour_str, _, minute_str = value.partition(":")
    hour = int(hour_str)
    minute = int(minute_str) if minute_str else 0
    return (hour + minute / 60) / 24
