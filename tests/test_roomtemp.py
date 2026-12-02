"""A room's temperature, blended and calibrated from all its sensors."""

from __future__ import annotations

import pytest
from homeassistant.config_entries import SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.cozynomics.config_model import temperature_sources
from custom_components.cozynomics.const import SUBENTRY_ROOM
from custom_components.cozynomics.roomtemp import (
    TemperatureSource,
    room_current,
    room_temperature,
)


async def test_weighted_and_corrected(hass: HomeAssistant) -> None:
    hass.states.async_set("sensor.ac", "18.6")
    hass.states.async_set("climate.valve", "heat", {"current_temperature": 20.0})
    hass.states.async_set("sensor.wall", "unavailable")
    sources = [
        TemperatureSource("sensor.ac", 75, -0.6),
        TemperatureSource("climate.valve", 25, -1.0),
        TemperatureSource("sensor.wall", 100, 0),
    ]
    # (18.0 * 75 + 19.0 * 25) / 100; the unavailable wall sensor is left out.
    assert room_temperature(hass, sources) == pytest.approx(18.25)


async def test_weight_zero_only_shown(hass: HomeAssistant) -> None:
    hass.states.async_set("sensor.ac", "18.6")
    hass.states.async_set("climate.valve", "heat", {"current_temperature": 21.0})
    sources = [TemperatureSource("sensor.ac", 100, -0.6), TemperatureSource("climate.valve", 0)]
    assert room_temperature(hass, sources) == pytest.approx(18.0)
    assert room_temperature(hass, [TemperatureSource("climate.valve", 0)]) is None


async def test_room_current_falls_back_to_thermostat(hass: HomeAssistant) -> None:
    hass.states.async_set("climate.emma", "heat", {"current_temperature": 19.5})
    room = {"thermostat_entity": "climate.emma", "thermostat_source": "existing"}
    assert room_current(hass, room) == 19.5
    assert room_current(hass, {**room, "thermostat_source": "virtual"}) is None


def test_config_sources_and_legacy() -> None:
    assert temperature_sources(
        {
            "temperature_entities": ["climate.valve", "sensor.ac"],
            "temperature_calibration": {
                "climate.valve": {"weight": 0, "offset": 0},
                "sensor.ac": {"weight": 100, "offset": -0.6},
            },
        }
    ) == {
        "temperature_sources": [
            {"entity": "climate.valve", "weight": 0.0, "offset": 0.0},
            {"entity": "sensor.ac", "weight": 100.0, "offset": -0.6},
        ],
        "current_temp_entity": "sensor.ac",
    }
    # A room from before 0.3.1 keeps its one sensor.
    assert temperature_sources({"current_temp_entity": "sensor.old"}) == {
        "temperature_sources": [{"entity": "sensor.old", "weight": 100.0, "offset": 0.0}],
        "current_temp_entity": "sensor.old",
    }


async def test_calibration_step_and_sensor(
    hass: HomeAssistant, config_entry: MockConfigEntry
) -> None:
    hass.states.async_set("sensor.bedroom_ac_temperature", "18.6")
    hass.states.async_set("climate.bedroom_valve", "heat", {"current_temperature": 19.4})
    config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    result = await hass.config_entries.subentries.async_init(
        (config_entry.entry_id, SUBENTRY_ROOM), context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"name": "Bedroom"}
    )
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"],
        {
            "thermostat_source": "virtual",
            "temperature_entities": ["sensor.bedroom_ac_temperature", "climate.bedroom_valve"],
            "manual_radiator": False,
            "mode": "auto",
        },
    )
    assert result["step_id"] == "calibration"
    assert "18.6" in result["description_placeholders"]["readings"]
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"],
        {
            "sensor.bedroom_ac_temperature": {"weight": 100, "offset": -0.6},
            "climate.bedroom_valve": {"weight": 0, "offset": 0},
        },
    )
    assert result["step_id"] == "settings"
    result = await hass.config_entries.subentries.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()

    state = hass.states.get("sensor.cozynomics_bedroom_temperature")
    assert state is not None
    assert float(state.state) == pytest.approx(18.0)
    assert hass.states.get("climate.cozynomics_bedroom").attributes[
        "current_temperature"
    ] == pytest.approx(18.0)

    hass.states.async_set("sensor.bedroom_ac_temperature", "19.1")
    await hass.async_block_till_done()
    assert float(hass.states.get("sensor.cozynomics_bedroom_temperature").state) == (
        pytest.approx(18.5)
    )
