"""Gas and electricity metering, plus slowly drifting prices.

Nets total house electricity draw (AC power + a fixed base load) against
solar production each tick: any shortfall is imported from the grid, any
surplus exported — never both at once, same as a real net meter. Gas use
tracks boiler modulation while it's firing.
"""

from __future__ import annotations

import random

from ..config import Config
from ..house import House
from ..mqtt_entities import SensorEntity
from ..registry import Registry

_DEVICE = ("meters", "Utility Meters (Sim)", "Smart Meter")

HOUSE_BASE_LOAD_W = 150.0  # fridge, standby stuff, etc. — always-on draw


def build(cfg: Config, house: House, reg: Registry) -> None:
    reg.add_sensor(
        SensorEntity(
            "gas_meter", "Gas Meter", *_DEVICE,
            unit="m³", device_class="gas", state_class="total_increasing", value=house.gas_total,
        )
    )
    reg.add_sensor(
        SensorEntity(
            "gas_flow_rate", "Gas Flow Rate", *_DEVICE,
            unit="m³/h", device_class="volume_flow_rate", state_class="measurement",
            value=house.gas_flow_rate_m3h,
        )
    )
    reg.add_sensor(
        SensorEntity(
            "electricity_meter", "Electricity Meter (Import)", *_DEVICE,
            unit="kWh", device_class="energy", state_class="total_increasing",
            value=house.electricity_total,
        )
    )
    reg.add_sensor(
        SensorEntity(
            "electricity_export_meter", "Electricity Meter (Export)", *_DEVICE,
            unit="kWh", device_class="energy", state_class="total_increasing",
            value=house.electricity_export_total,
        )
    )
    reg.add_sensor(
        SensorEntity(
            "gas_price", "Gas Price", *_DEVICE,
            unit="EUR/m³", state_class="measurement", value=house.gas_price,
        )
    )
    reg.add_sensor(
        SensorEntity(
            "electricity_price", "Electricity Price", *_DEVICE,
            unit="EUR/kWh", state_class="measurement", value=house.electricity_price,
        )
    )
    reg.add_sensor(
        SensorEntity(
            "grid_power", "Grid Power", *_DEVICE,
            unit="W", device_class="power", state_class="measurement",
            value=house.grid_power_now,
        )
    )


def tick(cfg: Config, house: House, reg: Registry, now: float, dt: float) -> None:
    total_ac_power = sum(house.ac_power.values())
    house_draw = total_ac_power + HOUSE_BASE_LOAD_W
    net_power = house_draw - house.solar_power_now
    house.grid_power_now = net_power

    if net_power >= 0:
        house.electricity_total += net_power * dt / 3600 / 1000
    else:
        house.electricity_export_total += (-net_power) * dt / 3600 / 1000

    house.gas_price = max(0.5, house.gas_price + random.uniform(-0.01, 0.01))
    house.electricity_price = max(0.05, house.electricity_price + random.uniform(-0.005, 0.005))

    reg.sensors["gas_meter"].value = round(house.gas_total, 3)
    reg.sensors["gas_flow_rate"].value = round(house.gas_flow_rate_m3h, 3)
    reg.sensors["electricity_meter"].value = round(house.electricity_total, 3)
    reg.sensors["electricity_export_meter"].value = round(house.electricity_export_total, 3)
    reg.sensors["gas_price"].value = round(house.gas_price, 3)
    reg.sensors["electricity_price"].value = round(house.electricity_price, 3)
    reg.sensors["grid_power"].value = round(house.grid_power_now, 1)
