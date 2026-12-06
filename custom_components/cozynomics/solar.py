"""Solar: the free electricity the panels make, and what it saves on heat.

Two jobs, both hour by hour, because that is where the money is: an AC that
heats at night gets nothing from the panels, however much they made at noon.

  * The past (`solar_days`): each hour, the panels' production goes to the
    electric heat sources first, in `SOLAR_ORDER` (the AC, then electric
    heaters), up to what each used that hour. That part is free; the rest
    was bought. Whatever is left over went to the rest of the house or the
    grid, which isn't heating's business.
  * The coming day: how much the panels will make each hour, from a
    weather forecast. Learned from history against what the forecasts
    *expected* for each hour (forecast_record.py), not the weather there
    turned out to be, so how far a forecast tends to be off is learned too.
    Each forecast series gets its own model: by cloud cover (`CloudModel`:
    each daylight hour's production next to what a clear sky gives at that
    sun position, in bands of cloud cover) or by forecast sunlight
    (`SunlightModel`). Every model is scored on how well it would have
    predicted each past day without knowing it (`skill`), and the coming day
    uses the best. Recent days count most, so it keeps up with the seasons.

History is read through `history.async_series` like everything else, so
the install's trust date and backfill apply here too.
"""

from __future__ import annotations

import logging
import math
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .const import SOURCE_AC, SOURCE_HEATER
from .cost import FUEL
from .forecast_record import VAR_CLOUD, VAR_SUN, ExpectedWeather, ForecastSeries, forecast_series
from .history import TrustPolicy, async_series
from .samples import HourlyReader, Sample, SeriesRequest, Statistic

_LOGGER = logging.getLogger(__name__)

HOUR = timedelta(hours=1)

# Which electric heat sources get the panels' power first. Sources not
# listed (a new electric one) come after these, in `FUEL` order.
SOLAR_ORDER = (SOURCE_AC, SOURCE_HEATER)
ELECTRIC = tuple(
    dict.fromkeys(
        [s for s in SOLAR_ORDER if FUEL.get(s) == "electricity"]
        + [s for s, fuel in FUEL.items() if fuel == "electricity"]
    )
)

# A unit's factor to kW (power, read as hourly means) or kWh (energy, read
# as hourly growth).
POWER_UNITS = {"W": 0.001, "kW": 1.0, "MW": 1000.0}
ENERGY_UNITS = {"Wh": 0.001, "kWh": 1.0, "MWh": 1000.0}

# How far back the model learns from, and how fast old days fade (a day
# this old counts half).
MODEL_LOOKBACK = timedelta(days=90)
HALF_LIFE_DAYS = 30.0
# Hours with less clear-sky sun than this (kWh/m²) teach nothing: dawn,
# dusk, and night.
MIN_CLEAR_SKY = 0.02
# Below this many (weighted) daylight hours there is no model yet.
MIN_MODEL_HOURS = 6.0
# Each cloud band starts from the general cloud curve, worth this many
# typical hours of measurements.
PRIOR_HOURS = 8.0
# Cloud cover bands (%): what the model learns separately. Finer near
# overcast, where most forecasts in a northern winter land.
CLOUD_BANDS: tuple[tuple[float, float], ...] = (
    (0, 25), (25, 50), (50, 75), (75, 90), (90, 98), (98, 100),
)
# An hour's production above this many kWh per kWh/m² of clear sky is a
# meter glitch (a catch-up after an outage), not sun.
MAX_PLANT_FACTOR = 100.0


# -- The sun ---------------------------------------------------------------------


def sun_elevation(moment: datetime, latitude: float, longitude: float) -> float:
    """The sun's height above the horizon, in degrees (NOAA's formulas)."""
    moment = dt_util.as_utc(moment)
    day = moment.timetuple().tm_yday
    hours = moment.hour + moment.minute / 60 + moment.second / 3600
    g = 2 * math.pi / 365 * (day - 1 + (hours - 12) / 24)
    declination = (
        0.006918 - 0.399912 * math.cos(g) + 0.070257 * math.sin(g)
        - 0.006758 * math.cos(2 * g) + 0.000907 * math.sin(2 * g)
        - 0.002697 * math.cos(3 * g) + 0.00148 * math.sin(3 * g)
    )
    equation_of_time = 229.18 * (
        0.000075 + 0.001868 * math.cos(g) - 0.032077 * math.sin(g)
        - 0.014615 * math.cos(2 * g) - 0.040849 * math.sin(2 * g)
    )
    solar_minutes = hours * 60 + equation_of_time + 4 * longitude
    hour_angle = math.radians(solar_minutes / 4 - 180)
    lat = math.radians(latitude)
    cos_zenith = math.sin(lat) * math.sin(declination) + math.cos(lat) * math.cos(
        declination
    ) * math.cos(hour_angle)
    return math.degrees(math.asin(max(-1.0, min(1.0, cos_zenith))))


def clear_sky(start: datetime, latitude: float, longitude: float) -> float:
    """Sunlight on flat ground under a clear sky over the hour from
    `start`, in kWh/m² (Haurwitz's model, averaged over the hour)."""
    total = 0.0
    steps = 6
    for step in range(steps):
        moment = start + timedelta(minutes=(step + 0.5) * 60 / steps)
        cos_zenith = math.sin(math.radians(sun_elevation(moment, latitude, longitude)))
        if cos_zenith > 0.01:
            total += 1.098 * cos_zenith * math.exp(-0.057 / cos_zenith)
    return total / steps


def cloud_curve(cover: float) -> float:
    """The share of clear-sky sunlight that gets through `cover` % of
    clouds, by Kasten and Czeplak: where every band starts."""
    return 1.0 - 0.75 * (max(0.0, min(100.0, cover)) / 100) ** 3.4


# -- Reading the panels ----------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SolarMeter:
    """One solar sensor and how to turn its hours into kWh."""

    entity_id: str
    statistic: Statistic
    scale: float


def _unit(hass: HomeAssistant, entity_id: str) -> str | None:
    if (state := hass.states.get(entity_id)) is not None and (
        unit := state.attributes.get("unit_of_measurement")
    ):
        return str(unit)
    from homeassistant.helpers import entity_registry as er

    entry = er.async_get(hass).async_get(entity_id)
    return entry.unit_of_measurement if entry else None


def meter_for(hass: HomeAssistant, entity_id: str) -> SolarMeter | None:
    """A power sensor is read as hourly means, an energy one as hourly
    growth; anything else isn't a solar sensor."""
    unit = _unit(hass, entity_id)
    if unit in POWER_UNITS:
        return SolarMeter(entity_id, Statistic.MEAN, POWER_UNITS[unit])
    if unit in ENERGY_UNITS:
        return SolarMeter(entity_id, Statistic.CHANGE, ENERGY_UNITS[unit])
    return None


async def async_solar_meters(hass: HomeAssistant, general: Mapping[str, Any]) -> list[SolarMeter]:
    """The configured solar sensors, else the Energy dashboard's panels
    (each by its power sensor where it has one: precise per hour, where an
    energy meter often counts in steps of 0.1 kWh)."""
    configured = list(general.get("solar_entities") or [])
    if not configured:
        from .discovery import async_energy_defaults

        energy = await async_energy_defaults(hass)
        for panel in energy.get("solar", []):
            for candidate in (panel.get("power"), panel.get("energy")):
                if candidate and meter_for(hass, candidate):
                    configured.append(candidate)
                    break
    meters = [m for e in configured if (m := meter_for(hass, e))]
    if len(meters) < len(configured):
        _LOGGER.debug("Solar sensors without a power or energy unit left out: %s", configured)
    return meters


async def async_production(
    hass: HomeAssistant,
    policy: TrustPolicy,
    meters: Sequence[SolarMeter],
    span: timedelta,
    *,
    now: datetime | None = None,
    reader: HourlyReader | None = None,
) -> dict[datetime, Sample]:
    """kWh made per hour, all panels together. An hour no sensor reported is
    left out (unknown), not zero."""
    hours: dict[datetime, list[Sample]] = defaultdict(list)
    for meter in meters:
        for sample in await async_series(
            hass, policy, SeriesRequest(meter.entity_id, meter.statistic), span, now=now, reader=reader
        ):
            hours[sample.start].append(
                Sample(sample.start, max(0.0, sample.value) * meter.scale, sample.weight, sample.source, sample.trusted)
            )
    return {
        hour: Sample(
            hour,
            sum(s.value for s in samples),
            min(s.weight for s in samples),
            samples[0].source,
            all(s.trusted for s in samples),
        )
        for hour, samples in hours.items()
    }


# -- The past: what solar paid for -------------------------------------------------


def allocate(solar: float, used: Mapping[str, float]) -> dict[str, float]:
    """One hour's solar kWh over the electric heat sources, first come
    first served in `ELECTRIC` order, each up to what it used."""
    left = max(0.0, solar)
    covered: dict[str, float] = {}
    for source in ELECTRIC:
        take = min(left, max(0.0, used.get(source, 0.0)))
        if take > 0:
            covered[source] = take
            left -= take
    return covered


@dataclass(slots=True)
class SolarDay:
    """One local day: kWh made, and per electric source kWh used and how
    much of that solar covered."""

    produced: float = 0.0
    used: dict[str, float] = field(default_factory=lambda: defaultdict(float))
    covered: dict[str, float] = field(default_factory=lambda: defaultdict(float))

    def share(self, source: str) -> float:
        """The part of the source's use solar paid for, 0 to 1."""
        used = self.used.get(source, 0.0)
        return min(1.0, self.covered.get(source, 0.0) / used) if used > 0 else 0.0


def solar_days(
    use: Mapping[str, Mapping[datetime, float]], production: Mapping[datetime, float]
) -> dict[date, SolarDay]:
    """Each local day's solar, matched to the heat sources hour by hour."""
    days: dict[date, SolarDay] = defaultdict(SolarDay)
    for hour, made in production.items():
        days[dt_util.as_local(hour).date()].produced += made
    hours = {h for source in ELECTRIC for h in use.get(source, {})}
    for hour in hours:
        used = {source: use.get(source, {}).get(hour, 0.0) for source in ELECTRIC}
        day = days[dt_util.as_local(hour).date()]
        for source, amount in used.items():
            day.used[source] += amount
        for source, amount in allocate(production.get(hour, 0.0), used).items():
            day.covered[source] += amount
    return dict(days)


# -- The coming day: what the panels will make --------------------------------------


@dataclass(frozen=True, slots=True)
class CloudBand:
    """What the panels make under one band of cloud cover: kWh per kWh/m²
    of clear-sky sunlight, from how many (weighted) hours, and how much of
    it is measured rather than the general cloud curve (0 to 1)."""

    low: float
    high: float
    factor: float
    hours: float
    measured: float

    @property
    def middle(self) -> float:
        return (self.low + self.high) / 2


@dataclass(frozen=True, slots=True)
class CloudModel:
    """The panels' production under each band of forecast cloud cover.
    `plant` is their output under a clear sky, the scale every band starts
    from."""

    plant: float
    bands: tuple[CloudBand, ...]
    hours: float
    trusted_hours: int

    def factor(self, cover: float) -> float:
        """kWh per kWh/m² of clear sky under `cover` % of clouds, straight
        between the bands' middles."""
        bands = self.bands
        if cover <= bands[0].middle:
            return bands[0].factor
        for lower, upper in zip(bands, bands[1:], strict=False):
            if cover <= upper.middle:
                t = (cover - lower.middle) / (upper.middle - lower.middle)
                return lower.factor + t * (upper.factor - lower.factor)
        return bands[-1].factor

    def expected(self, sky: float, cover: float) -> float:
        """kWh the panels make in an hour with `sky` kWh/m² of clear-sky
        sunlight under `cover` % of forecast clouds."""
        return self.factor(cover) * sky

    def as_dict(self, midday_sky: float) -> dict[str, Any]:
        return {
            "kind": "clouds",
            "clear_midday_kwh": round(self.plant * midday_sky, 2),
            "bands": [
                {
                    "low": b.low,
                    "high": b.high,
                    "midday_kwh": round(b.factor * midday_sky, 2),
                    "hours": round(b.hours, 1),
                    "measured": round(b.measured, 2),
                }
                for b in self.bands
            ],
        }


@dataclass(frozen=True, slots=True)
class SunlightModel:
    """The panels' production as a share of the forecast sunlight on flat
    ground: kWh per kWh/m², their size, angle and shade together."""

    factor: float
    hours: float
    trusted_hours: int

    def expected(self, sky: float, watts: float) -> float:
        return self.factor * max(0.0, watts) / 1000

    def as_dict(self, midday_sky: float) -> dict[str, Any]:
        return {"kind": "sunlight", "kwh_per_kwh_m2": round(self.factor, 2)}


def fit_sunlight(rows: Sequence[tuple[float, float, float, float]], trusted_hours: int = 0) -> SunlightModel | None:
    """The sunlight model from (clear sky kWh/m², forecast W/m², kWh made,
    weight) per daylight hour; None with too few hours."""
    rows = [r for r in rows if r[0] >= MIN_CLEAR_SKY and r[3] > 0]
    hours = sum(r[3] for r in rows)
    den = sum(w * (v / 1000) ** 2 for _, v, _, w in rows)
    if hours < MIN_MODEL_HOURS or den <= 0:
        return None
    return SunlightModel(sum(w * (v / 1000) * y for _, v, y, w in rows) / den, hours, trusted_hours)


def fit_model(
    rows: Sequence[tuple[float, float, float, float]], trusted_hours: int = 0
) -> CloudModel | None:
    """The cloud model from (clear sky kWh/m², cloud %, kWh made, weight)
    per daylight hour; None with too few hours."""
    rows = [r for r in rows if r[0] >= MIN_CLEAR_SKY and r[3] > 0 and r[2] <= MAX_PLANT_FACTOR * r[0]]
    hours = sum(r[3] for r in rows)
    if hours < MIN_MODEL_HOURS:
        return None
    # The plant: output under a clear sky, fitted through the cloud curve.
    num = sum(w * y * cloud_curve(c) * x for x, c, y, w in rows)
    den = sum(w * (cloud_curve(c) * x) ** 2 for x, c, y, w in rows)
    if den <= 0 or num <= 0:
        return None
    plant = num / den
    typical = sum(w * x for x, _, _, w in rows) / hours
    strength = PRIOR_HOURS * typical**2
    bands: list[CloudBand] = []
    for index, (low, high) in enumerate(CLOUD_BANDS):
        last = index == len(CLOUD_BANDS) - 1
        inside = [r for r in rows if low <= r[1] < high or (last and r[1] >= high)]
        xy = sum(w * x * y for x, _, y, w in inside)
        xx = sum(w * x * x for x, _, _, w in inside)
        prior = plant * cloud_curve((low + high) / 2)
        bands.append(
            CloudBand(
                low,
                high,
                (xy + strength * prior) / (xx + strength),
                sum(w for _, _, _, w in inside),
                xx / (xx + strength),
            )
        )
    return CloudModel(plant, tuple(bands), hours, trusted_hours)


def _recency(hour: datetime, now: datetime) -> float:
    age = (now - hour).total_seconds() / 86400
    return 0.5 ** (max(0.0, age) / HALF_LIFE_DAYS)


# Fitting each kind of forecast series.
FITTERS = {VAR_CLOUD: fit_model, VAR_SUN: fit_sunlight}
# A forecast is scored once it could have predicted this many past days.
MIN_SKILL_DAYS = 3
# A day counts for scoring with at least this many daylight hours.
MIN_DAY_HOURS = 4

Row = tuple[datetime, float, float, float, float]  # start, sky, value, made, weight


def skill(rows: Sequence[Row], variable: str) -> tuple[float | None, float | None, int]:
    """How far (kWh a day, recent days counting most) the series' model
    would have been off on each past day, fitted on the other days; next to
    that, how far always guessing the other days' average would have been
    off; and how many days were scored."""
    fit = FITTERS[variable]
    by_day: dict[date, list[Row]] = defaultdict(list)
    for row in rows:
        by_day[dt_util.as_local(row[0]).date()].append(row)
    days = {d: r for d, r in by_day.items() if len(r) >= MIN_DAY_HOURS}
    if len(days) < MIN_SKILL_DAYS:
        return None, None, len(days)
    errors = baseline = weights = 0.0
    for day, held in days.items():
        others = [r for d, rs in days.items() if d != day for r in rs]
        model = fit([(x, v, y, w) for _, x, v, y, w in others])
        if model is None:
            continue
        actual = sum(r[3] for r in held)
        predicted = sum(model.expected(x, v) for _, x, v, _, _ in held)
        average = sum(sum(r[3] for r in rs) for d, rs in days.items() if d != day) / (len(days) - 1)
        weight = max(r[4] for r in held)
        errors += weight * abs(predicted - actual)
        baseline += weight * abs(average - actual)
        weights += weight
    if not weights:
        return None, None, len(days)
    return errors / weights, baseline / weights, len(days)


@dataclass(slots=True)
class ForecastFit:
    """One forecast series: its model and how well it predicts the panels."""

    series: ForecastSeries
    model: CloudModel | SunlightModel | None
    error: float | None = None
    baseline: float | None = None
    days: int = 0


@dataclass(slots=True)
class SolarOutlook:
    """Everything solar: the past days, every forecast's model and the
    coming day from the best one."""

    entities: list[str] = field(default_factory=list)
    days: dict[date, SolarDay] = field(default_factory=dict)
    fits: list[ForecastFit] = field(default_factory=list)
    best: ForecastFit | None = None
    # The coming day: (hour start, expected kWh).
    coming: tuple[tuple[datetime, float], ...] = ()
    # A clear sky's sunlight at today's best hour (kWh/m²), to show cloud
    # bands as midday output.
    midday_clear_sky: float = 0.0
    hours: float = 0.0
    reason: str | None = None
    updated: datetime | None = None

    @property
    def model(self) -> CloudModel | SunlightModel | None:
        return self.best.model if self.best else None

    def coming_by_hour(self) -> dict[datetime, float]:
        return dict(self.coming)

    def as_dict(self) -> dict[str, Any]:
        """For the overview page."""
        best = self.best
        return {
            "entities": self.entities,
            "reason": self.reason,
            "updated": self.updated.isoformat() if self.updated else None,
            "hours": round(self.hours, 1),
            "forecasts": [
                {
                    "key": f.series.key,
                    "label": f.series.label,
                    "error": None if f.error is None else round(f.error, 2),
                    "baseline": None if f.baseline is None else round(f.baseline, 2),
                    "days": f.days,
                    "used": f is best,
                }
                for f in self.fits
                if f.model is not None
            ],
            "model": None
            if best is None or best.model is None
            else {"label": best.series.label, **best.model.as_dict(self.midday_clear_sky)},
            "coming": {
                "expected_kwh": round(sum(v for _, v in self.coming), 2),
                "hourly": [[start.isoformat(), round(v, 3)] for start, v in self.coming],
            }
            if self.coming
            else None,
        }


def expected_request(hass: HomeAssistant, series: ForecastSeries, general: Mapping[str, Any]) -> SeriesRequest | None:
    """Where a forecast series' history comes from: CozyNomics' own sensor,
    Open-Meteo's archive for its models, and for the weather entity an
    earlier record the person names."""
    from homeassistant.helpers import entity_registry as er
    from .const import DOMAIN

    own = er.async_get(hass).async_get_entity_id("sensor", DOMAIN, series.unique_id)
    earlier = general.get("cloud_cover_entity") if not series.archived else None
    entity_id = own or earlier
    if entity_id is None:
        return None
    return SeriesRequest(
        entity_id,
        substitutes=(earlier,) if earlier and earlier != entity_id else (),
        past_forecast=(series.source, series.variable) if series.archived else None,
    )


async def async_solar(
    hass: HomeAssistant,
    policy: TrustPolicy,
    general: Mapping[str, Any],
    use: Mapping[str, Mapping[datetime, float]],
    expected: ExpectedWeather,
    *,
    now: datetime | None = None,
    reader: HourlyReader | None = None,
) -> SolarOutlook:
    """The panels' recent days (matched to `use`, the house's fuel per
    source per hour), a model per forecast series, and the coming day from
    the series that predicts best."""
    now = now or dt_util.now()
    result = SolarOutlook(updated=dt_util.utcnow())
    meters = await async_solar_meters(hass, general)
    result.entities = [m.entity_id for m in meters]
    if not meters:
        result.reason = "no solar panels found: add them to the Energy dashboard or the CozyNomics options"
        return result
    latitude, longitude = hass.config.latitude, hass.config.longitude

    production = await async_production(hass, policy, meters, MODEL_LOOKBACK, now=now, reader=reader)
    result.days = solar_days(use, {h: s.value for h, s in production.items()})

    today = dt_util.start_of_local_day(now)
    result.midday_clear_sky = max(clear_sky(today + h * HOUR, latitude, longitude) for h in range(24))
    sky = {hour: clear_sky(hour, latitude, longitude) for hour in production}

    for series in forecast_series(general):
        if (request := expected_request(hass, series, general)) is None:
            continue
        values = {
            s.start: s
            for s in await async_series(hass, policy, request, MODEL_LOOKBACK, now=now, reader=reader)
        }
        rows: list[Row] = []
        trusted = 0
        for hour, made in production.items():
            if (value := values.get(hour)) is None or sky[hour] < MIN_CLEAR_SKY:
                continue
            rows.append((hour, sky[hour], value.value, made.value, min(made.weight, value.weight) * _recency(hour, now)))
            trusted += made.trusted and value.trusted
        model = FITTERS[series.variable]([(x, v, y, w) for _, x, v, y, w in rows], trusted)
        error, baseline, days = await hass.async_add_executor_job(skill, rows, series.variable)
        result.fits.append(ForecastFit(series, model, error, baseline, days))
        result.hours = max(result.hours, sum(r[4] for r in rows))

    usable = [f for f in result.fits if f.model is not None]
    scored = [f for f in usable if f.error is not None]
    result.best = min(scored, key=lambda f: f.error) if scored else (usable[0] if usable else None)
    if result.best is None:
        result.reason = "not enough daylight hours with solar and a forecast to learn from yet"
        return result

    coming = expected.coming(result.best.series)
    start = dt_util.utcnow().replace(minute=0, second=0, microsecond=0)
    result.coming = tuple(
        (hour, result.best.model.expected(clear_sky(hour, latitude, longitude), value))
        for hour, value in sorted(coming.items())
        if start <= hour < start + timedelta(hours=24)
    )
    if not result.coming:
        result.reason = f"no forecast from {result.best.series.label} for the coming day yet"
    return result
