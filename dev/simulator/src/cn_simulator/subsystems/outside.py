"""Outside temperature: a day/night sine wave plus a little sensor noise."""

from __future__ import annotations

import math
import random

from ..config import Config
from ..house import House
from ..mqtt_entities import SensorEntity
from ..registry import Registry
from ..timeutil import day_phase

_DEVICE = ("outside", "Outside (Sim)", "Weather Station")


def build(cfg: Config, house: House, reg: Registry) -> None:
    reg.add_sensor(
        SensorEntity(
            "outside_temperature", "Outside Temperature", *_DEVICE,
            unit="°C", device_class="temperature", state_class="measurement",
            value=house.outside_temp,
        )
    )


def tick(cfg: Config, house: House, reg: Registry, now: float, dt: float) -> None:
    phase = day_phase(now, cfg.simulation.day_length_minutes)
    mid = (cfg.outside.day_max_c + cfg.outside.day_min_c) / 2
    amp = (cfg.outside.day_max_c - cfg.outside.day_min_c) / 2
    house.outside_temp = mid + amp * math.sin(phase - math.pi / 2) + random.uniform(-0.05, 0.05)
    reg.sensors["outside_temperature"].value = round(house.outside_temp, 2)
