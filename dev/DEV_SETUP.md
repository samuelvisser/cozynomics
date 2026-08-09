# Local dev environment

A throwaway Home Assistant instance for testing this component, running in
Docker alongside a small simulated house (three rooms, an OpenTherm-style
boiler, AC units, radiators, and utility meters) so there's always something
realistic to develop against without touching real hardware.

Everything dev-only lives under `dev/` — simulator, broker config, and the
generated HA install — kept out of the way of the actual component. The one
exception is `docker-compose.yml`, which stays at the repo root on purpose:
it's what you or PyCharm actually run, and it should work with a plain
`docker compose up` from the project root, no `cd dev` required.

The stack is three containers, wired together by the root `docker-compose.yml`:

- **homeassistant** — vanilla HA core, config in `dev/ha_config/`.
  `custom_components/costly_climate_coordinator` is bind-mounted straight
  from the repo, so edits made in PyCharm show up on the next restart with
  no copy step.
- **mosquitto** — a local MQTT broker (`dev/mosquitto/`), used only by the
  simulator.
- **simulator** — `dev/simulator/simulate_devices.py`, a small Python script
  that announces every fake device over MQTT discovery and runs a
  lightweight thermal model so temperatures, the boiler, and power draw all
  behave believably over time.

## Prerequisites

Docker Desktop (or another Docker Engine) running locally. PyCharm's Docker
plugin (bundled with Professional; not available in Community) is only
needed if you want the one-click run configuration — everything also works
from a plain terminal.

## Quick start

From the project root:

```bash
dev/scripts/setup.sh
```

(The script finds the repo root itself, so this works regardless of your
current directory — no `cd` needed.) It builds the images, starts the
stack, and waits for HA to answer at <http://localhost:8123>. The same
thing is available in PyCharm as the **HA Dev Stack (docker-compose)** run
configuration (Run menu, or the configuration dropdown) — it starts all
three containers and streams their logs into the Services tool window. If
PyCharm doesn't pick up the bundled `.idea/runConfigurations/HA_Dev_Stack.xml`
(this varies a bit by IDE version), recreate it in ten seconds: **Run →
Edit Configurations → + → Docker → Docker-Compose**, then point it at the
root `docker-compose.yml`. It's gitignored along with the rest of `.idea/`,
so this is a one-time per-machine step either way.

First run only, in the browser:

1. Open <http://localhost:8123> and finish onboarding (create a local
   account — name and location don't matter, the simulated house has its
   own).
2. **Settings → Devices & services → Add integration → MQTT.** Broker:
   `mosquitto`, port `1883`, leave username/password empty. Home Assistant
   dropped YAML configuration for the broker connection itself a while ago,
   so this one click is unavoidable — everything downstream of it is
   automatic.
3. The simulated devices appear within a few seconds via MQTT discovery.
   Install this component the normal way (**Settings → Devices & services →
   Add integration → Costly Climate Coordinator**) and you'll have entities
   to wire rooms up to immediately.

## What's simulated

Three rooms, matching the setups the coordinator is meant to support — one
with both a radiator and AC, one radiator-only, one AC-only:

| Room | Radiator | AC | Entities |
|---|---|---|---|
| Living Room | ✅ | ✅ | `sensor.living_room_temperature`, `binary_sensor.living_room_window`, `climate.living_room_radiator`, `climate.living_room_ac`, `sensor.living_room_ac_power` |
| Bedroom | ✅ | — | `sensor.bedroom_temperature`, `binary_sensor.bedroom_window`, `climate.bedroom_radiator` |
| Office | — | ✅ | `sensor.office_temperature`, `binary_sensor.office_window`, `climate.office_ac`, `sensor.office_ac_power` |

Plus house-wide entities:

| Entity | What it is |
|---|---|
| `sensor.outside_temperature` | Slow day/night cycle (default 30 min per "day", adjustable) |
| `climate.boiler` | Central heating call (`off`/`heat`) — this is what actually enables the radiators |
| `binary_sensor.boiler_flame` | On while the boiler is firing |
| `sensor.boiler_water_temperature`, `sensor.boiler_return_temperature`, `sensor.boiler_modulation` | OpenTherm-gateway-shaped boiler telemetry |
| `water_heater.boiler_dhw` | Domestic hot water (`off`/`eco`/`performance`) |
| `sensor.gas_meter`, `sensor.electricity_meter` | `total_increasing`, ready for the Energy dashboard |
| `sensor.gas_price`, `sensor.electricity_price` | Slowly drifting, for testing cost-based logic |

There's no real OpenTherm gateway involved (that needs physical hardware) —
the boiler entities just expose the same shape of data the real `opentherm_gw`
integration does, which is what the coordinator actually consumes.

## How the simulation behaves

Every 5 seconds (`TICK_SECONDS` env var, set in the root `docker-compose.yml`) each room
loses or gains heat: it drifts toward the outside temperature (faster with a
window open), a radiator only warms the room while `climate.boiler` is in
`heat` mode *and* actually calling for heat, and an AC unit heats or cools
toward its setpoint while drawing simulated power. The boiler's flame,
modulation, and gas use follow whether any radiator is calling. All of this
responds to real commands — set a radiator's target temperature or flip the
boiler to `heat` from the HA UI (or from the component under test) and the
room will actually warm up over the next few minutes.

Windows flip open/closed on their own only rarely (~once per simulated hour)
so they don't get in the way of a focused test. To force a specific state
for a deterministic test, publish directly to the broker, e.g. from another
terminal (all `docker compose` commands below assume the project root, where
`docker-compose.yml` lives):

```bash
docker compose exec mosquitto mosquitto_pub \
  -t ccc_sim/living_room_window/state -m ON
docker compose exec mosquitto mosquitto_pub \
  -t ccc_sim/boiler/mode/set -m heat
```

## Iterating

- **Component changes**: edit files under `custom_components/costly_climate_coordinator/`
  as normal, then `docker compose restart homeassistant` (or use the
  restart button PyCharm's Services view puts on the container) to reload.
- **Simulator changes**: edit `dev/simulator/simulate_devices.py`, then
  `docker compose restart simulator` — no rebuild needed, the file is bind
  mounted. Add or remove rooms by editing the `ROOMS` dict near the top.
- **Logs**: `docker compose logs -f homeassistant` or `... -f simulator`.
  The component logs at `debug` level by default (see `dev/ha_config/configuration.yaml`).

## Resetting

From the project root:

```bash
dev/scripts/reset.sh
```

Stops the stack and clears everything in `dev/ha_config/` except
`configuration.yaml`, so the next `dev/scripts/setup.sh` starts from a blank
HA install (fresh onboarding, integrations, storage). It'll optionally also
wipe Mosquitto's retained messages if you want the simulator's discovery
state to start clean too.

## Troubleshooting

- **Stack won't build**: make sure Docker Desktop is actually running;
  `docker compose build` will otherwise fail with a connection error.
- **Devices never show up**: confirm the MQTT integration was added
  pointing at host `mosquitto` (not `localhost` — that's the *host's*
  localhost from HA's point of view, not the broker container), and check
  `docker compose logs simulator` for connection errors.
- **Component doesn't reload**: a container restart re-imports Python
  modules from scratch, so this should always pick up changes; if it
  doesn't, check `docker compose logs homeassistant` for a stack trace from
  the last edit.
