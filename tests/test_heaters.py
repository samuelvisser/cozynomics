"""Electric space heaters: a heat source of their own."""

from __future__ import annotations

from typing import Any

import pytest
from homeassistant.config_entries import ConfigSubentryData
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_mock_service

from custom_components.cozynomics.config_model import RuntimeConfig
from custom_components.cozynomics.const import (
    DEFAULT_BOILER,
    DOMAIN,
    OPT_BOILER,
    OPT_GENERAL,
)
from custom_components.cozynomics.coordinator import CozyNomicsCoordinator
from custom_components.cozynomics.cost import cheapest, warmth_prices
from custom_components.cozynomics.heat_yield import heat_inputs, prior_yield

from .test_decision_loop import (
    AC,
    VALVE,
    Services,
    _ac,
    _emma,
    _emma_boiler,
    _room,
    _room_temp,
    _run,
    _thermostat,
    _valve,
)

PLUG = "switch.room_heater_plug"
SMART = "climate.room_heater"


@pytest.fixture
def services(hass: HomeAssistant) -> Services:
    services = Services(hass)
    services.calls["switch.turn_on"] = async_mock_service(hass, "switch", "turn_on")
    return services


async def _coordinator(
    hass: HomeAssistant,
    room: ConfigSubentryData,
    *,
    general: dict[str, Any] | None = None,
    boiler: dict[str, Any] | None = None,
) -> CozyNomicsCoordinator:
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        options={OPT_GENERAL: general or {}, OPT_BOILER: boiler or dict(DEFAULT_BOILER)},
        subentries_data=[room],
    )
    coordinator = CozyNomicsCoordinator(hass, RuntimeConfig(entry))
    await coordinator.async_setup()
    return coordinator


def _prices(electricity: float, gas: float = 1.55) -> dict[str, Any]:
    return {
        "electricity_price_source": "static",
        "electricity_static_price": electricity,
        "gas_price_source": "static",
        "gas_static_price": gas,
    }


async def test_a_plug_in_heater_heats_a_room_with_nothing_else(
    hass: HomeAssistant, services: Services
) -> None:
    coordinator = await _coordinator(hass, _room(heater_entities=[PLUG]))
    _thermostat(hass, 20)
    _room_temp(hass, 18.0)
    hass.states.async_set(PLUG, "off")
    await _run(hass, coordinator)
    assert coordinator.room_decisions["room"].source == "heater"
    assert "electric heater" in coordinator.room_decisions["room"].reason
    assert services.to("switch.turn_on", PLUG) == [{"entity_id": PLUG}]

    hass.states.async_set(PLUG, "on")
    _room_temp(hass, 20.5)
    await _run(hass, coordinator)
    assert services.to("switch.turn_off", PLUG) == [{"entity_id": PLUG}]


async def test_the_ac_comes_first_and_the_heater_stands_in(
    hass: HomeAssistant, services: Services
) -> None:
    coordinator = await _coordinator(
        hass, _room(ac_entities=[AC], heater_entities=[SMART]), general=_prices(0.28)
    )
    _thermostat(hass, 20)
    _room_temp(hass, 18.0)
    _ac(hass)
    hass.states.async_set(SMART, "off", {"temperature": 15, "min_temp": 5, "max_temp": 30})
    await _run(hass, coordinator)
    assert coordinator.room_decisions["room"].source == "ac"
    assert services.to("climate.set_hvac_mode", SMART) == []

    hass.states.async_set(AC, "unavailable")
    services.clear()
    await _run(hass, coordinator)
    assert coordinator.room_decisions["room"].source == "heater"
    assert services.to("climate.set_hvac_mode", SMART) == [{"entity_id": SMART, "hvac_mode": "heat"}]
    assert services.to("climate.set_temperature", SMART) == [{"entity_id": SMART, "temperature": 20}]


async def test_cheap_electricity_beats_the_boiler(hass: HomeAssistant, services: Services) -> None:
    room = _room(radiator_entities=[VALVE], heater_entities=[PLUG])
    _thermostat(hass, 20)
    _room_temp(hass, 18.0)
    _valve(hass)
    _emma(hass, own=20.0)
    hass.states.async_set(PLUG, "off")

    coordinator = await _coordinator(hass, room, general=_prices(0.28), boiler=_emma_boiler())
    await _run(hass, coordinator)
    assert coordinator.room_decisions["room"].source == "boiler"

    coordinator = await _coordinator(hass, room, general=_prices(0.05), boiler=_emma_boiler())
    await _run(hass, coordinator)
    decision = coordinator.room_decisions["room"]
    assert decision.source == "heater" and "cheapest" in decision.note


async def test_full_blast_turns_every_heater_on(hass: HomeAssistant, services: Services) -> None:
    coordinator = await _coordinator(
        hass, _room(ac_entities=[AC], heater_entities=[PLUG, SMART]), general=_prices(0.28)
    )
    _thermostat(hass, 26)
    _room_temp(hass, 18.0)
    _ac(hass)
    hass.states.async_set(PLUG, "off")
    hass.states.async_set(SMART, "off", {"temperature": 15, "min_temp": 5, "max_temp": 30})
    await _run(hass, coordinator)
    decision = coordinator.room_decisions["room"]
    assert decision.full_blast == "heat" and decision.source == "ac"
    assert services.to("switch.turn_on", PLUG) == [{"entity_id": PLUG}]
    assert services.to("climate.set_temperature", SMART) == [{"entity_id": SMART, "temperature": 30}]


async def test_boiler_only_switches_a_heater_off(hass: HomeAssistant, services: Services) -> None:
    coordinator = await _coordinator(hass, _room(heater_entities=[PLUG]))
    _thermostat(hass, 20)
    _room_temp(hass, 18.0)
    hass.states.async_set(PLUG, "on")  # turned on by someone else
    await coordinator.async_set_heat_source("boiler_only")
    await _run(hass, coordinator)
    assert {"entity_id": PLUG} in services.to("switch.turn_off", PLUG)


async def test_a_heater_switched_on_by_hand_is_followed(
    hass: HomeAssistant, services: Services
) -> None:
    coordinator = await _coordinator(hass, _room(ac_entities=[AC], heater_entities=[PLUG]))
    _thermostat(hass, 20)
    _room_temp(hass, 20.0)
    _ac(hass)
    hass.states.async_set(PLUG, "off")
    await _run(hass, coordinator)
    hass.states.async_set(PLUG, "on")  # someone switched the plug on
    await hass.async_block_till_done()
    assert coordinator.overrides["room"].device == PLUG
    services.clear()
    await _run(hass, coordinator)
    assert services.to("switch.turn_off", PLUG) == []  # left as set


def test_heat_prices() -> None:
    """On the starting estimates, a degree-hour from each source costs its
    fuel over the textbook efficiency, the same in every room."""
    config = {"rooms": [{"id": "room", "volume": 40.0, "radiator_entities": [VALVE], "heater_entities": [PLUG]}]}
    start = prior_yield(heat_inputs(config, measuring=False))
    prices = warmth_prices({"boiler": 1.50, "heater": 0.30, "ac": 0.30}, start, "room")
    # 44 degree-hours of the house per m³ (9.77 kWh x 90 % / 0.2 kW per °C),
    # 5 per kWh of resistive heat; the room has no AC.
    assert prices["boiler"] == pytest.approx(1.50 / 44.0, rel=0.01)
    assert prices["heater"] == pytest.approx(0.30 / 5.0, rel=0.01)
    assert prices["ac"] is None
    assert cheapest(prices, ["boiler", "heater"]) == "boiler"
    assert cheapest({"ac": None, "heater": 0.1}, ["ac", "heater"]) is None
