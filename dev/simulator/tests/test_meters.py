"""Grid power should reflect house draw net of solar: positive (importing)
when the house uses more than solar produces, negative (exporting) when
solar covers it and then some. The cumulative energy meters should only
ever move in the direction matching the sign of that net power."""

from cn_simulator.config import Config
from cn_simulator.house import House
from cn_simulator.registry import Registry
from cn_simulator.subsystems import meters
from cn_simulator.subsystems.meters import HOUSE_BASE_LOAD_W


def _cfg() -> Config:
    return Config()


def test_grid_power_sensor_registered_on_build():
    cfg = _cfg()
    house = House()
    reg = Registry()

    meters.build(cfg, house, reg)

    assert "grid_power" in reg.sensors
    assert reg.sensors["grid_power"].unit == "W"
    assert reg.sensors["grid_power"].device_class == "power"
    assert reg.sensors["grid_power"].state_class == "measurement"


def test_grid_power_is_positive_when_importing():
    cfg = _cfg()
    house = House(solar_power_now=0.0)  # no solar, so house draw must be imported
    reg = Registry()
    meters.build(cfg, house, reg)

    meters.tick(cfg, house, reg, now=0.0, dt=5.0)

    assert house.grid_power_now == HOUSE_BASE_LOAD_W
    assert reg.sensors["grid_power"].value == HOUSE_BASE_LOAD_W
    assert house.electricity_total > 5000.0  # starting default, should have grown
    assert house.electricity_export_total == 0.0


def test_grid_power_is_negative_when_exporting():
    cfg = _cfg()
    house = House(solar_power_now=5000.0)  # solar way exceeds base load, no AC running
    reg = Registry()
    meters.build(cfg, house, reg)

    meters.tick(cfg, house, reg, now=0.0, dt=5.0)

    expected = HOUSE_BASE_LOAD_W - 5000.0
    assert house.grid_power_now == expected
    assert reg.sensors["grid_power"].value == round(expected, 1)
    assert house.electricity_export_total > 0.0
    assert house.electricity_total == 5000.0  # unchanged from default


def test_gas_flow_rate_sensor_registered_on_build():
    cfg = _cfg()
    house = House()
    reg = Registry()

    meters.build(cfg, house, reg)

    assert "gas_flow_rate" in reg.sensors
    assert reg.sensors["gas_flow_rate"].unit == "m³/h"
    assert reg.sensors["gas_flow_rate"].device_class == "volume_flow_rate"
    assert reg.sensors["gas_flow_rate"].state_class == "measurement"


def test_gas_flow_rate_sensor_tracks_house_value():
    cfg = _cfg()
    house = House(gas_flow_rate_m3h=0.0)
    reg = Registry()
    meters.build(cfg, house, reg)

    house.gas_flow_rate_m3h = 1.234  # pretend subsystems.boiler set this just before meters.tick
    meters.tick(cfg, house, reg, now=0.0, dt=5.0)

    assert reg.sensors["gas_flow_rate"].value == 1.234


def test_grid_power_accounts_for_ac_draw():
    cfg = _cfg()
    house = House(solar_power_now=100.0, ac_power={"living_room": 900.0})
    reg = Registry()
    meters.build(cfg, house, reg)

    meters.tick(cfg, house, reg, now=0.0, dt=5.0)

    expected = 900.0 + HOUSE_BASE_LOAD_W - 100.0
    assert house.grid_power_now == expected
    assert reg.sensors["grid_power"].value == round(expected, 1)
