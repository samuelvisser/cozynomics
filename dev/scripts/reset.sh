#!/usr/bin/env bash
# Wipes generated Home Assistant state (onboarding, .storage, recorder db,
# logs) so the next `dev/scripts/setup.sh` starts from a blank install.
# configuration.yaml is kept — it's the only tracked file in dev/ha_config/.
set -euo pipefail
cd "$(dirname "$0")/../.."   # dev/scripts -> dev -> repo root, where docker-compose.yml lives

echo "Stopping stack..."
docker compose down

echo "Clearing dev/ha_config (keeping configuration.yaml)..."
find dev/ha_config -mindepth 1 \
  ! -name 'configuration.yaml' \
  ! -name '.gitignore' \
  -exec rm -rf {} + 2>/dev/null || true

read -r -p "Also wipe the MQTT broker's retained messages? [y/N] " wipe_mqtt
if [[ "${wipe_mqtt:-}" =~ ^[Yy]$ ]]; then
  docker compose down -v
fi

echo "Done. Run dev/scripts/setup.sh to start fresh."
