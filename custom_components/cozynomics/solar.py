"""Solar: the free electricity the panels make, and what it saves on heat.

Two jobs, both hour by hour, because that is where the money is: an AC that
heats at night gets nothing from the panels, however much they made at noon.

  * The past (`solar_days`): each hour, the panels' production goes to the
    electric heat sources first, in `SOLAR_ORDER` (the AC, then electric
    heaters), up to what each used that hour. That part is free; the rest
    was bought. Whatever is left over went to the rest of the house or the
    grid, which isn't heating's business.
  * The coming day (`SolarModel`): how much the panels will make each hour,
    from the weather forecast's cloud cover. It is learned from history:
    every daylight hour's production next to what a clear sky gives at that
    sun position (`clear_sky`), sorted by the cloud cover *the forecast
    expected* for that hour (`ExpectedCloud`), not the cloud cover there
    turned out to be. So the model also learns how far the forecast tends to
    be off, and it knows what these panels, at their own angle and with
    their own shade, make under each kind of forecast sky. Recent days
    count most, so it keeps up with the seasons.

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
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import DOMAIN, SOURCE_AC, SOURCE_HEATER
from .cost import FUEL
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
# The forecast kept for each hour is the one made closest to this long
# before it: the middle of the coming day the projection looks at.
TARGET_LEAD = timedelta(hours=12)
# How long a kept forecast hour stays in storage (the sensor's long-term
# statistics keep the history).
KEEP_EXPECTED = timedelta(days=2)
EXPECTED_CLOUD_UNIQUE_ID = f"{DOMAIN}_expected_cloud_cover"
_STORAGE_KEY = f"{DOMAIN}.expected_cloud"
_STORAGE_VERSION = 1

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


class ExpectedCloud:
    """The cloud cover the forecast expected for each hour, as it was
    forecast about `TARGET_LEAD` before: what the coming day's projection
    works with. Shown as a sensor (sensor.py) whose long-term statistics are
    the history the solar model learns from."""

    def __init__(self, hass: HomeAssistant) -> None:
        self._store: Store[dict[str, Any]] = Store(hass, _STORAGE_VERSION, _STORAGE_KEY)
        # Hour start -> (lead in hours, cloud cover %).
        self.hours: dict[datetime, tuple[float, float]] = {}

    async def async_load(self) -> None:
        stored = await self._store.async_load() or {}
        for key, (lead, cover) in (stored.get("hours") or {}).items():
            if (when := dt_util.parse_datetime(key)) is not None:
                self.hours[dt_util.as_utc(when)] = (float(lead), float(cover))

    def record(self, cloud: Sequence[tuple[datetime, float]], fetched: datetime) -> None:
        """Keep, per hour, the forecast made closest to `TARGET_LEAD` before
        it (the newer one on a tie)."""
        target = TARGET_LEAD.total_seconds() / 3600
        for start, cover in cloud:
            lead = (start - fetched).total_seconds() / 3600
            if lead < 0:
                continue
            kept = self.hours.get(start)
            if kept is None or abs(lead - target) <= abs(kept[0] - target):
                self.hours[start] = (lead, cover)
        oldest = fetched - KEEP_EXPECTED
        self.hours = {h: v for h, v in self.hours.items() if h >= oldest}
        self._store.async_delay_save(
            lambda: {"hours": {h.isoformat(): list(v) for h, v in self.hours.items()}}, 60
        )

    def at(self, moment: datetime) -> tuple[float, float] | None:
        """(lead in hours, cloud cover %) for the hour holding `moment`."""
        return self.hours.get(dt_util.as_utc(moment).replace(minute=0, second=0, microsecond=0))


def cloud_requests(hass: HomeAssistant, general: Mapping[str, Any]) -> list[SeriesRequest]:
    """Where the expected cloud cover's history comes from, best first:
    CozyNomics' own record, then an earlier record the person names."""
    from homeassistant.helpers import entity_registry as er

    requests = []
    if own := er.async_get(hass).async_get_entity_id("sensor", DOMAIN, EXPECTED_CLOUD_UNIQUE_ID):
        requests.append(SeriesRequest(own))
    if (other := general.get("cloud_cover_entity")) and other != own:
        requests.append(SeriesRequest(other))
    return requests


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
class SolarModel:
    """The panels' production under each cloud band. `plant` is their
    output under a clear sky, the scale every band starts from."""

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

    def expected(self, start: datetime, cover: float, latitude: float, longitude: float) -> float:
        """kWh the panels make in the hour from `start`."""
        return self.factor(cover) * clear_sky(start, latitude, longitude)


def fit_model(
    rows: Sequence[tuple[float, float, float, float]], trusted_hours: int = 0
) -> SolarModel | None:
    """The model from (clear sky kWh/m², cloud %, kWh made, weight) per
    daylight hour; None with too few hours."""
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
    return SolarModel(plant, tuple(bands), hours, trusted_hours)


def _recency(hour: datetime, now: datetime) -> float:
    age = (now - hour).total_seconds() / 86400
    return 0.5 ** (max(0.0, age) / HALF_LIFE_DAYS)


# -- Together ---------------------------------------------------------------------


@dataclass(slots=True)
class SolarOutlook:
    """Everything solar: the past days, the model and the coming day."""

    entities: list[str] = field(default_factory=list)
    days: dict[date, SolarDay] = field(default_factory=dict)
    model: SolarModel | None = None
    # The coming day: (hour start, expected kWh) and the cloud cover used.
    coming: tuple[tuple[datetime, float], ...] = ()
    coming_cloud: float | None = None
    # A clear sky's sunlight at today's best hour (kWh/m²), to show the bands
    # as midday output.
    midday_clear_sky: float = 0.0
    reason: str | None = None
    updated: datetime | None = None

    def coming_by_hour(self) -> dict[datetime, float]:
        return dict(self.coming)

    def as_dict(self) -> dict[str, Any]:
        """For the overview page."""
        model = self.model
        return {
            "entities": self.entities,
            "reason": self.reason,
            "updated": self.updated.isoformat() if self.updated else None,
            "model": None
            if model is None
            else {
                "hours": round(model.hours, 1),
                "trusted_hours": model.trusted_hours,
                "clear_midday_kwh": round(model.plant * self.midday_clear_sky, 2),
                "bands": [
                    {
                        "low": b.low,
                        "high": b.high,
                        "midday_kwh": round(b.factor * self.midday_clear_sky, 2),
                        "hours": round(b.hours, 1),
                        "measured": round(b.measured, 2),
                    }
                    for b in model.bands
                ],
            },
            "coming": {
                "expected_kwh": round(sum(v for _, v in self.coming), 2),
                "cloud": None if self.coming_cloud is None else round(self.coming_cloud),
                "hourly": [[start.isoformat(), round(v, 3)] for start, v in self.coming],
            }
            if self.coming
            else None,
        }


def _cloud_at(cloud: Mapping[datetime, float], hour: datetime) -> float | None:
    """The forecast's cloud cover for `hour`, else the nearest hour's."""
    if hour in cloud:
        return cloud[hour]
    if not cloud:
        return None
    return cloud[min(cloud, key=lambda h: abs((h - hour).total_seconds()))]


async def async_solar(
    hass: HomeAssistant,
    policy: TrustPolicy,
    general: Mapping[str, Any],
    use: Mapping[str, Mapping[datetime, float]],
    forecast: Any | None,
    *,
    now: datetime | None = None,
    reader: HourlyReader | None = None,
) -> SolarOutlook:
    """The panels' recent days (matched to `use`, the house's fuel per
    source per hour), the model, and the coming day under `forecast`
    (projection.Forecast)."""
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

    cloud: dict[datetime, Sample] = {}
    for request in cloud_requests(hass, general):
        for sample in await async_series(hass, policy, request, MODEL_LOOKBACK, now=now, reader=reader):
            cloud.setdefault(sample.start, sample)
    rows: list[tuple[float, float, float, float]] = []
    trusted = 0
    for hour, made in production.items():
        if (cover := cloud.get(hour)) is None:
            continue
        sky = clear_sky(hour, latitude, longitude)
        if sky < MIN_CLEAR_SKY:
            continue
        rows.append((sky, cover.value, made.value, min(made.weight, cover.weight) * _recency(hour, now)))
        trusted += made.trusted and cover.trusted
    result.model = fit_model(rows, trusted)
    if result.model is None:
        result.reason = "not enough daylight hours with solar and cloud cover measured yet"
        return result

    forecast_cloud = dict(getattr(forecast, "cloud", ()) or ())
    hours = [start for start, _ in getattr(forecast, "hourly", ()) or ()]
    if not hours or not forecast_cloud:
        result.reason = "the weather forecast has no cloud cover"
        return result
    coming: list[tuple[datetime, float]] = []
    covers: list[float] = []
    for start in hours:
        cover = _cloud_at(forecast_cloud, start)
        if cover is None:
            continue
        coming.append((start, result.model.expected(start, cover, latitude, longitude)))
        if clear_sky(start, latitude, longitude) >= MIN_CLEAR_SKY:
            covers.append(cover)
    result.coming = tuple(coming)
    result.coming_cloud = sum(covers) / len(covers) if covers else None
    return result
