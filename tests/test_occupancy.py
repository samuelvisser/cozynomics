"""Empty rooms: the setback while the room's occupancy entity is off, and
the room's own targets again as soon as it is on."""

from __future__ import annotations

from datetime import datetime, timedelta

from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from custom_components.cozynomics import occupancy
from custom_components.cozynomics.config_model import normalise_room

OCCUPIED = "binary_sensor.room_occupied"
ROOM = {"occupancy_entity": OCCUPIED}
GENERAL: dict = {}


def _noon() -> datetime:
    return dt_util.start_of_local_day() + timedelta(hours=12)


async def test_no_entity_means_no_setback(hass: HomeAssistant) -> None:
    assert occupancy.setback(hass, {}, GENERAL, 20, 25, _noon()) is None


async def test_empty_room_is_set_back_while_the_entity_is_off(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    freezer.move_to(_noon())
    hass.states.async_set(OCCUPIED, "off")
    result = occupancy.setback(hass, ROOM, GENERAL, 20, 25, _noon() + timedelta(minutes=21))
    assert result is not None
    assert (result.low, result.high) == (17.0, 28.0)
    assert "21 min" in occupancy.describe(result, heating=True)


async def test_someone_there_cancels_the_setback(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    freezer.move_to(_noon())
    hass.states.async_set(OCCUPIED, "on")
    assert occupancy.setback(hass, ROOM, GENERAL, 20, 25, _noon() + timedelta(hours=1)) is None


async def test_no_reading_counts_as_occupied(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    freezer.move_to(_noon())
    later = _noon() + timedelta(hours=1)
    for state in ("unavailable", "unknown"):
        hass.states.async_set(OCCUPIED, state)
        assert occupancy.setback(hass, ROOM, GENERAL, 20, 25, later) is None
    assert occupancy.setback(hass, {"occupancy_entity": "binary_sensor.gone"}, GENERAL, 20, 25, later) is None


async def test_setback_never_warms_or_cools_more(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    freezer.move_to(_noon())
    hass.states.async_set(OCCUPIED, "off")
    later = _noon() + timedelta(hours=1)
    # Already below the setback: nothing to change.
    assert occupancy.setback(hass, ROOM, GENERAL, 15, 30, later) is None


async def test_room_settings_win_over_the_house(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    freezer.move_to(_noon())
    hass.states.async_set(OCCUPIED, "off")
    room = {**ROOM, "occupancy_setback_heat": 16}
    general = {**GENERAL, "default_occupancy_setback_heat": 18}
    result = occupancy.setback(hass, room, general, 20, 25, _noon() + timedelta(minutes=6))
    assert result is not None and result.low == 16
    result = occupancy.setback(hass, ROOM, general, 20, 25, _noon() + timedelta(minutes=6))
    assert result is not None and result.low == 18


def test_a_single_sensor_from_before_is_still_read() -> None:
    """Before 0.21 a room listed sensors that CozyNomics combined. One still
    reads as the room's entity; several need a group in Home Assistant."""
    assert normalise_room("room", {"name": "Room", "occupancy_entities": [OCCUPIED]})["occupancy_entity"] == OCCUPIED
    assert normalise_room("room", {"name": "Room", "occupancy_entities": [OCCUPIED, "binary_sensor.b"]})["occupancy_entity"] is None
    assert normalise_room("room", {"name": "Room", "occupancy_entity": OCCUPIED})["occupancy_entity"] == OCCUPIED
