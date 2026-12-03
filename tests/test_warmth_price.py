"""What a degree-hour of warmth costs from each source, as the sidebar shows it."""

from __future__ import annotations

import pytest

from custom_components.cozynomics.const import SOURCE_AC, SOURCE_BOILER, SOURCE_HEATER
from custom_components.cozynomics.cost import GAS_KWH_PER_M3, warmth_prices
from custom_components.cozynomics.heat_yield import HeatYield

PRICES = {SOURCE_BOILER: 1.55, SOURCE_AC: 0.28, SOURCE_HEATER: 0.28}


def test_nothing_measured_no_price() -> None:
    warmth = warmth_prices(PRICES, None)
    assert all(w == {"price": None, "basis": None} for w in warmth.values())


def test_measured_sources_cost_fuel_over_yield() -> None:
    # A m³ of gas bought 44 degree-hours, a kWh in the AC 15.
    warmth = warmth_prices(PRICES, HeatYield(per_unit={SOURCE_BOILER: 44.0, SOURCE_AC: 15.0}))
    assert warmth[SOURCE_BOILER] == {"price": pytest.approx(1.55 / 44.0), "basis": "measured"}
    assert warmth[SOURCE_AC] == {"price": pytest.approx(0.28 / 15.0), "basis": "measured"}


def test_unmeasured_source_estimated_from_a_measured_one() -> None:
    warmth = warmth_prices(
        PRICES, HeatYield(per_unit={SOURCE_BOILER: 44.0}, days_used={SOURCE_BOILER: 20.0})
    )
    # The AC's estimated COP 3 against the boiler's estimated 9.77 x 0.9.
    ac_yield = 44.0 * 3.0 / (GAS_KWH_PER_M3 * 0.9)
    assert warmth[SOURCE_AC] == {"price": pytest.approx(0.28 / ac_yield), "basis": "estimated"}
    assert warmth[SOURCE_HEATER]["basis"] == "estimated"


def test_no_fuel_price_no_warmth_price() -> None:
    warmth = warmth_prices({}, HeatYield(per_unit={SOURCE_BOILER: 44.0}))
    assert warmth[SOURCE_BOILER] == {"price": None, "basis": "measured"}
