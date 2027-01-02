"""Keeping the boiler's own thermostat from calling by itself, through its
temperature calibration (thermostat_hold.py)."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.cozynomics import history
from custom_components.cozynomics.const import DEFAULT_BOILER
from custom_components.cozynomics.corrections import READINGS
from custom_components.cozynomics.roomtemp import room_current
from custom_components.cozynomics.samples import SeriesRequest
from custom_components.cozynomics.thermostat_hold import (
    SETTLE,
    ThermostatHold,
    hold_offset,
    shifted_history,
)

CLIMATE = "climate.wall_thermostat"
TEMP = "sensor.wall_thermostat_temperature"
WATER = "sensor.wall_thermostat_water_temperature"
CAL = "number.wall_thermostat_calibration"

BOILER = {
    **DEFAULT_BOILER,
    "enabled": True,
    "demand_strategy": "flow_setpoint",
    "climate_entity": CLIMATE,
    "thermostat_calibration_entity": CAL,
}
ROOM = {
    "id": "lounge",
    "linked_thermostat": CLIMATE,
    "temperature_sources": [{"entity": TEMP, "weight": 100, "offset": 0}],
}


def test_offset_covers_the_gap_in_steps() -> None:
    # Room 18.2, setpoint 19, margin 0.5: 1.3 needed, 1.5 in steps.
    assert hold_offset(0.0, 19, 18.2, 0.5, 3.0) == 1.5
    # Still enough and not much more: left as it is.
    assert hold_offset(1.5, 19, 18.4, 0.5, 3.0) == 1.5
    # Warmer by far: comes down.
    assert hold_offset(3.0, 19, 19.0, 0.5, 3.0) == 0.5
    # Warm enough without: nothing, or a small one left.
    assert hold_offset(0.0, 19, 20.0, 0.5, 3.0) == 0.0
    assert hold_offset(0.5, 19, 20.0, 0.5, 3.0) == 0.5
    # Never past the maximum.
    assert hold_offset(0.0, 19, 14.0, 0.5, 3.0) == 3.0
    assert hold_offset(3.0, 19, 14.0, 0.5, 3.0) == 3.0


def _devices(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(domain="mqtt")
    entry.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={("mqtt", "wall")}
    )
    registry = er.async_get(hass)
    for entity_id in (CLIMATE, TEMP, WATER, CAL):
        domain, _, object_id = entity_id.partition(".")
        registry.async_get_or_create(
            domain, "mqtt", object_id, suggested_object_id=object_id,
            device_id=device.id, config_entry=entry,
        )


def _states(hass: HomeAssistant, real: float, offset: float, setpoint: float = 19.0) -> None:
    hass.states.async_set(
        CLIMATE, "heat",
        {"current_temperature": real + offset, "target_temp_low": setpoint, "target_temp_high": 26,
         "supported_features": 386},
    )
    hass.states.async_set(TEMP, str(real + offset))
    hass.states.async_set(WATER, "55")
    hass.states.async_set(CAL, str(offset), {"min": -12.5, "max": 12.5, "step": 0.1})


def _capture(hass: HomeAssistant) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []

    async def set_value(call: ServiceCall) -> None:
        calls.append(dict(call.data))

    hass.services.async_register("number", "set_value", set_value)
    return calls


async def test_raised_while_no_boiler_heat_wanted(hass: HomeAssistant) -> None:
    _devices(hass)
    _states(hass, 18.2, 0.0)
    calls = _capture(hass)
    hold = ThermostatHold()
    now = dt_util.utcnow()
    await hold.async_apply(hass, BOILER, [ROOM], set(), set(), now)
    assert calls == [{"entity_id": CAL, "value": 1.5}]
    # Until the thermostat reports with the new shift, it reads as before.
    assert room_current(hass, ROOM) == pytest.approx(18.2)
    _states(hass, 18.2, 1.5)
    await hold.async_apply(hass, BOILER, [ROOM], set(), set(), now + timedelta(seconds=30))
    assert not hold.status.settling
    assert hold.status.offset == 1.5
    # Corrected back: the room reads its real temperature...
    assert room_current(hass, ROOM) == pytest.approx(18.2)
    # ...and the boiler's water sensor on the same device is left alone.
    assert READINGS.shift(WATER) is None
    assert len(calls) == 1


async def test_back_to_zero_once_the_room_wants_the_boiler(hass: HomeAssistant) -> None:
    _devices(hass)
    _states(hass, 18.2, 1.5)
    calls = _capture(hass)
    hold = ThermostatHold()
    await hold.async_apply(hass, BOILER, [ROOM], {"lounge"}, set(), dt_util.utcnow())
    assert calls == [{"entity_id": CAL, "value": 0.0}]


async def test_a_stale_report_stays_frozen_until_settled(hass: HomeAssistant) -> None:
    _devices(hass)
    _states(hass, 18.2, 0.0)
    _capture(hass)
    hold = ThermostatHold()
    now = dt_util.utcnow()
    await hold.async_apply(hass, BOILER, [ROOM], set(), set(), now)
    # The calibration shows the new value but the temperature doesn't
    # carry it yet: still the reading from before.
    hass.states.async_set(CAL, "1.5", {"min": -12.5, "max": 12.5, "step": 0.1})
    await hold.async_apply(hass, BOILER, [ROOM], set(), set(), now + timedelta(minutes=1))
    assert hold.status.settling
    assert room_current(hass, ROOM) == pytest.approx(18.2)
    # After SETTLE the readings count as they are.
    hold.observe(hass, BOILER, [ROOM], now + SETTLE)
    assert not hold.status.settling
    assert room_current(hass, ROOM) == pytest.approx(16.7)


async def test_after_a_restart_the_shift_is_read_back(hass: HomeAssistant) -> None:
    _devices(hass)
    _states(hass, 18.0, 2.0)
    calls = _capture(hass)
    hold = ThermostatHold()
    assert hold.observe(hass, BOILER, [ROOM], dt_util.utcnow())
    assert room_current(hass, ROOM) == pytest.approx(18.0)
    # Rooms still holding just after the restart: nothing is changed.
    await hold.async_apply(hass, BOILER, [ROOM], set(), {"lounge"}, dt_util.utcnow())
    assert calls == []


async def test_unknown_calibration_leaves_the_reading_out(hass: HomeAssistant) -> None:
    _devices(hass)
    _states(hass, 18.0, 2.0)
    hass.states.async_set(CAL, "unavailable")
    hold = ThermostatHold()
    hold.observe(hass, BOILER, [ROOM], dt_util.utcnow())
    assert room_current(hass, ROOM) is None


@pytest.mark.parametrize(
    "boiler",
    [
        {**BOILER, "thermostat_calibration_entity": None},
        {**BOILER, "demand_strategy": "thermostat_setpoint"},
        {**BOILER, "enabled": False},
    ],
)
async def test_off(hass: HomeAssistant, boiler: dict) -> None:
    _devices(hass)
    _states(hass, 18.0, 2.0)
    calls = _capture(hass)
    hold = ThermostatHold()
    await hold.async_apply(hass, boiler, [ROOM], set(), set(), dt_util.utcnow())
    assert calls == []
    assert not hold.status.active
    assert room_current(hass, ROOM) == pytest.approx(20.0)


async def test_short_when_the_room_is_too_cold(hass: HomeAssistant) -> None:
    _devices(hass)
    _states(hass, 15.0, 0.0)
    calls = _capture(hass)
    hold = ThermostatHold()
    await hold.async_apply(hass, BOILER, [ROOM], set(), set(), dt_util.utcnow())
    assert calls == [{"entity_id": CAL, "value": 3.0}]
    assert hold.status.short


async def test_thermostat_off_or_room_off_means_no_shift(hass: HomeAssistant) -> None:
    _devices(hass)
    # Room off: the linked thermostat sits at standby, far below the room.
    _states(hass, 18.0, 1.5, setpoint=5.0)
    calls = _capture(hass)
    hold = ThermostatHold()
    await hold.async_apply(hass, BOILER, [ROOM], set(), set(), dt_util.utcnow())
    assert calls == [{"entity_id": CAL, "value": 0.0}]


async def test_learning_takes_the_shift_off(hass: HomeAssistant) -> None:
    _devices(hass)
    assert shifted_history(hass, BOILER, [ROOM]) == {CLIMATE: CAL, TEMP: CAL}

    first = dt_util.start_of_local_day(dt_util.now()) - timedelta(hours=4)

    class Reader:
        async def statistics(self, entity_id, start, end, statistic):
            if entity_id == TEMP:
                return {first + timedelta(hours=i): 20.0 for i in range(3)}
            return {}

        async def states(self, entity_id, start, end, statistic):
            if entity_id == CAL:
                return {first: 2.0, first + timedelta(hours=1): 0.5}
            return {}

    policy = history.TrustPolicy.from_general(
        {"data_trusted_from": (first - timedelta(days=1)).date().isoformat()}
    )
    samples = await history.async_series(
        hass, policy, SeriesRequest(TEMP, minus=CAL), timedelta(hours=6),
        now=first + timedelta(hours=4), reader=Reader(),
    )
    assert [s.value for s in samples if s.trusted] == [18.0, 19.5, 20.0]


async def test_ac_only_leaves_the_thermostat_alone(hass: HomeAssistant) -> None:
    _devices(hass)
    _states(hass, 18.2, 1.5)
    calls = _capture(hass)
    hold = ThermostatHold()
    await hold.async_apply(hass, BOILER, [ROOM], set(), set(), dt_util.utcnow(), hands_off=True)
    assert calls == [{"entity_id": CAL, "value": 0.0}]
    # Once at 0 it stays there, however cold the room.
    _states(hass, 15.0, 0.0)
    await hold.async_apply(
        hass, BOILER, [ROOM], set(), set(), dt_util.utcnow() + SETTLE, hands_off=True
    )
    assert len(calls) == 1
