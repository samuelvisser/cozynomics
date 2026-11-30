"""Gas flow rate is derived from the per-tick gas_total increment (gas_added
/ dt * 3600 -> m³/h), so it should be zero whenever the boiler isn't firing
and scale correctly with dt whenever it is."""

import random

from cn_simulator.config import Config
from cn_simulator.house import House, RoomState
from cn_simulator.registry import Registry
from cn_simulator.subsystems import boiler


def _cfg() -> Config:
    return Config()


def _house() -> House:
    # boiler.tick averages room temps for its current_temp mirror, so it
    # needs at least one room populated, same as test_rooms.py's setup.
    house = House()
    house.rooms["test_room"] = RoomState(temp=18.0)
    return house


def test_gas_flow_rate_zero_when_boiler_idle():
    cfg = _cfg()
    house = _house()
    reg = Registry()
    boiler.build(cfg, house, reg)
    reg.climates["boiler"].mode = "off"

    boiler.tick(cfg, house, reg, now=0.0, dt=5.0)

    assert house.boiler_flame is False
    assert house.gas_flow_rate_m3h == 0.0


def test_gas_flow_rate_positive_while_firing():
    cfg = _cfg()
    house = _house()
    house.any_radiator_calling = True
    reg = Registry()
    boiler.build(cfg, house, reg)
    reg.climates["boiler"].mode = "heat"

    gas_before = house.gas_total
    boiler.tick(cfg, house, reg, now=0.0, dt=5.0)
    # gas_total starts at 1000.0, so gas_total - gas_before loses precision
    # to floating-point cancellation; compare with a tolerance rather than ==.
    gas_added = house.gas_total - gas_before

    assert house.boiler_flame is True
    assert gas_added > 0
    assert abs(house.gas_flow_rate_m3h - gas_added / 5.0 * 3600) < 1e-6


def test_gas_flow_rate_scales_inversely_with_dt():
    """Same gas_added spread over a longer dt implies a lower rate."""
    cfg = _cfg()
    house = _house()
    house.any_radiator_calling = True
    reg = Registry()
    boiler.build(cfg, house, reg)
    reg.climates["boiler"].mode = "heat"

    random.seed(1)
    gas_before = house.gas_total
    boiler.tick(cfg, house, reg, now=0.0, dt=10.0)
    gas_added = house.gas_total - gas_before

    assert abs(house.gas_flow_rate_m3h - gas_added / 10.0 * 3600) < 1e-6


def _thermostat_cfg() -> Config:
    cfg = Config()
    cfg.boiler.thermostat_room = "test_room"
    return cfg


def test_thermostat_room_fires_below_setpoint_even_without_valve_demand():
    """Like a Plugwise Emma: the boiler follows the wall thermostat's room."""
    cfg = _thermostat_cfg()
    house = _house()  # test_room at 18.0, no radiator calling
    reg = Registry()
    boiler.build(cfg, house, reg)
    reg.climates["boiler"].mode = "heat"
    reg.climates["boiler"].target_temp = 20.0

    boiler.tick(cfg, house, reg, now=0.0, dt=5.0)

    assert house.boiler_flame is True
    assert reg.climates["boiler"].current_temp == 18.0


def test_thermostat_room_stays_off_at_setpoint_even_with_valve_demand():
    cfg = _thermostat_cfg()
    house = _house()
    house.any_radiator_calling = True
    reg = Registry()
    boiler.build(cfg, house, reg)
    reg.climates["boiler"].mode = "heat"
    reg.climates["boiler"].target_temp = 18.0

    boiler.tick(cfg, house, reg, now=0.0, dt=5.0)

    assert house.boiler_flame is False
