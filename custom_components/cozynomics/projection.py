"""What heating costs: the last days, and the coming day.

Built on what `heat_yield.py` measured. The past is plain arithmetic: each
day's metered gas and AC electricity at today's prices. The coming day takes
the weather forecast's outside temperature and the inside temperature of the
last days, turns them into degree-hours, takes off the free heat the house
gets, and prices what is left as if one source supplied it all. That is the
range CozyNomics plays in: its real mix lands between the two.

Both come twice: as if all electricity were bought, and after solar, where
the panels' production pays for the electric heat hour by hour (solar.py).
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .const import SOURCE_AC, SOURCE_BOILER
from .channels import CHANNELS
from .cost import FUEL, prefers_gas, price_outlook, room_radiator_base
from .config_model import with_room_overrides
from .heat_yield import DaySummary, HeatYield
from .solar import ELECTRIC, SolarOutlook
from .tuning import resolve

_LOGGER = logging.getLogger(__name__)

# What each source's fuel is priced as.
_FUEL = FUEL
# How many recent days set the inside temperature the coming day assumes.
INSIDE_FROM_DAYS = 3


@dataclass(frozen=True, slots=True)
class Forecast:
    """The outside temperature expected over the coming day."""

    outside: float
    hours: int
    fetched: datetime
    # Hour by hour: (start, °C). A daily forecast repeats its mean.
    hourly: tuple[tuple[datetime, float], ...] = ()
    # Hour by hour: (start, cloud cover %), where the forecast has it.
    cloud: tuple[tuple[datetime, float], ...] = ()


async def async_forecast(hass: HomeAssistant, weather_entity: str | None) -> Forecast | None:
    """The mean outside temperature of the next 24 hours, from the weather
    entity's hourly forecast (or its daily one, as a fallback)."""
    if not weather_entity or hass.states.get(weather_entity) is None:
        return None
    now = dt_util.utcnow().replace(minute=0, second=0, microsecond=0)
    for kind in ("hourly", "daily"):
        try:
            response = await hass.services.async_call(
                "weather",
                "get_forecasts",
                {"entity_id": weather_entity, "type": kind},
                blocking=True,
                return_response=True,
            )
        except Exception:  # a weather entity without this kind of forecast
            _LOGGER.debug("No %s forecast from %s", kind, weather_entity, exc_info=True)
            continue
        entries = (response or {}).get(weather_entity, {}).get("forecast") or []
        temps: list[float] = []
        hourly: list[tuple[datetime, float]] = []
        cloud: list[tuple[datetime, float]] = []
        for entry in entries:
            when = dt_util.parse_datetime(str(entry.get("datetime", "")))
            if when is None or not now <= dt_util.as_utc(when) < now + timedelta(hours=24):
                continue
            high, low = entry.get("temperature"), entry.get("templow")
            if high is None:
                continue
            value = (float(high) + float(low)) / 2 if kind == "daily" and low is not None else float(high)
            temps.append(value)
            hourly.append((dt_util.as_utc(when), value))
            if (cover := entry.get("cloud_coverage")) is not None:
                cloud.append((dt_util.as_utc(when), float(cover)))
        if temps:
            mean = sum(temps) / len(temps)
            if kind == "daily":
                hourly = [(now + timedelta(hours=h), mean) for h in range(24)]
                cover = sum(c for _, c in cloud) / len(cloud) if cloud else None
                cloud = [] if cover is None else [(start, cover) for start, _ in hourly]
            return Forecast(mean, len(temps), now, tuple(sorted(hourly)), tuple(sorted(cloud)))
    return None


def day_cost(
    day: DaySummary, prices: dict[str, float | None], solar_share: Mapping[str, float] | None = None
) -> dict[str, float | None]:
    """What a day's metered fuel costs per source, at `prices`; with
    `solar_share` (per source, 0 to 1), only the part that was bought."""
    share = solar_share or {}
    return {
        source: (amount * (1 - share.get(source, 0.0)) * prices[source])
        if prices.get(source) is not None
        else None
        for source, amount in day.fuel.items()
    }


def solar_cover(kwh: Mapping[datetime, float], solar: Mapping[datetime, float]) -> float:
    """How many of `kwh` (per hour) the panels' `solar` (per hour) covers."""
    return sum(min(amount, solar.get(hour, 0.0)) for hour, amount in kwh.items())


def coming_day(
    heat_yield: HeatYield | None,
    forecast: Forecast | None,
    prices: dict[str, float | None],
    solar: SolarOutlook | None = None,
) -> dict[str, Any] | None:
    """The coming day's heat, and what it costs from each measured source
    alone, bought and after solar. None without a forecast or recent days
    to go on."""
    if heat_yield is None or forecast is None or not heat_yield.recent:
        return None
    recent = heat_yield.recent[-INSIDE_FROM_DAYS:]
    inside = sum(d.inside for d in recent) / len(recent)
    degree_hours = max(0.0, (inside - forecast.outside) * 24)
    free = heat_yield.free or 0.0
    needed = max(0.0, degree_hours - free)
    # How the need spreads over the hours: colder hours need more.
    spread = {start: max(0.0, inside - outside - free / 24) for start, outside in forecast.hourly}
    spread_total = sum(spread.values())
    sun = solar.coming_by_hour() if solar else {}
    if_only: dict[str, float] = {}
    after_solar: dict[str, float] = {}
    fuel: dict[str, float] = {}
    covered: dict[str, float] = {}
    for source, per_unit in heat_yield.per_unit.items():
        price = prices.get(source)
        if price is None or per_unit <= 0:
            continue
        amount = needed / per_unit
        if_only[source] = amount * price
        fuel[source] = amount
        if source in ELECTRIC and sun and spread_total > 0:
            hourly = {h: amount * n / spread_total for h, n in spread.items()}
            covered[source] = solar_cover(hourly, sun)
            after_solar[source] = (amount - covered[source]) * price
    return {
        "outside": round(forecast.outside, 1),
        "inside": round(inside, 1),
        "degree_hours": round(degree_hours),
        "free_degree_hours": round(free),
        "cost_if_only": {k: round(v, 2) for k, v in if_only.items()},
        "cost_if_only_after_solar": {k: round(v, 2) for k, v in after_solar.items()},
        "fuel_if_only": {k: round(v, 2) for k, v in fuel.items()},
        "solar_covers": {k: round(v, 2) for k, v in covered.items()},
    }


def _round(value: float | None, digits: int = 4) -> float | None:
    return None if value is None else round(value, digits)


def warmth_overview(heat_yield: HeatYield | None, prices: dict[str, float | None]) -> dict[str, Any]:
    """Euros per degree-hour per channel, for the house and every room,
    with how much of each is measured (0 to 1)."""
    if heat_yield is None:
        return {"house": {}, "rooms": {}}
    house: dict[str, Any] = {}
    rooms: dict[str, dict[str, Any]] = {}
    for c in CHANNELS:
        price = prices.get(c.source)
        reached = any(
            (fit := fits.get(c.direction)) is not None and c.key in fit.per_unit
            for fits in heat_yield.rooms.values()
        )
        if reached:
            house[c.key] = {
                "price": _round(heat_yield.house_price(c.key, price)),
                "measured": round(heat_yield.house_measured(c.key), 2),
            }
        for room_id, fits in heat_yield.rooms.items():
            fit = fits.get(c.direction)
            if fit is None or c.key not in fit.per_unit:
                continue
            rooms.setdefault(room_id, {})[c.key] = {
                "price": _round(fit.price(c.key, price)),
                "measured": round(fit.measured.get(c.key, 0.0), 2),
                "days": round(fit.days_used.get(c.key, 0.0), 1),
            }
    return {"house": house, "rooms": rooms}


def cost_overview(
    hass: HomeAssistant,
    general: dict[str, Any],
    heat_yield: HeatYield | None,
    forecast: Forecast | None,
    *,
    ratio: float | None,
    basis: str,
    radiator_base: float,
    solar: SolarOutlook | None = None,
) -> dict[str, Any]:
    """Everything the overview page shows about cost, as plain JSON."""
    prices = {source: price_outlook(hass, general, fuel) for source, fuel in _FUEL.items()}
    days = []

    def rounded(values: Mapping[str, float | None], digits: int = 2) -> dict[str, float | None]:
        return {k: None if v is None else round(v, digits) for k, v in values.items()}

    for day in heat_yield.recent if heat_yield else []:
        sunny = solar.days.get(day.day) if solar else None
        share = {s: sunny.share(s) for s in ELECTRIC} if sunny else {}
        days.append(
            {
                **{k: v for k, v in asdict(day).items() if k not in ("day", "fuel")},
                "fuel": rounded(day.fuel),
                "day": day.day.isoformat(),
                "cost": rounded(day_cost(day, prices)),
                "cost_after_solar": rounded(day_cost(day, prices, share)),
                "solar": {
                    "produced": round(sunny.produced, 2),
                    "covered": rounded({s: day.fuel[s] * share[s] for s in ELECTRIC if s in day.fuel}),
                }
                if sunny
                else None,
            }
        )
    return {
        "ratio": None if ratio is None else round(ratio, 3),
        "basis": basis,
        "radiator_base": radiator_base,
        "prices": {k: v for k, v in prices.items()},
        "warmth_prices": warmth_overview(heat_yield, prices),
        "currency": hass.config.currency,
        "measured": {
            "per_unit": {k: round(v, 2) for k, v in (heat_yield.per_unit if heat_yield else {}).items()},
            "days": round(heat_yield.days, 1) if heat_yield else 0,
            "trusted_days": heat_yield.trusted_days if heat_yield else 0,
            "days_used": {k: round(v, 1) for k, v in (heat_yield.days_used if heat_yield else {}).items()},
            "reason": heat_yield.reason if heat_yield else "the sensors it needs aren't set up",
            "updated": heat_yield.updated.isoformat() if heat_yield and heat_yield.updated else None,
        },
        "days": days,
        "coming_day": coming_day(heat_yield, forecast, prices, solar),
        "solar": solar.as_dict() if solar else None,
    }


# -- What-if: the coming day under other preferences -------------------------------

def effective_yields(heat_yield: HeatYield | None) -> tuple[dict[str, float], float, str] | None:
    """The house's degree-hours per unit of fuel for gas and the AC, its
    free degree-hours a day, and whether they are mostly measured."""
    if heat_yield is None or not (SOURCE_BOILER in heat_yield.per_unit and SOURCE_AC in heat_yield.per_unit):
        return None
    learned = min(heat_yield.measured.get(SOURCE_BOILER, 0.0), heat_yield.measured.get(SOURCE_AC, 0.0))
    basis = "measured" if learned >= 0.5 else "estimated"
    return dict(heat_yield.per_unit), heat_yield.free or 0.0, basis


@dataclass(frozen=True, slots=True)
class RoomShare:
    """One room's part of the heated volume, and what can heat it."""

    room_id: str
    share: float
    kind: str  # "both" (an AC and controlled radiators), "ac" or "radiator"
    # The smallest useful opening of its valves, and the largest (%).
    min_opening: float = 20.0
    max_opening: float = 100.0


def room_shares(
    rooms: list[dict[str, Any]], boiler: dict[str, Any] | None = None
) -> list[RoomShare]:
    """The heated rooms by volume. Rooms that neither an AC nor a radiator
    heats are left out."""
    found: list[tuple[str, float, str, float]] = []
    for room in rooms:
        ac = bool(room.get("ac_entities"))
        radiator = bool(room.get("radiator_entities"))
        kind = (
            "both" if ac and radiator
            else "ac" if ac
            else "radiator" if radiator or room.get("manual_radiator")
            else None
        )
        if kind:
            valves = with_room_overrides(boiler or {}, room)
            found.append(
                (
                    room["id"],
                    float(room.get("volume") or 1.0),
                    kind,
                    float(valves.get("valve_min_opening") or 20),
                    float(valves.get("valve_max_opening") or 100),
                )
            )
    total = sum(f[1] for f in found) or 1.0
    return [
        RoomShare(room_id, volume / total, kind, minimum, maximum)
        for room_id, volume, kind, minimum, maximum in found
    ]


def simulate(
    forecast: Forecast,
    inside: float,
    yields: dict[str, float],
    free_per_day: float,
    prices: dict[str, float | None],
    rooms: list[RoomShare],
    tuning: dict[str, Any],
    sun: Mapping[datetime, float] | None = None,
) -> dict[str, Any] | None:
    """The coming day hour by hour under `tuning` ({house, rooms}):
    cumulative cost, and the choices CozyNomics would make.

    A model, kept simple and stated: the heat a house needs follows the
    degree-hours, shared by volume; rooms with only radiators use gas, rooms
    with only an AC the AC; in a room with both, a radiator held at X % under
    the AC supplies X % of that room's heat, and once gas is the cheaper
    heat, all of it. The AC's electricity comes from the panels first,
    where `sun` (kWh per hour) has any.
    """
    gas_price, ac_price = prices.get(SOURCE_BOILER), prices.get(SOURCE_AC)
    per_gas, per_ac = yields.get(SOURCE_BOILER), yields.get(SOURCE_AC)
    if None in (gas_price, ac_price) or not per_gas or not per_ac or not forecast.hourly:
        return None
    gas_cost, ac_cost = gas_price / per_gas, ac_price / per_ac  # per degree-hour
    ratio = ac_cost / gas_cost
    gas_first = prefers_gas(ratio)
    bases: dict[str, float] = {}
    gas_share = 0.0
    for room in rooms:
        if room.kind == "radiator":
            gas_share += room.share
        elif room.kind == "both":
            base = min(
                room.max_opening,
                100.0
                if gas_first
                else room_radiator_base(
                    ratio,
                    lambda key, room_id=room.room_id: resolve(tuning, key, room_id),
                    room.min_opening,
                ),
            )
            bases[room.room_id] = base
            gas_share += room.share * base / 100
    sun = sun or {}
    hours, cumulative, gas_total, ac_total, ac_bought, from_sun = [], [], 0.0, 0.0, 0.0, 0.0
    for start, outside in forecast.hourly:
        need = max(0.0, inside - outside - free_per_day / 24)
        gas_total += need * gas_share * gas_cost
        ac_kwh = need * (1 - gas_share) / per_ac
        covered = min(ac_kwh, sun.get(start, 0.0))
        ac_bought += ac_kwh * ac_price
        from_sun += covered
        ac_total += (ac_kwh - covered) * ac_price
        hours.append(start.isoformat())
        cumulative.append(round(gas_total + ac_total, 3))
    return {
        "hours": hours,
        "cost": cumulative,
        "total": round(gas_total + ac_total, 2),
        "gas": round(gas_total, 2),
        "ac": round(ac_total, 2),
        "ac_if_bought": round(ac_bought, 2),
        "solar_kwh": round(from_sun, 2),
        "ratio": round(ratio, 3),
        "radiator_bases": bases,
        "gas_first": gas_first,
        "gas_share": round(gas_share, 3),
    }


def preview(
    hass: HomeAssistant,
    config: dict[str, Any],
    heat_yield: HeatYield | None,
    forecast: Forecast | None,
    current: dict[str, Any],
    proposed: dict[str, Any],
    solar: SolarOutlook | None = None,
) -> dict[str, Any]:
    """The coming day under the current and the proposed preferences."""
    effective = effective_yields(heat_yield)
    if forecast is None or not forecast.hourly:
        return {"available": False, "reason": "no weather forecast yet"}
    if effective is None or heat_yield is None or not heat_yield.recent:
        return {"available": False, "reason": "no days of gas and AC use measured yet"}
    yields, free, basis = effective
    general = config.get("general", {})
    prices = {source: price_outlook(hass, general, fuel) for source, fuel in _FUEL.items()}
    recent = heat_yield.recent[-INSIDE_FROM_DAYS:]
    inside = sum(d.inside for d in recent) / len(recent)
    shares = room_shares(config.get("rooms", []), config.get("boiler", {}))
    sun = solar.coming_by_hour() if solar else None
    now = simulate(forecast, inside, yields, free, prices, shares, current, sun)
    then = simulate(forecast, inside, yields, free, prices, shares, proposed, sun)
    if now is None or then is None:
        return {"available": False, "reason": "gas and electricity prices are needed"}
    return {
        "available": True,
        "basis": basis,
        "inside": round(inside, 1),
        "current": now,
        "proposed": then,
    }
