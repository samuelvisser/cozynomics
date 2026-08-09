"""Solar production should track the day/night cycle: near zero at
simulated midnight, near peak at simulated noon. cloud_min/cloud_max are
pinned to 1.0 here so the test doesn't fight the random cloud drift."""

from ccc_simulator.config import Config, SimulationConfig, SolarConfig
from ccc_simulator.house import House
from ccc_simulator.registry import Registry
from ccc_simulator.subsystems import solar


def _cfg() -> Config:
    return Config(
        simulation=SimulationConfig(day_length_minutes=30),
        solar=SolarConfig(peak_watts=4000.0, cloud_min=1.0, cloud_max=1.0),
    )


def test_solar_is_near_zero_at_midnight():
    cfg = _cfg()
    house = House()
    reg = Registry()
    solar.build(cfg, house, reg)

    solar.tick(cfg, house, reg, now=0.0, dt=5.0)

    assert reg.sensors["solar_power"].value <= 25  # just sensor noise around zero


def test_solar_peaks_near_simulated_noon():
    cfg = _cfg()
    house = House()
    reg = Registry()
    solar.build(cfg, house, reg)

    noon = cfg.simulation.day_length_minutes * 60 / 2
    solar.tick(cfg, house, reg, now=noon, dt=5.0)

    assert reg.sensors["solar_power"].value > cfg.solar.peak_watts * 0.9


def test_solar_energy_accumulates():
    cfg = _cfg()
    house = House()
    reg = Registry()
    solar.build(cfg, house, reg)

    noon = cfg.simulation.day_length_minutes * 60 / 2
    for _ in range(10):
        solar.tick(cfg, house, reg, now=noon, dt=5.0)

    assert house.solar_energy_total > 0
    assert reg.sensors["solar_energy"].value == round(house.solar_energy_total, 3)
