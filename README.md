# CozyNomics

**Smart comfort without stupid energy bills.**

A Home Assistant custom integration that decides, per room, where heat should
come from (the boiler, the AC units, or both) based on what each costs to run
right now.

CozyNomics is built to feel like the rest of Home Assistant:

- **It owns the heating plan.** Each room gets a thermostat, and CozyNomics
  works out which source serves it and drives the devices.
- **Home Assistant owns the rest.** *When* and *how warm* (schedules, presence,
  holidays) and *who gets told what* (notifications) are ordinary automations,
  helpers and blueprints, the same tools you use for everything else.

The architecture behind this, and the steps still to come, are in
[the architecture proposal](https://claude.ai/artifact/TN6Xr9PzgQWKtRwHbG1WUb).

---

## Status (0.3)

| Area | Status |
|---|---|
| Setup through a normal config flow; no custom panel | ✅ |
| Rooms and compressor groups as subentries, added under the integration's page | ✅ |
| Room devices pre-filled from the room's areas | ✅ |
| Energy, prices, weather and boiler in the integration's options | ✅ |
| Old panel configuration imported automatically on upgrade | ✅ |
| Virtual thermostat per room (`climate.cozynomics_<room>`) | ✅ |
| Status, reasoning and attention sensors per room and for the house | ✅ |
| Window sensors pause a room | ✅ |
| Decision loop: comfort band, source routing, compressor arbitration, drivers | ✅ |
| Logbook "triggered by CozyNomics" reasoning | ✅ |
| HomeKit-safe room thermostats: mode and target only, no fan, live `hvac_action` | ✅ 0.3 |
| AC held at target while it serves a room; released once, then left alone | ✅ 0.3 |
| Smart radiator valves, fed the room's temperature (SONOFF TRVZB and others) | ✅ 0.3 |
| Boiler demand through a wall thermostat's setpoint (Plugwise Emma) | ✅ 0.3 |
| Decision-loop tests | ✅ 0.3 |
| Rooms as their own HA devices, on `DataUpdateCoordinator` | ⏳ step 2 |
| Thermostat presets (comfort, eco, sleep, away, boost) | ⏳ step 3 |
| Per-device control mode: direct, advisory, none | ⏳ step 4 |
| Cost model and combined boiler base + AC top-up plan | ⏳ step 5 |
| Learning boiler efficiency and AC COP from history | ⏳ step 6 |
| Blueprints (room schedule, presence, radiator notifications) and an ESPHome thermostat example | ⏳ step 7 |

---

## Install

1. In Home Assistant's Marketplace (HACS), add this repository as a custom
   repository of type Integration, download CozyNomics and restart Home
   Assistant. (Or copy `custom_components/cozynomics/` into
   `config/custom_components/` by hand.)
2. **Settings → Devices & services → Add integration → CozyNomics.** The
   first form asks for the outside temperature, the weather forecast and your
   gas and electricity prices. Meters and prices are pre-filled from the
   Energy dashboard when it is set up.
3. On the CozyNomics integration page, use **Add room** for each room, and
   **Add compressor group** for AC indoor units that share an outdoor unit.
4. **Configure** on the integration page edits the house-wide settings and
   the boiler.

### Adding a room

A room is one space CozyNomics keeps comfortable. It can span several HA
areas (an open-plan kitchen and living room), or none.

1. Give it a name and pick its areas.
2. The next form lists its devices, pre-filled from what's in those areas:
   temperature sensor, window and door sensors, AC units and smart radiators.
   Check them, add what's missing, remove what doesn't belong.
3. Choose its thermostat. By default CozyNomics creates one
   (`climate.cozynomics_<room>`); you can also point it at an existing
   `climate`, `number` or `input_number` entity, such as an ESP32 display.
4. Tick **Has a radiator that must be opened by hand** for a radiator that
   isn't smart yet.

To change a room later, open it from the integration page and choose
**Reconfigure**. Changes apply right away, without a restart.

### Upgrading from 0.1

The old sidebar panel stored its configuration in `.storage/cozynomics.config`.
On the first start of 0.2 it is imported into the config entry (house-wide
settings into the options, rooms and compressor groups into subentries) and
the old file is removed. Rooms keep their ids, so their entities keep their
entity ids.

A few settings no longer exist and are dropped, with a warning in the log:

- **Schedules and "off" slots.** Use a `schedule` helper or an automation that
  sets the room's thermostat. Blueprints for this come in step 7.
- **Notification rules.** Use an automation that triggers on the
  `cozynomics_decision` event or on a room's attention binary sensor, and
  notifies whoever you like.
- **Per-indoor-unit power sensors.** They return with the learning step.

### Sharing rooms with HomeKit

The room thermostat (`climate.cozynomics_<room>`) has a mode (off, heat, cool,
auto) and a target temperature, and nothing else. It has no fan mode or swing,
so the Home app has no fan to switch on by accident. Its `hvac_action` shows
whether CozyNomics is heating or cooling the room right now.

In the HomeKit Bridge options, include the room thermostats and leave out the
AC units' own climate entities. Keep the AC units' fan, vane and night mode
entities in the bridge if you want those in the Home app.

### Boilers fired by a wall thermostat (Plugwise Emma)

A Plugwise Emma or Anna without External Control fires the boiler whenever its
own room is below its setpoint. Choose **Raise the thermostat's setpoint** as
the boiler's demand strategy:

- While any room needs boiler heat, CozyNomics sets the thermostat to its own
  temperature plus **Raise by** (1.5 °C by default), never above **Highest
  thermostat setpoint** (23 °C). Raise by must exceed the thermostat's own
  switching margin.
- Otherwise it sets the **standby setpoint** (15 °C).
- It never changes the thermostat's mode. Turning it off (or to cool) by hand
  takes the boiler out of play, and rooms fall back to their AC.
- If Home Assistant or CozyNomics stops, the thermostat keeps its last
  setpoint and keeps heating on its own.

The thermostat's own room is heated whenever the boiler fires, so give that
room a radiator valve too, or the highest setpoint is what bounds it.

### Radiator valves

Add a room's valves under **Smart radiators**. While the room needs boiler heat
a valve gets the room's target; otherwise it gets the **valve standby
temperature** (12 °C), never off, so it still protects the room if CozyNomics
stops. A valve heating on its own also makes the boiler fire.

A valve's own sensor sits next to the radiator and reads warm. Valves that
accept an external reading get the room's temperature sensor instead (turn
this off per room under Advanced). Supported today: SONOFF TRVZB in
Zigbee2MQTT. Adding another valve family is one entry in
`valves.EXTERNAL_SENSOR_PROFILES`.

### Data reference date

From **1 December 2026** on, Home Assistant records everything CozyNomics
needs in long-term statistics (boiler, gas split between heating and hot
water, AC setpoints and modes, tariffs, weather). Data from that date counts as
accurate. It is `DATA_REFERENCE_DATE` in `const.py`.

Older data has gaps. Until **1 June 2027** (`LEGACY_DATA_SUNSET`) CozyNomics may
still use it, but only through the workarounds in `legacy_data/`. From then on
it uses only data from the reference date onward. Until then, older data counts
for less: at most half as much as accurate data on the reference date, falling
to nothing by the sunset, and falling faster wherever accurate data already
covers what is being estimated (`history.sample_weight`). From the sunset on,
`legacy_data/` and every
import of it are deleted, and `tests/test_data_reference.py` fails until they
are. All history reads go through `history.py`, which applies this rule.

---

## How it's configured

| Where | What |
|---|---|
| Entry options, `general` | Outside temperature, weather entity, gas and electricity meters and prices, default comfort band and window timeout |
| Entry options, `boiler` | Whether CozyNomics manages the boiler, its protocol, its climate entity and optional telemetry |
| Subentry `room` | Name, areas, thermostat, temperature sensor, windows, AC units, smart radiators, manual radiator, source mode, overrides |
| Subentry `compressor_group` | Indoor units sharing one outdoor unit, its power sensor, whether it can heat and cool |

`config_model.build_config()` flattens all of this into the one dict the
decision loop reads. AC units are identified by their climate entity, so the
same unit can be referenced from a room and from a compressor group. A unit
no group claims gets a private "own outdoor unit" group, so heat and cool
capability always lives in exactly one place.

Adding a setting is adding one `Field` in `config_flow.py` and its label in
`strings.json`; the same list builds the form and reads it back
(`flow_fields.py`). Adding a kind of subentry is adding a flow and a builder
in `config_model._SUBENTRY_BUILDERS`.

## How suggestions work

When a room is added, `discovery.py` gathers candidate entities: every entity
in the room's areas, or, without areas, every entity whose id or name shares a
word with the room's name. Each is classified by domain, device class, unit
and name into roles (temperature sensor, window, AC, radiator) and scored.
Only confident matches are pre-filled; the form always has the final say.

The boiler form does the same house-wide, looking for OpenTherm gateways,
Plugwise and anything named like a boiler or cv-ketel.

---

## Architecture

```
__init__.py       entry setup; runtime data (config + coordinator)
config_flow.py    config flow, options flow, room and compressor-group subentry flows
flow_fields.py    declarative form fields shared by every flow
config_model.py   entry options + subentries -> the decision loop's config
migration.py      one-time import of the 0.1 panel configuration
discovery.py      entity suggestions for rooms and the boiler
coordinator.py    the decision loop
decision.py       what a cycle decides, shared by the loop, drivers and entities
drivers.py        AC, radiator valve and boiler drivers; boiler demand strategies
valves.py         external temperature inputs on radiator valves
history.py        which history may be read (data reference date, legacy sunset)
legacy_data/      workarounds for data before 2026-12-01; removed on 2027-06-01
climate.py        virtual thermostats
sensor.py         room status and reasoning, boiler status, house reasoning
binary_sensor.py  attention needed, per room and for the house
reasoning.py      the sentences that explain a decision
logbook.py        "triggered by CozyNomics" entries in the Logbook
```

### The decision loop

`coordinator.py` runs every 30 seconds and right after any configuration
change. Each cycle, per room:

1. **Comfort band.** Compares the thermostat's target with the room's
   temperature, with hysteresis so a room doesn't chatter at the band's edge.
2. **Window pause.** Any open window pauses the room.
3. **Source routing.** Boiler or AC. The thermostat's preset (`ac`, `boiler`,
   `auto`) wins; otherwise the room's configured mode decides. In `auto`, heat
   prefers the boiler when the room has a radiator and cooling is always AC.
   The cost model (step 5) replaces this rule without changing anything after it.
4. **Arbitration.** Rooms sharing a compressor group can't heat and cool at
   once; the side with fewer rooms loses and falls back to the boiler if it can.
5. **Drivers.** Command the AC units, radiator valves and the boiler
   (`drivers.py`). An AC serving a room keeps calling across the whole comfort
   band and is only released once the room overshoots to its far edge,
   because an inverter AC modulates and its heat is gone once it's off.

### Reasoning and automations

Whenever a room's decision changes, CozyNomics fires a `cozynomics_decision`
event under a fresh context, and reuses that context for the device commands
it causes. The Logbook shows those as "triggered by CozyNomics" with the
reason. The event carries the room, source, direction, target, current
temperature, window state, whether a manual radiator should be opened, and
whether the room is blocked, so automations can react to it.

Example: tell everyone when a manual radiator should be opened.

```yaml
triggers:
  - trigger: event
    event_type: cozynomics_decision
    event_data:
      manual_radiator_needed: true
actions:
  - action: notify.notify
    data:
      message: "Open the radiator in {{ trigger.event.data.room_name }}."
```

---

## Development

### Releasing

Bump `version` in `custom_components/cozynomics/manifest.json` (and
`pyproject.toml`) in the pull request. Once it is merged, the Release workflow
publishes a GitHub release for that version, and the Marketplace offers it as
an update.

A dockerized Home Assistant with a simulated house is described in
[dev/DEV_SETUP.md](dev/DEV_SETUP.md).

Tests use `pytest-homeassistant-custom-component` (in the `dev` dependency
group, which `uv` installs by default):

```bash
uv run pytest
```
