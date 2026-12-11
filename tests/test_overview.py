"""The sidebar overview: what the page is sent."""

from __future__ import annotations

import json
from types import SimpleNamespace

from homeassistant.core import HomeAssistant

from custom_components.cozynomics.overview import build_overview

from .test_decision_loop import (
    AC,
    VALVE,
    Services,
    _ac,
    _coordinator,
    _emma,
    _emma_boiler,
    _room,
    _room_temp,
    _run,
    _thermostat,
    _valve,
)


async def test_overview_shows_setup_and_decisions(hass: HomeAssistant) -> None:
    Services(hass)
    coordinator = await _coordinator(
        hass,
        _room(radiator_entities=[VALVE], ac_entities=[AC]),
        _room(
            room_id="living", name="Living room", mode="off", manual_radiator=True,
            manual_warm_enough=25.0,
        ),
        boiler=_emma_boiler(boiler_off_above=21),
    )
    _thermostat(hass, 21)
    _room_temp(hass, 19.0)
    _valve(hass)
    _ac(hass)
    _emma(hass)
    await _run(hass, coordinator)
    entry = SimpleNamespace(
        entry_id="entry",
        runtime_data=SimpleNamespace(config=coordinator._config, coordinator=coordinator),
    )

    overview = build_overview(hass, entry)

    json.dumps(overview)  # goes over the websocket as is
    room, living = overview["rooms"]
    assert room["ac_entities"] == [{"entity_id": AC, "outdoor_unit": None}]
    assert room["decision"]["source"] == "ac"
    assert room["decision"]["radiator_assist"] == 30
    assert room["boiler_off_above"] is None
    assert living["boiler_off_above"] == 21
    assert overview["boiler"]["enabled"] is True
    assert overview["boiler"]["room_ids"] == ["room"]


async def test_overview_leads_with_costs(hass: HomeAssistant) -> None:
    """Measured days, priced; the coming day from the forecast."""
    from datetime import date

    from homeassistant.util import dt as dt_util

    from custom_components.cozynomics.heat_yield import DaySummary, HeatYield
    from custom_components.cozynomics.projection import Forecast

    Services(hass)
    coordinator = await _coordinator(hass, _room(radiator_entities=[VALVE], ac_entities=[AC]))
    coordinator._config.data["general"].update(
        electricity_price_source="static", electricity_static_price=0.30,
        gas_price_source="static", gas_static_price=1.40,
    )
    from custom_components.cozynomics.heat_yield import RoomFit, aggregate

    measured = {"boiler_heat": 1.0, "ac_heat": 1.0}
    coordinator.heat_yield = HeatYield(
        days=20,
        recent=[DaySummary(date(2026, 12, 1), 4.0, 20.0, 384.0, {"boiler": 5.0, "ac": 6.0})],
        rooms={"room": {"heat": RoomFit(
            "heat", per_unit={"boiler_heat": 44.0, "ac_heat": 15.0}, free=40.0, measured=measured
        )}},
        volumes={"room": 1.0},
        house_volume=1.0,
    )
    aggregate(coordinator.heat_yield)
    coordinator.forecast = Forecast(outside=5.0, hours=24, fetched=dt_util.utcnow())
    _thermostat(hass, 21)
    _room_temp(hass, 19.0)
    _valve(hass)
    _ac(hass)
    await _run(hass, coordinator)
    entry = SimpleNamespace(
        entry_id="entry",
        runtime_data=SimpleNamespace(config=coordinator._config, coordinator=coordinator),
    )

    costs = build_overview(hass, entry)["costs"]

    json.dumps(costs)
    assert list(build_overview(hass, entry))[2] == "costs"  # first after the name
    assert costs["basis"] == "measured"
    (day,) = costs["days"]
    assert day["day"] == "2026-12-01"
    assert day["cost"] == {"boiler": 7.0, "ac": 1.8}
    coming = costs["coming_day"]
    # (20 - 5) x 24 = 360 degree-hours, 40 of them free: 320 to buy.
    assert coming["degree_hours"] == 360
    assert coming["cost_if_only"] == {"boiler": round(320 / 44 * 1.40, 2), "ac": round(320 / 15 * 0.30, 2)}
    house = costs["warmth_prices"]["house"]
    assert house["boiler_heat"] == {"price": round(1.40 / 44, 4), "measured": 1.0}
    assert house["ac_heat"] == {"price": round(0.30 / 15, 4), "measured": 1.0}
    assert costs["warmth_prices"]["rooms"]["room"]["ac_heat"]["price"] == round(0.30 / 15, 4)


async def test_the_forecast_comes_from_the_weather_entity(hass: HomeAssistant) -> None:
    from datetime import timedelta

    from homeassistant.core import SupportsResponse
    from homeassistant.util import dt as dt_util

    from custom_components.cozynomics.projection import async_forecast

    now = dt_util.utcnow()
    hass.states.async_set("weather.home", "cloudy")

    async def forecasts(call):
        if call.data["type"] != "hourly":
            raise ValueError("no daily")
        return {"weather.home": {"forecast": [
            {"datetime": (now + timedelta(hours=h)).isoformat(), "temperature": 2.0 if h < 12 else 6.0}
            for h in range(48)
        ]}}

    hass.services.async_register("weather", "get_forecasts", forecasts, supports_response=SupportsResponse.ONLY)

    forecast = await async_forecast(hass, "weather.home")
    assert forecast is not None and forecast.hours == 24
    assert forecast.outside == 4.0
    assert await async_forecast(hass, None) is None
