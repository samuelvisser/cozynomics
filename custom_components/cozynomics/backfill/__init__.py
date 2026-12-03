"""Backfill: start useful on day one, then lean on your own data.

CozyNomics learns from history (how fast a room heats, what the boiler and the
AC cost per degree, how much solar a sunny day gives). A new install has none
of its own yet, but Home Assistant usually has plenty: long-term statistics
going back months, recorded states from the last days, a weather entity that
knows the outside temperature when no outdoor sensor did.

Everything before the install's *trusted-from* moment (see `history.py`) is
backfill. This package finds it and says how much it is worth:

  * `sources` reads it, best source first, hour by hour: the entity's own
    long-term statistics, then its recorded states, then a stand-in entity
    the caller names (a substitute), a value the person says held, and
    finally an estimate from an entity the series moves with (a newer room
    sensor from the outside temperature plus the room's usual difference).
    Each source has a quality, so a stand-in counts for less than the real
    sensor's own history.
  * `estimates` holds the guesses CozyNomics starts from where it has
    measured nothing yet (a heat source's efficiency), worth a number of
    days of measurements that fades the same way.
  * `weighting` decides how much one backfilled sample counts against one
    trusted sample: never more than half, falling to nothing over the
    install's learning period, and faster wherever trusted data already
    covers what is being estimated.

Callers never use this package directly: they ask `history.async_series`,
which reads trusted data itself and asks this package only for the part
before the trusted-from moment. Every gap filler or estimate for older data
belongs here, so the rest of CozyNomics only ever sees weighted samples.
"""

from __future__ import annotations

from .estimates import WARMTH_ESTIMATE, StartingEstimate, estimate_days
from .sources import BACKFILL_SOURCES, BackfillSource, async_backfill
from .weighting import MAX_BACKFILL_WEIGHT, backfill_weight, learning_progress

__all__ = [
    "BACKFILL_SOURCES",
    "MAX_BACKFILL_WEIGHT",
    "BackfillSource",
    "StartingEstimate",
    "WARMTH_ESTIMATE",
    "async_backfill",
    "backfill_weight",
    "estimate_days",
    "learning_progress",
]
