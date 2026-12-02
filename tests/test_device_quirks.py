"""Devices that don't look like the textbook case."""

from __future__ import annotations

from homeassistant.components.climate import ClimateEntityFeature
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import async_mock_service

from custom_components.cozynomics import discovery
from custom_components.cozynomics.drivers import set_target

RANGE_ONLY = int(
    ClimateEntityFeature.TARGET_TEMPERATURE_RANGE
    | ClimateEntityFeature.TURN_ON
    | ClimateEntityFeature.TURN_OFF
)


async def test_range_only_thermostat_gets_its_heating_edge(hass: HomeAssistant) -> None:
    """A Plugwise Emma in Zigbee2MQTT takes only a low/high range."""
    hass.states.async_set(
        "climate.emma",
        "heat",
        {
            "supported_features": RANGE_ONLY,
            "target_temp_low": 19,
            "target_temp_high": 26,
            "target_temp_step": 0.5,
        },
    )
    calls = async_mock_service(hass, "climate", "set_temperature")

    await set_target(hass, "climate.emma", 20.5, direction="heat")
    await set_target(hass, "climate.emma", 19, direction="heat")  # already there
    await set_target(hass, "climate.emma", 27, direction="heat")  # pushes high up
    await hass.async_block_till_done()

    assert [dict(c.data) for c in calls] == [
        {"entity_id": "climate.emma", "target_temp_low": 20.5, "target_temp_high": 26},
        {"entity_id": "climate.emma", "target_temp_low": 27, "target_temp_high": 27.5},
    ]


async def test_single_target_entities_get_temperature(hass: HomeAssistant) -> None:
    hass.states.async_set(
        "climate.ac",
        "heat",
        {"supported_features": int(ClimateEntityFeature.TARGET_TEMPERATURE), "temperature": 20},
    )
    calls = async_mock_service(hass, "climate", "set_temperature")
    await set_target(hass, "climate.ac", 21, direction="heat")
    await hass.async_block_till_done()
    assert [dict(c.data) for c in calls] == [{"entity_id": "climate.ac", "temperature": 21}]


async def test_wall_thermostat_is_not_suggested_as_an_ac(hass: HomeAssistant) -> None:
    hass.states.async_set(
        "climate.living_room_thermostat",
        "heat",
        {"hvac_modes": ["off", "heat", "cool", "auto"], "friendly_name": "Living room thermostat"},
    )
    roles = {role for role, _, _ in discovery._classify(hass, "climate.living_room_thermostat")}
    assert discovery.ROLE_AC not in roles


async def test_setpoint_sensor_is_not_the_room_temperature(hass: HomeAssistant) -> None:
    for entity_id, name in (
        ("sensor.living_room_ac_setpoint", "Living room AC setpoint"),
        ("sensor.living_room_thermostat_temperature", "Living room thermostat temperature"),
    ):
        hass.states.async_set(entity_id, "19", {"device_class": "temperature", "friendly_name": name})
    score = {
        entity_id: max(s for r, s, _ in discovery._classify(hass, entity_id) if r == discovery.ROLE_CURRENT_TEMP)
        for entity_id in ("sensor.living_room_ac_setpoint", "sensor.living_room_thermostat_temperature")
    }
    assert score["sensor.living_room_thermostat_temperature"] > score["sensor.living_room_ac_setpoint"]


async def test_only_a_valves_climate_entity_is_a_radiator(hass: HomeAssistant) -> None:
    hass.states.async_set(
        "climate.bathroom_radiator_valve",
        "heat",
        {"hvac_modes": ["off", "heat", "auto"], "friendly_name": "Bathroom radiator valve"},
    )
    for entity_id in (
        "switch.bathroom_radiator_valve_child_lock",
        "number.bathroom_radiator_valve_valve_opening_degree",
    ):
        hass.states.async_set(entity_id, "on", {"friendly_name": "Bathroom radiator valve"})
        roles = {role for role, _, _ in discovery._classify(hass, entity_id)}
        assert discovery.ROLE_RADIATOR not in roles
    roles = {role for role, _, _ in discovery._classify(hass, "climate.bathroom_radiator_valve")}
    assert discovery.ROLE_RADIATOR in roles
