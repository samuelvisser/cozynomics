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
from ..mqtt_entities import BinarySensorEntity, ClimateEntity, NumberEntity, SensorEntity, SwitchEntity
from ..registry import Registry
from ..timeutil import day_fraction, hhmm_to_fraction


def _device(room_id: str, name: str) -> tuple[str, str, str]:
    return (room_id, f"{name} (Sim)", "Room Sensor Pack")


def _valve_device(room_id: str, name: str) -> tuple[str, str, str]:
    return (f"{room_id}_valve", f"{name} Radiator Valve (Sim)", "Thermostatic Radiator Valve")


def valve_sensed_temp(cfg: Config, room_temp: float, external_input: float) -> float:
    """The temperature a radiator valve regulates on: the external input
    when something feeds it one, otherwise its own sensor, which sits next to
    the radiator and reads warm."""
    if external_input > 0:
        return external_input
    return room_temp + cfg.thermal.valve_sensor_bias_c


def _scheduled_setpoint(cfg: Config, now: float) -> float:
    """The thermostat schedule's target for right now: a plain day/night
    split on the same simulated clock everything else uses. Rooms don't
    have to be on this exact value — a manual override can sit on top of it
    between transitions — but this is what it jumps back to at each one."""
    frac = day_fraction(now, cfg.simulation.day_length_minutes)
    day_start = hhmm_to_fraction(cfg.thermostat.day_start)
    night_start = hhmm_to_fraction(cfg.thermostat.night_start)
    is_day = day_start <= frac < night_start
    return cfg.thermostat.day_temp if is_day else cfg.thermostat.night_temp


def build(cfg: Config, house: House, reg: Registry) -> None:
    initial_setpoint = _scheduled_setpoint(cfg, 0.0)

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
        # Test-only control: the window binary_sensor above is what
        # CozyNomics reads (kept read-only, matching a real contact sensor),
        # this switch is what actually drives it — flipped at random for
        # ambient realism same as before, or by hand for deterministic
        # testing. Same entity_id for the sensor either way, so nothing
        # wired up to it needs to change.
        reg.add_switch(
            SwitchEntity(
                f"{room_id}_window_switch", f"{room_cfg.name} Window Switch", *dev,
            )
        )
        # The thermostat dial — "what the person asks for" — separate from
        # any radiator or AC's own target. Starts on the schedule; see
        # `tick()` for how it holds a manual override between transitions.
        reg.add_number(
            NumberEntity(
                f"{room_id}_setpoint", f"{room_cfg.name} Setpoint", *dev,
                unit="°C", min_value=10, max_value=28, step=0.5, value=initial_setpoint,
            )
        )
        house.rooms[room_id].scheduled_setpoint = initial_setpoint

        if room_cfg.radiator:
            # A thermostatic radiator valve is its own device, shaped like a
            # SONOFF TRVZB in Zigbee2MQTT: a climate entity plus an external
            # temperature input it uses instead of its own (radiator-warmed)
            # sensor once something writes to it. 0 means "never fed".
            valve_dev = _valve_device(room_id, room_cfg.name)
            reg.add_climate(
                ClimateEntity(
                    f"{room_id}_radiator", f"{room_cfg.name} Radiator", *valve_dev,
                    modes=["off", "heat"], min_temp=5, max_temp=28, temp_step=0.5,
                    mode="off", target_temp=room_cfg.initial_temp, current_temp=room_cfg.initial_temp,
                )
            )
            reg.add_number(
                NumberEntity(
                    f"{room_id}_radiator_external_temperature_input",
                    f"{room_cfg.name} Radiator External temperature input", *valve_dev,
                    unit="°C", min_value=0, max_value=60, step=0.1, value=0.0,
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
    scheduled = _scheduled_setpoint(cfg, now)

    for room_id, room_cfg in cfg.rooms.items():
        room = house.rooms[room_id]

        # The schedule only actually touches the setpoint at a transition —
        # any manual override made since the last one is left alone, same as
        # a real thermostat (or the coordinator's grace period) would.
        if scheduled != room.scheduled_setpoint:
            reg.numbers[f"{room_id}_setpoint"].value = scheduled
            room.scheduled_setpoint = scheduled

        window_switch = reg.switches[f"{room_id}_window_switch"]
        if random.random() < thermal.window_flip_chance_per_tick:
            window_switch.state = not window_switch.state
        window = reg.binaries[f"{room_id}_window"]
        window.state = window_switch.state
        room.window_open = window.state

        loss = thermal.ambient_k * (house.outside_temp - room.temp)
        if room.window_open:
            loss *= thermal.window_open_multiplier

        heat = 0.0
        room.radiator_calling = False
        if room_cfg.radiator:
            rad = reg.climates[f"{room_id}_radiator"]
            sensed = valve_sensed_temp(
                cfg, room.temp, reg.numbers[f"{room_id}_radiator_external_temperature_input"].value
            )
            room.valve_sensed_temp = sensed
            calling = rad.mode == "heat" and rad.target_temp > sensed + thermal.hysteresis_c
            room.radiator_calling = calling
            if calling:
                any_calling = True
            if calling and house.boiler_flame:
                heat += thermal.radiator_k * (rad.target_temp - room.temp)
            rad.current_temp = round(sensed, 2)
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
