"""Central heating boiler + domestic hot water, shaped like the entities the
real OpenTherm Gateway integration exposes (no real OpenTherm hardware
involved — see dev/DEV_SETUP.md). Fires whenever `subsystems.rooms` marked
any radiator as calling for heat and `climate.boiler` itself is in `heat`
mode; water temperature, modulation and gas use all follow from that.
"""

from __future__ import annotations

import random

from ..config import Config
from ..house import House
from ..mqtt_entities import BinarySensorEntity, ClimateEntity, SensorEntity, WaterHeaterEntity
from ..registry import Registry

_DEVICE = ("boiler", "Boiler (OpenTherm, Sim)", "OpenTherm Gateway")


def build(cfg: Config, house: House, reg: Registry) -> None:
    reg.add_climate(
        ClimateEntity(
            "boiler", "Boiler Central Heating", *_DEVICE,
            modes=["off", "heat"], min_temp=10, max_temp=30, temp_step=0.5,
            mode="off", target_temp=20.0, current_temp=house.outside_temp,
        )
    )
    reg.add_binary(BinarySensorEntity("boiler_flame", "Boiler Flame", *_DEVICE, device_class="heat"))
    reg.add_sensor(
        SensorEntity(
            "boiler_water_temperature", "Boiler Water Temperature", *_DEVICE,
            unit="°C", device_class="temperature", state_class="measurement",
            value=house.boiler_water_temp,
        )
    )
    reg.add_sensor(
        SensorEntity(
            "boiler_return_temperature", "Boiler Return Temperature", *_DEVICE,
            unit="°C", device_class="temperature", state_class="measurement",
            value=house.boiler_return_temp,
        )
    )
    reg.add_sensor(
        SensorEntity(
            "boiler_modulation", "Boiler Modulation", *_DEVICE,
            unit="%", state_class="measurement", value=0.0,
        )
    )
    reg.add_water_heater(
        WaterHeaterEntity(
            "boiler_dhw", "Boiler Hot Water", *_DEVICE,
            modes=["off", "eco", "performance"], mode="eco", target_temp=55.0, current_temp=45.0,
        )
    )


def tick(cfg: Config, house: House, reg: Registry, now: float, dt: float) -> None:
    b = cfg.boiler
    boiler = reg.climates["boiler"]

    house.boiler_flame = house.any_radiator_calling and boiler.mode == "heat"
    if house.boiler_flame:
        house.boiler_water_temp += (b.target_water_temp_c - house.boiler_water_temp) * b.heat_rate
        house.boiler_modulation = min(100.0, house.boiler_modulation + random.uniform(5, 20))
        gas_added = 0.002 * (house.boiler_modulation / 100)
        house.gas_total += gas_added
    else:
        house.boiler_water_temp += (b.idle_temp_c - house.boiler_water_temp) * b.cool_rate
        house.boiler_modulation = max(0.0, house.boiler_modulation - random.uniform(10, 30))
        gas_added = 0.0
    house.gas_flow_rate_m3h = (gas_added / dt) * 3600 if dt > 0 else 0.0
    house.boiler_return_temp += ((house.boiler_water_temp - 8) - house.boiler_return_temp) * 0.08

    boiler.current_temp = round(sum(r.temp for r in house.rooms.values()) / len(house.rooms), 2)
    boiler.hvac_action = (
        "heating" if house.boiler_flame
        else "idle" if boiler.mode == "heat"
        else "off"
    )
    reg.binaries["boiler_flame"].state = house.boiler_flame
    reg.sensors["boiler_water_temperature"].value = round(house.boiler_water_temp, 1)
    reg.sensors["boiler_return_temperature"].value = round(house.boiler_return_temp, 1)
    reg.sensors["boiler_modulation"].value = round(house.boiler_modulation, 1)

    dhw = reg.water_heaters["boiler_dhw"]
    if dhw.mode != "off":
        dhw.current_temp += (dhw.target_temp - dhw.current_temp) * 0.03
    else:
        dhw.current_temp += (20 - dhw.current_temp) * 0.01
