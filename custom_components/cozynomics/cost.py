"""What a kWh of heat costs from each source, right now.

The groundwork for the cost model: every source turns a priced fuel into
heat with some efficiency, and the cheapest heat wins.

    boiler:  gas price / (kWh per m³ × boiler efficiency)
    AC:      electricity price / COP
    heater:  electricity price / 1   (resistive heating, a COP of 1)

The AC's COP is a fixed estimate until CozyNomics learns it from history
(step 6); the boiler's efficiency likewise. A source whose fuel has no
price returns None: unknown, never "free".
"""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant

from .const import (
    PRICE_SOURCE_ENTITY,
    PRICE_SOURCE_STATIC,
    SOURCE_AC,
    SOURCE_BOILER,
    SOURCE_HEATER,
)

# Natural gas in the Netherlands (Groningen equivalent, 35.17 MJ/m³).
GAS_KWH_PER_M3 = 9.77
DEFAULT_BOILER_EFFICIENCY = 0.9
DEFAULT_AC_COP = 3.0
HEATER_COP = 1.0


def fuel_price(hass: HomeAssistant, general: dict[str, Any], fuel: str) -> float | None:
    """The price of `fuel` ("gas" per m³, "electricity" per kWh)."""
    source = general.get(f"{fuel}_price_source")
    if source == PRICE_SOURCE_STATIC:
        return general.get(f"{fuel}_static_price")
    if source == PRICE_SOURCE_ENTITY and (entity := general.get(f"{fuel}_price_entity")):
        state = hass.states.get(entity)
        try:
            return float(state.state) if state is not None else None
        except (TypeError, ValueError):
            return None
    return None


def heat_prices(hass: HomeAssistant, general: dict[str, Any]) -> dict[str, float | None]:
    """Price per kWh of heat for each source, None where unknown."""
    gas = fuel_price(hass, general, "gas")
    electricity = fuel_price(hass, general, "electricity")
    return {
        SOURCE_BOILER: gas / (GAS_KWH_PER_M3 * DEFAULT_BOILER_EFFICIENCY) if gas is not None else None,
        SOURCE_AC: electricity / DEFAULT_AC_COP if electricity is not None else None,
        SOURCE_HEATER: electricity / HEATER_COP if electricity is not None else None,
    }


def cheapest(prices: dict[str, float | None], sources: list[str]) -> str | None:
    """The cheapest of `sources`, if every one of them has a price."""
    known = [(prices.get(s), s) for s in sources]
    if not known or any(p is None for p, _ in known):
        return None
    return min(known)[1]
