#!/usr/bin/env bash
# One-shot dev environment bring-up: builds and starts Home Assistant, the
# Mosquitto broker, and the device simulator, then waits for HA to answer.
# Can be run from anywhere — it finds the repo root itself, so
# `dev/scripts/setup.sh` from the project root works with no cd needed.
set -euo pipefail
cd "$(dirname "$0")/../.."   # dev/scripts -> dev -> repo root, where docker-compose.yml lives

mkdir -p dev/ha_config

echo "Building images..."
docker compose build

echo "Starting stack..."
docker compose up -d

echo "Waiting for Home Assistant to come up..."
until curl -fs http://localhost:8123 >/dev/null 2>&1; do
  sleep 2
done

cat <<'EOF'

Home Assistant is up: http://localhost:8123

First time only:
  1. Open http://localhost:8123 and finish onboarding (create a local
     account — name/location don't matter, the simulator has its own).
  2. Settings -> Devices & services -> Add integration -> MQTT
       Broker: mosquitto
       Port:   1883
     (leave username/password empty)
  3. The simulated devices (temp sensors, windows, AC units, radiators,
     the OpenTherm-style boiler, gas/electricity meters) appear within a
     few seconds via MQTT discovery — no further setup needed.

Useful commands (from the repo root):
  docker compose logs -f homeassistant   # HA logs
  docker compose logs -f simulator       # device simulator logs
  docker compose restart homeassistant   # after editing the component
  docker compose down                    # stop everything
  dev/scripts/reset.sh                   # wipe HA state, start clean

See dev/DEV_SETUP.md for the full entity roster and troubleshooting.
EOF
