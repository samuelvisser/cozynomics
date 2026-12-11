"""Open windows, heating that doesn't warm a room, and silent sensors."""

from __future__ import annotations

from datetime import timedelta

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from custom_components.cozynomics.coordinator import HeatingCheck
from custom_components.cozynomics.roomtemp import TemperatureSource, room_temperature
from custom_components.cozynomics.windows import (
    RoomWindow,
    WindowSettings,
    hot_water_in_use,
    slope_per_hour,
)

WINDOW = "binary_sensor.office_window"


async def test_window_sensor_delays(hass: HomeAssistant) -> None:
    settings = WindowSettings(open_delay=30, close_delay=60)
    room = RoomWindow()
    hass.states.async_set(WINDOW, "on")
    t0 = dt_util.utcnow()
    # Just opened: someone walking through doesn't pause the room.
    assert room.update(hass, [WINDOW], t0 + timedelta(seconds=10), settings) is None
    assert room.update(hass, [WINDOW], t0 + timedelta(seconds=31), settings) == "sensor"

    hass.states.async_set(WINDOW, "off")
    t1 = dt_util.utcnow()
    # Closed again: paused until the air settles.
    assert room.update(hass, [WINDOW], t1 + timedelta(seconds=30), settings) == "sensor"
    assert room.update(hass, [WINDOW], t1 + timedelta(seconds=61), settings) is None


async def test_window_open_too_long_heats_again(hass: HomeAssistant) -> None:
    settings = WindowSettings(open_delay=0, override_minutes=120)
    room = RoomWindow()
    hass.states.async_set(WINDOW, "on")
    t0 = dt_util.utcnow()
    assert room.update(hass, [WINDOW], t0, settings) == "sensor"
    assert room.update(hass, [WINDOW], t0 + timedelta(minutes=119), settings) == "sensor"
    assert room.update(hass, [WINDOW], t0 + timedelta(minutes=121), settings) is None


def _feed(room: RoomWindow, start, temps: list[float], step=timedelta(minutes=1)):
    for i, temp in enumerate(temps):
        room.add_sample(start + i * step, temp)
    return start + (len(temps) - 1) * step


async def test_temperature_drop_means_an_open_window(hass: HomeAssistant) -> None:
    settings = WindowSettings(drop_detection=True, drop_rate=3.0, drop_min=1.0, drop_max_minutes=30)
    room = RoomWindow()
    t0 = dt_util.utcnow()
    # 20 °C falling 0.15 °C a minute: 9 °C/h, 1.5 °C in 10 minutes.
    now = _feed(room, t0, [20 - 0.15 * i for i in range(11)])
    assert room.update(hass, [], now, settings) == "drop"
    # The window is closed and the temperature recovers: the pause ends.
    now = _feed(room, now + timedelta(minutes=1), [18.5 + 0.1 * i for i in range(16)])
    assert room.update(hass, [], now, settings) is None


async def test_drop_pause_has_a_limit(hass: HomeAssistant) -> None:
    settings = WindowSettings(drop_detection=True, drop_max_minutes=10)
    room = RoomWindow()
    t0 = dt_util.utcnow()
    now = _feed(room, t0, [20 - 0.15 * i for i in range(11)])
    assert room.update(hass, [], now, settings) == "drop"
    # Still falling, but the pause has lasted long enough.
    now = _feed(room, now + timedelta(minutes=1), [18.4 - 0.15 * i for i in range(12)])
    assert room.update(hass, [], now, settings) is None
    # And it rests 15 minutes before pausing again (tado° does the same),
    # rather than pausing again on the very same fall.
    now = _feed(room, now + timedelta(minutes=1), [16.6 - 0.15 * i for i in range(10)])
    assert room.update(hass, [], now, settings) is None
    now = _feed(room, now + timedelta(minutes=1), [15.1 - 0.15 * i for i in range(11)])
    assert room.update(hass, [], now, settings) == "drop"


async def test_rounding_and_cooling_are_not_windows(hass: HomeAssistant) -> None:
    settings = WindowSettings(drop_detection=True)
    room = RoomWindow()
    t0 = dt_util.utcnow()
    # An AC sensor that reports in 0.5 °C steps ticks down once.
    now = _feed(room, t0, [20.0] * 7 + [19.5] * 8)
    assert room.update(hass, [], now, settings) is None
    # A room being cooled is supposed to get cooler.
    room = RoomWindow()
    now = _feed(room, t0, [26 - 0.2 * i for i in range(11)])
    assert room.update(hass, [], now, settings, cooling=True) is None
    # Off by default.
    room = RoomWindow()
    now = _feed(room, t0, [20 - 0.2 * i for i in range(11)])
    assert room.update(hass, [], now, WindowSettings()) is None


SHOWER = "binary_sensor.bathroom_shower"


async def test_steam_clearing_is_not_a_window(hass: HomeAssistant, freezer) -> None:
    """After a shower the room cools fast as the steam clears; the
    temperature stays real, but the fall doesn't pause the room."""
    settings = WindowSettings(drop_detection=True)
    t0 = dt_util.utcnow()
    hass.states.async_set(SHOWER, "on")
    assert hot_water_in_use(hass, [SHOWER], t0)
    room = RoomWindow()
    # 22.9 °C falling 2 °C in 8 minutes (bathroom, 8 Dec 2026).
    now = _feed(room, t0, [22.9 - 0.25 * i for i in range(9)])
    assert room.update(hass, [], now, settings, hot_water=True) is None
    # Off again, but the steam is still clearing for a while.
    hass.states.async_set(SHOWER, "off")
    assert hot_water_in_use(hass, [SHOWER], dt_util.utcnow() + timedelta(minutes=29))
    assert not hot_water_in_use(hass, [SHOWER], dt_util.utcnow() + timedelta(minutes=31))
    # Without hot water the same fall is a window.
    room = RoomWindow()
    now = _feed(room, t0, [22.9 - 0.25 * i for i in range(9)])
    assert room.update(hass, [], now, settings) == "drop"


async def test_hot_water_sensor_without_data_says_nothing(hass: HomeAssistant) -> None:
    now = dt_util.utcnow()
    assert not hot_water_in_use(hass, [], now)
    assert not hot_water_in_use(hass, ["binary_sensor.missing"], now)
    hass.states.async_set(SHOWER, "unavailable")
    assert not hot_water_in_use(hass, [SHOWER], now)


def test_slope() -> None:
    t0 = dt_util.utcnow()
    samples = [(t0 + timedelta(minutes=i), 20 - 0.1 * i) for i in range(10)]
    assert slope_per_hour(samples) == pytest.approx(-6.0)
    assert slope_per_hour(samples[:1]) is None


def test_heating_check() -> None:
    t0 = dt_util.utcnow()
    check = HeatingCheck("heat", t0, 18.0)
    # Not yet due.
    check, problem = check.problem(t0 + timedelta(minutes=30), 18.1, 60, 0.3)
    assert problem is None
    # An hour without getting 0.3 °C warmer.
    check, problem = check.problem(t0 + timedelta(minutes=61), 18.1, 60, 0.3)
    assert problem is not None and "not getting warmer" in problem
    # It warms up: the clock starts again.
    check, problem = check.problem(t0 + timedelta(minutes=70), 18.4, 60, 0.3)
    assert problem is None
    assert check.start == 18.4
    # Cooling is judged the other way round.
    cool = HeatingCheck("cool", t0, 26.0)
    _, problem = cool.problem(t0 + timedelta(minutes=61), 26.5, 60, 0.3)
    assert problem is not None and "not getting cooler" in problem


async def test_silent_sensors_are_left_out(hass: HomeAssistant, freezer) -> None:
    hass.states.async_set("sensor.ac", "19.5")
    hass.states.async_set("sensor.wall", "17.0")
    sources = [TemperatureSource("sensor.ac", 100, -1.5), TemperatureSource("sensor.wall")]
    assert room_temperature(hass, sources, timedelta(hours=3)) == 17.5
    freezer.tick(timedelta(hours=4))
    hass.states.async_set("sensor.wall", "17.0", force_update=True)
    # The AC sensor went quiet while the wall sensor reports: left out.
    assert room_temperature(hass, sources, timedelta(hours=3)) == 17.0
    assert room_temperature(hass, sources) == 17.5
    # A lone quiet sensor: no temperature, hands off (see roomtemp.py).
    assert room_temperature(hass, sources[:1], timedelta(hours=3)) is None


async def test_no_drop_detection_on_an_acs_own_reading(hass: HomeAssistant) -> None:
    """An AC's own reading falls by degrees once it stops blowing: a room that
    reads only its AC (the AC entity, or a sensor of the AC's device) has
    no temperature to judge a window by."""
    from homeassistant.helpers import device_registry as dr, entity_registry as er
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    from custom_components.cozynomics.windows import reads_only_ac

    entry = MockConfigEntry(domain="esphome")
    entry.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={("esphome", "clim2")}
    )
    registry = er.async_get(hass)
    ac = registry.async_get_or_create(
        "climate", "esphome", "clim2_climate", device_id=device.id, config_entry=entry
    ).entity_id
    ac_temp = registry.async_get_or_create(
        "sensor", "esphome", "clim2_temperature", device_id=device.id, config_entry=entry
    ).entity_id

    def room(*sources: tuple[str, float]) -> dict:
        return {
            "ac_entities": [ac],
            "temperature_sources": [{"entity": e, "weight": w} for e, w in sources],
        }

    assert reads_only_ac(hass, room((ac_temp, 100)))
    assert reads_only_ac(hass, room((ac, 100)))
    assert reads_only_ac(hass, room((ac_temp, 100), ("sensor.room", 0)))  # weight 0 isn't used
    assert not reads_only_ac(hass, room((ac_temp, 100), ("sensor.room", 50)))
    assert not reads_only_ac(hass, room(("sensor.room", 100)))
    assert not reads_only_ac(hass, {"temperature_sources": [{"entity": ac_temp}]})
