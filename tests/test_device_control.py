"""Device controls: mode and target only, and their changes count as by hand."""

from __future__ import annotations

from homeassistant.components.climate import DATA_COMPONENT, HVACMode
from homeassistant.config_entries import SOURCE_USER
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_mock_service,
)

from custom_components.cozynomics.const import SUBENTRY_ROOM
from custom_components.cozynomics.overrides import OWN_COMMANDS

AC = "climate.bedroom_ac"
CONTROL = "climate.cozynomics_bedroom_ac"


async def test_ac_control(hass: HomeAssistant, config_entry: MockConfigEntry) -> None:
    hass.states.async_set(
        AC,
        "heat",
        {
            "friendly_name": "Bedroom AC",
            "hvac_modes": ["off", "heat", "cool", "dry", "fan_only", "heat_cool"],
            "fan_modes": ["auto", "quiet", "high"],
            "temperature": 19.0,
            "current_temperature": 18.6,
            "hvac_action": "heating",
            "min_temp": 16,
            "max_temp": 31,
            "target_temp_step": 0.5,
            "supported_features": 425,
        },
    )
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
            "ac_entities": [AC],
            "manual_radiator": False,
            "mode": "auto",
        },
    )
    await hass.config_entries.subentries.async_configure(result["flow_id"], {})
    await hass.async_block_till_done()

    state = hass.states.get(CONTROL)
    assert state is not None
    assert state.state == "heat"
    assert state.name == "Bedroom AC"
    assert state.attributes["temperature"] == 19.0
    assert state.attributes["current_temperature"] == 18.6
    assert state.attributes["hvac_action"] == "heating"
    assert state.attributes["hvac_modes"] == ["off", "heat", "cool", "heat_cool"]
    assert "fan_modes" not in state.attributes
    assert "swing_modes" not in state.attributes

    # The climate services are mocked from here on, so call the control's
    # own methods, as the climate service would.
    control = hass.data[DATA_COMPONENT].get_entity(CONTROL)
    set_temp = async_mock_service(hass, "climate", "set_temperature")
    set_mode = async_mock_service(hass, "climate", "set_hvac_mode")
    await control.async_set_temperature(temperature=21)
    await control.async_set_hvac_mode(HVACMode.COOL)
    device_calls = [c for c in set_temp if c.data["entity_id"] == AC]
    assert [c.data for c in device_calls] == [{"entity_id": AC, "temperature": 21.0}]
    assert [c.data for c in set_mode if c.data["entity_id"] == AC] == [
        {"entity_id": AC, "hvac_mode": "cool"}
    ]
    # A person's change, not CozyNomics' own: the room will follow it.
    assert not OWN_COMMANDS.is_own(device_calls[0].context)

    # The control follows the device.
    hass.states.async_set(AC, "cool", {**hass.states.get(AC).attributes, "temperature": 21.0})
    await hass.async_block_till_done()
    assert hass.states.get(CONTROL).state == "cool"
    assert hass.states.get(CONTROL).attributes["temperature"] == 21.0
