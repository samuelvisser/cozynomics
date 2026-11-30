"""The physical world the simulated MQTT devices are windows into.

Entities (`mqtt_entities.py`) are the MQTT-facing view: command topics,
published state, HA-visible attributes. `House` is the ground truth each
subsystem's `tick()` reads and mutates — a room's actual temperature,
whether the boiler is actually firing, how much solar is coming in right
now. Subsystems mirror the bits of this that should be visible in HA onto
the matching entity each tick, and hand off values other subsystems need
(radiator demand, AC power draw, solar output) as plain fields here rather
than reaching into each other's entities directly.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .config import Config


@dataclass
class RoomState:
    temp: float
    window_open: bool = False
    radiator_calling: bool = False  # set by subsystems.rooms, read by subsystems.boiler
    valve_sensed_temp: float | None = None  # what the radiator valve thinks the room is at
    # Last schedule target applied to this room's thermostat setpoint, so
    # subsystems.rooms can tell a schedule transition from a manual override
    # sitting untouched between transitions. None until the first tick/build.
    scheduled_setpoint: float | None = None


@dataclass
class House:
    outside_temp: float = 7.0
    rooms: dict[str, RoomState] = field(default_factory=dict)
    ac_power: dict[str, float] = field(default_factory=dict)  # room_id -> watts, set by subsystems.rooms
    any_radiator_calling: bool = False  # set by subsystems.rooms, read by subsystems.boiler

    boiler_water_temp: float = 25.0
    boiler_return_temp: float = 25.0
    boiler_modulation: float = 0.0
    boiler_flame: bool = False

    solar_power_now: float = 0.0  # set by subsystems.solar, read by subsystems.meters
    solar_energy_total: float = 0.0
    cloud_factor: float = 0.8

    grid_power_now: float = 0.0  # set by subsystems.meters; +import / -export, watts

    gas_total: float = 1000.0
    gas_flow_rate_m3h: float = 0.0  # set by subsystems.boiler, read by subsystems.meters
    electricity_total: float = 5000.0       # imported from the grid
    electricity_export_total: float = 0.0   # exported to the grid (solar surplus)
    gas_price: float = 1.35
    electricity_price: float = 0.28


def new_house(cfg: Config) -> House:
    house = House(
        boiler_water_temp=cfg.boiler.idle_temp_c,
        boiler_return_temp=cfg.boiler.idle_temp_c,
    )
    for room_id, room_cfg in cfg.rooms.items():
        house.rooms[room_id] = RoomState(temp=room_cfg.initial_temp)
        if room_cfg.ac:
            house.ac_power[room_id] = 0.0
    return house
