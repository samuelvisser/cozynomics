"""How much a data point from before the reference date counts.

A data point from the reference date on always weighs 1. One from before it
weighs `legacy_weight(...)`, which is never more than `MAX_LEGACY_WEIGHT` and
falls to 0 as accurate data builds up, in two ways:

  * Time: it falls linearly from the reference date to the sunset, so on
    `LEGACY_DATA_SUNSET` it is 0 whatever else is known.
  * Data: a caller that knows how much accurate data it has for the thing it
    is estimating (a season, an outdoor temperature bucket, a room) passes
    `accurate_samples` and `enough_samples`. The weight then also falls as that
    bucket fills, reaching 0 once it holds `enough_samples`, so a well-covered
    bucket stops using old data long before the sunset while a sparse one
    still leans on it.

The two factors multiply, so the stronger signal wins.
"""

from __future__ import annotations

from datetime import datetime

from homeassistant.util import dt as dt_util

from ..const import DATA_REFERENCE_DATE, LEGACY_DATA_SUNSET

# Even on the reference date itself, an accurate data point counts twice as
# much as a backfilled one.
MAX_LEGACY_WEIGHT = 0.5


def _clamp(value: float) -> float:
    return min(1.0, max(0.0, value))


def time_progress(now: datetime) -> float:
    """0 at the start of the reference date, 1 at the start of the sunset."""
    start = dt_util.start_of_local_day(DATA_REFERENCE_DATE)
    end = dt_util.start_of_local_day(LEGACY_DATA_SUNSET)
    return _clamp((now - start) / (end - start))


def legacy_weight(
    now: datetime,
    *,
    accurate_samples: float | None = None,
    enough_samples: float | None = None,
) -> float:
    """The weight of one data point from before the reference date."""
    weight = MAX_LEGACY_WEIGHT * (1.0 - time_progress(now))
    if accurate_samples is not None and enough_samples:
        weight *= 1.0 - _clamp(accurate_samples / enough_samples)
    return weight
