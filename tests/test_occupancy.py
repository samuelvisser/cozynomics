"""Empty rooms: the setback while nobody is there, and the room's own
targets again as soon as someone is seen."""

from __future__ import annotations

from datetime import datetime, timedelta

from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from custom_components.cozynomics import occupancy

MMWAVE = "binary_sensor.room_presence"
PIR = "binary_sensor.room_motion"
ROOM = {"occupancy_entities": [MMWAVE, PIR]}
GENERAL = {"occupancy_start": "09:00:00", "occupancy_end": "21:00:00"}


def _noon() -> datetime:
    return dt_util.start_of_local_day() + timedelta(hours=12)


async def test_no_sensors_means_no_setback(hass: HomeAssistant) -> None:
    assert occupancy.setback(hass, {}, GENERAL, 20, 25, _noon()) is None


async def test_empty_room_is_set_back_after_the_wait(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    freezer.move_to(_noon())
    hass.states.async_set(MMWAVE, "off")
    hass.states.async_set(PIR, "off")

    assert (
        occupancy.setback(hass, ROOM, GENERAL, 20, 25, _noon() + timedelta(minutes=19))
        is None
    )
    result = occupancy.setback(
        hass, ROOM, GENERAL, 20, 25, _noon() + timedelta(minutes=21)
    )
    assert result is not None
    assert (result.low, result.high) == (17.0, 28.0)
    assert "21 min" in occupancy.describe(result, heating=True)


async def test_anyone_seen_cancels_the_setback(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    freezer.move_to(_noon())
    hass.states.async_set(MMWAVE, "off")
    hass.states.async_set(PIR, "on")
    assert (
        occupancy.setback(hass, ROOM, GENERAL, 20, 25, _noon() + timedelta(hours=1))
        is None
    )


async def test_unavailable_sensors_are_left_out(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    freezer.move_to(_noon())
    hass.states.async_set(MMWAVE, "unavailable")
    hass.states.async_set(PIR, "off")
    later = _noon() + timedelta(hours=1)
    assert occupancy.setback(hass, ROOM, GENERAL, 20, 25, later) is not None

    # With no sensor reading at all, the room counts as occupied.
    hass.states.async_set(PIR, "unavailable")
    assert occupancy.setback(hass, ROOM, GENERAL, 20, 25, later) is None


async def test_no_setback_outside_occupancy_hours(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    evening = dt_util.start_of_local_day() + timedelta(hours=21, minutes=30)
    freezer.move_to(evening - timedelta(hours=2))
    hass.states.async_set(MMWAVE, "off")
    hass.states.async_set(PIR, "off")
    assert occupancy.setback(hass, ROOM, GENERAL, 20, 25, evening) is None


async def test_setback_never_warms_or_cools_more(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    freezer.move_to(_noon())
    hass.states.async_set(MMWAVE, "off")
    later = _noon() + timedelta(hours=1)
    # Already below the setback: nothing to change.
    assert occupancy.setback(hass, ROOM, GENERAL, 15, 30, later) is None


async def test_room_settings_win_over_the_house(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    freezer.move_to(_noon())
    hass.states.async_set(MMWAVE, "off")
    room = {**ROOM, "occupancy_setback_heat": 16, "occupancy_empty_minutes": 5}
    general = {**GENERAL, "default_occupancy_setback_heat": 18}
    result = occupancy.setback(
        hass, room, general, 20, 25, _noon() + timedelta(minutes=6)
    )
    assert result is not None and result.low == 16
