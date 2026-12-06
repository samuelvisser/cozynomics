"""Solar: matching production to electric heat, the sun, and the cloud model."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

from custom_components.cozynomics.const import SOURCE_AC, SOURCE_BOILER, SOURCE_HEATER
from custom_components.cozynomics.heat_yield import DaySummary, HeatYield
from custom_components.cozynomics.projection import Forecast, coming_day, day_cost, simulate
from custom_components.cozynomics.projection import RoomShare
from custom_components.cozynomics.solar import (
    CLOUD_BANDS,
    ExpectedCloud,
    SolarOutlook,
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


def test_expected_cloud_keeps_the_forecast_made_half_a_day_ahead(monkeypatch) -> None:
    monkeypatch.setattr("custom_components.cozynomics.solar.Store", _FakeStore)
    kept = ExpectedCloud(None)
    hour = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
    kept.record([(hour, 80.0)], hour - timedelta(hours=20))
    assert kept.at(hour + timedelta(minutes=30)) == (20.0, 80.0)
    kept.record([(hour, 60.0)], hour - timedelta(hours=11))
    assert kept.at(hour) == (11.0, 60.0)
    # A later forecast, further from half a day ahead, doesn't replace it.
    kept.record([(hour, 10.0)], hour - timedelta(hours=1))
    assert kept.at(hour) == (11.0, 60.0)
    # Past hours aren't forecasts.
    kept.record([(hour, 0.0)], hour + HOUR)
    assert kept.at(hour) == (11.0, 60.0)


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
