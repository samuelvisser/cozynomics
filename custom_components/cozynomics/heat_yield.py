"""What each heat source really delivers per unit of fuel, measured.

CozyNomics doesn't take a boiler's efficiency or an AC's COP from a label.
It measures how much warmth each source bought this house, from the house's
own meters:

    degree-hours that day  ≈  a × m³ of heating gas
                            + b × kWh of AC electricity
                            + c                      (sun, people, appliances)

A *degree-hour* is one hour of the inside being one degree warmer than the
outside. The heat a house needs is proportional to it, whichever source
supplies the heat, so `a` and `b` say how much warmth one m³ of gas and one
kWh of electricity actually bought, everything included: the boiler's real
efficiency, the AC's real COP at the weather it ran in, its standby power,
pipes that lose heat in the walls.

Whole days are compared, not hours: water in the radiators keeps heating
long after the boiler stops, and a room stores heat in its walls, so an
hour's gas and that hour's warmth don't line up, but a day's do.

Days count only in the heating season (mean outside temperature below
`MAX_OUTSIDE`), so no electricity spent on cooling is read as heat. The fit
weighs each day by its history weight (`history.TrustPolicy`): older data from
Home Assistant helps at the start and fades out as the install's own builds
up. A source gets a yield only with enough days of real use; until then
`cost.py` keeps its fixed estimate.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .const import SOURCE_AC, SOURCE_BOILER
from .history import TrustPolicy, async_series
from .samples import HourlyReader, Sample, SeriesRequest, Statistic

_LOGGER = logging.getLogger(__name__)

# How far back the fit looks.
LOOKBACK = timedelta(days=120)
# A day needs this many hours of every series to count.
MIN_HOURS = 20
# Warmer days than this (mean outside, °C) are left out: little heating,
# and an AC may have cooled.
MAX_OUTSIDE = 15.0
# The house must be this much warmer inside than out (mean, °C).
MIN_DIFFERENCE = 3.0
# A source needs this many (weighted) days of use for its yield to count.
MIN_DAYS_USED = 7.0
# And the fit this many (weighted) days altogether.
MIN_DAYS = 14.0


@dataclass(frozen=True, slots=True)
class FuelInput:
    """One meter that feeds one heat source.

    `statistic` says how an hour of it becomes fuel: the change of a total
    (a gas meter, m³) or the mean of a power sensor (W), which `per_hour`
    turns into the fuel's unit (1/1000 for kWh).
    """

    source: str
    entity_id: str
    statistic: Statistic
    per_hour: float = 1.0


@dataclass(frozen=True, slots=True)
class HeatInputs:
    """Everything the fit reads, from the CozyNomics configuration."""

    # Room temperature sensors and how much each counts (its volume).
    indoor: tuple[tuple[str, float], ...]
    outdoor: str
    outdoor_substitutes: tuple[str, ...]
    fuels: tuple[FuelInput, ...]

    @property
    def sources(self) -> list[str]:
        return sorted({fuel.source for fuel in self.fuels})


@dataclass(frozen=True, slots=True)
class DaySummary:
    """One day of the house: what it used and how cold it was, for the
    overview page (degree-hours, mean temperatures, fuel per source)."""

    day: date
    outside: float
    inside: float
    degree_hours: float
    fuel: dict[str, float]


# How many recent days the overview page shows.
RECENT_DAYS = 14


@dataclass(slots=True)
class HeatYield:
    """The measured warmth per unit of fuel, per source.

    `per_unit[source]` is degree-hours per m³ (gas) or per kWh (electricity);
    a source missing from it has no measurement yet.
    """

    per_unit: dict[str, float] = field(default_factory=dict)
    # Degree-hours a day the house gets for free (sun, people, appliances).
    free: float | None = None
    days: float = 0.0
    days_used: dict[str, float] = field(default_factory=dict)
    trusted_days: int = 0
    updated: datetime | None = None
    reason: str | None = None
    # The last `RECENT_DAYS` complete days, warm ones too, oldest first.
    recent: list[DaySummary] = field(default_factory=list)

    def get(self, source: str) -> float | None:
        return self.per_unit.get(source)


def heat_inputs(config: Mapping[str, Any]) -> HeatInputs | None:
    """What to measure, or None while a needed sensor isn't configured."""
    general = config.get("general", {})
    outdoor = general.get("outside_temp_entity") or general.get("weather_entity")
    if not outdoor:
        return None
    substitutes = tuple(
        e for e in (general.get("weather_entity"),) if e and e != outdoor
    )
    indoor = tuple(
        (room["current_temp_entity"], float(room.get("volume") or 1.0))
        for room in config.get("rooms", [])
        if room.get("current_temp_entity")
    )
    if not indoor:
        return None
    fuels: list[FuelInput] = []
    gas = general.get("gas_heating_entity") or general.get("gas_usage_entity")
    if gas and config.get("boiler", {}).get("enabled"):
        fuels.append(FuelInput(SOURCE_BOILER, gas, Statistic.CHANGE))
    fuels.extend(
        FuelInput(SOURCE_AC, group["power_entity"], Statistic.MEAN, per_hour=1 / 1000)
        for group in config.get("compressor_groups", [])
        if group.get("power_entity")
    )
    if not fuels:
        return None
    return HeatInputs(indoor, outdoor, substitutes, tuple(fuels))


# -- From hours to days --------------------------------------------------------


@dataclass(slots=True)
class _Day:
    hours: int = 0
    degree_hours: float = 0.0
    outside: float = 0.0
    inside: float = 0.0
    weight: float = 1.0
    trusted: bool = True
    fuel: dict[str, float] = field(default_factory=lambda: defaultdict(float))


def _by_hour(samples: Sequence[Sample]) -> dict[datetime, Sample]:
    return {s.start: s for s in samples}


def _local_day(hour: datetime) -> date:
    return dt_util.as_local(hour).date()


def daily_totals(
    inputs: HeatInputs,
    indoor: Mapping[str, Sequence[Sample]],
    outdoor: Sequence[Sample],
    fuels: Mapping[FuelInput, Sequence[Sample]],
) -> dict[date, _Day]:
    """One row per local day: degree-hours, fuel per source, and its weight.

    A day counts only with `MIN_HOURS` hours where the inside, the outside
    and every meter all have a value; its degree-hours and fuel scale up to
    24 hours. `heating_days` picks the ones the fit uses.
    """
    outside = _by_hour(outdoor)
    rooms = {entity: (_by_hour(indoor.get(entity, ())), weight) for entity, weight in inputs.indoor}
    meters = {fuel: _by_hour(samples) for fuel, samples in fuels.items()}
    days: dict[date, _Day] = {}
    for hour, out in sorted(outside.items()):
        readings = [
            (by_hour[hour], weight) for by_hour, weight in rooms.values() if hour in by_hour
        ]
        if not readings or any(hour not in by_hour for by_hour in meters.values()):
            continue
        volume = sum(weight for _, weight in readings)
        inside = sum(s.value * weight for s, weight in readings) / volume
        day = days.setdefault(_local_day(hour), _Day())
        day.hours += 1
        day.degree_hours += inside - out.value
        day.outside += out.value
        day.inside += inside
        used = [out, *(s for s, _ in readings)]
        for fuel, by_hour in meters.items():
            sample = by_hour[hour]
            day.fuel[fuel.source] += max(0.0, sample.value) * fuel.per_hour
            used.append(sample)
        day.weight = min(day.weight, *(s.weight for s in used))
        day.trusted = day.trusted and all(s.trusted for s in used)
    complete: dict[date, _Day] = {}
    for when, day in days.items():
        if day.hours < MIN_HOURS:
            continue
        scale = 24 / day.hours
        day.degree_hours *= scale
        day.outside /= day.hours
        day.inside /= day.hours
        for source in day.fuel:
            day.fuel[source] *= scale
        complete[when] = day
    return complete


def heating_days(days: Mapping[date, _Day]) -> dict[date, _Day]:
    """The days the fit uses: cold enough that the house was heated and no
    AC can have cooled, and with some weight."""
    return {
        when: day
        for when, day in days.items()
        if day.outside < MAX_OUTSIDE and day.degree_hours / 24 >= MIN_DIFFERENCE and day.weight > 0
    }


def recent_days(days: Mapping[date, _Day], count: int = RECENT_DAYS) -> list[DaySummary]:
    return [
        DaySummary(when, day.outside, day.inside, day.degree_hours, dict(day.fuel))
        for when, day in sorted(days.items())[-count:]
    ]


# -- The fit ---------------------------------------------------------------------


def _solve(matrix: list[list[float]], vector: list[float]) -> list[float] | None:
    """Gaussian elimination with partial pivoting; None if singular."""
    size = len(vector)
    rows = [row[:] + [value] for row, value in zip(matrix, vector, strict=True)]
    for col in range(size):
        pivot = max(range(col, size), key=lambda r: abs(rows[r][col]))
        if abs(rows[pivot][col]) < 1e-9:
            return None
        rows[col], rows[pivot] = rows[pivot], rows[col]
        for r in range(size):
            if r != col:
                factor = rows[r][col] / rows[col][col]
                for c in range(col, size + 1):
                    rows[r][c] -= factor * rows[col][c]
    return [rows[i][size] / rows[i][i] for i in range(size)]


def fit_yield(days: Mapping[date, _Day], sources: Sequence[str]) -> HeatYield:
    """Weighted least squares of degree-hours on each source's fuel."""
    result = HeatYield(updated=dt_util.utcnow())
    result.days = sum(d.weight for d in days.values())
    result.trusted_days = sum(1 for d in days.values() if d.trusted)
    result.days_used = {
        source: sum(d.weight for d in days.values() if d.fuel.get(source, 0) > 0)
        for source in sources
    }
    if result.days < MIN_DAYS:
        result.reason = f"{result.days:.1f} of {MIN_DAYS:.0f} heating days so far"
        return result
    # Only sources with enough days of use; the rest stay unmeasured.
    measured = [s for s in sources if result.days_used[s] >= MIN_DAYS_USED]
    if not measured:
        result.reason = "no source has been used on enough days yet"
        return result
    columns = [*measured, None]  # None: the free gains
    size = len(columns)
    matrix = [[0.0] * size for _ in range(size)]
    vector = [0.0] * size
    for day in days.values():
        x = [day.fuel.get(s, 0.0) if s else 1.0 for s in columns]
        for i in range(size):
            vector[i] += day.weight * x[i] * day.degree_hours
            for j in range(size):
                matrix[i][j] += day.weight * x[i] * x[j]
    solution = _solve(matrix, vector)
    if solution is None:
        result.reason = "the sources were always used together; they can't be told apart yet"
        return result
    result.free = solution[-1]
    for source, value in zip(measured, solution, strict=False):
        if value > 0:
            result.per_unit[source] = value
    if missing := [s for s in measured if s not in result.per_unit]:
        result.reason = f"no sensible result yet for {', '.join(missing)}"
    return result


async def async_measure(
    hass: HomeAssistant,
    policy: TrustPolicy,
    inputs: HeatInputs,
    *,
    now: datetime | None = None,
    reader: HourlyReader | None = None,
) -> HeatYield:
    """Read the history (through `history.async_series`) and fit it."""

    async def series(request: SeriesRequest) -> list[Sample]:
        return await async_series(hass, policy, request, LOOKBACK, now=now, reader=reader)

    indoor = {
        entity: await series(SeriesRequest(entity)) for entity, _ in inputs.indoor
    }
    outdoor = await series(SeriesRequest(inputs.outdoor, substitutes=inputs.outdoor_substitutes))
    fuels = {
        fuel: await series(SeriesRequest(fuel.entity_id, fuel.statistic)) for fuel in inputs.fuels
    }
    # Several meters for one source (two outdoor units) add up per day.
    days = daily_totals(inputs, indoor, outdoor, fuels)
    result = fit_yield(heating_days(days), inputs.sources)
    result.recent = recent_days(days)
    return result
