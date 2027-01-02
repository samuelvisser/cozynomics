"""The one place CozyNomics reads history from.

Anything that learns from the past (cost model, boiler efficiency and AC COP,
solar calibration) asks `async_series` for an hourly series and gets weighted
`Sample`s back. It never reads the recorder itself.

Every install has a *trusted-from* moment (`TrustPolicy`): from then on, the
sensors CozyNomics needs are set up and recorded, so their data counts fully.
It defaults to the first midnight after CozyNomics was added, and can be set
in the options. Before it, `backfill` fills in whatever Home Assistant already
has, at a lower weight that fades out over the install's learning period (six
months by default). So CozyNomics is useful straight after install and gets
more accurate on its own as trusted data builds up; nothing has to be removed
later.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from homeassistant.core import HomeAssistant, State
from homeassistant.util import dt as dt_util

from .backfill import (
    BACKFILL_SOURCES,
    StartingEstimate,
    async_backfill,
    backfill_weight,
    estimate_days,
    learning_progress,
)
from .const import DEFAULT_LEARNING_DAYS
from .samples import HourlyReader, Sample, SeriesRequest, Statistic

_LOGGER = logging.getLogger(__name__)

HOUR = timedelta(hours=1)

# Entities whose number lives in an attribute rather than their state, by
# domain. Lets a weather or climate entity stand in for a sensor.
_VALUE_ATTRIBUTE = {
    "weather": "temperature",
    "climate": "current_temperature",
}


# -- Which data counts -------------------------------------------------------


@dataclass(frozen=True, slots=True)
class TrustPolicy:
    """From when data counts fully, and how long backfill keeps helping."""

    trusted_from: datetime
    learning_period: timedelta = timedelta(days=DEFAULT_LEARNING_DAYS)

    @classmethod
    def from_general(cls, general: Mapping[str, Any]) -> TrustPolicy:
        """Built from the `general` options (see config_model)."""
        trusted = general.get("data_trusted_from")
        day = date.fromisoformat(trusted) if trusted else dt_util.now().date() + timedelta(days=1)
        days = general.get("learning_days")
        return cls(
            trusted_from=dt_util.start_of_local_day(day),
            learning_period=timedelta(days=DEFAULT_LEARNING_DAYS if days is None else days),
        )

    def is_trusted(self, moment: datetime) -> bool:
        return moment >= self.trusted_from

    def progress(self, now: datetime | None = None) -> float:
        """How far the install is through its learning period, 0 to 1."""
        return learning_progress(now or dt_util.now(), self.trusted_from, self.learning_period)

    def sample_weight(
        self,
        moment: datetime,
        now: datetime | None = None,
        *,
        quality: float = 1.0,
        trusted_samples: float | None = None,
        enough_samples: float | None = None,
    ) -> float:
        """How much one sample from `moment` counts in an estimate made `now`.

        Trusted data weighs 1. Backfill weighs less, and less again as the
        learning period passes and as the caller's bucket (season, outdoor
        temperature, room) fills with trusted samples. See
        `backfill.weighting`.
        """
        if self.is_trusted(moment):
            return 1.0
        return backfill_weight(
            now or dt_util.now(),
            self.trusted_from,
            self.learning_period,
            quality=quality,
            trusted_samples=trusted_samples,
            enough_samples=enough_samples,
        )


    def estimate_days(
        self,
        estimate: StartingEstimate,
        now: datetime | None = None,
        *,
        trusted_days: float | None = None,
        enough_days: float | None = None,
    ) -> float:
        """How many days of measurements a starting estimate is still worth
        (see `backfill.estimates`)."""
        return estimate_days(
            estimate,
            now or dt_util.now(),
            self.trusted_from,
            self.learning_period,
            trusted_days=trusted_days,
            enough_days=enough_days,
        )


# -- Reading the recorder ------------------------------------------------------


def _floor_hour(moment: datetime) -> datetime:
    return moment.replace(minute=0, second=0, microsecond=0)


def _numeric(state: State) -> float | None:
    # The recorder hands back LazyState rows, which have no `domain`.
    domain = state.entity_id.partition(".")[0]
    raw = (
        state.attributes.get(attribute)
        if (attribute := _VALUE_ATTRIBUTE.get(domain))
        else state.state
    )
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def hourly_means(
    points: Iterable[tuple[datetime, float | None]], start: datetime, end: datetime
) -> dict[datetime, float]:
    """Time-weighted hourly averages of a step series. A `None` value (the
    sensor was unavailable) counts as a gap, not as zero."""
    totals: dict[datetime, list[float]] = {}
    ordered = sorted(points, key=lambda p: p[0])
    # Each value holds until the next one, the last until the end.
    untils = [p[0] for p in ordered[1:]] + [end] if ordered else []
    for (since, value), until in zip(ordered, untils, strict=True):
        moment, until = max(since, start), min(until, end)
        if value is None:
            continue
        while moment < until:
            hour = _floor_hour(moment)
            step_end = min(hour + HOUR, until)
            seconds = (step_end - moment).total_seconds()
            acc = totals.setdefault(hour, [0.0, 0.0])
            acc[0] += value * seconds
            acc[1] += seconds
            moment = step_end
    return {hour: total / seconds for hour, (total, seconds) in totals.items() if seconds}


def hourly_changes(
    points: Iterable[tuple[datetime, float | None]], start: datetime, end: datetime
) -> dict[datetime, float]:
    """How much a growing total grew in each hour. A drop is a meter reset:
    that hour counts from zero."""
    readings = sorted((t, v) for t, v in points if v is not None)
    changes: dict[datetime, float] = {}
    if not readings:
        return changes
    hour = _floor_hour(max(start, readings[0][0]))
    index, last = 0, None
    while hour < end:
        while index < len(readings) and readings[index][0] <= hour:
            last = readings[index][1]
            index += 1
        at_start = last
        while index < len(readings) and readings[index][0] < hour + HOUR:
            last = readings[index][1]
            index += 1
        if at_start is not None and last is not None:
            changes[hour] = last - at_start if last >= at_start else last
        hour += HOUR
    return changes


class RecorderReader(HourlyReader):
    """Reads Home Assistant's recorder: long-term statistics and states.
    Also an online archive of past weather forecasts, for the sensors that
    record them (backfill.sources.PastForecasts)."""

    def __init__(self, hass: HomeAssistant) -> None:
        self._hass = hass

    async def past_forecast(
        self, source: str, variable: str, start: datetime, end: datetime
    ) -> dict[datetime, float]:
        from .forecast_record import ForecastSeries, async_past_forecasts

        return await async_past_forecasts(self._hass, ForecastSeries(source, variable), start, end)

    def _recorder(self):
        from homeassistant.helpers.recorder import get_instance

        try:
            return get_instance(self._hass)
        except KeyError:  # recorder not loaded
            return None

    async def statistics(
        self, entity_id: str, start: datetime, end: datetime, statistic: Statistic
    ) -> dict[datetime, float]:
        if (recorder := self._recorder()) is None:
            return {}
        from homeassistant.components.recorder.statistics import (
            statistics_during_period,
        )

        rows = await recorder.async_add_executor_job(
            statistics_during_period,
            self._hass, start, end, {entity_id}, "hour", None, {statistic.value},
        )
        values: dict[datetime, float] = {}
        for row in rows.get(entity_id, []):
            value = row.get(statistic.value)
            if value is None:
                continue
            row_start = row["start"]
            if not isinstance(row_start, datetime):
                row_start = dt_util.utc_from_timestamp(row_start)
            values[row_start] = float(value)
        return values

    async def states(
        self, entity_id: str, start: datetime, end: datetime, statistic: Statistic
    ) -> dict[datetime, float]:
        if (recorder := self._recorder()) is None:
            return {}
        from homeassistant.components.recorder.history import (
            state_changes_during_period,
        )

        domain = entity_id.partition(".")[0]
        found = await recorder.async_add_executor_job(
            lambda: state_changes_during_period(
                self._hass, start, end, entity_id,
                no_attributes=domain not in _VALUE_ATTRIBUTE,
                include_start_time_state=True,
            )
        )
        points = [(s.last_changed, _numeric(s)) for s in found.get(entity_id, [])]
        resample = hourly_changes if statistic is Statistic.CHANGE else hourly_means
        return resample(points, start, end)


# -- What callers use ----------------------------------------------------------


async def async_series(
    hass: HomeAssistant,
    policy: TrustPolicy,
    request: SeriesRequest,
    span: timedelta,
    *,
    now: datetime | None = None,
    enough_samples: float | None = None,
    reader: HourlyReader | None = None,
) -> list[Sample]:
    """The last `span` of one hourly series, oldest first, each hour weighted.

    Trusted hours come from the entity's own long-term statistics (or its
    states, for a sensor without a state class). Hours before the
    trusted-from moment come from `backfill`. Pass `enough_samples` when the
    caller knows how many trusted hours make this series trustworthy on its
    own: backfill then fades as they arrive.
    """
    reader = reader or RecorderReader(hass)
    end = _floor_hour(now or dt_util.now())
    start = end - span
    split = min(max(start, policy.trusted_from), end)

    source = "statistics"
    trusted = await reader.statistics(request.entity_id, split, end, request.statistic)
    if not trusted:
        source = "states"
        trusted = await reader.states(request.entity_id, split, end, request.statistic)
    if request.minus and trusted:
        added = await reader.statistics(request.minus, split, end, Statistic.MEAN)
        if not added:
            added = await reader.states(request.minus, split, end, Statistic.MEAN)
        trusted = {hour: value - added.get(hour, 0.0) for hour, value in trusted.items()}
    samples = [
        Sample(hour, value, 1.0, source, trusted=True)
        for hour, value in sorted(trusted.items())
        if split <= hour < end
    ]

    # An archive of the very same record fills what the entity missed
    # since (a forecast sensor added after the trusted-from moment).
    if request.past_forecast and split < end:
        have = {s.start for s in samples}
        archives = tuple(s for s in BACKFILL_SOURCES if s.fills_gaps)
        for hour in await async_backfill(reader, request, split, end, archives):
            if hour.start not in have:
                samples.append(Sample(hour.start, hour.value, hour.quality, hour.source, trusted=True))

    for hour in await async_backfill(reader, request, start, split):
        weight = policy.sample_weight(
            hour.start, end,
            quality=hour.quality,
            trusted_samples=len(samples) if enough_samples else None,
            enough_samples=enough_samples,
        )
        if weight > 0:
            samples.append(Sample(hour.start, hour.value, weight, hour.source))

    samples.sort(key=lambda s: s.start)
    return samples
