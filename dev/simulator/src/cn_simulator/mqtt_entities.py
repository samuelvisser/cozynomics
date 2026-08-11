"""MQTT-facing entity types: what gets announced over discovery, what state
gets published, and what command topics HA can write back to. This is the
one part of a simulated device that's about talking to Home Assistant, not
about the physics — subsystems own the physics and just mirror values onto
these each tick.
"""

from __future__ import annotations

from dataclasses import dataclass

DISCOVERY_PREFIX = "homeassistant"


def device_block(node_id: str, name: str, model: str) -> dict:
    """The `device` block every entity's discovery payload shares, so
    entities belonging to the same physical (simulated) device group
    together in the HA UI."""
    return {
        "identifiers": [f"cn_sim_{node_id}"],
        "name": name,
        "manufacturer": "CN Dev Simulator",
        "model": model,
    }


@dataclass
class ClimateEntity:
    object_id: str
    name: str
    device_id: str
    device_name: str
    device_model: str
    modes: list[str]
    min_temp: float = 5.0
    max_temp: float = 28.0
    temp_step: float = 0.5
    mode: str = "off"
    target_temp: float = 20.0
    current_temp: float = 20.0
    hvac_action: str = "off"

    def topics(self) -> dict[str, str]:
        base = f"cn_sim/{self.object_id}"
        return {
            "mode_state": f"{base}/mode",
            "mode_command": f"{base}/mode/set",
            "temp_state": f"{base}/target",
            "temp_command": f"{base}/target/set",
            "current_temp_state": f"{base}/current",
            "action_state": f"{base}/action",
        }

    def discovery(self) -> tuple[str, dict]:
        t = self.topics()
        payload = {
            "name": self.name,
            "unique_id": f"cn_sim_{self.object_id}",
            "device": device_block(self.device_id, self.device_name, self.device_model),
            "modes": self.modes,
            "mode_state_topic": t["mode_state"],
            "mode_command_topic": t["mode_command"],
            "temperature_state_topic": t["temp_state"],
            "temperature_command_topic": t["temp_command"],
            "current_temperature_topic": t["current_temp_state"],
            "action_topic": t["action_state"],
            "min_temp": self.min_temp,
            "max_temp": self.max_temp,
            "temp_step": self.temp_step,
            "temperature_unit": "C",
            "precision": 0.1,
        }
        topic = f"{DISCOVERY_PREFIX}/climate/{self.object_id}/config"
        return topic, payload


@dataclass
class BinarySensorEntity:
    object_id: str
    name: str
    device_id: str
    device_name: str
    device_model: str
    device_class: str
    state: bool = False

    def state_topic(self) -> str:
        return f"cn_sim/{self.object_id}/state"

    def discovery(self) -> tuple[str, dict]:
        payload = {
            "name": self.name,
            "unique_id": f"cn_sim_{self.object_id}",
            "device": device_block(self.device_id, self.device_name, self.device_model),
            "state_topic": self.state_topic(),
            "payload_on": "ON",
            "payload_off": "OFF",
            "device_class": self.device_class,
        }
        topic = f"{DISCOVERY_PREFIX}/binary_sensor/{self.object_id}/config"
        return topic, payload


@dataclass
class SensorEntity:
    object_id: str
    name: str
    device_id: str
    device_name: str
    device_model: str
    unit: str
    device_class: str | None = None
    state_class: str | None = None
    value: float = 0.0

    def state_topic(self) -> str:
        return f"cn_sim/{self.object_id}/state"

    def discovery(self) -> tuple[str, dict]:
        payload = {
            "name": self.name,
            "unique_id": f"cn_sim_{self.object_id}",
            "device": device_block(self.device_id, self.device_name, self.device_model),
            "state_topic": self.state_topic(),
            "unit_of_measurement": self.unit,
        }
        if self.device_class:
            payload["device_class"] = self.device_class
        if self.state_class:
            payload["state_class"] = self.state_class
        topic = f"{DISCOVERY_PREFIX}/sensor/{self.object_id}/config"
        return topic, payload


@dataclass
class WaterHeaterEntity:
    object_id: str
    name: str
    device_id: str
    device_name: str
    device_model: str
    modes: list[str]
    mode: str = "off"
    target_temp: float = 55.0
    current_temp: float = 40.0
    min_temp: float = 35.0
    max_temp: float = 65.0

    def topics(self) -> dict[str, str]:
        base = f"cn_sim/{self.object_id}"
        return {
            "mode_state": f"{base}/mode",
            "mode_command": f"{base}/mode/set",
            "temp_state": f"{base}/target",
            "temp_command": f"{base}/target/set",
            "current_temp_state": f"{base}/current",
        }

    def discovery(self) -> tuple[str, dict]:
        t = self.topics()
        payload = {
            "name": self.name,
            "unique_id": f"cn_sim_{self.object_id}",
            "device": device_block(self.device_id, self.device_name, self.device_model),
            "modes": self.modes,
            "mode_state_topic": t["mode_state"],
            "mode_command_topic": t["mode_command"],
            "temperature_state_topic": t["temp_state"],
            "temperature_command_topic": t["temp_command"],
            "current_temperature_topic": t["current_temp_state"],
            "min_temp": self.min_temp,
            "max_temp": self.max_temp,
            "temperature_unit": "C",
        }
        topic = f"{DISCOVERY_PREFIX}/water_heater/{self.object_id}/config"
        return topic, payload


@dataclass
class NumberEntity:
    """A plain settable number — used for the simulated thermostat dial
    (`number.<room>_setpoint`): "what the person asks for", independent of
    any radiator or AC's own target temperature."""

    object_id: str
    name: str
    device_id: str
    device_name: str
    device_model: str
    unit: str = "°C"
    min_value: float = 5.0
    max_value: float = 30.0
    step: float = 0.5
    value: float = 20.0
    mode: str = "box"

    def state_topic(self) -> str:
        return f"cn_sim/{self.object_id}/state"

    def command_topic(self) -> str:
        return f"cn_sim/{self.object_id}/set"

    def discovery(self) -> tuple[str, dict]:
        payload = {
            "name": self.name,
            "unique_id": f"cn_sim_{self.object_id}",
            "device": device_block(self.device_id, self.device_name, self.device_model),
            "state_topic": self.state_topic(),
            "command_topic": self.command_topic(),
            "unit_of_measurement": self.unit,
            "min": self.min_value,
            "max": self.max_value,
            "step": self.step,
            "mode": self.mode,
        }
        topic = f"{DISCOVERY_PREFIX}/number/{self.object_id}/config"
        return topic, payload


@dataclass
class SwitchEntity:
    """A plain on/off control — used for test-only overrides (e.g. forcing a
    simulated window open/closed) that a real device wouldn't have. Kept
    separate from whatever sensor mirrors it, so that sensor's entity_id
    never changes and nothing pointing at it needs updating."""

    object_id: str
    name: str
    device_id: str
    device_name: str
    device_model: str
    state: bool = False

    def state_topic(self) -> str:
        return f"cn_sim/{self.object_id}/state"

    def command_topic(self) -> str:
        return f"cn_sim/{self.object_id}/set"

    def discovery(self) -> tuple[str, dict]:
        payload = {
            "name": self.name,
            "unique_id": f"cn_sim_{self.object_id}",
            "device": device_block(self.device_id, self.device_name, self.device_model),
            "state_topic": self.state_topic(),
            "command_topic": self.command_topic(),
            "payload_on": "ON",
            "payload_off": "OFF",
        }
        topic = f"{DISCOVERY_PREFIX}/switch/{self.object_id}/config"
        return topic, payload


Entity = (
    ClimateEntity | BinarySensorEntity | SensorEntity | WaterHeaterEntity | NumberEntity | SwitchEntity
)
