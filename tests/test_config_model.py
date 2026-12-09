"""Building the coordinator config from options and subentries."""

from __future__ import annotations

from homeassistant.config_entries import ConfigSubentryData
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.cozynomics.config_model import ac_unit_id, build_config
from custom_components.cozynomics.const import (
    DOMAIN,
    OPT_BOILER,
    OPT_GENERAL,
    SUBENTRY_COMPRESSOR_GROUP,
    SUBENTRY_ROOM,
)


def _entry(*subentries: ConfigSubentryData, options: dict | None = None) -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN, version=2, options=options or {}, subentries_data=list(subentries)
    )


def test_rooms_and_shared_compressor() -> None:
    entry = _entry(
        ConfigSubentryData(
            data={"room_id": "living", "name": "Living", "ac_entities": ["climate.living_ac"]},
            subentry_type=SUBENTRY_ROOM,
            title="Living",
            unique_id="living",
        ),
        ConfigSubentryData(
            data={"name": "Office", "ac_entities": ["climate.office_ac"], "radiator_entities": ["climate.office_trv"]},
            subentry_type=SUBENTRY_ROOM,
            title="Office",
            unique_id="office",
        ),
        ConfigSubentryData(
            data={
                "name": "Multi-split",
                "ac_entities": ["climate.living_ac", "climate.office_ac"],
                "power_entity": "sensor.outdoor_power",
                "can_cool": False,
            },
            subentry_type=SUBENTRY_COMPRESSOR_GROUP,
            title="Multi-split",
        ),
    )
    config = build_config(entry)

    rooms = {r["name"]: r for r in config["rooms"]}
    assert rooms["Living"]["id"] == "living"
    assert rooms["Living"]["thermostat_entity"] == "climate.cozynomics_living"
    assert rooms["Living"]["ac_unit_ids"] == [ac_unit_id("climate.living_ac")]
    assert rooms["Office"]["radiator_entities"] == ["climate.office_trv"]

    groups = config["compressor_groups"]
    assert len(groups) == 1
    assert groups[0]["can_cool"] is False
    assert {u["group_id"] for u in config["ac_units"]} == {groups[0]["id"]}


def test_ungrouped_ac_gets_its_own_group() -> None:
    entry = _entry(
        ConfigSubentryData(
            data={"room_id": "bed", "name": "Bedroom", "ac_entities": ["climate.bed_ac"]},
            subentry_type=SUBENTRY_ROOM,
            title="Bedroom",
            unique_id="bed",
        )
    )
    config = build_config(entry)
    (unit,) = config["ac_units"]
    (group,) = config["compressor_groups"]
    assert group["implicit"] is True
    assert unit["group_id"] == group["id"]


def test_general_defaults_and_price_sources() -> None:
    config = build_config(
        _entry(options={OPT_GENERAL: {"gas_usage_entity": "sensor.gas", "gas_price_source": "bogus"}})
    )
    general = config["general"]
    assert general["gas_usage_source"] == "manual"
    assert general["electricity_usage_source"] == "energy"
    assert general["gas_price_source"] == "none"
    assert general["default_comfort_band"] == 0.4
    assert config["boiler"]["enabled"] is False


def test_the_lowered_setpoint_keeps_its_old_away_name() -> None:
    """Stored as `away_setpoint` before 0.20, when Away lowered the boiler's
    thermostat too."""
    config = build_config(_entry(options={OPT_BOILER: {"away_setpoint": 12}}))
    assert config["boiler"]["lowered_setpoint"] == 12
    config = build_config(_entry(options={OPT_BOILER: {"lowered_setpoint": 14, "away_setpoint": 12}}))
    assert config["boiler"]["lowered_setpoint"] == 14


def test_schedule_pause_entities() -> None:
    config = build_config(
        _entry(options={OPT_GENERAL: {"schedule_pause_entities": ["input_boolean.away", "", "input_boolean.away"]}})
    )
    assert config["general"]["schedule_pause_entities"] == ["input_boolean.away"]


def test_room_size() -> None:
    from custom_components.cozynomics.config_model import room_size
    from custom_components.cozynomics.const import DEFAULT_CEILING_HEIGHT

    assert room_size({"floor_area": 26.97, "ceiling_height": 2.81}) == {
        "floor_area": 26.97,
        "ceiling_height": 2.81,
        "volume": 75.79,
    }
    assert room_size({"floor_area": 10}) == {
        "floor_area": 10.0,
        "ceiling_height": None,
        "volume": 10 * DEFAULT_CEILING_HEIGHT,
    }
    assert room_size({}) == {"floor_area": None, "ceiling_height": None, "volume": None}


def test_presets_left_empty_by_a_form_follow_the_defaults() -> None:
    """A form that stored None for presets keeps Comfort/Eco/Sleep; a list
    the user emptied on purpose stays empty."""
    from custom_components.cozynomics.config_model import normalise_general
    from custom_components.cozynomics.const import DEFAULT_GENERAL

    assert normalise_general({"schedule_presets": None})["schedule_presets"] == list(
        DEFAULT_GENERAL["schedule_presets"]
    )
    assert normalise_general({"schedule_presets": []})["schedule_presets"] == []
