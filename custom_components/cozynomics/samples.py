"""The shapes history is handed around in.

`history.py` reads Home Assistant's recorder and `backfill` fills in what came
before the trusted-from moment; both speak in these types, so neither needs
to know how the other gets its numbers.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Protocol


class Statistic(StrEnum):
    """Which number one hour of an entity boils down to."""

    # The time-weighted average: temperatures, power, setpoints, duty cycles.
    MEAN = "mean"
    # How much a growing total grew: energy and gas meters.
    CHANGE = "change"


@dataclass(frozen=True, slots=True)
class SeriesRequest:
    """One hourly series a caller wants.

    `substitutes` are entities that may stand in for `entity_id` where it has
    no history at all, best first (a weather entity's temperature for an
    outdoor sensor that did not exist yet), each value times
    `substitute_scale` (a room's share of a house meter). `assumed` is a
    value known to hold where nothing was measured (a radiator that was off:
    0). `relative_to` is an entity the series moves with (the outside
    temperature for a room's): where the series has no history, it is
    estimated as that entity plus their usual difference. All of these only
    ever fill backfill, except `past_forecast`: (forecast source, variable)
    of a weather forecast the entity records, whose archive of past
    forecasts (Open-Meteo's) holds the same record, so it also fills hours
    the entity missed after the trusted-from moment. `minus` is an entity
    whose hourly mean is taken off every measured hour: what the device
    added on purpose (a wall thermostat's raised calibration,
    thermostat_hold.py). Hours it has no data for take nothing off.
    """

    entity_id: str
    statistic: Statistic = Statistic.MEAN
    substitutes: tuple[str, ...] = ()
    substitute_scale: float = 1.0
    assumed: float | None = None
    relative_to: str | None = None
    past_forecast: tuple[str, str] | None = None
    minus: str | None = None


@dataclass(frozen=True, slots=True)
class Sample:
    """One hour of one series, and how much it counts.

    `weight` is 1 for trusted data and less for backfill; `source` says where
    the number came from, so an estimate can explain itself.
    """

    start: datetime
    value: float
    weight: float
    source: str
    trusted: bool = field(default=False)


class HourlyReader(Protocol):
    """Reads one entity's history as {hour start: value}."""

    async def statistics(
        self, entity_id: str, start: datetime, end: datetime, statistic: Statistic
    ) -> dict[datetime, float]:
        """From Home Assistant's long-term statistics."""

    async def states(
        self, entity_id: str, start: datetime, end: datetime, statistic: Statistic
    ) -> dict[datetime, float]:
        """From the recorded states, resampled to hours."""
