"""Measuring what each heat channel delivers per room (heat_yield.py)."""

from __future__ import annotations

import random
from datetime import datetime, timedelta
from unittest.mock import MagicMock

import pytest
from homeassistant.util import dt as dt_util

from custom_components.cozynomics.channels import BY_KEY, meter_entity_id
from custom_components.cozynomics.heat_yield import (
    REST,
    HeatYield,
    RoomFit,
    async_measure,
    heat_inputs,
    prior_yield,
)
from custom_components.cozynomics.history import TrustPolicy

OUTSIDE = "sensor.outside_temperature"
GAS = "sensor.gas_use_space_heating"
LIVING_T = "sensor.living_temperature"
BED_T = "sensor.bedroom_temperature"

# The living room: one m³ of gas buys it 60 degree-hours, one kWh in its AC
# 25; 30 % of the bedroom's warmth comes through the wall; the sun and the
# people give it 100 a day. The bedroom: one kWh in its AC buys 40, 20 % of
# the living room's warmth reaches it, and it gets 80 free.
GAS_A, AC_A, K_A, FREE_A = 60.0, 25.0, 0.3, 100.0
AC_B, K_B, FREE_B = 40.0, 0.2, 80.0


def _meter(room: str, key: str) -> str:
    return meter_entity_id("cozynomics", room, BY_KEY[key])


def _config(**bedroom) -> dict:
    return {
        "general": {"outside_temp_entity": OUTSIDE, "gas_heating_entity": GAS},
        "boiler": {"enabled": True},
        "rooms": [
            {
                "id": "living", "current_temp_entity": LIVING_T, "volume": 75.0,
                "radiator_entities": ["climate.living_valve"], "ac_unit_ids": ["living_ac"],
                "neighbours": ["bedroom"],
            },
            {
                "id": "bedroom", "current_temp_entity": BED_T, "volume": 25.0,
                "ac_unit_ids": ["bed_ac"], "neighbours": ["living"], **bedroom,
            },
        ],
        "compressor_groups": [{"id": "outdoor", "can_heat": True, "can_cool": True}],
        "ac_units": [
            {"id": "living_ac", "group_id": "outdoor", "climate_entity": "climate.living_ac"},
            {"id": "bed_ac", "group_id": "outdoor", "climate_entity": "climate.bed_ac"},
        ],
    }


class FakeReader:
    """Hourly series from a dict, as the recorder's statistics would be."""

    def __init__(self, series: dict[str, dict[datetime, float]]) -> None:
        self.series = series

    async def statistics(self, entity_id, start, end, statistic):
        return {h: v for h, v in self.series.get(entity_id, {}).items() if start <= h < end}

    async def states(self, entity_id, start, end, statistic):
        return {}


def _house(days: int, *, seed: int = 1, together: bool = False, cooling: bool = False):
    rng = random.Random(seed)
    end = dt_util.start_of_local_day(dt_util.now().date())
    start = end - timedelta(days=days)
    names = [OUTSIDE, LIVING_T, BED_T, _meter("living", "boiler_heat"), _meter("living", "ac_heat"),
             _meter("bedroom", "ac_heat"), _meter("living", "ac_cool"), _meter("bedroom", "ac_cool")]
    series: dict[str, dict[datetime, float]] = {n: {} for n in names}
    for day in range(days):
        gas = rng.uniform(0, 4)
        ac_a = gas * 3 if together else rng.uniform(0, 10)
        ac_b = rng.uniform(0, 6)
        if cooling:
            outside = rng.uniform(22, 30)
            # Degree-hours of cooling: how far below outside the rooms stay.
            raw_a, raw_b = AC_A * ac_a + FREE_A * -1, AC_B * ac_b + FREE_B * -1
        else:
            outside = rng.uniform(-2, 10)
            raw_a, raw_b = GAS_A * gas + AC_A * ac_a + FREE_A, AC_B * ac_b + FREE_B
        dh_a = (raw_a + K_A * raw_b) / (1 - K_A * K_B)
        dh_b = raw_b + K_B * dh_a
        sign = -1 if cooling else 1
        for hour in range(24):
            moment = dt_util.as_utc(start + timedelta(days=day, hours=hour))
            series[OUTSIDE][moment] = outside
            series[LIVING_T][moment] = outside + sign * dh_a / 24
            series[BED_T][moment] = outside + sign * dh_b / 24
            series[_meter("living", "boiler_heat")][moment] = 0.0 if cooling else gas / 24
            series[_meter("living", "ac_heat")][moment] = 0.0 if cooling else ac_a / 24
            series[_meter("bedroom", "ac_heat")][moment] = 0.0 if cooling else ac_b / 24
            series[_meter("living", "ac_cool")][moment] = ac_a / 24 if cooling else 0.0
            series[_meter("bedroom", "ac_cool")][moment] = ac_b / 24 if cooling else 0.0
    return series, end


async def _measure(series, end, config=None, *, trusted_days: int = 365) -> HeatYield:
    policy = TrustPolicy(trusted_from=end - timedelta(days=trusted_days), learning_period=timedelta(days=30))
    inputs = heat_inputs(config or _config())
    return await async_measure(MagicMock(), policy, inputs, now=end, reader=FakeReader(series))


async def test_it_measures_each_room_and_its_neighbour() -> None:
    measured = await _measure(*_house(60))

    living, bedroom = measured.room("living"), measured.room("bedroom")
    assert living.per_unit["boiler_heat"] == pytest.approx(GAS_A, rel=0.03)
    assert living.per_unit["ac_heat"] == pytest.approx(AC_A, rel=0.03)
    assert living.coupling["bedroom"] == pytest.approx(K_A, abs=0.02)
    assert living.free == pytest.approx(FREE_A, abs=2)
    assert bedroom.per_unit["ac_heat"] == pytest.approx(AC_B, rel=0.03)
    assert bedroom.coupling["living"] == pytest.approx(K_B, abs=0.02)
    assert living.measured["ac_heat"] > 0.95


async def test_cooling_is_measured_on_warm_days() -> None:
    measured = await _measure(*_house(60, cooling=True))

    assert measured.room("bedroom", "cool").per_unit["ac_cool"] == pytest.approx(AC_B, rel=0.03)
    # No heating days: heating stays on the estimate.
    assert measured.room("bedroom").measured["ac_heat"] == 0.0


async def test_without_days_every_room_starts_from_the_estimates() -> None:
    inputs = heat_inputs(_config())
    start = prior_yield(inputs)

    living = start.room("living")
    # 44 degree-hours of the whole house per m³, the living room 3/4 of it,
    # 30 % of its warmth assumed to come from next door.
    assert living.per_unit["boiler_heat"] == pytest.approx(44.0 * 100 / 75 * 0.7, rel=0.01)
    assert living.measured == {}
    # The house per degree-hour is what the estimates say, whatever the split.
    assert start.house_price("boiler_heat", 1.55) == pytest.approx(1.55 / 44.0, rel=0.01)
    assert start.house_price("ac_heat", 0.28) == pytest.approx(0.28 / 15.0, rel=0.01)
    assert start.get("boiler") == pytest.approx(44.0, rel=0.01)


async def test_sources_always_used_together_stay_near_the_estimates() -> None:
    measured = await _measure(*_house(60, together=True))

    living = measured.room("living")
    estimate = prior_yield(heat_inputs(_config())).room("living")
    # Together they still explain the room's warmth...
    together = living.per_unit["boiler_heat"] + 3 * living.per_unit["ac_heat"]
    assert together == pytest.approx(GAS_A + 3 * AC_A, rel=0.05)
    # ...and the split between them follows the estimates' ratio.
    ratio = living.per_unit["ac_heat"] / living.per_unit["boiler_heat"]
    assert ratio == pytest.approx(
        estimate.per_unit["ac_heat"] / estimate.per_unit["boiler_heat"], rel=0.2
    )


async def test_a_few_new_days_lean_on_the_estimate() -> None:
    measured = await _measure(*_house(3), trusted_days=3)

    share = measured.room("bedroom").measured["ac_heat"]
    assert 0 < share < 0.6


def test_what_is_measured_comes_from_the_configuration() -> None:
    config = _config(ac_energy_history_entity="sensor.ac_bedroom_energy", radiator_history="off")
    config["rooms"][1]["radiator_entities"] = ["climate.bed_valve"]
    inputs = heat_inputs(config)
    rooms = {r.room_id: r for r in inputs.rooms}

    bedroom = rooms["bedroom"]
    requests = {c.key: c.request for c in bedroom.channels}
    assert set(requests) == {"boiler_heat", "ac_heat", "ac_cool"}
    assert requests["ac_heat"].substitutes == ("sensor.ac_bedroom_energy",)
    assert requests["boiler_heat"].assumed == 0.0
    assert [n.name for n in bedroom.neighbours] == ["living"]

    del config["rooms"][0]["neighbours"]
    assert [n.name for n in {r.room_id: r for r in heat_inputs(config).rooms}["living"].neighbours] == [REST]

    config["general"]["outside_temp_entity"] = None
    assert heat_inputs(config) is None  # nothing to measure against


def test_a_room_price_includes_what_its_neighbours_give() -> None:
    fit = RoomFit("heat", per_unit={"ac_heat": 20.0}, coupling={"hall": 0.25})
    # 0.30 € per kWh over 20 degree-hours, of which the room itself pays 75 %.
    assert fit.price("ac_heat", 0.30) == pytest.approx(0.30 / 20 * 0.75)
    assert fit.price("boiler_heat", 1.5) is None
    assert fit.price("ac_heat", None) is None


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

    start = prior_yield(heat_inputs(_config()))
    ratio, basis = ac_cost_ratio(hass, general, start)
    assert basis == "estimated"
    assert ratio == pytest.approx((0.1167 / 15) / (1.40 / 44), rel=0.03)
    # A room on its own estimates comes to the same.
    room_ratio, _ = ac_cost_ratio(hass, general, start, "living")
    assert room_ratio == pytest.approx(ratio, rel=0.01)


def test_floors_and_ceilings_start_out_passing_little() -> None:
    config = _config()
    config["rooms"][1]["neighbours"] = []
    config["rooms"][1]["neighbours_above_below"] = ["living"]
    inputs = heat_inputs(config)
    start = prior_yield(inputs)

    living, bedroom = start.room("living"), start.room("bedroom")
    assert living.coupling == {"bedroom": pytest.approx(0.3)}
    assert bedroom.coupling == {"living": pytest.approx(0.02)}
    rooms = {r.room_id: r for r in inputs.rooms}
    assert [n.connection for n in rooms["bedroom"].neighbours] == ["above_below"]
