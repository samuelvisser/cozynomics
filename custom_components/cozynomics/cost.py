"""What a degree-hour of warmth costs, per room and heat channel.

Everything CozyNomics weighs is in euros per degree-hour: what it costs to
keep a room one degree warmer (or cooler) than the outside for an hour.
Each room has its own figure per heat channel (channels.py), from what the
house's meters measured it bought (heat_yield.py), starting from a textbook
estimate until there's enough to go on:

    € per degree-hour = fuel price / degree-hours one unit of fuel bought

A room's sources are compared on its own figures; the house's figures are
the rooms', weighted by volume. A channel whose fuel has no price is
unknown, never "free".
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from datetime import datetime, timedelta
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .channels import channel
from .const import (
    DIRECTION_HEAT,
    PRICE_SOURCE_ENTITY,
    PRICE_SOURCE_STATIC,
    SOURCE_AC,
    SOURCE_BOILER,
    SOURCE_HEATER,
)
from .heat_yield import HeatYield

# Each heat source's fuel.
FUEL = {SOURCE_BOILER: "gas", SOURCE_AC: "electricity", SOURCE_HEATER: "electricity"}
# A figure counts as measured once at least this much of it is.
MEASURED_FROM = 0.5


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


def fuel_prices(
    hass: HomeAssistant, general: dict[str, Any], *, outlook: bool = False, now: datetime | None = None
) -> dict[str, float | None]:
    """Each source's fuel price: now, or averaged over the coming day."""
    return {
        source: price_outlook(hass, general, fuel, now) if outlook else fuel_price(hass, general, fuel)
        for source, fuel in FUEL.items()
    }


def warmth_prices(
    prices: Mapping[str, float | None],
    heat_yield: HeatYield | None,
    room_id: str | None = None,
    direction: str = DIRECTION_HEAT,
) -> dict[str, float | None]:
    """Euros per degree-hour from each source, for a room (its own figures)
    or, without one, the house. `prices` are the fuels' prices by source."""
    result: dict[str, float | None] = {}
    fit = heat_yield.room(room_id, direction) if heat_yield and room_id else None
    for source, price in prices.items():
        if (c := channel(source, direction)) is None:
            continue
        if fit is not None:
            result[source] = fit.price(c.key, price)
        elif heat_yield is not None and room_id is None:
            result[source] = heat_yield.house_price(c.key, price)
        else:
            result[source] = None
    return result


def measured_share(heat_yield: HeatYield | None, source: str, room_id: str | None = None) -> float:
    """How much of a source's heating figure is measured, 0 to 1."""
    if heat_yield is None or (c := channel(source)) is None:
        return 0.0
    if room_id is None:
        return heat_yield.house_measured(c.key)
    fit = heat_yield.room(room_id)
    return fit.measured.get(c.key, 0.0) if fit else 0.0


def cheapest(prices: Mapping[str, float | None], sources: list[str]) -> str | None:
    """The cheapest of `sources`, if every one of them has a price."""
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
    hass: HomeAssistant,
    general: dict[str, Any],
    heat_yield: HeatYield | None,
    room_id: str | None = None,
) -> tuple[float | None, str]:
    """What the AC's heat costs over the coming day as a share of the
    boiler's (0.5: half), for a room or the house, and whether that is
    measured or still mostly the starting estimate."""
    prices = warmth_prices(fuel_prices(hass, general, outlook=True), heat_yield, room_id)
    gas, ac = prices.get(SOURCE_BOILER), prices.get(SOURCE_AC)
    if gas is None or ac is None or gas <= 0:
        return None, "unknown"
    learned = min(
        measured_share(heat_yield, SOURCE_BOILER, room_id),
        measured_share(heat_yield, SOURCE_AC, room_id),
    )
    return ac / gas, "measured" if learned >= MEASURED_FROM else "estimated"


# -- The radiator base under the AC -----------------------------------------------

# Without prices there is nothing to weigh: a modest base.
BASE_WITHOUT_PRICES = 30.0


def gas_premium(ratio: float | None) -> float | None:
    """How much more gas heat costs than AC heat, as a share of AC heat
    (0.85: gas heat costs 85 % more), from `ratio`, the AC's heat cost as a
    share of gas heat. Negative when gas heat is the cheaper. The
    preferences (tuning.py) are written in these terms."""
    if ratio is None or ratio <= 0:
        return None
    return 1 / ratio - 1


def cost_comparison(ratio: float | None) -> str | None:
    """`ratio` in words, the way the preferences put it: "gas heat costs
    85% more than AC heat"."""
    premium = gas_premium(ratio)
    if premium is None:
        return None
    if round(premium * 100) == 0:
        return "gas heat and AC heat cost the same"
    if premium > 0:
        return f"gas heat costs {premium:.0%} more than AC heat"
    return f"AC heat costs {(ratio or 0) - 1:.0%} more than gas heat"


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
    the person would pay to make the radiator a main source. The gap is
    measured the same way, as gas heat's extra cost over AC heat
    (`gas_premium`). The opening falls in a straight line from 100 % (equal
    prices) to 0 % (the gap at that reach): gas heat 25 % dearer with a
    reach of 50 % opens it half.

    Below `min_opening`, a radiator barely adds warmth. An opening that comes
    out within `min_opening_margin` under it opens to `min_opening` anyway;
    lower than that, the valve stays shut. In steps of 5 %. No threshold of
    its own: it moves with the prices.
    """
    if ratio is None:
        return BASE_WITHOUT_PRICES
    gap = gas_premium(ratio)  # how much more gas heat costs, over AC heat
    if gap is None or gap <= 0:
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


# A condensing boiler's efficiency by return water temperature: about 98 %
# at 30 °C, falling in a straight line to about 87 % at 55 °C, where the flue
# gas stops condensing. Textbook figures: only used to scale the measured
# cost of gas heat to a cooler flow temperature.
_CONDENSING_BEST = (30.0, 0.98)
_CONDENSING_WORST = (55.0, 0.87)
# How much cooler the water comes back than it goes out.
_RETURN_DROP = 7.0


def condensing_efficiency(flow: float) -> float:
    (best_t, best), (worst_t, worst) = _CONDENSING_BEST, _CONDENSING_WORST
    share = min(1.0, max(0.0, (flow - _RETURN_DROP - best_t) / (worst_t - best_t)))
    return best + (worst - best) * share


def cooler_water_gain(normal_flow: float | None, flow: float | None) -> float:
    """How much more heat a m³ of gas gives with `flow` instead of the
    usual `normal_flow` (1.1: 10 % more), the measured gas cost being for
    the usual. 1 when either is unknown or the water isn't cooler."""
    if normal_flow is None or flow is None or flow >= normal_flow:
        return 1.0
    return condensing_efficiency(flow) / condensing_efficiency(normal_flow)


def prefers_gas(ratio: float | None) -> bool:
    """Whether a room with both should heat with gas instead of its AC:
    once gas is the cheaper heat."""
    return ratio is not None and ratio >= 1
