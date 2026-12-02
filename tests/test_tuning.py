"""Preferences on the CozyNomics page, and their preview (tuning.py, projection.py)."""

from __future__ import annotations

from datetime import date, timedelta
from unittest.mock import MagicMock

import pytest
from homeassistant.util import dt as dt_util

from custom_components.cozynomics.heat_yield import DaySummary, HeatYield
from custom_components.cozynomics.projection import (
    Forecast,
    HouseShares,
    effective_yields,
    preview,
)
from custom_components.cozynomics.tuning import SETTINGS, defaults, validate

GENERAL = {
    "electricity_price_source": "static", "electricity_static_price": 0.30,
    "gas_price_source": "static", "gas_static_price": 1.40,
}
ROOMS = [
    {"id": "living", "ac_entities": ["climate.ac"], "radiator_entities": ["climate.valve"], "volume": 60},
    {"id": "bath", "radiator_entities": ["climate.bath"], "volume": 20},
    {"id": "office", "ac_entities": ["climate.ac2"], "volume": 20},
]


def _forecast(outside: float = 5.0) -> Forecast:
    now = dt_util.utcnow().replace(minute=0, second=0, microsecond=0)
    return Forecast(outside, 24, now, tuple((now + timedelta(hours=h), outside) for h in range(24)))


def _measured() -> HeatYield:
    return HeatYield(
        per_unit={"boiler": 44.0, "ac": 15.0},
        free=48.0,
        recent=[DaySummary(date(2026, 12, 1), 5.0, 20.0, 360.0, {"boiler": 4.0, "ac": 10.0})],
    )


def test_settings_are_preferences_within_range() -> None:
    assert all(s.minimum <= s.default <= s.maximum for s in SETTINGS)
    assert validate({"radiator_value": 500, "nonsense": 1}) == {**defaults(), "radiator_value": 100.0}
    assert validate({"radiator_value": "x"}) == defaults()


def test_house_shares_by_volume() -> None:
    shares = HouseShares.from_rooms(ROOMS)
    assert (shares.both, shares.radiator_only, shares.ac_only) == (0.6, 0.2, 0.2)


def test_the_preview_shows_what_a_preference_costs() -> None:
    config = {"general": GENERAL, "rooms": ROOMS}
    result = preview(
        MagicMock(), config, _measured(), _forecast(),
        current={"radiator_value": 0.0}, proposed={"radiator_value": 50.0},
    )
    assert result["available"] and result["basis"] == "measured"
    now, then = result["current"], result["proposed"]
    # AC heat 0.02 €/degree-hour, gas 0.0318: 63 %. Valued 50 % up: 94 %.
    assert now["ratio"] == pytest.approx((0.30 / 15) / (1.40 / 44), abs=0.001)
    assert (now["radiator_base"], then["radiator_base"]) == (25.0, 85.0)
    # 15 °C x 24 h = 360 degree-hours, 48 free: 13 an hour to buy.
    assert len(now["cost"]) == 24 and now["cost"][-1] == pytest.approx(now["total"], abs=0.01)
    assert then["total"] > now["total"]  # radiator warmth costs money
    assert then["gas_share"] == pytest.approx(0.2 + 0.6 * 0.85)


def test_until_measured_the_estimates_stand_in() -> None:
    partly = HeatYield(per_unit={"boiler": 44.0}, recent=_measured().recent)
    yields, free, basis = effective_yields(partly)
    assert basis == "estimated" and free == 0
    # The house's meters scale the fixed efficiencies: 4 m³ x 8.79 + 10 kWh x 3 over 360.
    per_degree_hour = (4 * 9.77 * 0.9 + 10 * 3) / 360
    assert yields["boiler"] == pytest.approx(9.77 * 0.9 / per_degree_hour)
    assert effective_yields(HeatYield()) is None

    result = preview(MagicMock(), {"general": GENERAL, "rooms": ROOMS}, partly, None, {}, {})
    assert result == {"available": False, "reason": "no weather forecast yet"}
