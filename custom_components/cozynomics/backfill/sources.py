"""Where backfill comes from, best first.

Each `BackfillSource` reads what Home Assistant already has for one series
and returns it per hour. `async_backfill` asks them in order of quality and,
hour by hour, keeps the first answer, so the entity's own statistics win,
recorded states fill the hours statistics lack, and a substitute entity only
fills what is still empty.

Adding a source (an energy provider's export, an imported CSV, a model
estimate) is adding a class here and an instance to `BACKFILL_SOURCES`, at
the place its quality puts it.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime, timedelta

from ..samples import HourlyReader, SeriesRequest


@dataclass(frozen=True, slots=True)
class BackfilledHour:
    start: datetime
    value: float
    source: str
    quality: float


class BackfillSource(ABC):
    """One way to find older data for a series."""

    name: str
    # How far this source's numbers can be trusted next to the entity's own
    # recorded history (1.0). It scales the sample's weight.
    quality: float

    @abstractmethod
    async def fetch(
        self, reader: HourlyReader, request: SeriesRequest, start: datetime, end: datetime
    ) -> dict[datetime, float]:
        """Hourly values for `request` between `start` and `end`."""


class LongTermStatistics(BackfillSource):
    """The entity's own hourly long-term statistics. Kept indefinitely for
    every sensor with a state class, so this usually reaches back furthest."""

    name = "statistics"
    quality = 1.0

    async def fetch(self, reader, request, start, end):
        return await reader.statistics(request.entity_id, start, end, request.statistic)


class RecordedStates(BackfillSource):
    """The entity's recorded states, for sensors without statistics. Only as
    old as the recorder keeps (10 days by default), and resampled to hours."""

    name = "states"
    quality = 0.9

    async def fetch(self, reader, request, start, end):
        return await reader.states(request.entity_id, start, end, request.statistic)


class Substitutes(BackfillSource):
    """Another entity standing in for this one, where the caller names one.
    Close, but not the same sensor (another spot, another kind of device)."""

    name = "substitute"
    quality = 0.6

    async def fetch(self, reader, request, start, end):
        values: dict[datetime, float] = {}
        for entity_id in request.substitutes:
            for read in (reader.statistics, reader.states):
                for hour, value in (await read(entity_id, start, end, request.statistic)).items():
                    values.setdefault(hour, value * request.substitute_scale)
        return values


class Assumed(BackfillSource):
    """A value the person says held where nothing was measured: a radiator
    that was off all winter used no gas. Every hour gets it, so it counts
    for less than any measurement."""

    name = "assumed"
    quality = 0.5

    async def fetch(self, reader, request, start, end):
        if request.assumed is None:
            return {}
        values: dict[datetime, float] = {}
        hour = start.replace(minute=0, second=0, microsecond=0)
        while hour < end:
            values[hour] = request.assumed
            hour += timedelta(hours=1)
        return values


BACKFILL_SOURCES: tuple[BackfillSource, ...] = (
    LongTermStatistics(),
    RecordedStates(),
    Substitutes(),
    Assumed(),
)


async def async_backfill(
    reader: HourlyReader,
    request: SeriesRequest,
    start: datetime,
    end: datetime,
    sources: tuple[BackfillSource, ...] = BACKFILL_SOURCES,
) -> list[BackfilledHour]:
    """Every hour between `start` and `end` that some source knows, each
    from the best source that has it, oldest first."""
    hours: dict[datetime, BackfilledHour] = {}
    if start >= end:
        return []
    for source in sorted(sources, key=lambda s: s.quality, reverse=True):
        for hour, value in (await source.fetch(reader, request, start, end)).items():
            if start <= hour < end and hour not in hours:
                hours[hour] = BackfilledHour(hour, value, source.name, source.quality)
    return [hours[hour] for hour in sorted(hours)]
