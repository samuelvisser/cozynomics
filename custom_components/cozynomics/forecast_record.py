"""What the weather forecasts expected, hour by hour, kept to learn from.

The solar model (solar.py) learns what the panels make under the weather a
forecast *expected*, not the weather there turned out to be: the coming
day's projection only ever has a forecast, so learning against forecasts
also learns how far they tend to be off. Weather models differ a lot in
that (ECMWF saw the sunny days of a grey week coming, others didn't), so
CozyNomics keeps several and learns which predicts the panels best.

  * `ForecastSeries`: one variable of one forecast: the cloud cover of the
    Home Assistant weather entity, or the cloud cover or sunlight (W/m²) of
    one Open-Meteo weather model.
  * `ExpectedWeather`: per series and hour, the value forecast about
    `TARGET_LEAD` before the hour (shown as sensors, whose long-term
    statistics are the record), and the latest forecast, for the coming day.
  * `async_open_meteo` and `async_past_forecasts`: Open-Meteo's forecast,
    and its archive of past day-ahead forecasts (no API key needed), which
    backfill fills the record from (backfill.sources.PastForecasts).
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

HOUR = timedelta(hours=1)

VAR_CLOUD = "cloud_cover"
VAR_SUN = "shortwave_radiation"
VARIABLE_LABELS = {VAR_CLOUD: "clouds", VAR_SUN: "sunlight"}
VARIABLE_UNITS = {VAR_CLOUD: "%", VAR_SUN: "W/m²"}
# The series that reads the Home Assistant weather entity.
SOURCE_WEATHER = "weather"

# Open-Meteo's weather models CozyNomics can follow, by its model id.
OPEN_METEO_MODELS: dict[str, str] = {
    "ecmwf_ifs025": "ECMWF",
    "icon_seamless": "ICON",
    "metno_seamless": "met.no",
    "knmi_seamless": "KNMI",
    "gfs_seamless": "GFS",
    "meteofrance_seamless": "Météo-France",
    "ukmo_seamless": "UK Met Office",
}
DEFAULT_MODELS = ["ecmwf_ifs025", "icon_seamless", "metno_seamless"]

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
PAST_FORECAST_URL = "https://previous-runs-api.open-meteo.com/v1/forecast"
# The archive keeps the run of the day before: about a day ahead. The own
# record keeps the forecast made closest to the same lead, so both agree.
PAST_SUFFIX = "_previous_day1"
TARGET_LEAD = timedelta(hours=24)
# How long kept hours stay in storage (the sensors' statistics keep the
# history), and how far ahead forecasts are read.
KEEP = timedelta(days=3)
FORECAST_DAYS = 3
# The home's position is sent rounded to this many decimals (about a km):
# weather models are coarser than that anyway.
POSITION_DECIMALS = 2
TIMEOUT = 30

_STORAGE_KEY = f"{DOMAIN}.expected_weather"
_STORAGE_VERSION = 1


@dataclass(frozen=True, slots=True)
class ForecastSeries:
    """One variable of one forecast."""

    source: str
    variable: str

    @property
    def key(self) -> str:
        return f"{self.variable}_{self.source}"

    @property
    def unique_id(self) -> str:
        return f"{DOMAIN}_expected_{self.key}"

    @property
    def label(self) -> str:
        name = "weather entity" if self.source == SOURCE_WEATHER else OPEN_METEO_MODELS.get(self.source, self.source)
        return f"{name} {VARIABLE_LABELS[self.variable]}"

    @property
    def unit(self) -> str:
        return VARIABLE_UNITS[self.variable]

    @property
    def archived(self) -> bool:
        """Open-Meteo keeps past forecasts of its models."""
        return self.source != SOURCE_WEATHER


def forecast_series(general: Mapping[str, Any]) -> list[ForecastSeries]:
    """Every series the settings ask for: each Open-Meteo model's cloud
    cover and sunlight, and the weather entity's cloud cover."""
    series = [
        ForecastSeries(model, variable)
        for model in models(general)
        for variable in (VAR_CLOUD, VAR_SUN)
    ]
    if general.get("weather_entity"):
        series.append(ForecastSeries(SOURCE_WEATHER, VAR_CLOUD))
    return series


def models(general: Mapping[str, Any]) -> list[str]:
    chosen = general.get("solar_forecast_models")
    if chosen is None:
        return list(DEFAULT_MODELS)
    return [m for m in chosen if m in OPEN_METEO_MODELS]


def _floor_hour(moment: datetime) -> datetime:
    return dt_util.as_utc(moment).replace(minute=0, second=0, microsecond=0)


class ExpectedWeather:
    """Per series and hour: the value forecast about `TARGET_LEAD` before
    it, and the latest forecast."""

    def __init__(self, hass: HomeAssistant | None) -> None:
        self._store: Store[dict[str, Any]] = Store(hass, _STORAGE_VERSION, _STORAGE_KEY)
        # Series key -> hour start -> (lead in hours, value).
        self.kept: dict[str, dict[datetime, tuple[float, float]]] = {}
        # Series key -> hour start -> value, from the newest forecast.
        self.latest: dict[str, dict[datetime, float]] = {}

    async def async_load(self) -> None:
        stored = await self._store.async_load() or {}
        for key, hours in (stored.get("kept") or {}).items():
            kept = self.kept.setdefault(key, {})
            for when, (lead, value) in hours.items():
                if (moment := dt_util.parse_datetime(when)) is not None:
                    kept[dt_util.as_utc(moment)] = (float(lead), float(value))

    def record(
        self, series: ForecastSeries, values: Iterable[tuple[datetime, float]], fetched: datetime
    ) -> None:
        """Take in one forecast of one series, made at `fetched`."""
        target = TARGET_LEAD.total_seconds() / 3600
        kept = self.kept.setdefault(series.key, {})
        latest: dict[datetime, float] = {}
        for start, value in values:
            latest[start] = value
            lead = (start - fetched).total_seconds() / 3600
            if lead < 0:
                continue
            old = kept.get(start)
            if old is None or abs(lead - target) <= abs(old[0] - target):
                kept[start] = (lead, value)
        oldest = fetched - KEEP
        self.kept[series.key] = {h: v for h, v in kept.items() if h >= oldest}
        self.latest[series.key] = latest
        self._store.async_delay_save(
            lambda: {
                "kept": {
                    key: {h.isoformat(): list(v) for h, v in hours.items()}
                    for key, hours in self.kept.items()
                }
            },
            60,
        )

    def at(self, series: ForecastSeries, moment: datetime) -> tuple[float, float] | None:
        """(lead in hours, value) kept for the hour holding `moment`."""
        return self.kept.get(series.key, {}).get(_floor_hour(moment))

    def coming(self, series: ForecastSeries) -> dict[datetime, float]:
        """The newest forecast of a series, per hour."""
        return dict(self.latest.get(series.key, {}))


# -- Open-Meteo ----------------------------------------------------------------------


def _position(hass: HomeAssistant) -> tuple[float, float]:
    return (
        round(hass.config.latitude, POSITION_DECIMALS),
        round(hass.config.longitude, POSITION_DECIMALS),
    )


def parse_hourly(
    payload: Mapping[str, Any],
    wanted: Sequence[ForecastSeries],
    suffix: str = "",
) -> dict[ForecastSeries, list[tuple[datetime, float]]]:
    """Open-Meteo's hourly answer, per series, by hour start (UTC).

    Sunlight is the mean over the hour *before* each timestamp, so it moves
    an hour back; cloud cover is the value at the timestamp. With one model
    asked, Open-Meteo leaves the model out of the field names."""
    hourly = payload.get("hourly") or {}
    times = [dt_util.parse_datetime(f"{t}Z") or dt_util.parse_datetime(t) for t in hourly.get("time", [])]
    single = len({s.source for s in wanted}) == 1
    result: dict[ForecastSeries, list[tuple[datetime, float]]] = {}
    for series in wanted:
        field = f"{series.variable}{suffix}" if single else f"{series.variable}{suffix}_{series.source}"
        values = hourly.get(field) or hourly.get(f"{series.variable}{suffix}_{series.source}") or []
        shift = HOUR if series.variable == VAR_SUN else timedelta(0)
        result[series] = [
            (dt_util.as_utc(when) - shift, float(value))
            for when, value in zip(times, values, strict=False)
            if when is not None and value is not None
        ]
    return result


async def _get_json(hass: HomeAssistant, url: str, params: Mapping[str, Any]) -> dict[str, Any] | None:
    from homeassistant.helpers.aiohttp_client import async_get_clientsession

    session = async_get_clientsession(hass)
    try:
        async with session.get(url, params=dict(params), timeout=TIMEOUT) as response:
            payload = await response.json(content_type=None)
    except Exception:  # noqa: BLE001 - weather is a nice-to-have
        _LOGGER.debug("Open-Meteo request failed: %s", url, exc_info=True)
        return None
    if not isinstance(payload, dict) or payload.get("error"):
        _LOGGER.debug("Open-Meteo said no: %s", payload)
        return None
    return payload


async def async_open_meteo(
    hass: HomeAssistant, wanted: Sequence[ForecastSeries]
) -> dict[ForecastSeries, list[tuple[datetime, float]]]:
    """The coming days' forecast of every Open-Meteo series in `wanted`."""
    wanted = [s for s in wanted if s.archived]
    if not wanted:
        return {}
    latitude, longitude = _position(hass)
    payload = await _get_json(
        hass,
        FORECAST_URL,
        {
            "latitude": latitude,
            "longitude": longitude,
            "hourly": ",".join(sorted({s.variable for s in wanted})),
            "models": ",".join(sorted({s.source for s in wanted})),
            "forecast_days": FORECAST_DAYS,
            "timezone": "UTC",
        },
    )
    return parse_hourly(payload, wanted) if payload else {}


# Past forecasts don't change: each day asked once is kept for the session.
_PAST_CACHE: dict[tuple[str, str, date], dict[datetime, float]] = {}


async def async_past_forecasts(
    hass: HomeAssistant, series: ForecastSeries, start: datetime, end: datetime
) -> dict[datetime, float]:
    """What the series' model forecast a day ahead for each hour between
    `start` and `end`, from Open-Meteo's archive."""
    if not series.archived or start >= end:
        return {}
    first, last = dt_util.as_utc(start).date(), dt_util.as_utc(end - HOUR).date()
    today = dt_util.utcnow().date()
    days = [first + timedelta(days=i) for i in range((last - first).days + 1)]
    missing = [d for d in days if (series.source, series.variable, d) not in _PAST_CACHE]
    if missing:
        latitude, longitude = _position(hass)
        payload = await _get_json(
            hass,
            PAST_FORECAST_URL,
            {
                "latitude": latitude,
                "longitude": longitude,
                "hourly": f"{series.variable}{PAST_SUFFIX}",
                "models": series.source,
                "start_date": missing[0].isoformat(),
                "end_date": missing[-1].isoformat(),
                "timezone": "UTC",
            },
        )
        if payload:
            values = parse_hourly(payload, [series], PAST_SUFFIX)[series]
            by_day: dict[date, dict[datetime, float]] = {d: {} for d in missing}
            for hour, value in values:
                by_day.setdefault(hour.date(), {})[hour] = value
            for day, hours in by_day.items():
                if day < today:  # today's archive is still filling up
                    _PAST_CACHE[(series.source, series.variable, day)] = hours
                else:
                    _PAST_CACHE.pop((series.source, series.variable, day), None)
            fresh = {h: v for hours in by_day.values() for h, v in hours.items()}
        else:
            fresh = {}
    else:
        fresh = {}
    result: dict[datetime, float] = {}
    for day in days:
        result.update(_PAST_CACHE.get((series.source, series.variable, day), {}))
    result.update(fresh)
    return {h: v for h, v in result.items() if start <= h < end}
