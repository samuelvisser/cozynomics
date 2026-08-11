# CozyNomics

**Smart comfort without stupid energy bills.**

A Home Assistant custom integration that decides, per room, whether heat should
come from the boiler or from the AC units — based on what each actually costs to
run right now.

This is **v0.1: the configuration foundation**. It ships the data model, the
entity discovery, and the panel. The decision loop, the thermal model learner and
the cost estimator build on top of it.

---

## What's in this version

| Area | Status |
|---|---|
| Sidebar panel with full setup UI | ✅ |
| Gas & electricity pulled from the Energy dashboard, with manual override | ✅ |
| Outside temperature (manual pick) | ✅ |
| Rooms, optionally spanning several HA areas | ✅ |
| Per-room wiring: thermostat, current temp, windows, radiators, AC | ✅ |
| Virtual thermostats — a real `climate` entity CozyNomics generates for rooms with no physical one | ✅ |
| Quick-fill entity suggestions per room | ✅ |
| AC units as first-class objects with power metering | ✅ |
| Compressor groups (arbitrary, not one shared unit) | ✅ |
| House schedule + per-room schedule override | ✅ |
| Grace period, comfort band, window override timeout | ✅ (stored) |
| Boiler config — protocol-agnostic, OpenTherm today | ✅ |
| Decision loop: Comfort Zone Filter, Arbitrator, AC + boiler/radiator drivers | ✅ |
| Status sensors per room + boiler, for monitoring | ✅ |
| Thermostat-side source preference (ac/boiler/auto), physical or virtual | ✅ |
| Cost estimator (currently a simple heat-prefers-boiler / cool-needs-ac rule) | ⏳ next |
| Thermal model learner | ⏳ next |
| Grace period + window override timeout runtime (window pause itself works; the timed override doesn't yet) | ⏳ next |

Nothing is hardcoded. Every entity ID, room composition, compressor grouping and
schedule lives in config. An AC-only home and a radiators-only home are both
valid setups.

---

## Install

1. Copy `custom_components/cozynomics/` into your Home Assistant
   `config/custom_components/` directory.
2. Restart Home Assistant.
3. **Settings → Devices & services → Add integration → CozyNomics.**
4. **CozyNomics** appears in the sidebar.

Requires an admin account — the panel and all its websocket commands are
admin-only.

For local development — a dockerized HA instance with a simulated house
(radiators, AC, an OpenTherm-style boiler, temp/window sensors) to test
against — see [dev/DEV_SETUP.md](dev/DEV_SETUP.md).

## Preview the UI without installing

Open `preview.html` from a local web server (module imports won't load over
`file://`):

```bash
cd cozynomics
python3 -m http.server 8000
# then open http://localhost:8000/preview.html
```

It runs the real panel against a mock Home Assistant with four areas and a
couple dozen entities, so you can click through every screen. Nothing persists.

---

## How entity suggestions work

When you open a room, the backend gathers candidate entities and sorts them into
the roles the coordinator needs:

- **If the room has areas assigned** — every entity in those areas, including
  entities that inherit their area from their device.
- **If it has none** — every entity whose entity ID or friendly name shares a
  word with the room name.

Each candidate is then classified by domain, device class, unit and name hints
into `thermostat`, `current_temp`, `window`, `radiator`, `ac`, `power`, `gas`,
`energy` or `outside_temp`, and scored. The panel shows the top matches as
one-click chips; you can always type an entity ID by hand instead.

Rooms are a coordinator concept, not a Home Assistant one. HA has *areas*
(one space) and *floors* (a group of areas), but nothing that merges two areas
into one logical space — so an open-plan kitchen and living room needs this
integration's own Room object, which can hold several area IDs.

---

## Data model

Stored in `.storage/cozynomics.config`.

```jsonc
{
  "general": {
    "gas_usage_source": "energy",        // "energy" | "manual"
    "gas_usage_entity": "sensor.gas",
    "gas_price_entity": null,
    "electricity_usage_source": "energy",
    "electricity_usage_entity": "sensor.power",
    "electricity_price_entity": null,
    "outside_temp_entity": "sensor.outside_temperature",
    "default_comfort_band": 0.4,          // °C dead-band
    "default_grace_minutes": 120,         // manual change carries into next slot
    "default_window_override_minutes": 120
  },

  "global_schedule": [
    { "id": "...", "start": "07:00", "temp": 20.0,
      "days": ["mon","tue","wed","thu","fri"], "grace_minutes": null }
  ],

  // Every AC unit belongs to a compressor group. Units that share an outdoor
  // unit get an explicit group here; a unit with its own outdoor unit gets a
  // private "implicit" group generated automatically (see below), so
  // heat/cool capability and outdoor power metering always live on the
  // group, never conditionally on the unit itself.
  "compressor_groups": [
    { "id": "grp_a", "name": "Group A", "power_entity": "sensor.outdoor_a",
      "notes": "", "can_heat": true, "can_cool": true, "implicit": false },
    { "id": "grp_b2f1", "name": "Bedroom AC — own unit",
      "power_entity": "sensor.outdoor_b", "notes": "",
      "can_heat": true, "can_cool": true, "implicit": true }
  ],

  "ac_units": [
    { "id": "ac_1", "name": "Living AC",
      "climate_entity": "climate.living_ac",
      "power_entity": "sensor.living_ac_power",
      "group_id": "grp_a" },
    { "id": "ac_2", "name": "Bedroom AC",
      "climate_entity": "climate.bedroom_ac",
      "power_entity": "sensor.bedroom_ac_power",
      "group_id": "grp_b2f1" }             // its own implicit group
  ],

  // A single, house-wide appliance — the boiler and its radiators are one
  // shared piece of equipment, unlike AC units there's nothing to group.
  // `protocol` decides which of the optional telemetry fields below are
  // worth asking for; every protocol shares this same shape, so adding one
  // is adding an id in const.py, not a new code path here.
  "boiler": {
    "enabled": true,
    "protocol": "opentherm",              // "opentherm" | "generic"
    "name": "Boiler",
    "climate_entity": "climate.opentherm_gateway",  // on/off + setpoint
    "flame_entity": "binary_sensor.boiler_flame",   // optional telemetry —
    "water_temp_entity": "sensor.boiler_water_temperature",  // populated
    "return_temp_entity": "sensor.boiler_return_temperature", // only when
    "modulation_entity": "sensor.boiler_modulation",          // the
    "dhw_entity": "water_heater.boiler_dhw"                   // protocol has it
  },

  "rooms": [
    { "id": "room_1", "name": "Living",
      "areas": ["living_room", "kitchen"], // optional, any number
      "mode": "auto",                      // off | ac | boiler | auto
      "thermostat_source": "existing",     // "existing" | "virtual"
      "thermostat_entity": "number.living_setpoint",
      "current_temp_entity": "sensor.living_temperature",
      "window_entities": ["binary_sensor.living_window"],
      "radiator_entities": ["climate.living_trv"],
      "ac_unit_ids": ["ac_1"],
      "comfort_band": null,                // null = inherit the default
      "window_override_minutes": null,
      "use_global_schedule": true,
      "schedule": [] },
    { "id": "room_2", "name": "Study",
      "areas": ["study"],
      "mode": "boiler",
      "thermostat_source": "virtual",      // no physical thermostat yet
      "thermostat_entity": "climate.cozynomics_room_2", // generated, read-only
      "current_temp_entity": "sensor.study_temperature",
      "window_entities": [], "radiator_entities": ["climate.study_trv"],
      "ac_unit_ids": [], "comfort_band": null, "window_override_minutes": null,
      "use_global_schedule": true, "schedule": [] }
  ]
}
```

### Virtual thermostats

Not every room has a dial, an input_number, or a smart radiator display —
setting `thermostat_source: "virtual"` instead of pointing at an existing
entity tells CozyNomics to generate one. It creates a normal `climate` entity
at `climate.cozynomics_<room id>` (the `climate.py` platform), which shows up
like any other thermostat: on a dashboard, or exposed to Apple Home through
the HomeKit Bridge integration or Homebridge's Home Assistant plugin.

A few things worth knowing:

- **`thermostat_entity` is derived, not user-set**, once a room is virtual —
  it's always `climate.cozynomics_<room id>`, computed by
  `store.normalise_config()` so nothing downstream has to special-case it.
- **Available HVAC modes follow what's actually wired to the room.** Off,
  Heat and Auto (let CozyNomics pick heat or cool) are always offered; Cool
  is added once the room has an AC unit in `ac_unit_ids`. There's no
  separate capability flag to keep in sync — add a radiator or an AC unit
  and the thermostat picks it up on the next save.
- **Its preset (`ac` / `boiler` / `auto`) is the live source preference** —
  the same choice as a room's configured `mode`, but settable straight from
  the thermostat (physical, via its own firmware, or this virtual one)
  rather than only from the panel. The decision loop uses it ahead of the
  room's configured mode whenever it's set to something other than the
  default `auto`; offered options follow the same wiring as the hvac modes.
- **The decision loop drives it.** The target temperature and mode a person
  sets here is read every cycle by `coordinator.py`, which decides whether
  the boiler or an AC unit should serve the room and commands it — see "The
  decision loop" below.
- **Entities appear and disappear with the config**, no restart needed —
  switching a room's `thermostat_source` away from `"virtual"`, or deleting
  the room, removes the generated entity (and its registry entry) on the next
  save.

`null` on any per-room setting means *inherit the global default*. The panel
shows the inherited value as the input's placeholder.

Everything written through the websocket API is passed through
`store.normalise_config()` first, which coerces types, drops invalid time slots,
de-duplicates entity lists, and clears references to AC units or compressor
groups that no longer exist. A malformed save can't corrupt the config.

---

## Architecture

```
__init__.py       config entry setup, static assets, panel registration
config_flow.py    single-instance setup flow
const.py          domain constants and default config
store.py          load / validate / persist  ← the contract everything else uses
discovery.py      entity suggestions + Energy dashboard detection
websocket_api.py  admin-only WS commands used by the panel
climate.py        virtual thermostats — a climate entity for rooms with none
coordinator.py    the decision loop: Comfort Zone Filter, Arbitrator, drivers
sensor.py         per-room + boiler status sensors, for monitoring
logbook.py        gives CozyNomics's own reasoning to HA's Logbook
panel/            the frontend (one file, no build step)
```

### The decision loop

`coordinator.py` runs on a timer (`COORDINATOR_UPDATE_INTERVAL_SECONDS`, and
again right after any config save). Each cycle, per room:

1. **Comfort Zone Filter** — compares the thermostat's target against the
   room's current temperature with hysteresis around the comfort band, so a
   room doesn't chatter on and off right at the edge.
2. **Window pause** — any open window pauses the room outright, independent
   of everything else.
3. **Source routing** — decides boiler vs. AC. A room's thermostat can state
   a live preference itself (its `preset_mode`: `ac` / `boiler` / `auto` —
   settable from a physical thermostat's own firmware exactly like the
   virtual one, see below) which wins; otherwise the room's configured mode
   is the fallback. In `auto`, heat prefers the boiler when the room has a
   radiator, cool is always AC — the cost estimator will replace this
   heuristic once it lands, without changing anything downstream of it.
4. **Arbitrator** — resolves conflicts *within each compressor group*: if
   rooms sharing an outdoor unit disagree on heat vs. cool, the side with
   fewer rooms loses, and each losing room is pushed to the boiler if it can
   (has a radiator, and isn't forced AC-only) or idled otherwise.
5. **Drivers** — command the actual `climate` entities: AC units on/off and
   to a mode + temperature, radiators the same way, and the boiler's own
   climate entity kept in `heat` whenever CozyNomics manages it at all (the
   simulator's — and OpenTherm's — flame is gated on whether anything is
   actually calling, not on this master switch).

The virtual thermostat (and any physical one built the same way) exposes
this same `auto` hvac mode and `ac`/`boiler`/`auto` preset directly, so the
choice can be made at the thermostat without opening the CozyNomics panel.

### Reasoning in the Logbook

Whenever a room's decision meaningfully changes (source, direction or window
state), the coordinator fires a `cozynomics_decision` event under a fresh
`Context`, then reuses that same `Context` for the `climate.set_hvac_mode`/
`set_temperature` calls it makes because of it. `logbook.py` registers a
describer for that event (`async_describe_events`, the same mechanism core
integrations like `automation`/`script` use for their own "triggered by"
entries) — so instead of HA's generic "Via Climate" on e.g. a radiator's
"→ Heat" entry, the Logbook shows "triggered by CozyNomics: heating via the
boiler (18.2°C → 21.0°C)" on that same entry. No separate CozyNomics log —
this rides HA's native one. Repeated cycles that don't change anything don't
fire again, so it only speaks up when there's something to explain.

### Websocket commands

| Command | Returns |
|---|---|
| `cozynomics/config/get` | the saved config |
| `cozynomics/config/save` | the normalised config, after persisting |
| `cozynomics/meta` | areas, entity index, Energy dashboard detection |
| `cozynomics/suggestions` | role-bucketed candidates for one room |
| `cozynomics/boiler_suggestions` | role-bucketed candidates for the boiler (house-wide) |

All are `require_admin`. The panel talks over the authenticated HA websocket
connection, so there are no tokens to manage in the frontend.

---

## What comes next

The pieces this foundation was shaped for:

1. **Thermal model learner** — per room, fit how fast radiator heat decays into
   the room as a function of the inside/outside delta, on a rolling window so it
   adapts as insulation or habits change.
2. **Cost estimator** — simulate forward using the learned decay plus live
   prices, to compare boiler vs AC per room in currency, replacing the decision
   loop's current heat-prefers-boiler / cool-needs-ac heuristic.
3. **Grace period + window override runtime** — the config already exists and
   a window pauses a room outright; the timed override button (and grace
   period holding a manual change into the next schedule slot) don't act yet.
4. **Direct boiler water-temperature control** — today the boiler climate
   entity is just kept in `heat`/`off`; OpenTherm (and Plugwise Emma/Anna in
   external-control mode) can take a direct setpoint instead.
