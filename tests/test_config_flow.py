"""Config, options and subentry flows."""

from __future__ import annotations

from homeassistant.config_entries import SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.cozynomics.config_model import build_config
from custom_components.cozynomics.const import (
    DOMAIN,
    OPT_BOILER,
    OPT_GENERAL,
    SUBENTRY_COMPRESSOR_GROUP,
    SUBENTRY_ROOM,
)


async def test_user_flow_creates_entry(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.FORM

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            "outside_temp_entity": "sensor.outside",
            "gas": {"gas_price_source": "static", "gas_static_price": 1.35},
            "electricity": {"electricity_price_source": "none"},
            "defaults": {"default_comfort_band": 0.5, "default_window_override_minutes": 60},
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    entry = result["result"]
    assert entry.options[OPT_GENERAL]["gas_static_price"] == 1.35
    assert entry.options[OPT_GENERAL]["outside_temp_entity"] == "sensor.outside"
    assert entry.options[OPT_BOILER]["enabled"] is False


async def test_user_flow_requires_price_value(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"gas": {"gas_price_source": "entity"}, "electricity": {"electricity_price_source": "none"}},
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"gas": "price_entity_required"}


async def test_single_instance(hass: HomeAssistant, config_entry: MockConfigEntry) -> None:
    config_entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.ABORT


async def test_options_boiler(hass: HomeAssistant, config_entry: MockConfigEntry) -> None:
    config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    result = await hass.config_entries.options.async_init(config_entry.entry_id)
    assert result["type"] is FlowResultType.MENU
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": OPT_BOILER}
    )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"enabled": True, "protocol": "opentherm"}
    )
    assert result["errors"] == {"climate_entity": "boiler_entity_required"}

    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {"enabled": True, "protocol": "opentherm", "climate_entity": "climate.boiler"},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert config_entry.options[OPT_BOILER]["climate_entity"] == "climate.boiler"
    assert OPT_GENERAL in config_entry.options
    assert config_entry.runtime_data.config.data["boiler"]["enabled"] is True


async def test_room_subentry_add_and_edit(
    hass: HomeAssistant, config_entry: MockConfigEntry
) -> None:
    config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    result = await hass.config_entries.subentries.async_init(
        (config_entry.entry_id, SUBENTRY_ROOM), context={"source": SOURCE_USER}
    )
    assert result["step_id"] == "room"
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"name": "Living Room"}
    )
    assert result["step_id"] == "devices"
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"],
        {
            "thermostat_source": "virtual",
            "ac_entities": ["climate.living_room_ac"],
            "manual_radiator": True,
            "mode": "auto",
        },
    )
    # Adding goes on with Next; the last step saves.
    assert result["step_id"] == "settings" and result["last_step"] is not False
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"advanced": {"valve_idle": "off"}}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY

    (subentry,) = config_entry.subentries.values()
    assert subentry.unique_id == "living_room"
    assert subentry.data["room_id"] == "living_room"
    await hass.async_block_till_done()

    config = config_entry.runtime_data.config.data
    assert [r["id"] for r in config["rooms"]] == ["living_room"]
    assert hass.states.get("climate.cozynomics_living_room") is not None

    # Same name twice is refused.
    result = await hass.config_entries.subentries.async_init(
        (config_entry.entry_id, SUBENTRY_ROOM), context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"name": "living room"}
    )
    assert result["errors"] == {"name": "name_taken"}

    # Edit: a menu picks the part; saving it is done. Rename, keep the id.
    result = await config_entry.start_subentry_reconfigure_flow(hass, subentry.subentry_id)
    assert result["type"] is FlowResultType.MENU
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"next_step_id": "room"}
    )
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"name": "Lounge"}
    )
    assert result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()

    result = await config_entry.start_subentry_reconfigure_flow(hass, subentry.subentry_id)
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"next_step_id": "devices"}
    )
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"],
        {"thermostat_source": "virtual", "manual_radiator": False, "mode": "ac"},
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()

    (room,) = config_entry.runtime_data.config.data["rooms"]
    assert room["id"] == "living_room"
    assert room["name"] == "Lounge"
    assert room["mode"] == "ac"
    assert room["ac_entities"] == []
    assert room["valve_idle"] == "off"  # untouched by the edits


async def test_room_existing_thermostat_required(
    hass: HomeAssistant, config_entry: MockConfigEntry
) -> None:
    config_entry.add_to_hass(hass)
    result = await hass.config_entries.subentries.async_init(
        (config_entry.entry_id, SUBENTRY_ROOM), context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.subentries.async_configure(result["flow_id"], {"name": "Office"})
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"],
        {"thermostat_source": "existing", "manual_radiator": False, "mode": "auto"},
    )
    assert result["errors"] == {"thermostat_entity": "thermostat_required"}


async def test_compressor_group_rejects_shared_unit(
    hass: HomeAssistant, config_entry: MockConfigEntry
) -> None:
    config_entry.add_to_hass(hass)

    async def add(name: str, units: list[str]):
        result = await hass.config_entries.subentries.async_init(
            (config_entry.entry_id, SUBENTRY_COMPRESSOR_GROUP), context={"source": SOURCE_USER}
        )
        return await hass.config_entries.subentries.async_configure(
            result["flow_id"],
            {"name": name, "ac_entities": units, "can_heat": True, "can_cool": True},
        )

    assert (await add("Upstairs", ["climate.a", "climate.b"]))["type"] is FlowResultType.CREATE_ENTRY
    result = await add("Downstairs", ["climate.b"])
    assert result["errors"] == {"ac_entities": "ac_in_other_group"}

    config = build_config(config_entry)
    assert [g["name"] for g in config["compressor_groups"]] == ["Upstairs"]
