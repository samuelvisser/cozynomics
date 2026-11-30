"""Load dev/simulator/config.yaml into typed, defaulted config objects.

Every simulated subsystem reads its tuning knobs from here instead of
hard-coded constants, so adding a new device type or adjusting how fast a
room cools down is a config edit, not a code change. Any field left out of
config.yaml falls back to the default below rather than crashing — handy
while you're mid-edit.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

import yaml

DEFAULT_CONFIG_PATH = Path(os.environ.get("CN_SIM_CONFIG", "config.yaml"))


@dataclass
class SimulationConfig:
    tick_seconds: float = 5.0
    day_length_minutes: float = 30.0  # real minutes per simulated day/night cycle


@dataclass
class RoomConfig:
    name: str
    radiator: bool = False
    ac: bool = False
    initial_temp: float = 20.0


@dataclass
class OutsideConfig:
    day_max_c: float = 11.0
    day_min_c: float = 3.0


@dataclass
class ThermostatConfig:
    """The simulated wall thermostat's default day/night schedule — the
    dial a person would actually turn, distinct from a radiator or AC's own
    target temperature. It follows this schedule, jumping to the new target
    at each transition, but holds whatever it's set to manually in between
    (matching how a real thermostat, or the CozyNomics coordinator's own
    grace period, behaves)."""

    day_start: str = "07:00"
    night_start: str = "22:00"
    day_temp: float = 21.0
    night_temp: float = 17.0


@dataclass
class ThermalConfig:
    ambient_k: float = 0.015
    window_open_multiplier: float = 6.0
    radiator_k: float = 0.09
    ac_k: float = 0.12
    window_flip_chance_per_tick: float = 0.0015
    hysteresis_c: float = 0.3
    # A radiator valve's own sensor sits next to the hot radiator and reads
    # warmer than the room. This is how much, while nothing feeds it the
    # room's real temperature through its external temperature input.
    valve_sensor_bias_c: float = 1.5


@dataclass
class BoilerConfig:
    target_water_temp_c: float = 60.0
    idle_temp_c: float = 25.0
    heat_rate: float = 0.06
    cool_rate: float = 0.015
    # How heat demand reaches the boiler:
    #   None: any radiator valve calling fires it (an OpenTherm gateway that
    #         aggregates valve demand).
    #   "<room id>": a wall thermostat in that room fires it whenever the room
    #         is below `climate.boiler`'s setpoint, like a Plugwise Emma. Valves
    #         then only decide which radiators the hot water reaches.
    thermostat_room: str | None = None


@dataclass
class SolarConfig:
    peak_watts: float = 4000.0
    cloud_drift_per_tick: float = 0.02
    cloud_min: float = 0.15
    cloud_max: float = 1.0


@dataclass
class Config:
    simulation: SimulationConfig = field(default_factory=SimulationConfig)
    rooms: dict[str, RoomConfig] = field(default_factory=dict)
    outside: OutsideConfig = field(default_factory=OutsideConfig)
    thermostat: ThermostatConfig = field(default_factory=ThermostatConfig)
    thermal: ThermalConfig = field(default_factory=ThermalConfig)
    boiler: BoilerConfig = field(default_factory=BoilerConfig)
    solar: SolarConfig = field(default_factory=SolarConfig)


def _build(cls: type, data: dict[str, Any] | None) -> Any:
    """Construct a dataclass from a dict, catching typos early instead of
    silently ignoring an unrecognised key."""
    data = data or {}
    known = {f.name for f in fields(cls)}
    unknown = set(data) - known
    if unknown:
        raise ValueError(f"{cls.__name__}: unknown config key(s) {sorted(unknown)}")
    return cls(**data)


def load_config(path: Path | str | None = None) -> Config:
    path = Path(path) if path else DEFAULT_CONFIG_PATH
    raw: dict[str, Any] = {}
    if path.exists():
        raw = yaml.safe_load(path.read_text()) or {}
    else:
        print(f"[cn_simulator] {path} not found, using built-in defaults")

    room_data = raw.get("rooms") or {}
    rooms = {room_id: _build(RoomConfig, cfg) for room_id, cfg in room_data.items()}
    if not rooms:
        raise ValueError("config.yaml must define at least one room under `rooms:`")

    return Config(
        simulation=_build(SimulationConfig, raw.get("simulation")),
        rooms=rooms,
        outside=_build(OutsideConfig, raw.get("outside")),
        thermostat=_build(ThermostatConfig, raw.get("thermostat")),
        thermal=_build(ThermalConfig, raw.get("thermal")),
        boiler=_build(BoilerConfig, raw.get("boiler")),
        solar=_build(SolarConfig, raw.get("solar")),
    )
