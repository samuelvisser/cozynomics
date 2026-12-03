"""What a kWh of heat costs from each source, as the sidebar shows it."""

from __future__ import annotations

import pytest

from custom_components.cozynomics.const import SOURCE_AC, SOURCE_BOILER, SOURCE_HEATER
from custom_components.cozynomics.cost import GAS_KWH_PER_M3, heat_per_kwh
from custom_components.cozynomics.heat_yield import HeatYield

PRICES = {SOURCE_BOILER: 1.55, SOURCE_AC: 0.28, SOURCE_HEATER: 0.28}


def test_estimated_until_measured() -> None:
    heat = heat_per_kwh(PRICES, None)
    assert heat[SOURCE_BOILER]["price"] == pytest.approx(1.55 / (GAS_KWH_PER_M3 * 0.9))
    assert heat[SOURCE_AC]["price"] == pytest.approx(0.28 / 3)
    assert heat[SOURCE_HEATER]["price"] == pytest.approx(0.28)
    assert {h["basis"] for h in heat.values()} == {"estimated"}


def test_measured_yield_is_anchored_on_the_boiler() -> None:
    # A m³ of gas bought 100 degree-hours, a kWh of electricity in the AC 30:
    # the boiler's 8.79 kWh of heat per m³ make 0.0879 kWh per degree-hour,
    # so the AC delivered 2.64 kWh of heat per kWh: a measured COP of 2.64.
    heat = heat_per_kwh(PRICES, HeatYield(per_unit={SOURCE_BOILER: 100.0, SOURCE_AC: 30.0}))
    cop = 30.0 * GAS_KWH_PER_M3 * 0.9 / 100.0
    assert heat[SOURCE_AC]["efficiency"] == pytest.approx(cop)
    assert heat[SOURCE_AC]["price"] == pytest.approx(0.28 / cop)
    assert heat[SOURCE_AC]["basis"] == "measured"
    # The boiler is the yardstick, so it stays on its assumption.
    assert heat[SOURCE_BOILER]["basis"] == "estimated"
    assert heat[SOURCE_BOILER]["efficiency"] == pytest.approx(0.9)
    # The ratio between the two matches the measured comparison.
    measured_ratio = (0.28 / 30.0) / (1.55 / 100.0)
    assert heat[SOURCE_AC]["price"] / heat[SOURCE_BOILER]["price"] == pytest.approx(measured_ratio)


def test_no_anchor_no_measured_kwh() -> None:
    heat = heat_per_kwh(PRICES, HeatYield(per_unit={SOURCE_AC: 30.0}))
    assert heat[SOURCE_AC]["basis"] == "estimated"
    assert heat[SOURCE_AC]["efficiency"] == pytest.approx(3.0)


def test_no_fuel_price_no_heat_price() -> None:
    heat = heat_per_kwh({SOURCE_BOILER: None}, None)
    assert heat[SOURCE_BOILER]["price"] is None
    assert heat[SOURCE_AC]["price"] is None
