"""What heating costs: the last days, and the coming day.

Built on what `heat_yield.py` measured. The past is plain arithmetic: each
day's metered gas and AC electricity at today's prices. The coming day takes
the weather forecast's outside temperature and the inside temperature of the
last days, turns them into degree-hours, takes off the free heat the house
gets, and prices what is left as if one source supplied it all. That is the
range CozyNomics plays in: its real mix lands between the two.
"""

from __future__ import annotations

import logging
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .const import SOURCE_AC, SOURCE_BOILER
from .cost import price_outlook
from .heat_yield import DaySummary, HeatYield

_LOGGER = logging.getLogger(__name__)

# What each source's fuel is priced as.
_FUEL = {SOURCE_BOILER: "gas", SOURCE_AC: "electricity"}
# How many recent days set the inside temperature the coming day assumes.
INSIDE_FROM_DAYS = 3


@dataclass(frozen=True, slots=True)
class Forecast:
    """The outside temperature expected over the coming day."""

    outside: float
    hours: int
    fetched: datetime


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
        temps = []
        for entry in entries:
            when = dt_util.parse_datetime(str(entry.get("datetime", "")))
            if when is None or not now <= dt_util.as_utc(when) < now + timedelta(hours=24):
                continue
            high, low = entry.get("temperature"), entry.get("templow")
            if high is None:
                continue
            temps.append((float(high) + float(low)) / 2 if kind == "daily" and low is not None else float(high))
        if temps:
            return Forecast(sum(temps) / len(temps), len(temps), now)
    return None


def day_cost(day: DaySummary, prices: dict[str, float | None]) -> dict[str, float | None]:
    """What a day's metered fuel costs per source, at `prices`."""
    return {
        source: (amount * prices[source]) if prices.get(source) is not None else None
        for source, amount in day.fuel.items()
    }


def coming_day(
    heat_yield: HeatYield | None, forecast: Forecast | None, prices: dict[str, float | None]
) -> dict[str, Any] | None:
    """The coming day's heat, and what it costs from each measured source
    alone. None without a forecast or recent days to go on."""
    if heat_yield is None or forecast is None or not heat_yield.recent:
        return None
    recent = heat_yield.recent[-INSIDE_FROM_DAYS:]
    inside = sum(d.inside for d in recent) / len(recent)
    degree_hours = max(0.0, (inside - forecast.outside) * 24)
    needed = max(0.0, degree_hours - (heat_yield.free or 0.0))
    if_only: dict[str, float] = {}
    for source, per_unit in heat_yield.per_unit.items():
        price = prices.get(source)
        if price is not None and per_unit > 0:
            if_only[source] = needed / per_unit * price
    return {
        "outside": round(forecast.outside, 1),
        "inside": round(inside, 1),
        "degree_hours": round(degree_hours),
        "free_degree_hours": round(heat_yield.free or 0.0),
        "cost_if_only": {k: round(v, 2) for k, v in if_only.items()},
    }


def cost_overview(
    hass: HomeAssistant,
    general: dict[str, Any],
    heat_yield: HeatYield | None,
    forecast: Forecast | None,
    *,
    ratio: float | None,
    basis: str,
    radiator_base: float,
) -> dict[str, Any]:
    """Everything the overview page shows about cost, as plain JSON."""
    prices = {source: price_outlook(hass, general, fuel) for source, fuel in _FUEL.items()}
    days = []
    for day in heat_yield.recent if heat_yield else []:
        costs = day_cost(day, prices)
        days.append(
            {
                **{k: v for k, v in asdict(day).items() if k != "day"},
                "day": day.day.isoformat(),
                "cost": {k: None if v is None else round(v, 2) for k, v in costs.items()},
            }
        )
    return {
        "ratio": None if ratio is None else round(ratio, 3),
        "basis": basis,
        "radiator_base": radiator_base,
        "prices": {k: v for k, v in prices.items()},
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
        "coming_day": coming_day(heat_yield, forecast, prices),
    }
