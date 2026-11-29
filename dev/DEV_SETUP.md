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
  `custom_components/cozynomics` is bind-mounted straight
  from the repo, so edits made in PyCharm show up on the next restart with
  no copy step.
- **mosquitto** — a local MQTT broker (`dev/mosquitto/`), used only by the
  simulator.
- **simulator** — `dev/simulator/`, a small `uv`-managed Python package
  (`cn_simulator`) that announces every fake device over MQTT discovery and
  runs a lightweight physics model so temperatures, the boiler, solar
  output, and power draw all behave believably over time. See
  [Extending the simulator](#extending-the-simulator) below.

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
2. Login
user: climonomics
pass: admin
2. **Settings → Devices & services → Add integration → MQTT.** Broker:
   `mosquitto`, port `1883`, leave username/password empty. Home Assistant
   dropped YAML configuration for the broker connection itself a while ago,
   so this one click is unavoidable — everything downstream of it is
   automatic.
3. The simulated devices appear within a few seconds via MQTT discovery.
   Install this component the normal way (**Settings → Devices & services →
   Add integration → CozyNomics**), then use **Add room** on its
   integration page to wire the simulated rooms up.

## What's simulated

Three rooms, matching the setups the coordinator is meant to support — one
with both a radiator and AC, one radiator-only, one AC-only:

Every room also gets `number.<room>_setpoint` — the wall thermostat dial
("what the person asks for"), separate from any radiator or AC's own target.
It follows the day/night schedule in `thermostat:` (`config.yaml`), jumping to
the new target at each transition, but holds whatever you set it to manually
in between — that's what CozyNomics's `thermostat_entity` should point to.

| Room | Radiator | AC | Entities |
|---|---|---|---|
| Living Room | ✅ | ✅ | `sensor.living_room_temperature`, `binary_sensor.living_room_window`, `number.living_room_setpoint`, `climate.living_room_radiator`, `number.living_room_radiator_external_temperature_input`, `climate.living_room_ac`, `sensor.living_room_ac_power` |
| Bedroom | ✅ | — | `sensor.bedroom_temperature`, `binary_sensor.bedroom_window`, `number.bedroom_setpoint`, `climate.bedroom_radiator`, `number.bedroom_radiator_external_temperature_input` |

Each radiator is a valve on its own device, shaped like a SONOFF TRVZB: its
own sensor reads `thermal.valve_sensor_bias_c` warmer than the room until
something writes the room's temperature to its external temperature input.
| Office | — | ✅ | `sensor.office_temperature`, `binary_sensor.office_window`, `number.office_setpoint`, `climate.office_ac`, `sensor.office_ac_power` |

Plus house-wide entities:

| Entity | What it is |
|---|---|
| `sensor.outside_temperature` | Slow day/night cycle (default 30 min per "day", adjustable) |
| `climate.boiler` | With `boiler.thermostat_room` set (the default, `living_room`): a wall thermostat in that room that fires the boiler while the room is below its setpoint, like a Plugwise Emma. Without it: a central heating call (`off`/`heat`) that fires whenever a valve calls |
| `binary_sensor.boiler_flame` | On while the boiler is firing |
| `sensor.boiler_water_temperature`, `sensor.boiler_return_temperature`, `sensor.boiler_modulation` | OpenTherm-gateway-shaped boiler telemetry |
| `water_heater.boiler_dhw` | Domestic hot water (`off`/`eco`/`performance`) |
| `sensor.solar_power` | Instantaneous rooftop solar production (W), 0 at night |
| `sensor.solar_energy` | Lifetime solar production (kWh, `total_increasing`) — feed this to the Energy dashboard's "Solar production" source |
| `sensor.gas_meter` | Gas imported (`total_increasing`), ready for the Energy dashboard |
| `sensor.electricity_meter` | Electricity **imported** from the grid (`total_increasing`) |
| `sensor.electricity_export_meter` | Electricity **exported** to the grid (`total_increasing`) — solar surplus once production beats house draw |
| `sensor.gas_price`, `sensor.electricity_price` | Slowly drifting, for testing cost-based logic |

There's no real OpenTherm gateway involved (that needs physical hardware) —
the boiler entities just expose the same shape of data the real `opentherm_gw`
integration does, which is what the coordinator actually consumes.

The solar array is a single 4kWp rooftop system (`solar.peak_watts` in
`dev/simulator/config.yaml`) feeding the whole house, no battery. Production
follows the same day/night cycle as the outside temperature, scaled by a
slowly drifting "how cloudy is it" factor, so you'll see good days and bad
days rather than an identical curve every simulated day. House draw (AC
power + a fixed base load) nets against solar production each tick: any
shortfall accrues on `sensor.electricity_meter`, any surplus on
`sensor.electricity_export_meter` — never both, same as a real net meter.
To wire it into the Energy dashboard: **Settings → Dashboards → Energy**,
add `sensor.electricity_meter` as grid import and `sensor.electricity_export_meter`
as grid export, then add `sensor.solar_energy` as a solar production source.

## How the simulation behaves

Every 5 seconds (`simulation.tick_seconds` in `dev/simulator/config.yaml`) each room
loses or gains heat: it drifts toward the outside temperature (faster with a
window open), a radiator only warms the room while its valve calls for heat
*and* the boiler is firing, and an AC unit heats or cools toward its setpoint
while drawing simulated power. The boiler fires while `climate.boiler` is in
`heat` and its thermostat room is below its setpoint (or, without a
thermostat room, while any valve calls); flame, modulation and gas use follow
from that. All of this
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
  -t cn_sim/living_room_window/state -m ON
docker compose exec mosquitto mosquitto_pub \
  -t cn_sim/boiler/mode/set -m heat
```

## Iterating

- **Component changes**: edit files under `custom_components/cozynomics/`
  as normal, then `docker compose restart homeassistant` (or use the
  restart button PyCharm's Services view puts on the container) to reload.
- **Simulator tuning** (room list, thermal constants, solar size, tick
  rate, ...): edit `dev/simulator/config.yaml`, then `docker compose
  restart simulator` — no rebuild needed, it's bind mounted and re-read on
  startup.
- **Simulator code changes**: edit files under `dev/simulator/src/cn_simulator/`,
  then `docker compose restart simulator`. Adding a genuinely new device
  type (not just tuning an existing one) means adding a module — see
  [Extending the simulator](#extending-the-simulator).
- **Logs**: `docker compose logs -f homeassistant` or `... -f simulator`.
  The component logs at `debug` level by default (see `dev/ha_config/configuration.yaml`).

## Extending the simulator

`dev/simulator/` is a normal `uv` package (`cn_simulator`), split by
subsystem so adding a new simulated device or condition doesn't mean
growing one increasingly tangled script:

```
dev/simulator/
├── pyproject.toml
├── config.yaml              # tuning knobs — see "How the simulation behaves" above
└── src/cn_simulator/
    ├── app.py                # MQTT connect/publish/command loop, ties everything together
    ├── config.py             # config.yaml -> typed dataclasses, with defaults
    ├── house.py               # `House`: the shared ground-truth simulation state
    ├── mqtt_entities.py       # ClimateEntity/SensorEntity/BinarySensorEntity/WaterHeaterEntity
    ├── registry.py             # discovery + state publish + command dispatch for all entities
    └── subsystems/
        ├── outside.py          # outside temperature
        ├── rooms.py            # per-room temp, windows, radiators, AC
        ├── boiler.py           # central heating + DHW
        ├── solar.py            # rooftop solar production
        └── meters.py           # gas/electricity import, export, pricing
```

`House` (in `house.py`) is the physical world every subsystem reads and
writes — actual room temperature, whether the boiler is really firing, how
much solar is coming in right now. MQTT entities are just the HA-facing
view of that; subsystems mirror the bits that should be visible in HA onto
the matching entity each tick.

To add a new simulated device or condition:

1. Add a module to `subsystems/` exposing two functions with these exact
   signatures — `app.py` calls every subsystem's `build()` once at startup
   and every `tick()` once per simulation step:
   ```python
   def build(cfg: Config, house: House, reg: Registry) -> None: ...
   def tick(cfg: Config, house: House, reg: Registry, now: float, dt: float) -> None: ...
   ```
2. If it needs to share state with other subsystems (like radiator demand
   feeding into the boiler, or AC power feeding into the meters), add
   fields to `House` in `house.py`.
3. If it should be tunable, add a dataclass to `config.py` and a matching
   section to `config.yaml`.
4. Register it in `subsystems/__init__.py`'s `SUBSYSTEMS` list, in the
   right spot relative to whatever it reads from or writes to — order
   matters there.

`tests/test_solar.py` and `tests/test_rooms.py` are the pattern for testing
a subsystem's `tick()` logic directly, without needing MQTT or Docker
running. To run them locally (needs `uv` installed — <https://docs.astral.sh/uv/>):

```bash
cd dev/simulator
uv run pytest
```

The first `uv run` in a fresh checkout also creates `uv.lock` if one isn't
committed yet — worth committing it afterwards so Docker builds are
reproducible (the Dockerfile works either way, see its comments).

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
