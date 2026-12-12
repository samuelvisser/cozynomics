"""Preferences on the CozyNomics page, and their preview (tuning.py, projection.py)."""

from __future__ import annotations

from datetime import date, timedelta
from unittest.mock import MagicMock

import pytest
from homeassistant.util import dt as dt_util

from custom_components.cozynomics.heat_yield import DaySummary, HeatYield
from custom_components.cozynomics.projection import (
    Forecast,
    effective_yields,
    preview,
    room_shares,
)
from custom_components.cozynomics.tuning import (
    SETTINGS,
    defaults,
    resolve,
    validate,
    validate_rooms,
)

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
        measured={"boiler": 1.0, "ac": 1.0},
    )


def test_settings_are_preferences_within_range() -> None:
    assert all(s.minimum <= s.default <= s.maximum for s in SETTINGS)
    assert defaults()["radiator_value"] == 0  # pure cost unless you say otherwise
    assert validate({"radiator_value": 500, "nonsense": 1}) == {**defaults(), "radiator_value": 200.0}
    assert validate({"radiator_value": "x"}) == defaults()


def test_a_room_has_its_own_value_or_follows_the_house() -> None:
    rooms = validate_rooms({"living": {"radiator_value": 60}, "bedroom": {"radiator_value": 20}})
    rooms = validate_rooms({"bedroom": {"radiator_value": None}}, rooms)  # back to the house
    assert rooms == {"living": {"radiator_value": 60.0}}
    tuning = {"house": {"radiator_value": 10.0}, "rooms": rooms}
    assert resolve(tuning, "radiator_value", "living") == 60
    assert resolve(tuning, "radiator_value", "bedroom") == 10


def test_room_shares_by_volume() -> None:
    shares = {r.room_id: (r.share, r.kind) for r in room_shares(ROOMS)}
    assert shares == {"living": (0.6, "both"), "bath": (0.2, "radiator"), "office": (0.2, "ac")}


def test_the_preview_shows_what_a_preference_costs() -> None:
    config = {"general": GENERAL, "rooms": ROOMS}
    result = preview(
        MagicMock(), config, _measured(), _forecast(),
        current={"house": {"radiator_value": 0.0}, "rooms": {}},
        proposed={"house": {"radiator_value": 0.0}, "rooms": {"living": {"radiator_value": 60.0}}},
    )
    assert result["available"] and result["basis"] == "measured"
    now, then = result["current"], result["proposed"]
    # AC heat 0.02 €/degree-hour, gas 0.0318: 63 %, so gas heat costs 59 % more.
    assert now["ratio"] == pytest.approx((0.30 / 15) / (1.40 / 44), abs=0.001)
    # 59 % is past the 10 % mixing range: shut. Worth 60 % more as well:
    # 1 - 59/70 = 16 %, rounded up to the smallest opening, 20 %.
    assert now["radiator_bases"] == {"living": 0.0}
    assert then["radiator_bases"] == {"living": 20.0}
    assert len(now["cost"]) == 24 and now["cost"][-1] == pytest.approx(now["total"], abs=0.01)
    assert then["total"] > now["total"]  # radiator warmth costs money
    assert then["gas_share"] == pytest.approx(0.2 + 0.6 * 0.2)


def test_until_measured_the_estimates_stand_in() -> None:
    from custom_components.cozynomics.heat_yield import heat_inputs, prior_yield

    start = prior_yield(heat_inputs({"rooms": ROOMS}, measuring=False))
    start.recent = _measured().recent
    yields, free, basis = effective_yields(start)
    assert basis == "estimated" and free == 0
    # The textbook: 44 degree-hours of the house per m³, 15 per kWh.
    assert yields["boiler"] == pytest.approx(44.0, rel=0.01)
    assert yields["ac"] == pytest.approx(15.0, rel=0.01)
    assert effective_yields(HeatYield()) is None

    result = preview(MagicMock(), {"general": GENERAL, "rooms": ROOMS}, start, None, {}, {})
    assert result == {"available": False, "reason": "no weather forecast yet"}
