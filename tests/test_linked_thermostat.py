"""A wall thermostat linked to a room's virtual thermostat (linked_thermostat.py)."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigSubentryData
from homeassistant.const import EVENT_CALL_SERVICE
from homeassistant.core import Context, Event, HomeAssistant, State, callback
from pytest_homeassistant_custom_component.common import MockConfigEntry, mock_restore_cache

from custom_components.cozynomics.const import (
    DEFAULT_BOILER,
    DOMAIN,
    OPT_BOILER,
    OPT_GENERAL,
    SUBENTRY_ROOM,
)
from custom_components.cozynomics.migration import CONFIG_ENTRY_VERSION

THERMOSTAT = "climate.cozynomics_living_room"
EMMA = "climate.emma"
AC = "climate.living_room_ac"
# Range only, like a Plugwise Emma in Zigbee2MQTT.
RANGE_ONLY = 2 | 128 | 256


def _emma(hass: HomeAssistant, low: float, high: float = 26.0, mode: str = "heat", **kw: Any) -> None:
    hass.states.async_set(
        EMMA,
        mode,
        {
            "target_temp_low": low,
            "target_temp_high": high,
            "current_temperature": 18.0,
            "min_temp": 5,
            "max_temp": 30,
            "target_temp_step": 0.5,
            "supported_features": RANGE_ONLY,
        },
        **kw,
    )


async def _setup(
    hass: HomeAssistant, emma_low: float = 19.0, **boiler: Any
) -> tuple[MockConfigEntry, list[dict]]:
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=CONFIG_ENTRY_VERSION,
        unique_id=DOMAIN,
        options={OPT_GENERAL: {}, OPT_BOILER: {**DEFAULT_BOILER, **boiler}},
        subentries_data=[
            ConfigSubentryData(
                data={
                    "room_id": "living_room",
                    "name": "Living room",
                    "thermostat_source": "virtual",
                    "linked_thermostat": EMMA,
                    "current_temp_entity": "sensor.living_room_temperature",
                    "ac_entities": [AC],
                },
                subentry_type=SUBENTRY_ROOM,
                title="Living room",
                unique_id="living_room",
            )
        ],
    )
    entry.add_to_hass(hass)
    hass.states.async_set("sensor.living_room_temperature", "18.0")
    hass.states.async_set(AC, "off", {"temperature": 20, "target_temp_step": 1})
    _emma(hass, emma_low)
    sent: list[dict] = []

    @callback
    def _record(event: Event) -> None:
        data = event.data.get("service_data", {})
        if event.data.get("domain") == "climate" and data.get("entity_id") == EMMA:
            sent.append({"service": event.data["service"], **data})

    hass.bus.async_listen(EVENT_CALL_SERVICE, _record)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry, sent


async def _set(hass: HomeAssistant, **data: Any) -> None:
    await hass.services.async_call(
        "climate", "set_temperature", {"entity_id": THERMOSTAT, **data}, blocking=True
    )
    await hass.async_block_till_done()


async def test_the_room_setpoint_goes_to_the_wall_thermostat(hass: HomeAssistant) -> None:
    _, sent = await _setup(hass)
    await _set(hass, hvac_mode="heat", target_temp_low=21, target_temp_high=25)

    assert sent[-1] == {
        "service": "set_temperature",
        "entity_id": EMMA,
        "target_temp_low": 21.0,
        "target_temp_high": 25.0,
    }
    # Only setpoints: the wall thermostat's mode is its own.
    assert not [call for call in sent if call["service"] == "set_hvac_mode"]


async def test_turning_the_wall_thermostat_sets_the_room(hass: HomeAssistant) -> None:
    entry, _ = await _setup(hass)
    await _set(hass, hvac_mode="heat", target_temp_low=19, target_temp_high=25)

    _emma(hass, 21.5, 25.0, context=Context())
    await hass.async_block_till_done()

    state = hass.states.get(THERMOSTAT)
    assert state.attributes["target_temp_low"] == 21.5
    assert entry.runtime_data.coordinator.room_decisions["living_room"].target == 21.5


async def test_the_echo_of_what_cozynomics_sent_changes_nothing(hass: HomeAssistant) -> None:
    _, sent = await _setup(hass)
    await _set(hass, hvac_mode="heat", target_temp_low=19, target_temp_high=25)
    await hass.services.async_call(
        "climate", "set_hvac_mode", {"entity_id": THERMOSTAT, "hvac_mode": "off"}, blocking=True
    )
    await hass.async_block_till_done()

    # Off: the wall thermostat goes to the house's standby, mode untouched.
    standby = DEFAULT_BOILER["valve_standby_temp"]
    assert sent[-1]["target_temp_low"] == standby

    # The device reports it back, with a context of its own (Zigbee2MQTT).
    _emma(hass, standby, sent[-1]["target_temp_high"], context=Context())
    await hass.async_block_till_done()
    assert hass.states.get(THERMOSTAT).state == "off"


async def test_switching_the_wall_thermostat_off_leaves_the_room_on(hass: HomeAssistant) -> None:
    await _setup(hass)
    await _set(hass, hvac_mode="heat", target_temp_low=20, target_temp_high=25)

    _emma(hass, 20.0, 25.0, mode="off", context=Context())
    await hass.async_block_till_done()

    state = hass.states.get(THERMOSTAT)
    assert (state.state, state.attributes["target_temp_low"]) == ("heat", 20.0)


async def test_turning_the_wall_thermostat_up_turns_an_off_room_on(hass: HomeAssistant) -> None:
    await _setup(hass)
    await _set(hass, hvac_mode="heat", target_temp_low=20, target_temp_high=25)
    await hass.services.async_call(
        "climate", "set_hvac_mode", {"entity_id": THERMOSTAT, "hvac_mode": "off"}, blocking=True
    )
    await hass.async_block_till_done()

    _emma(hass, 21.0, 25.0, context=Context())
    await hass.async_block_till_done()

    state = hass.states.get(THERMOSTAT)
    assert (state.state, state.attributes["target_temp_low"]) == ("heat", 21.0)


async def test_a_setpoint_put_on_the_wall_while_ha_was_down_is_kept(hass: HomeAssistant) -> None:
    """At startup the room takes what the wall thermostat shows."""
    mock_restore_cache(
        hass, [State(THERMOSTAT, "heat", {"target_temp_low": 19.0, "target_temp_high": 25.0})]
    )
    await _setup(hass, emma_low=22.0)

    assert hass.states.get(THERMOSTAT).attributes["target_temp_low"] == 22.0


async def test_the_boilers_own_thermostat_is_left_to_ac_only(hass: HomeAssistant) -> None:
    """Linked to the boiler's thermostat: while heat source AC only holds
    that one at the lowered setpoint, the link stays out of it."""
    entry, sent = await _setup(hass, climate_entity=EMMA, lowered_setpoint=14)
    await _set(hass, hvac_mode="heat", target_temp_low=20, target_temp_high=25)
    sent.clear()

    await entry.runtime_data.coordinator.async_set_heat_source("ac_only")
    await hass.async_block_till_done()

    standby = DEFAULT_BOILER["valve_standby_temp"]
    assert [call["target_temp_low"] for call in sent] == [14.0]
    assert standby != 14.0
