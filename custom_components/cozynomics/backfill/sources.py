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
    # Holds the same record as the entity, so it also fills the entity's
    # gaps after the trusted-from moment (history.async_series).
    fills_gaps: bool = False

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


class PastForecasts(BackfillSource):
    """A weather model's archive of its own past forecasts (Open-Meteo
    keeps the run of the day before), for a sensor that records what that
    model expected (forecast_record.py). The same numbers the sensor keeps,
    so it counts nearly as much, and fills the sensor's gaps too."""

    name = "past forecasts"
    quality = 0.9
    fills_gaps = True

    async def fetch(self, reader, request, start, end):
        archive = getattr(reader, "past_forecast", None)
        if not request.past_forecast or archive is None:
            return {}
        source, variable = request.past_forecast
        return await archive(source, variable, start, end)


class UsualDifference(BackfillSource):
    """The series estimated from an entity it moves with: that entity plus
    their usual difference where both were measured. A room's temperature
    before its sensor existed, from the outside temperature and how much
    warmer than outside the room usually is (a bathroom with its window
    open: hardly; a living room: a lot). Rough, so it counts for little."""

    name = "usual difference"
    quality = 0.3
    # How far after the gap to look for hours where both were measured.
    LOOK_AHEAD = timedelta(days=30)

    async def fetch(self, reader, request, start, end):
        if not request.relative_to:
            return {}
        later = end + self.LOOK_AHEAD
        own = await _read(reader, request.entity_id, start, later, request.statistic)
        other = await _read(reader, request.relative_to, start, later, request.statistic)
        both = [own[h] - other[h] for h in own if h in other]
        if not both:
            return {}
        difference = sum(both) / len(both)
        return {
            hour: value + difference
            for hour, value in other.items()
            if start <= hour < end and hour not in own
        }


async def _read(reader, entity_id, start, end, statistic) -> dict[datetime, float]:
    """Statistics, with recorded states filling the hours they lack."""
    values = dict(await reader.states(entity_id, start, end, statistic))
    values.update(await reader.statistics(entity_id, start, end, statistic))
    return values


BACKFILL_SOURCES: tuple[BackfillSource, ...] = (
    LongTermStatistics(),
    RecordedStates(),
    PastForecasts(),
    Substitutes(),
    Assumed(),
    UsualDifference(),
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
