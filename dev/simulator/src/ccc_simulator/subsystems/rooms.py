"""Per-room temperature, window sensors, radiators and AC units.

Each room loses or gains heat toward the outside temperature every tick
(faster with a window open), a radiator only warms it while the boiler is
actually firing, and an AC unit heats or cools toward its own setpoint
while drawing power. Radiator demand (`house.rooms[*].radiator_calling`)
and total AC draw (`house.ac_power`) are what this subsystem hands off to
`subsystems.boiler` and `subsystems.meters` — see house.py for the full
list of shared fields.
"""

from __future__ import annotations

import random

from ..config import Config
from ..house import House
from ..mqtt_entities import BinarySensorEntity, ClimateEntity, SensorEntity
from ..registry import Registry


def _device(room_id: str, name: str) -> tuple[str, str, str]:
    return (room_id, f"{name} (Sim)", "Room Sensor Pack")


def build(cfg: Config, house: House, reg: Registry) -> None:
    for room_id, room_cfg in cfg.rooms.items():
        dev = _device(room_id, room_cfg.name)

        reg.add_sensor(
            SensorEntity(
                f"{room_id}_temperature", f"{room_cfg.name} Temperature", *dev,
                unit="°C", device_class="temperature", state_class="measurement",
                value=room_cfg.initial_temp,
            )
        )
        reg.add_binary(
            BinarySensorEntity(
                f"{room_id}_window", f"{room_cfg.name} Window", *dev,
                device_class="window",
            )
        )

        if room_cfg.radiator:
            reg.add_climate(
                ClimateEntity(
                    f"{room_id}_radiator", f"{room_cfg.name} Radiator", *dev,
                    modes=["off", "heat"], min_temp=5, max_temp=28, temp_step=0.5,
                    mode="off", target_temp=room_cfg.initial_temp, current_temp=room_cfg.initial_temp,
                )
            )
        if room_cfg.ac:
            reg.add_climate(
                ClimateEntity(
                    f"{room_id}_ac", f"{room_cfg.name} AC", *dev,
                    modes=["off", "cool", "heat", "fan_only"], min_temp=16, max_temp=30, temp_step=0.5,
                    mode="off", target_temp=room_cfg.initial_temp, current_temp=room_cfg.initial_temp,
                )
            )
            reg.add_sensor(
                SensorEntity(
                    f"{room_id}_ac_power", f"{room_cfg.name} AC Power", *dev,
                    unit="W", device_class="power", state_class="measurement", value=0.0,
                )
            )


def tick(cfg: Config, house: House, reg: Registry, now: float, dt: float) -> None:
    thermal = cfg.thermal
    any_calling = False

    for room_id, room_cfg in cfg.rooms.items():
        room = house.rooms[room_id]
        window = reg.binaries[f"{room_id}_window"]
        if random.random() < thermal.window_flip_chance_per_tick:
            window.state = not window.state
        room.window_open = window.state

        loss = thermal.ambient_k * (house.outside_temp - room.temp)
        if room.window_open:
            loss *= thermal.window_open_multiplier

        heat = 0.0
        room.radiator_calling = False
        if room_cfg.radiator:
            rad = reg.climates[f"{room_id}_radiator"]
            calling = rad.mode == "heat" and rad.target_temp > room.temp + thermal.hysteresis_c
            room.radiator_calling = calling
            if calling:
                any_calling = True
            if calling and house.boiler_flame:
                heat += thermal.radiator_k * (rad.target_temp - room.temp)
            rad.current_temp = round(room.temp, 2)
            rad.hvac_action = (
                "heating" if (calling and house.boiler_flame)
                else "idle" if rad.mode == "heat"
                else "off"
            )

        cool_heat = 0.0
        if room_cfg.ac:
            ac = reg.climates[f"{room_id}_ac"]
            running = ac.mode in ("cool", "heat") and abs(ac.target_temp - room.temp) > 0.3
            if running:
                cool_heat += thermal.ac_k * (ac.target_temp - room.temp)
                house.ac_power[room_id] = random.uniform(750, 1500)
                ac.hvac_action = "cooling" if ac.mode == "cool" else "heating"
            else:
                house.ac_power[room_id] = random.uniform(2, 5)  # standby draw
                ac.hvac_action = "idle" if ac.mode != "off" else "off"
            ac.current_temp = round(room.temp, 2)
            reg.sensors[f"{room_id}_ac_power"].value = round(house.ac_power[room_id], 1)

        room.temp += loss + heat + cool_heat + random.uniform(-0.02, 0.02)
        reg.sensors[f"{room_id}_temperature"].value = round(room.temp, 2)

    house.any_radiator_calling = any_calling
