"""Entry point: builds the config, house and registry, lets every subsystem
register its entities, then runs the MQTT connect / publish / command loop.

MQTT_HOST/MQTT_PORT stay as environment variables (set by docker-compose.yml)
since they're a deployment concern, not a simulation-tuning one — everything
that shapes *how the house behaves* lives in config.yaml instead, see
config.py.
"""

from __future__ import annotations

import logging
import os
import time

import paho.mqtt.client as mqtt

from .config import Config, load_config
from .house import House, new_house
from .registry import Registry
from .subsystems import SUBSYSTEMS

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("ccc_simulator")

MQTT_HOST = os.environ.get("MQTT_HOST", "mosquitto")
MQTT_PORT = int(os.environ.get("MQTT_PORT", "1883"))


def build_all(cfg: Config, house: House) -> Registry:
    reg = Registry()
    for subsystem in SUBSYSTEMS:
        subsystem.build(cfg, house, reg)
    return reg


def tick_all(cfg: Config, house: House, reg: Registry, now: float, dt: float) -> None:
    for subsystem in SUBSYSTEMS:
        subsystem.tick(cfg, house, reg, now, dt)


def _connect_with_retry(client: mqtt.Client) -> None:
    log.info("Connecting to %s:%s ...", MQTT_HOST, MQTT_PORT)
    while True:
        try:
            client.connect(MQTT_HOST, MQTT_PORT, keepalive=30)
            return
        except OSError as exc:
            log.warning("Broker not ready yet (%s), retrying in 3s...", exc)
            time.sleep(3)


def main() -> None:
    cfg = load_config()
    house = new_house(cfg)
    reg = build_all(cfg, house)
    handlers = reg.command_handlers()

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="ccc-dev-simulator")

    def on_connect(c: mqtt.Client, userdata, flags, reason_code, properties=None) -> None:
        log.info("Connected to MQTT broker at %s:%s (rc=%s)", MQTT_HOST, MQTT_PORT, reason_code)
        for topic in handlers:
            c.subscribe(topic)
        reg.publish_discovery(c)
        reg.publish_states(c)

    def on_message(c: mqtt.Client, userdata, msg) -> None:
        handler = handlers.get(msg.topic)
        if handler is None:
            return
        payload = msg.payload.decode("utf-8", errors="replace")
        handler(payload)
        log.info("Command %s -> %s", msg.topic, payload)
        reg.publish_states(c)

    client.on_connect = on_connect
    client.on_message = on_message

    _connect_with_retry(client)
    client.loop_start()

    tick_seconds = cfg.simulation.tick_seconds
    start = time.monotonic()
    try:
        while True:
            now = time.monotonic() - start
            tick_all(cfg, house, reg, now, tick_seconds)
            reg.publish_states(client)
            time.sleep(tick_seconds)
    except KeyboardInterrupt:
        pass
    finally:
        client.loop_stop()
        client.disconnect()


if __name__ == "__main__":
    main()
