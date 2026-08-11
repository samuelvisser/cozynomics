"""Central collection of every simulated entity, plus the MQTT plumbing
(discovery payloads, state publishing, command dispatch) shared by every
subsystem. Subsystems only ever touch MQTT through the handful of add_* /
lookup helpers here — they never talk to paho directly, which is what keeps
adding a new device type a matter of writing a `build()`/`tick()` pair
rather than re-plumbing publish logic each time.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field

import paho.mqtt.client as mqtt

from .mqtt_entities import (
    BinarySensorEntity,
    ClimateEntity,
    Entity,
    NumberEntity,
    SensorEntity,
    SwitchEntity,
    WaterHeaterEntity,
)

log = logging.getLogger("cn_simulator")

CommandHandler = Callable[[str], None]


@dataclass
class Registry:
    climates: dict[str, ClimateEntity] = field(default_factory=dict)
    binaries: dict[str, BinarySensorEntity] = field(default_factory=dict)
    sensors: dict[str, SensorEntity] = field(default_factory=dict)
    water_heaters: dict[str, WaterHeaterEntity] = field(default_factory=dict)
    numbers: dict[str, NumberEntity] = field(default_factory=dict)
    switches: dict[str, SwitchEntity] = field(default_factory=dict)

    def add_climate(self, entity: ClimateEntity) -> ClimateEntity:
        self.climates[entity.object_id] = entity
        return entity

    def add_binary(self, entity: BinarySensorEntity) -> BinarySensorEntity:
        self.binaries[entity.object_id] = entity
        return entity

    def add_sensor(self, entity: SensorEntity) -> SensorEntity:
        self.sensors[entity.object_id] = entity
        return entity

    def add_water_heater(self, entity: WaterHeaterEntity) -> WaterHeaterEntity:
        self.water_heaters[entity.object_id] = entity
        return entity

    def add_number(self, entity: NumberEntity) -> NumberEntity:
        self.numbers[entity.object_id] = entity
        return entity

    def add_switch(self, entity: SwitchEntity) -> SwitchEntity:
        self.switches[entity.object_id] = entity
        return entity

    def all_entities(self) -> Iterator[Entity]:
        yield from self.climates.values()
        yield from self.binaries.values()
        yield from self.sensors.values()
        yield from self.water_heaters.values()
        yield from self.numbers.values()
        yield from self.switches.values()

    def command_handlers(self) -> dict[str, CommandHandler]:
        handlers: dict[str, CommandHandler] = {}
        for c in self.climates.values():
            handlers.update(_climate_handlers(c))
        for w in self.water_heaters.values():
            handlers.update(_water_heater_handlers(w))
        for n in self.numbers.values():
            handlers.update(_number_handlers(n))
        for s in self.switches.values():
            handlers.update(_switch_handlers(s))
        return handlers

    def publish_discovery(self, client: mqtt.Client) -> None:
        count = 0
        for entity in self.all_entities():
            topic, payload = entity.discovery()
            client.publish(topic, json.dumps(payload), retain=True)
            count += 1
        log.info("Published discovery for %d entities", count)

    def publish_states(self, client: mqtt.Client) -> None:
        for c in self.climates.values():
            t = c.topics()
            client.publish(t["mode_state"], c.mode, retain=True)
            client.publish(t["temp_state"], c.target_temp, retain=True)
            client.publish(t["current_temp_state"], c.current_temp, retain=True)
            client.publish(t["action_state"], c.hvac_action, retain=True)
        for b in self.binaries.values():
            client.publish(b.state_topic(), "ON" if b.state else "OFF", retain=True)
        for s in self.sensors.values():
            client.publish(s.state_topic(), s.value, retain=True)
        for w in self.water_heaters.values():
            t = w.topics()
            client.publish(t["mode_state"], w.mode, retain=True)
            client.publish(t["temp_state"], w.target_temp, retain=True)
            client.publish(t["current_temp_state"], w.current_temp, retain=True)
        for n in self.numbers.values():
            client.publish(n.state_topic(), n.value, retain=True)
        for s in self.switches.values():
            client.publish(s.state_topic(), "ON" if s.state else "OFF", retain=True)


def _climate_handlers(c: ClimateEntity) -> dict[str, CommandHandler]:
    t = c.topics()

    def on_mode(payload: str) -> None:
        if payload in c.modes:
            c.mode = payload

    def on_temp(payload: str) -> None:
        try:
            c.target_temp = round(float(payload), 1)
        except ValueError:
            log.warning("Bad temperature payload for %s: %r", c.object_id, payload)

    return {t["mode_command"]: on_mode, t["temp_command"]: on_temp}


def _water_heater_handlers(w: WaterHeaterEntity) -> dict[str, CommandHandler]:
    t = w.topics()

    def on_mode(payload: str) -> None:
        if payload in w.modes:
            w.mode = payload

    def on_temp(payload: str) -> None:
        try:
            w.target_temp = round(float(payload), 1)
        except ValueError:
            log.warning("Bad temperature payload for %s: %r", w.object_id, payload)

    return {t["mode_command"]: on_mode, t["temp_command"]: on_temp}


def _number_handlers(n: NumberEntity) -> dict[str, CommandHandler]:
    def on_set(payload: str) -> None:
        try:
            n.value = round(float(payload), 1)
        except ValueError:
            log.warning("Bad number payload for %s: %r", n.object_id, payload)

    return {n.command_topic(): on_set}


def _switch_handlers(s: SwitchEntity) -> dict[str, CommandHandler]:
    def on_set(payload: str) -> None:
        if payload in ("ON", "OFF"):
            s.state = payload == "ON"
        else:
            log.warning("Bad switch payload for %s: %r", s.object_id, payload)

    return {s.command_topic(): on_set}
