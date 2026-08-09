"""Rooftop solar production: follows the same day/night cycle as the outside
temperature, scaled by a slowly drifting "how cloudy is it today" factor so
cost-driven logic sees good and bad solar days, not an identical curve
every cycle. No battery — production either offsets house draw or is
exported (see subsystems.meters).
"""

from __future__ import annotations

import random

from ..config import Config
from ..house import House
from ..mqtt_entities import SensorEntity
from ..registry import Registry
from ..timeutil import day_phase, sun_factor

_DEVICE = ("solar", "Solar Inverter (Sim)", "PV Inverter")


def build(cfg: Config, house: House, reg: Registry) -> None:
    reg.add_sensor(
        SensorEntity(
            "solar_power", "Solar Power", *_DEVICE,
            unit="W", device_class="power", state_class="measurement", value=0.0,
        )
    )
    reg.add_sensor(
        SensorEntity(
            "solar_energy", "Solar Energy (Total)", *_DEVICE,
            unit="kWh", device_class="energy", state_class="total_increasing",
            value=house.solar_energy_total,
        )
    )


def tick(cfg: Config, house: House, reg: Registry, now: float, dt: float) -> None:
    s = cfg.solar
    phase = day_phase(now, cfg.simulation.day_length_minutes)
    sun = sun_factor(phase)

    house.cloud_factor = min(
        s.cloud_max,
        max(s.cloud_min, house.cloud_factor + random.uniform(-s.cloud_drift_per_tick, s.cloud_drift_per_tick)),
    )
    house.solar_power_now = max(0.0, s.peak_watts * sun * house.cloud_factor + random.uniform(-20, 20))
    house.solar_energy_total += house.solar_power_now * dt / 3600 / 1000

    reg.sensors["solar_power"].value = round(house.solar_power_now, 1)
    reg.sensors["solar_energy"].value = round(house.solar_energy_total, 3)
