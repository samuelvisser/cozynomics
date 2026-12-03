"""What a kWh of heat costs from each source, right now.

The groundwork for the cost model: every source turns a priced fuel into
heat with some efficiency, and the cheapest heat wins.

    boiler:  gas price / (kWh per m³ × boiler efficiency)
    AC:      electricity price / COP
    heater:  electricity price / 1   (resistive heating, a COP of 1)

These efficiencies are fixed estimates, and only a fallback. Once the
house's own meters have shown what each source really delivers
(`heat_yield.py`), sources are compared on what their heat actually cost:

    measured: fuel price / degree-hours that one unit of fuel bought

Measured and estimated prices are in different units, so they are never
mixed: a comparison uses measured prices only when every source in it has
one. A source whose fuel has no price returns None: unknown, never "free".
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from datetime import datetime, timedelta
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .const import (
    PRICE_SOURCE_ENTITY,
    PRICE_SOURCE_STATIC,
    SOURCE_AC,
    SOURCE_BOILER,
    SOURCE_HEATER,
)
from .heat_yield import HeatYield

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


_FUEL = {SOURCE_BOILER: "gas", SOURCE_AC: "electricity", SOURCE_HEATER: "electricity"}


def measured_heat_prices(
    hass: HomeAssistant, general: dict[str, Any], heat_yield: HeatYield | None
) -> dict[str, float]:
    """Price per degree-hour of warmth for each source with a measured yield
    and a fuel price (see heat_yield.py)."""
    if heat_yield is None:
        return {}
    prices: dict[str, float] = {}
    for source, per_unit in heat_yield.per_unit.items():
        fuel = _FUEL.get(source)
        price = fuel_price(hass, general, fuel) if fuel else None
        if price is not None and per_unit > 0:
            prices[source] = price / per_unit
    return prices


def cheapest(
    prices: dict[str, float | None],
    sources: list[str],
    measured: dict[str, float] | None = None,
) -> str | None:
    """The cheapest of `sources`, if every one of them has a price: on
    measured prices when all of them have one, else on the estimates."""
    if measured and sources and all(s in measured for s in sources):
        return min((measured[s], s) for s in sources)[1]
    known = [(prices.get(s), s) for s in sources]
    if not known or any(p is None for p, _ in known):
        return None
    return min(known)[1]


# -- The coming day ---------------------------------------------------------------

OUTLOOK = timedelta(hours=24)
# Attributes dynamic-price integrations list their coming prices in (Nord
# Pool, ENTSO-E, Tibber, EnergyZero and the like), and the keys of one entry.
_FORECAST_ATTRIBUTES = ("raw_today", "raw_tomorrow", "prices_today", "prices_tomorrow", "prices", "forecast")
_START_KEYS = ("start", "from", "startsAt", "time", "datetime")
_PRICE_KEYS = ("value", "price", "total", "price_ct_per_kwh")


def _entries(attributes: Mapping[str, Any]) -> Iterable[tuple[datetime, float]]:
    for name in _FORECAST_ATTRIBUTES:
        items = attributes.get(name)
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, Mapping):
                continue
            start = next((item[k] for k in _START_KEYS if k in item), None)
            price = next((item[k] for k in _PRICE_KEYS if k in item), None)
            when = start if isinstance(start, datetime) else dt_util.parse_datetime(str(start))
            try:
                value = float(price)
            except (TypeError, ValueError):
                continue
            if when is not None:
                yield dt_util.as_utc(when), value


def price_outlook(
    hass: HomeAssistant, general: dict[str, Any], fuel: str, now: datetime | None = None
) -> float | None:
    """The fuel's average price over the coming day: from the price
    sensor's forecast where it lists one, else today's price."""
    current = fuel_price(hass, general, fuel)
    entity = general.get(f"{fuel}_price_entity")
    if general.get(f"{fuel}_price_source") != PRICE_SOURCE_ENTITY or not entity:
        return current
    state = hass.states.get(entity)
    if state is None:
        return current
    start = now or dt_util.utcnow()
    coming = {
        when: value
        for when, value in _entries(state.attributes)
        if start - timedelta(hours=1) < when < start + OUTLOOK
    }
    return sum(coming.values()) / len(coming) if coming else current


def ac_cost_ratio(
    hass: HomeAssistant, general: dict[str, Any], heat_yield: HeatYield | None
) -> tuple[float | None, str]:
    """What the AC's heat costs over the coming day as a share of the
    boiler's (0.5: half), and whether that is measured or estimated."""
    gas = price_outlook(hass, general, "gas")
    electricity = price_outlook(hass, general, "electricity")
    if gas is None or electricity is None or gas <= 0:
        return None, "unknown"
    per_ac = heat_yield.get(SOURCE_AC) if heat_yield else None
    per_gas = heat_yield.get(SOURCE_BOILER) if heat_yield else None
    if per_ac and per_gas:
        return (electricity / per_ac) / (gas / per_gas), "measured"
    return (
        (electricity / DEFAULT_AC_COP) / (gas / (GAS_KWH_PER_M3 * DEFAULT_BOILER_EFFICIENCY)),
        "estimated",
    )


# -- A kWh of heat ----------------------------------------------------------------

# What one unit of each fuel holds as heat, before a source's efficiency.
_KWH_PER_UNIT = {"gas": GAS_KWH_PER_M3, "electricity": 1.0}
_DEFAULT_EFFICIENCY = {
    SOURCE_BOILER: DEFAULT_BOILER_EFFICIENCY,
    SOURCE_AC: DEFAULT_AC_COP,
    SOURCE_HEATER: HEATER_COP,
}
# The source whose efficiency is known well enough to turn measured warmth
# (degree-hours) into kWh: a condensing boiler sits close to its rating,
# while an AC's real COP swings with the weather and the house.
ANCHOR_SOURCE = SOURCE_BOILER


def heat_per_kwh(
    fuel_prices: Mapping[str, float | None], heat_yield: HeatYield | None
) -> dict[str, dict[str, Any]]:
    """What a kWh of heat costs from each source, for showing to people.

    `fuel_prices` maps a source to its fuel's price (per m³ of gas, per kWh
    of electricity). Every source gets its estimated efficiency until the
    meters have measured it. Measured warmth is in degree-hours, so it is
    turned into kWh through the anchor source, whose efficiency is assumed:
    a source that bought twice the anchor's degree-hours per kWh of fuel
    heat delivers twice the anchor's kWh (the anchor itself always stays
    estimated). Each entry holds `price` (per kWh
    of heat, None without a fuel price), `efficiency` (kWh of heat per kWh
    of fuel: a COP) and `basis` ("measured" or "estimated").
    """
    per_unit = heat_yield.per_unit if heat_yield else {}
    anchor = per_unit.get(ANCHOR_SOURCE)
    # kWh of heat per degree-hour, through the anchor's assumed efficiency.
    kwh_per_degree_hour = (
        _KWH_PER_UNIT[_FUEL[ANCHOR_SOURCE]] * _DEFAULT_EFFICIENCY[ANCHOR_SOURCE] / anchor
        if anchor
        else None
    )
    result: dict[str, dict[str, Any]] = {}
    for source, efficiency in _DEFAULT_EFFICIENCY.items():
        fuel_kwh = _KWH_PER_UNIT[_FUEL[source]]
        basis = "estimated"
        measured = per_unit.get(source)
        if measured and kwh_per_degree_hour and source != ANCHOR_SOURCE:
            efficiency = measured * kwh_per_degree_hour / fuel_kwh
            basis = "measured"
        price = fuel_prices.get(source)
        result[source] = {
            "price": None if price is None or efficiency <= 0 else price / (fuel_kwh * efficiency),
            "efficiency": efficiency,
            "basis": basis,
        }
    return result


# -- The radiator base under the AC -----------------------------------------------

# Without prices there is nothing to weigh: a modest base.
BASE_WITHOUT_PRICES = 30.0


def radiator_base(
    ratio: float | None,
    radiator_value: float = 0.0,
    *,
    mix_band: float = 0.0,
    min_opening: float = 0.0,
    min_opening_margin: float = 0.0,
) -> float:
    """How far (%) a room's valves open under its heating AC.

    `ratio` is the AC's heat cost as a share of gas heat. The radiator joins
    in while gas heat costs at most `mix_band` + `radiator_value` percent
    more than AC heat (both preferences, tuning.py): `mix_band` mixes the two
    a little whenever the prices are close, `radiator_value` is how much more
    the person would pay to make the radiator a main source. The opening
    falls in a straight line from 100 % (equal prices) to 0 % (the gap at
    that reach): AC heat 25 % cheaper with a reach of 50 % opens it half.

    Below `min_opening`, a radiator barely adds warmth. An opening that comes
    out within `min_opening_margin` under it opens to `min_opening` anyway;
    lower than that, the valve stays shut. In steps of 5 %. No threshold of
    its own: it moves with the prices.
    """
    if ratio is None:
        return BASE_WITHOUT_PRICES
    gap = 1 - ratio  # how much cheaper AC heat is, as a share of gas heat
    if gap <= 0:
        return 100.0
    reach = (max(0.0, mix_band) + max(0.0, radiator_value)) / 100
    if reach <= 0:
        return 0.0
    opening = 100 * max(0.0, 1 - gap / reach)
    if opening <= 0:
        return 0.0
    if opening < min_opening:
        if opening < min_opening - max(0.0, min_opening_margin):
            return 0.0
        opening = min_opening
    return float(min(100, 5 * round(opening / 5)))


def room_radiator_base(
    ratio: float | None, preference: Callable[[str], float], min_opening: float
) -> float:
    """`radiator_base` for one room: `preference(key)` gives the room's
    value of each preference (tuning.py), `min_opening` its valves' smallest
    useful opening (the boiler's `valve_min_opening`, or the room's own)."""
    return radiator_base(
        ratio,
        preference("radiator_value"),
        mix_band=preference("radiator_mix_band"),
        min_opening=min_opening,
        min_opening_margin=preference("min_opening_margin"),
    )


def prefers_gas(ratio: float | None) -> bool:
    """Whether a room with both should heat with gas instead of its AC:
    once gas is the cheaper heat."""
    return ratio is not None and ratio >= 1
