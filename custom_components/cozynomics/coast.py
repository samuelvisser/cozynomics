"""Coasting: let a radiator's stored heat finish the job.

A radiator stays hot for a while after its valve closes or the boiler
stops, so a room heated by radiators keeps warming after the heat is cut.
Heating until the room reaches its target therefore overshoots it.

CozyNomics watches how fast each room is warming. While a radiator-heated
room is still below its target but warming fast enough that the heat
stored in its radiators will carry it there (`coast_minutes` of the
current rise, by default 10 minutes), it stops calling and coasts.
Rooms an AC is serving don't coast: an AC's heat stops the moment it
does.

The coast time is a boiler setting (`valve_coast_minutes`) that a room can
set for itself; 0 turns it off. Learning it per room from history can replace the fixed value later.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from .windows import slope_per_hour

# A radiator's output fades within minutes of its valve closing, so the
# room gains only about this many minutes of its current rise. Measured on
# a bathroom radiator (2 Dec 2026): warming 2.1 °C/h, it overshot less than
# 0.5 °C after closing, so this is well under 15 minutes.
DEFAULT_COAST_MINUTES = 10
# The window the warming rate is measured over.
TREND_WINDOW = timedelta(minutes=30)
# Below this much data the rate says nothing.
MIN_TREND_SPAN = timedelta(minutes=10)


@dataclass
class RoomTrend:
    """A room's recent temperatures."""

    samples: deque[tuple[datetime, float]] = field(default_factory=lambda: deque(maxlen=120))

    def add(self, now: datetime, temperature: float) -> None:
        self.samples.append((now, temperature))
        while self.samples and now - self.samples[0][0] > TREND_WINDOW:
            self.samples.popleft()

    def rate(self) -> float | None:
        """°C per hour over the trend window, or None without enough data."""
        if len(self.samples) < 2 or self.samples[-1][0] - self.samples[0][0] < MIN_TREND_SPAN:
            return None
        return slope_per_hour(list(self.samples))


def will_coast_to(target: float, current: float, rate: float | None, coast_minutes: float) -> bool:
    """Whether a room warming at `rate` reaches `target` on stored heat."""
    if rate is None or rate <= 0 or coast_minutes <= 0 or current >= target:
        return False
    return current + rate * coast_minutes / 60 >= target
