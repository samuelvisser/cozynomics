"""Measuring what each heat source delivers per unit of fuel (heat_yield.py)."""

from __future__ import annotations

import random
from datetime import datetime, timedelta
from unittest.mock import MagicMock

import pytest
from homeassistant.util import dt as dt_util

from custom_components.cozynomics.cost import cheapest, measured_heat_prices
from custom_components.cozynomics.heat_yield import (
    MIN_DAYS,
    FuelInput,
    HeatInputs,
    HeatYield,
    async_measure,
    heat_inputs,
)
from custom_components.cozynomics.history import TrustPolicy
from custom_components.cozynomics.samples import Statistic

GAS = "sensor.gas_use_space_heating"
AC_POWER = "sensor.outdoor_unit_ac_input_power"
INSIDE = "sensor.living_room_temperature"
OUTSIDE = "sensor.outside_temperature"

# The house (0.2 kW per degree of difference): one m³ of gas buys 44
# degree-hours, one kWh of AC electricity 15, and the sun and the people
# give 40 a day.
PER_M3, PER_KWH, FREE = 44.0, 15.0, 40.0

INPUTS = HeatInputs(
    indoor=((INSIDE, 1.0),),
    outdoor=OUTSIDE,
    outdoor_substitutes=(),
    fuels=(
        FuelInput("boiler", GAS, Statistic.CHANGE),
        FuelInput("ac", AC_POWER, Statistic.MEAN, per_hour=1 / 1000),
    ),
)


class FakeReader:
    """Hourly series from a dict, as the recorder's statistics would be."""

    def __init__(self, series: dict[str, dict[datetime, float]]) -> None:
        self.series = series

    async def statistics(self, entity_id, start, end, statistic):
        return {h: v for h, v in self.series.get(entity_id, {}).items() if start <= h < end}

    async def states(self, entity_id, start, end, statistic):
        return {}


def _house(days: int, *, burst: bool = False, seed: int = 1, together: bool = False):
    """`days` of hourly data for the house above. With `burst`, the boiler
    burns all of a day's gas in two hours, and the warmth spreads over the
    day (radiator water and walls keep giving it off)."""
    rng = random.Random(seed)
    end = dt_util.start_of_local_day(dt_util.now().date())
    start = end - timedelta(days=days)
    series: dict[str, dict[datetime, float]] = {GAS: {}, AC_POWER: {}, INSIDE: {}, OUTSIDE: {}}
    for day in range(days):
        gas = rng.uniform(0, 6)
        ac = gas * 2 if together else rng.uniform(0, 15)
        outside = rng.uniform(0, 10)
        inside = outside + (PER_M3 * gas + PER_KWH * ac + FREE) / 24
        for hour in range(24):
            moment = dt_util.as_utc(start + timedelta(days=day, hours=hour))
            series[GAS][moment] = (gas / 2 if hour in (6, 7) else 0.0) if burst else gas / 24
            series[AC_POWER][moment] = ac / 24 * 1000
            series[INSIDE][moment] = inside
            series[OUTSIDE][moment] = outside
    return series, end


async def _measure(series, end) -> HeatYield:
    policy = TrustPolicy(trusted_from=end - timedelta(days=365))
    return await async_measure(MagicMock(), policy, INPUTS, now=end, reader=FakeReader(series))


async def test_it_measures_what_each_source_bought() -> None:
    measured = await _measure(*_house(30))

    assert measured.get("boiler") == pytest.approx(PER_M3, rel=0.01)
    assert measured.get("ac") == pytest.approx(PER_KWH, rel=0.01)
    assert measured.free == pytest.approx(FREE, abs=0.5)
    assert measured.trusted_days == 30
    assert measured.reason is None


async def test_heat_given_off_after_the_boiler_stops_counts() -> None:
    """The boiler burns its gas in a burst; the room keeps warming from the
    water after. Whole days are compared, so all that warmth is the gas's."""
    measured = await _measure(*_house(30, burst=True))

    assert measured.get("boiler") == pytest.approx(PER_M3, rel=0.01)


async def test_too_few_days_keep_the_estimates() -> None:
    measured = await _measure(*_house(int(MIN_DAYS) - 4))

    assert measured.per_unit == {}
    assert "heating days" in (measured.reason or "")


async def test_sources_always_used_together_cant_be_told_apart() -> None:
    measured = await _measure(*_house(30, together=True))

    assert measured.per_unit == {}
    assert measured.reason


def test_what_is_measured_comes_from_the_configuration() -> None:
    config = {
        "general": {"outside_temp_entity": OUTSIDE, "gas_heating_entity": GAS, "gas_usage_entity": "sensor.gas"},
        "boiler": {"enabled": True},
        "rooms": [
            {"id": "living", "current_temp_entity": INSIDE, "volume": 60.0},
            {"id": "hall"},
        ],
        "compressor_groups": [{"id": "outdoor", "power_entity": AC_POWER}, {"id": "implicit"}],
    }
    inputs = heat_inputs(config)
    assert inputs is not None
    assert inputs.indoor == ((INSIDE, 60.0),)
    assert [f.entity_id for f in inputs.fuels] == [GAS, AC_POWER]
    assert inputs.sources == ["ac", "boiler"]

    config["general"]["gas_heating_entity"] = None  # falls back to the gas meter
    assert heat_inputs(config).fuels[0].entity_id == "sensor.gas"
    config["general"]["outside_temp_entity"] = None
    assert heat_inputs(config) is None  # nothing to measure against


def test_measured_prices_decide_once_every_source_has_one() -> None:
    general = {
        "gas_price_source": "static", "gas_static_price": 1.40,
        "electricity_price_source": "static", "electricity_static_price": 0.30,
    }
    measured = measured_heat_prices(
        MagicMock(), general, HeatYield(per_unit={"boiler": 8.0, "ac": 3.0})
    )
    assert measured["boiler"] == pytest.approx(1.40 / 8)  # € per degree-hour
    assert measured["ac"] == pytest.approx(0.30 / 3)

    estimates = {"boiler": 0.10, "ac": 0.20, "heater": 0.05}
    # Both measured: the measurement decides, whatever the estimates say.
    assert cheapest(estimates, ["ac", "boiler"], measured) == "ac"
    # The heater has no measurement: never mix the two, use the estimates.
    assert cheapest(estimates, ["ac", "heater"], measured) == "heater"


async def test_the_coming_day_comes_from_the_price_forecast(hass) -> None:
    """A dynamic price sensor's forecast decides, not this hour's price."""
    from custom_components.cozynomics.cost import ac_cost_ratio, price_outlook

    now = dt_util.utcnow().replace(minute=0, second=0, microsecond=0)
    hass.states.async_set(
        "sensor.electricity_price",
        "0.50",
        {"raw_today": [
            {"start": (now + timedelta(hours=h)).isoformat(), "value": 0.10 if h else 0.50}
            for h in range(24)
        ]},
    )
    general = {
        "electricity_price_source": "entity", "electricity_price_entity": "sensor.electricity_price",
        "gas_price_source": "static", "gas_static_price": 1.40,
    }
    assert price_outlook(hass, general, "electricity", now) == pytest.approx((0.50 + 23 * 0.10) / 24)
    assert price_outlook(hass, general, "gas", now) == 1.40

    ratio, basis = ac_cost_ratio(hass, general, HeatYield(per_unit={"boiler": 44.0, "ac": 15.0}))
    assert basis == "measured"
    assert ratio == pytest.approx((0.1167 / 15) / (1.40 / 44), rel=0.01)
