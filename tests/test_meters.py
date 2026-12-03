"""Each room's own meters (meters.py)."""

from __future__ import annotations

from datetime import timedelta

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from custom_components.cozynomics.meters import RoomMeters, ac_direction, ac_shares, radiator_weights

GAS = "sensor.gas_use_space_heating"
POWER = "sensor.outdoor_unit_power"


def _config(**boiler) -> dict:
    return {
        "general": {"gas_heating_entity": GAS},
        "boiler": {"enabled": True, **boiler},
        "rooms": [
            {"id": "living", "volume": 60.0, "manual_radiator": True, "ac_unit_ids": ["living_ac"]},
            {"id": "bedroom", "volume": 30.0, "radiator_entities": ["climate.bed_valve"], "ac_unit_ids": ["bed_ac"]},
        ],
        "compressor_groups": [{"id": "outdoor", "power_entity": POWER}],
        "ac_units": [
            {"id": "living_ac", "group_id": "outdoor", "climate_entity": "climate.living_ac"},
            {"id": "bed_ac", "group_id": "outdoor", "climate_entity": "climate.bed_ac"},
        ],
    }


def test_which_way_an_ac_works(hass: HomeAssistant) -> None:
    hass.states.async_set("climate.a", "heat", {"hvac_action": "heating"})
    hass.states.async_set("climate.b", "heat", {"hvac_action": "idle"})
    hass.states.async_set("climate.c", "cool")  # no action reported: the mode says
    hass.states.async_set("climate.d", "heat_cool")  # auto without an action: unknown
    hass.states.async_set("climate.e", "off", {"hvac_action": "off"})
    assert [ac_direction(hass, f"climate.{x}") for x in "abcde"] == ["heat", None, "cool", None, None]


def test_the_outdoor_unit_is_split_over_the_running_units(hass: HomeAssistant) -> None:
    hass.states.async_set(POWER, "900")
    hass.states.async_set("climate.living_ac", "heat", {"hvac_action": "heating"})
    hass.states.async_set("climate.bed_ac", "cool", {"hvac_action": "cooling"})
    assert ac_shares(hass, _config()) == {("living", "ac_heat"): 450.0, ("bedroom", "ac_cool"): 450.0}

    hass.states.async_set("climate.bed_ac", "off")
    assert ac_shares(hass, _config()) == {("living", "ac_heat"): 900.0}
    hass.states.async_set("climate.living_ac", "heat", {"hvac_action": "idle"})
    assert ac_shares(hass, _config()) == {}  # standby: nobody's heat


def test_radiators_take_gas_by_opening_and_size(hass: HomeAssistant) -> None:
    hass.states.async_set("climate.bed_valve", "heat", {"hvac_action": "heating"})
    weights = radiator_weights(hass, _config(other_radiator_volume=40), {"living": 0.5}, True)
    # No opening control found: a heating valve counts as fully open.
    assert weights == {"bedroom": 30.0, "living": 30.0, "_other": 40.0}
    # The boiler is off: manual radiators and the rest take nothing.
    assert radiator_weights(hass, _config(), {"living": 0.5}, False) == {"bedroom": 30.0}


async def test_meters_add_up_what_each_room_used(hass: HomeAssistant) -> None:
    meters = RoomMeters(hass)
    config = _config(other_radiator_volume=30)
    now = dt_util.utcnow()
    hass.states.async_set(POWER, "1000")
    hass.states.async_set("climate.living_ac", "heat", {"hvac_action": "heating"})
    hass.states.async_set("climate.bed_ac", "off")
    hass.states.async_set("climate.bed_valve", "heat", {"hvac_action": "heating"})
    hass.states.async_set(GAS, "100.0")
    meters.update(config, manual_settings={"living": 0.5}, boiler_firing=True, now=now)
    for minute in range(1, 61):  # an hour of 1 kW heating in the living room
        meters.update(config, manual_settings={"living": 0.5}, boiler_firing=True, now=now + timedelta(minutes=minute))
    assert meters.total("living", "ac_heat") == pytest.approx(1.0)
    assert meters.total("bedroom", "ac_heat") == 0.0
    # 0.9 m³ of gas: living 30 (60 x 0.5), bedroom 30, the rest 30.
    hass.states.async_set(GAS, "100.9")
    meters.update(config, manual_settings={"living": 0.5}, boiler_firing=True, now=now + timedelta(minutes=61))
    assert meters.total("living", "boiler_heat") == pytest.approx(0.3, rel=0.02)
    assert meters.total("bedroom", "boiler_heat") == pytest.approx(0.3, rel=0.02)
    # Every channel of every room has a meter, used or not.
    assert set(meters.totals["bedroom"]) == {"boiler_heat", "ac_heat", "ac_cool"}


async def test_a_long_pause_is_not_billed(hass: HomeAssistant) -> None:
    meters = RoomMeters(hass)
    config = _config()
    now = dt_util.utcnow()
    hass.states.async_set(POWER, "1200")
    hass.states.async_set("climate.living_ac", "heat", {"hvac_action": "heating"})
    meters.update(config, now=now)
    meters.update(config, now=now + timedelta(hours=3))  # a restart in between
    assert meters.total("living", "ac_heat") == pytest.approx(1.2 * 5 / 60)
