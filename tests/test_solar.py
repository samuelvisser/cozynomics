"""Solar: matching production to electric heat, the sun, and the cloud model."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

from custom_components.cozynomics.const import SOURCE_AC, SOURCE_BOILER, SOURCE_HEATER
from custom_components.cozynomics.heat_yield import DaySummary, HeatYield
from custom_components.cozynomics.projection import Forecast, coming_day, day_cost, simulate
from custom_components.cozynomics.projection import RoomShare
from custom_components.cozynomics.forecast_record import (
    VAR_CLOUD,
    VAR_SUN,
    ExpectedWeather,
    ForecastSeries,
    parse_hourly,
)
from custom_components.cozynomics.solar import (
    CLOUD_BANDS,
    SolarOutlook,
    fit_sunlight,
    skill,
    allocate,
    clear_sky,
    cloud_curve,
    fit_model,
    solar_days,
    sun_elevation,
)

LAT, LON = 52.1, 5.1
HOUR = timedelta(hours=1)


def test_sun_is_up_at_noon_and_down_at_midnight() -> None:
    # Midwinter and midsummer at solar noon in the Netherlands (~11:40 UTC).
    winter = sun_elevation(datetime(2026, 12, 21, 11, 40, tzinfo=UTC), LAT, LON)
    summer = sun_elevation(datetime(2026, 6, 21, 11, 40, tzinfo=UTC), LAT, LON)
    assert 13 < winter < 16
    assert 60 < summer < 63
    assert sun_elevation(datetime(2026, 12, 21, 23, 40, tzinfo=UTC), LAT, LON) < 0


def test_clear_sky_is_zero_at_night_and_more_in_summer() -> None:
    assert clear_sky(datetime(2026, 12, 21, 22, 0, tzinfo=UTC), LAT, LON) == 0
    winter = clear_sky(datetime(2026, 12, 21, 11, 0, tzinfo=UTC), LAT, LON)
    summer = clear_sky(datetime(2026, 6, 21, 11, 0, tzinfo=UTC), LAT, LON)
    assert 0.1 < winter < summer < 1.0


def test_allocate_gives_the_ac_first_up_to_its_use() -> None:
    assert allocate(0.5, {SOURCE_AC: 0.3, SOURCE_HEATER: 1.0}) == {SOURCE_AC: 0.3, SOURCE_HEATER: 0.2}
    assert allocate(0.2, {SOURCE_AC: 0.3}) == {SOURCE_AC: 0.2}
    assert allocate(0.0, {SOURCE_AC: 0.3}) == {}
    # Gas never takes solar.
    assert allocate(1.0, {SOURCE_BOILER: 2.0}) == {}


def test_solar_days_match_hour_by_hour() -> None:
    noon = datetime(2026, 12, 5, 11, 0, tzinfo=UTC)
    night = datetime(2026, 12, 5, 21, 0, tzinfo=UTC)
    use = {SOURCE_AC: {noon: 0.2, night: 1.0}}
    production = {noon: 0.5, noon + HOUR: 0.3}
    days = solar_days(use, production)
    day = days[date(2026, 12, 5)]
    assert day.produced == pytest.approx(0.8)
    # Only the noon hour's use is covered: the panels make nothing at night.
    assert day.covered[SOURCE_AC] == pytest.approx(0.2)
    assert day.share(SOURCE_AC) == pytest.approx(0.2 / 1.2)


def test_day_cost_after_solar() -> None:
    day = DaySummary(date(2026, 12, 5), 5.0, 19.0, 336.0, {SOURCE_AC: 10.0, SOURCE_BOILER: 2.0})
    prices = {SOURCE_AC: 0.3, SOURCE_BOILER: 1.5}
    assert day_cost(day, prices) == pytest.approx({SOURCE_AC: 3.0, SOURCE_BOILER: 3.0})
    assert day_cost(day, prices, {SOURCE_AC: 0.25}) == pytest.approx({SOURCE_AC: 2.25, SOURCE_BOILER: 3.0})


def _rows(factor_by_cloud: dict[float, float], hours: int = 10) -> list[tuple[float, float, float, float]]:
    rows = []
    for cover, factor in factor_by_cloud.items():
        for i in range(hours):
            sky = 0.1 + 0.03 * i
            rows.append((sky, cover, factor * sky, 1.0))
    return rows


def test_model_learns_each_cloud_band() -> None:
    # Clear hours give 2 kWh per kWh/m², overcast ones 0.2.
    model = fit_model(_rows({10.0: 2.0, 94.0: 0.2}, hours=40))
    assert model is not None
    assert len(model.bands) == len(CLOUD_BANDS)
    assert model.factor(10) == pytest.approx(2.0, rel=0.1)
    # Pulled a little towards the cloud curve by its starting weight.
    assert model.factor(94) == pytest.approx(0.2, abs=0.08)
    # An unmeasured band in between stays on the cloud curve's shape.
    middle = model.factor(62.5)
    assert model.factor(94) < middle < model.factor(10)
    assert model.bands[0].measured > 0.5
    assert model.bands[2].measured == 0


def test_no_model_without_daylight_hours() -> None:
    assert fit_model([]) is None
    # Night hours teach nothing.
    assert fit_model([(0.0, 50.0, 0.0, 1.0)] * 50) is None


def test_cloud_curve_falls_with_clouds() -> None:
    assert cloud_curve(0) == 1.0
    assert cloud_curve(100) == pytest.approx(0.25)
    assert cloud_curve(50) > cloud_curve(80)


class _FakeStore:
    def __init__(self, *args, **kwargs) -> None:
        self.saved = None

    async def async_load(self):
        return None

    def async_delay_save(self, data, delay) -> None:
        self.saved = data()


def test_expected_weather_keeps_the_forecast_made_a_day_ahead(monkeypatch) -> None:
    monkeypatch.setattr("custom_components.cozynomics.forecast_record.Store", _FakeStore)
    kept = ExpectedWeather(None)
    series = ForecastSeries("ecmwf_ifs025", VAR_CLOUD)
    hour = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
    kept.record(series, [(hour, 80.0)], hour - timedelta(hours=40))
    assert kept.at(series, hour + timedelta(minutes=30)) == (40.0, 80.0)
    kept.record(series, [(hour, 60.0)], hour - timedelta(hours=23))
    assert kept.at(series, hour) == (23.0, 60.0)
    # A later forecast, further from a day ahead, isn't kept, but is the
    # latest for the coming day.
    kept.record(series, [(hour, 10.0)], hour - timedelta(hours=1))
    assert kept.at(series, hour) == (23.0, 60.0)
    assert kept.coming(series) == {hour: 10.0}
    # Past hours aren't forecasts.
    kept.record(series, [(hour, 0.0)], hour + HOUR)
    assert kept.at(series, hour) == (23.0, 60.0)


def test_parse_open_meteo_models_and_sunlight_shift() -> None:
    ecmwf_cloud = ForecastSeries("ecmwf_ifs025", VAR_CLOUD)
    ecmwf_sun = ForecastSeries("ecmwf_ifs025", VAR_SUN)
    icon_sun = ForecastSeries("icon_seamless", VAR_SUN)
    payload = {
        "hourly": {
            "time": ["2026-12-07T11:00", "2026-12-07T12:00"],
            "cloud_cover_ecmwf_ifs025": [70, None],
            "shortwave_radiation_ecmwf_ifs025": [100.0, 200.0],
            "shortwave_radiation_icon_seamless": [50.0, 60.0],
        }
    }
    parsed = parse_hourly(payload, [ecmwf_cloud, ecmwf_sun, icon_sun])
    eleven = datetime(2026, 12, 7, 11, 0, tzinfo=UTC)
    assert parsed[ecmwf_cloud] == [(eleven, 70.0)]
    # Sunlight is the mean of the hour before its timestamp.
    assert parsed[ecmwf_sun] == [(eleven - HOUR, 100.0), (eleven, 200.0)]
    # One model asked: no model in the field names; the archive's suffix.
    single = parse_hourly(
        {"hourly": {"time": ["2026-12-07T11:00"], "cloud_cover_previous_day1": [90]}},
        [ecmwf_cloud],
        "_previous_day1",
    )
    assert single[ecmwf_cloud] == [(eleven, 90.0)]


def _days_of_rows(daily: dict[int, tuple[float, float]], variable: str):
    """Rows over several days: (forecast value, kWh made per hour) each."""
    rows = []
    for day, (value, made) in daily.items():
        for h in range(9, 15):
            start = datetime(2026, 12, day, h, 0, tzinfo=UTC)
            rows.append((start, 0.2, value, made, 1.0))
    return rows


def test_skill_prefers_the_forecast_that_saw_it_coming() -> None:
    made = {1: 0.4, 2: 0.05, 3: 0.05, 4: 0.4, 5: 0.05, 6: 0.05}
    # One model forecast thinner clouds on the sunny days, the other 100 % always.
    good = _days_of_rows({d: (60.0 if m > 0.1 else 100.0, m) for d, m in made.items()}, VAR_CLOUD)
    blind = _days_of_rows({d: (100.0, m) for d, m in made.items()}, VAR_CLOUD)
    good_error, baseline, days = skill(good, VAR_CLOUD)
    blind_error, _, _ = skill(blind, VAR_CLOUD)
    assert days == 6
    assert good_error < blind_error
    assert good_error < baseline


def test_skill_needs_a_few_days() -> None:
    assert skill(_days_of_rows({1: (50.0, 0.2), 2: (90.0, 0.1)}, VAR_CLOUD), VAR_CLOUD) == (None, None, 2)


def test_sunlight_model() -> None:
    rows = [(0.2, watts, 2.0 * watts / 1000, 1.0) for watts in (50, 100, 150, 200, 250, 300, 350)]
    model = fit_sunlight(rows)
    assert model.factor == pytest.approx(2.0)
    assert model.expected(0.2, 400) == pytest.approx(0.8)
    assert fit_sunlight(rows[:2]) is None


def _forecast(start: datetime) -> Forecast:
    hourly = tuple((start + h * HOUR, 5.0) for h in range(24))
    return Forecast(5.0, 24, start, hourly)


def test_coming_day_after_solar() -> None:
    start = datetime(2026, 12, 7, 0, 0, tzinfo=UTC)
    heat_yield = HeatYield(per_unit={SOURCE_AC: 15.0, SOURCE_BOILER: 50.0}, free=24.0)
    heat_yield.recent = [DaySummary(date(2026, 12, 6), 5.0, 19.0, 336.0, {})]
    prices = {SOURCE_AC: 0.3, SOURCE_BOILER: 1.5}
    # 1 kWh of sun at noon.
    solar = SolarOutlook(coming=((start + 12 * HOUR, 1.0),))
    result = coming_day(heat_yield, _forecast(start), prices, solar)
    # (19 - 5) × 24 = 336 degree-hours, 24 free: 312 to buy = 20.8 kWh of AC.
    assert result["fuel_if_only"][SOURCE_AC] == pytest.approx(20.8)
    assert result["cost_if_only"][SOURCE_AC] == pytest.approx(6.24)
    # The AC uses 20.8/24 kWh that hour, less than the sun makes.
    assert result["solar_covers"][SOURCE_AC] == pytest.approx(20.8 / 24, abs=0.01)
    assert result["cost_if_only_after_solar"][SOURCE_AC] == pytest.approx((20.8 - 20.8 / 24) * 0.3, abs=0.01)
    assert SOURCE_BOILER not in result["cost_if_only_after_solar"]


def test_simulate_takes_the_sun_off_the_ac() -> None:
    start = datetime(2026, 12, 7, 0, 0, tzinfo=UTC)
    rooms = [RoomShare("living", 1.0, "ac")]
    yields = {SOURCE_AC: 15.0, SOURCE_BOILER: 50.0}
    prices = {SOURCE_AC: 0.3, SOURCE_BOILER: 1.5}
    plain = simulate(_forecast(start), 19.0, yields, 24.0, prices, rooms, {})
    sunny = simulate(_forecast(start), 19.0, yields, 24.0, prices, rooms, {}, {start + 12 * HOUR: 0.5})
    assert sunny["solar_kwh"] == pytest.approx(0.5)
    assert sunny["ac_if_bought"] == plain["ac"]
    assert sunny["ac"] == pytest.approx(plain["ac"] - 0.15, abs=0.01)


class _Reader:
    """Statistics per entity, and an archive of past forecasts."""

    def __init__(self, statistics, archive) -> None:
        self._statistics = statistics
        self._archive = archive

    async def statistics(self, entity_id, start, end, statistic):
        return {h: v for h, v in self._statistics.get(entity_id, {}).items() if start <= h < end}

    async def states(self, entity_id, start, end, statistic):
        return {}

    async def past_forecast(self, source, variable, start, end):
        return {h: v for h, v in self._archive.get((source, variable), {}).items() if start <= h < end}


async def test_async_solar_picks_the_forecast_that_predicts_best(hass, monkeypatch) -> None:
    from homeassistant.helpers import entity_registry as er
    from homeassistant.util import dt as dt_util

    from custom_components.cozynomics.history import TrustPolicy
    from custom_components.cozynomics.solar import async_solar

    monkeypatch.setattr("custom_components.cozynomics.forecast_record.Store", _FakeStore)
    hass.config.latitude, hass.config.longitude = LAT, LON
    hass.states.async_set("sensor.pv_power", "0", {"unit_of_measurement": "W"})
    general = {"solar_entities": ["sensor.pv_power"], "solar_forecast_models": ["ecmwf_ifs025", "knmi_seamless"]}
    for model in ("ecmwf_ifs025", "knmi_seamless"):
        for variable in (VAR_CLOUD, VAR_SUN):
            er.async_get(hass).async_get_or_create(
                "sensor", "cozynomics", ForecastSeries(model, variable).unique_id
            )

    now = datetime(2026, 12, 8, 0, 0, tzinfo=UTC)
    power, archive = {}, {}
    sunny = {1, 4}
    for day in range(1, 8):
        for hour in range(24):
            start = datetime(2026, 12, day, hour, 0, tzinfo=UTC)
            sky = clear_sky(start, LAT, LON)
            power[start] = 1000 * sky * (2.0 if day in sunny else 0.3)
            # ECMWF saw the sunny days coming; KNMI said overcast every day.
            archive.setdefault(("ecmwf_ifs025", VAR_CLOUD), {})[start] = 40.0 if day in sunny else 100.0
            archive.setdefault(("knmi_seamless", VAR_CLOUD), {})[start] = 100.0
            archive.setdefault(("ecmwf_ifs025", VAR_SUN), {})[start] = 100.0
            archive.setdefault(("knmi_seamless", VAR_SUN), {})[start] = 100.0
    expected = ExpectedWeather(hass)
    tomorrow = [(now + h * HOUR, 40.0) for h in range(24)]
    expected.record(ForecastSeries("ecmwf_ifs025", VAR_CLOUD), tomorrow, now)
    policy = TrustPolicy.from_general({"data_trusted_from": "2026-11-01", "learning_days": 0})
    monkeypatch.setattr(dt_util, "utcnow", lambda: now)
    result = await async_solar(
        hass,
        policy,
        general,
        {},
        expected,
        now=now,
        reader=_Reader({"sensor.pv_power": power}, archive),
    )
    assert result.best is not None
    assert result.best.series == ForecastSeries("ecmwf_ifs025", VAR_CLOUD)
    knmi = next(f for f in result.fits if f.series == ForecastSeries("knmi_seamless", VAR_CLOUD))
    assert result.best.error < knmi.error
    # Tomorrow is forecast like the sunny days: about their production.
    sunny_day = sum(1000 * clear_sky(now + h * HOUR, LAT, LON) * 2.0 for h in range(24)) / 1000
    assert sum(v for _, v in result.coming) == pytest.approx(sunny_day, rel=0.25)
    assert result.as_dict()["forecasts"][0]["label"] == "ECMWF clouds"
