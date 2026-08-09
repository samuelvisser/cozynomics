"""Fake heating hardware for testing Costly Climate Coordinator.

Publishes a small house over MQTT discovery: three rooms with temperature
and window sensors, a mix of radiators and AC units (one room has both, one
has only a radiator, one has only AC — mirroring the setups the coordinator's
README says it supports), an OpenTherm-style boiler cluster, and gas/
electricity meters for the Energy dashboard.

Entities respond to real commands (mode/temperature changes from the HA UI
or from the component) and a tiny thermal model keeps values drifting in a
believable way — rooms lose heat to the outside faster with a window open,
radiators only warm a room while the boiler is actually firing, AC draws
power while running, and the boiler's flame/modulation/gas use follow demand
from the radiators.

Nothing here is trying to be a faithful OpenTherm protocol implementation —
it just exposes the same *shape* of entities the real otgw integration does,
which is what matters for testing a component that consumes them.
"""

from __future__ import annotations

import json
import logging
import math
import os
import random
import time
from dataclasses import dataclass, field

import paho.mqtt.client as mqtt

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("ccc-simulator")

MQTT_HOST = os.environ.get("MQTT_HOST", "mosquitto")
MQTT_PORT = int(os.environ.get("MQTT_PORT", "1883"))
TICK_SECONDS = float(os.environ.get("TICK_SECONDS", "5"))
DAY_LENGTH_MINUTES = float(os.environ.get("DAY_LENGTH_MINUTES", "30"))
DISCOVERY_PREFIX = "homeassistant"

# --- House layout -----------------------------------------------------------
# One room with both a radiator and AC, one radiator-only, one AC-only — the
# three setups the coordinator is meant to handle.
ROOMS = {
    "living_room": {"name": "Living Room", "radiator": True, "ac": True, "initial_temp": 19.5},
    "bedroom": {"name": "Bedroom", "radiator": True, "ac": False, "initial_temp": 18.0},
    "office": {"name": "Office", "radiator": False, "ac": True, "initial_temp": 21.0},
}

OUTSIDE_DAY_MAX = 11.0
OUTSIDE_DAY_MIN = 3.0

# Thermal model constants — tuned so a tick every few seconds visibly moves
# things within a few minutes, not for physical accuracy.
AMBIENT_K = 0.015
WINDOW_OPEN_MULTIPLIER = 6.0
RADIATOR_K = 0.09
AC_K = 0.12
WINDOW_FLIP_CHANCE_PER_TICK = 0.0015

BOILER_TARGET_WATER_TEMP = 60.0
BOILER_IDLE_TEMP = 25.0
BOILER_HEAT_RATE = 0.06
BOILER_COOL_RATE = 0.015
HYSTERESIS = 0.3


def device_block(node_id: str, name: str, model: str) -> dict:
    return {
        "identifiers": [f"ccc_sim_{node_id}"],
        "name": name,
        "manufacturer": "CCC Dev Simulator",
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
        base = f"ccc_sim/{self.object_id}"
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
            "unique_id": f"ccc_sim_{self.object_id}",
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
        return f"ccc_sim/{self.object_id}/state"

    def discovery(self) -> tuple[str, dict]:
        payload = {
            "name": self.name,
            "unique_id": f"ccc_sim_{self.object_id}",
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
        return f"ccc_sim/{self.object_id}/state"

    def discovery(self) -> tuple[str, dict]:
        payload = {
            "name": self.name,
            "unique_id": f"ccc_sim_{self.object_id}",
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
        base = f"ccc_sim/{self.object_id}"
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
            "unique_id": f"ccc_sim_{self.object_id}",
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
class House:
    outside_temp: float = 7.0
    rooms: dict = field(default_factory=dict)
    boiler_water_temp: float = BOILER_IDLE_TEMP
    boiler_return_temp: float = BOILER_IDLE_TEMP
    boiler_modulation: float = 0.0
    boiler_flame: bool = False
    gas_total: float = 1000.0
    electricity_total: float = 5000.0
    gas_price: float = 1.35
    electricity_price: float = 0.28


def build_entities() -> tuple[dict, dict, dict, dict, dict, House]:
    """Build every entity plus the shared House state they read/write."""
    climates: dict[str, ClimateEntity] = {}
    binaries: dict[str, BinarySensorEntity] = {}
    sensors: dict[str, SensorEntity] = {}
    water_heaters: dict[str, WaterHeaterEntity] = {}
    ac_power: dict[str, float] = {}

    house = House()

    outside_dev = ("outside", "Outside (Sim)", "Weather Station")
    sensors["outside_temperature"] = SensorEntity(
        "outside_temperature", "Outside Temperature", *outside_dev,
        unit="°C", device_class="temperature", state_class="measurement",
        value=house.outside_temp,
    )

    for room_id, cfg in ROOMS.items():
        room_dev = (room_id, f"{cfg['name']} (Sim)", "Room Sensor Pack")
        house.rooms[room_id] = {"temp": cfg["initial_temp"], "window_open": False}

        sensors[f"{room_id}_temperature"] = SensorEntity(
            f"{room_id}_temperature", f"{cfg['name']} Temperature", *room_dev,
            unit="°C", device_class="temperature", state_class="measurement",
            value=cfg["initial_temp"],
        )
        binaries[f"{room_id}_window"] = BinarySensorEntity(
            f"{room_id}_window", f"{cfg['name']} Window", *room_dev,
            device_class="window",
        )

        if cfg["radiator"]:
            climates[f"{room_id}_radiator"] = ClimateEntity(
                f"{room_id}_radiator", f"{cfg['name']} Radiator", *room_dev,
                modes=["off", "heat"], min_temp=5, max_temp=28, temp_step=0.5,
                mode="off", target_temp=cfg["initial_temp"], current_temp=cfg["initial_temp"],
            )
        if cfg["ac"]:
            climates[f"{room_id}_ac"] = ClimateEntity(
                f"{room_id}_ac", f"{cfg['name']} AC", *room_dev,
                modes=["off", "cool", "heat", "fan_only"], min_temp=16, max_temp=30, temp_step=0.5,
                mode="off", target_temp=cfg["initial_temp"], current_temp=cfg["initial_temp"],
            )
            sensors[f"{room_id}_ac_power"] = SensorEntity(
                f"{room_id}_ac_power", f"{cfg['name']} AC Power", *room_dev,
                unit="W", device_class="power", state_class="measurement", value=0.0,
            )
            ac_power[room_id] = 0.0

    boiler_dev = ("boiler", "Boiler (OpenTherm, Sim)", "OpenTherm Gateway")
    climates["boiler"] = ClimateEntity(
        "boiler", "Boiler Central Heating", *boiler_dev,
        modes=["off", "heat"], min_temp=10, max_temp=30, temp_step=0.5,
        mode="off", target_temp=20.0, current_temp=house.outside_temp,
    )
    binaries["boiler_flame"] = BinarySensorEntity(
        "boiler_flame", "Boiler Flame", *boiler_dev, device_class="heat",
    )
    sensors["boiler_water_temperature"] = SensorEntity(
        "boiler_water_temperature", "Boiler Water Temperature", *boiler_dev,
        unit="°C", device_class="temperature", state_class="measurement", value=house.boiler_water_temp,
    )
    sensors["boiler_return_temperature"] = SensorEntity(
        "boiler_return_temperature", "Boiler Return Temperature", *boiler_dev,
        unit="°C", device_class="temperature", state_class="measurement", value=house.boiler_return_temp,
    )
    sensors["boiler_modulation"] = SensorEntity(
        "boiler_modulation", "Boiler Modulation", *boiler_dev,
        unit="%", state_class="measurement", value=0.0,
    )
    water_heaters["boiler_dhw"] = WaterHeaterEntity(
        "boiler_dhw", "Boiler Hot Water", *boiler_dev,
        modes=["off", "eco", "performance"], mode="eco", target_temp=55.0, current_temp=45.0,
    )

    meter_dev = ("meters", "Utility Meters (Sim)", "Smart Meter")
    sensors["gas_meter"] = SensorEntity(
        "gas_meter", "Gas Meter", *meter_dev,
        unit="m³", device_class="gas", state_class="total_increasing", value=house.gas_total,
    )
    sensors["electricity_meter"] = SensorEntity(
        "electricity_meter", "Electricity Meter", *meter_dev,
        unit="kWh", device_class="energy", state_class="total_increasing", value=house.electricity_total,
    )
    sensors["gas_price"] = SensorEntity(
        "gas_price", "Gas Price", *meter_dev,
        unit="EUR/m³", state_class="measurement", value=house.gas_price,
    )
    sensors["electricity_price"] = SensorEntity(
        "electricity_price", "Electricity Price", *meter_dev,
        unit="EUR/kWh", state_class="measurement", value=house.electricity_price,
    )

    return climates, binaries, sensors, water_heaters, ac_power, house


CLIMATES, BINARIES, SENSORS, WATER_HEATERS, AC_POWER, HOUSE = build_entities()

START = time.monotonic()


def outside_temp_for(now: float) -> float:
    """Slow day/night sine wave plus a little noise."""
    day_seconds = DAY_LENGTH_MINUTES * 60
    phase = (now % day_seconds) / day_seconds * 2 * math.pi
    mid = (OUTSIDE_DAY_MAX + OUTSIDE_DAY_MIN) / 2
    amp = (OUTSIDE_DAY_MAX - OUTSIDE_DAY_MIN) / 2
    return mid + amp * math.sin(phase - math.pi / 2) + random.uniform(-0.05, 0.05)


def tick(client: mqtt.Client) -> None:
    now = time.monotonic() - START
    HOUSE.outside_temp = outside_temp_for(now)
    sensors_ = SENSORS
    sensors_["outside_temperature"].value = round(HOUSE.outside_temp, 2)

    any_calling_for_heat = False

    for room_id, cfg in ROOMS.items():
        room = HOUSE.rooms[room_id]
        window_bin = BINARIES[f"{room_id}_window"]
        if random.random() < WINDOW_FLIP_CHANCE_PER_TICK:
            window_bin.state = not window_bin.state
        room["window_open"] = window_bin.state

        loss = AMBIENT_K * (HOUSE.outside_temp - room["temp"])
        if room["window_open"]:
            loss *= WINDOW_OPEN_MULTIPLIER

        heat = 0.0
        rad = CLIMATES.get(f"{room_id}_radiator")
        if rad is not None:
            calling = rad.mode == "heat" and rad.target_temp > room["temp"] + HYSTERESIS
            if calling:
                any_calling_for_heat = True
            if calling and HOUSE.boiler_flame:
                heat += RADIATOR_K * (rad.target_temp - room["temp"])
            rad.current_temp = round(room["temp"], 2)
            rad.hvac_action = "heating" if (calling and HOUSE.boiler_flame) else ("idle" if rad.mode == "heat" else "off")

        cool_heat = 0.0
        ac = CLIMATES.get(f"{room_id}_ac")
        if ac is not None:
            running = ac.mode in ("cool", "heat") and abs(ac.target_temp - room["temp"]) > 0.3
            if running:
                cool_heat += AC_K * (ac.target_temp - room["temp"])
                AC_POWER[room_id] = random.uniform(750, 1500)
                ac.hvac_action = "cooling" if ac.mode == "cool" else "heating"
            else:
                AC_POWER[room_id] = random.uniform(2, 5)  # standby draw
                ac.hvac_action = "idle" if ac.mode != "off" else "off"
            ac.current_temp = round(room["temp"], 2)
            sensors_[f"{room_id}_ac_power"].value = round(AC_POWER[room_id], 1)

        room["temp"] += loss + heat + cool_heat + random.uniform(-0.02, 0.02)
        sensors_[f"{room_id}_temperature"].value = round(room["temp"], 2)

    # --- Boiler ---------------------------------------------------------
    HOUSE.boiler_flame = any_calling_for_heat and CLIMATES["boiler"].mode == "heat"
    if HOUSE.boiler_flame:
        HOUSE.boiler_water_temp += (BOILER_TARGET_WATER_TEMP - HOUSE.boiler_water_temp) * BOILER_HEAT_RATE
        HOUSE.boiler_modulation = min(100.0, HOUSE.boiler_modulation + random.uniform(5, 20))
        HOUSE.gas_total += 0.002 * (HOUSE.boiler_modulation / 100)
    else:
        HOUSE.boiler_water_temp += (BOILER_IDLE_TEMP - HOUSE.boiler_water_temp) * BOILER_COOL_RATE
        HOUSE.boiler_modulation = max(0.0, HOUSE.boiler_modulation - random.uniform(10, 30))
    HOUSE.boiler_return_temp += ((HOUSE.boiler_water_temp - 8) - HOUSE.boiler_return_temp) * 0.08

    CLIMATES["boiler"].current_temp = round(
        sum(HOUSE.rooms[r]["temp"] for r in HOUSE.rooms) / len(HOUSE.rooms), 2
    )
    CLIMATES["boiler"].hvac_action = "heating" if HOUSE.boiler_flame else ("idle" if CLIMATES["boiler"].mode == "heat" else "off")
    BINARIES["boiler_flame"].state = HOUSE.boiler_flame
    sensors_["boiler_water_temperature"].value = round(HOUSE.boiler_water_temp, 1)
    sensors_["boiler_return_temperature"].value = round(HOUSE.boiler_return_temp, 1)
    sensors_["boiler_modulation"].value = round(HOUSE.boiler_modulation, 1)

    # --- DHW --------------------------------------------------------------
    dhw = WATER_HEATERS["boiler_dhw"]
    if dhw.mode != "off":
        dhw.current_temp += (dhw.target_temp - dhw.current_temp) * 0.03
    else:
        dhw.current_temp += (20 - dhw.current_temp) * 0.01

    # --- Meters -------------------------------------------------------------
    total_ac_power = sum(AC_POWER.values())
    house_base_load = 150  # fridge, standby stuff, etc.
    HOUSE.electricity_total += (total_ac_power + house_base_load) * TICK_SECONDS / 3600 / 1000
    HOUSE.gas_price = max(0.5, HOUSE.gas_price + random.uniform(-0.01, 0.01))
    HOUSE.electricity_price = max(0.05, HOUSE.electricity_price + random.uniform(-0.005, 0.005))
    sensors_["gas_meter"].value = round(HOUSE.gas_total, 3)
    sensors_["electricity_meter"].value = round(HOUSE.electricity_total, 3)
    sensors_["gas_price"].value = round(HOUSE.gas_price, 3)
    sensors_["electricity_price"].value = round(HOUSE.electricity_price, 3)

    publish_all_states(client)


def publish_all_states(client: mqtt.Client) -> None:
    for c in CLIMATES.values():
        t = c.topics()
        client.publish(t["mode_state"], c.mode, retain=True)
        client.publish(t["temp_state"], c.target_temp, retain=True)
        client.publish(t["current_temp_state"], c.current_temp, retain=True)
        client.publish(t["action_state"], c.hvac_action, retain=True)
    for b in BINARIES.values():
        client.publish(b.state_topic(), "ON" if b.state else "OFF", retain=True)
    for s in SENSORS.values():
        client.publish(s.state_topic(), s.value, retain=True)
    for w in WATER_HEATERS.values():
        t = w.topics()
        client.publish(t["mode_state"], w.mode, retain=True)
        client.publish(t["temp_state"], w.target_temp, retain=True)
        client.publish(t["current_temp_state"], w.current_temp, retain=True)


def publish_discovery(client: mqtt.Client) -> None:
    count = 0
    for c in CLIMATES.values():
        topic, payload = c.discovery()
        client.publish(topic, json.dumps(payload), retain=True)
        count += 1
    for b in BINARIES.values():
        topic, payload = b.discovery()
        client.publish(topic, json.dumps(payload), retain=True)
        count += 1
    for s in SENSORS.values():
        topic, payload = s.discovery()
        client.publish(topic, json.dumps(payload), retain=True)
        count += 1
    for w in WATER_HEATERS.values():
        topic, payload = w.discovery()
        client.publish(topic, json.dumps(payload), retain=True)
        count += 1
    log.info("Published discovery for %d entities", count)


def command_topics() -> dict[str, callable]:
    handlers: dict[str, callable] = {}

    def make_climate_handlers(c: ClimateEntity):
        t = c.topics()

        def on_mode(payload: str):
            if payload in c.modes:
                c.mode = payload

        def on_temp(payload: str):
            try:
                c.target_temp = round(float(payload), 1)
            except ValueError:
                log.warning("Bad temperature payload for %s: %r", c.object_id, payload)

        handlers[t["mode_command"]] = on_mode
        handlers[t["temp_command"]] = on_temp

    def make_water_heater_handlers(w: WaterHeaterEntity):
        t = w.topics()

        def on_mode(payload: str):
            if payload in w.modes:
                w.mode = payload

        def on_temp(payload: str):
            try:
                w.target_temp = round(float(payload), 1)
            except ValueError:
                log.warning("Bad temperature payload for %s: %r", w.object_id, payload)

        handlers[t["mode_command"]] = on_mode
        handlers[t["temp_command"]] = on_temp

    for c in CLIMATES.values():
        make_climate_handlers(c)
    for w in WATER_HEATERS.values():
        make_water_heater_handlers(w)
    return handlers


HANDLERS = command_topics()


def on_connect(client: mqtt.Client, userdata, flags, reason_code, properties=None) -> None:
    log.info("Connected to MQTT broker at %s:%s (rc=%s)", MQTT_HOST, MQTT_PORT, reason_code)
    for topic in HANDLERS:
        client.subscribe(topic)
    publish_discovery(client)
    publish_all_states(client)


def on_message(client: mqtt.Client, userdata, msg) -> None:
    handler = HANDLERS.get(msg.topic)
    if handler is None:
        return
    payload = msg.payload.decode("utf-8", errors="replace")
    handler(payload)
    log.info("Command %s -> %s", msg.topic, payload)
    publish_all_states(client)


def main() -> None:
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="ccc-dev-simulator")
    client.on_connect = on_connect
    client.on_message = on_message

    log.info("Connecting to %s:%s ...", MQTT_HOST, MQTT_PORT)
    while True:
        try:
            client.connect(MQTT_HOST, MQTT_PORT, keepalive=30)
            break
        except OSError as exc:
            log.warning("Broker not ready yet (%s), retrying in 3s...", exc)
            time.sleep(3)

    client.loop_start()
    try:
        while True:
            tick(client)
            time.sleep(TICK_SECONDS)
    except KeyboardInterrupt:
        pass
    finally:
        client.loop_stop()
        client.disconnect()


if __name__ == "__main__":
    main()
