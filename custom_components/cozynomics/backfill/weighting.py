"""How much one backfilled sample counts.

A trusted sample (from the install's trusted-from moment on) always weighs 1.
A backfilled one weighs `backfill_weight(...)`: never more than
`MAX_BACKFILL_WEIGHT` times its source's quality, falling to 0 in two ways:

  * Time: linearly over the learning period that starts at the trusted-from
    moment, so once the period is over backfill no longer counts at all.
  * Coverage: a caller that knows how much trusted data it has for the thing
    it is estimating (a season, an outdoor temperature bucket, a room) passes
    `trusted_samples` and `enough_samples`. The weight then also falls as that
    bucket fills, reaching 0 once it holds `enough_samples`, so a well-covered
    bucket stops using backfill early while a sparse one still leans on it.

The two factors multiply, so the stronger signal wins.
"""

from __future__ import annotations

from datetime import datetime, timedelta

# Even at the trusted-from moment itself, a trusted sample counts at least
# twice as much as the best backfilled one.
MAX_BACKFILL_WEIGHT = 0.5


def _clamp(value: float) -> float:
    return min(1.0, max(0.0, value))


def learning_progress(now: datetime, trusted_from: datetime, learning_period: timedelta) -> float:
    """0 at the trusted-from moment, 1 once the learning period is over."""
    if learning_period <= timedelta(0):
        return 1.0
    return _clamp((now - trusted_from) / learning_period)


def backfill_weight(
    now: datetime,
    trusted_from: datetime,
    learning_period: timedelta,
    *,
    quality: float = 1.0,
    trusted_samples: float | None = None,
    enough_samples: float | None = None,
) -> float:
    """The weight of one backfilled sample of the given source quality."""
    weight = MAX_BACKFILL_WEIGHT * _clamp(quality)
    weight *= 1.0 - learning_progress(now, trusted_from, learning_period)
    if trusted_samples is not None and enough_samples:
        weight *= 1.0 - _clamp(trusted_samples / enough_samples)
    return weight
