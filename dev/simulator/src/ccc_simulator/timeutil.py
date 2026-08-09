"""Shared helpers for turning elapsed simulation time into a repeating
day/night cycle. Anything that varies with time of day — outside temp,
solar production, and whatever gets added later — reads from here so they
all agree on when "noon" is.
"""

from __future__ import annotations

import math


def day_phase(now: float, day_length_minutes: float) -> float:
    """Position within the simulated day, in radians: 0/2π is midnight, π is
    solar noon."""
    day_seconds = day_length_minutes * 60
    return (now % day_seconds) / day_seconds * 2 * math.pi


def sun_factor(phase: float) -> float:
    """0 at night, ramping up to 1 at solar noon and back to 0 — a simple
    rectified half-sine "how much sun is out" curve used by anything
    solar-driven."""
    return max(0.0, math.sin(phase - math.pi / 2))
