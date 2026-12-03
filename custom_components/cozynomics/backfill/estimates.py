"""Starting estimates: what CozyNomics assumes before it has measured.

Not every estimate is a series of older hours. The warmth a heat source
buys per unit of fuel (warmth in heat_yield.py) starts from a textbook
guess (a 90 % boiler, an AC with a COP of 3, in an average house) so a new
install can weigh its sources from the first day. That guess is backfill
in the same sense as older recorded data: worth less than the house's own
measurements, and fading out over the learning period as they build up,
faster wherever measurements already cover it.

A `StartingEstimate` says how many days of measurements the guess is worth
at the start; `estimate_days` how many it is still worth now.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from .weighting import MAX_BACKFILL_WEIGHT, backfill_weight


@dataclass(frozen=True, slots=True)
class StartingEstimate:
    name: str
    # How sure the guess is next to a measurement (as a backfill quality).
    quality: float
    # How many days of the house's own measurements it is worth, at most.
    days: float


# The warmth per unit of fuel of each heat channel.
WARMTH_ESTIMATE = StartingEstimate("textbook efficiency", quality=1.0, days=14.0)


def estimate_days(
    estimate: StartingEstimate,
    now: datetime,
    trusted_from: datetime,
    learning_period: timedelta,
    *,
    trusted_days: float | None = None,
    enough_days: float | None = None,
) -> float:
    """How many days of measurements the estimate is still worth."""
    weight = backfill_weight(
        now,
        trusted_from,
        learning_period,
        quality=estimate.quality,
        trusted_samples=trusted_days,
        enough_samples=enough_days,
    )
    return estimate.days * weight / MAX_BACKFILL_WEIGHT
