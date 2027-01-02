# CozyNomics

**Smart comfort without stupid energy bills.**

A Home Assistant custom integration that decides, per room, where heat should
come from (the boiler, the AC units, or both) based on what each costs to run
right now.

The AC units it expects are **ductless splits** (mini-splits): an indoor
unit on the wall or ceiling of each room, with its own setpoint, piped to
an outdoor unit. Ducted and central forced-air systems, which push air
through vents from one unit, aren't supported yet.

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
| Setup through a normal config flow; settings in Home Assistant's own dialogs | ✅ |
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
| Heat/cool range on room thermostats (heating and cooling setpoints) | ✅ 0.3.1 |
| AC held at target while it serves a room; released once, then left alone | ✅ 0.3 |
| Smart radiator valves, fed the room's temperature (SONOFF TRVZB and others) | ✅ 0.3 |
| Radiator valves opened by percentage, room by room (position control) | ✅ 0.3.1 |
| Boiler demand through a wall thermostat's setpoint (Plugwise Emma) | ✅ 0.3 |
| Decision-loop tests | ✅ 0.3 |
| Learns from history Home Assistant already has, then from its own data | ✅ 0.3.1 |
| Room temperature blended from all the room's sensors, calibrated per sensor | ✅ 0.3.1 |
| A device changed by hand serves its room alone until the room's next target | ✅ 0.3.1 |
| A second device changed by hand helps the first, only where needed | ✅ 0.4.0 |
| Full blast: a setpoint past the limits heats (or cools) at full, then as normal | ✅ 0.4.0 |
| Electric space heaters (smart, or on a smart plug), used when cheapest or needed | ✅ 0.4.0 |
| Auto level 1/2/3 and a Full blast switch per room, reset by the schedule | ✅ 0.4.0 |
| Auto level on the room thermostat itself (its fan modes), for dashboard tiles | ✅ 0.17.0 |
| Schedule slots set the auto level; settings set by hand hold through the override window | ✅ 0.21.0 |
| Auto level 3 is called "strong" ("3 fast" still understood) | ✅ 0.23.0 |
| A level can set the AC fan (level 1: Quiet by default), above the schedule's | ✅ 0.24.0 |
| Full blast sets the AC fan too (High by default) | ✅ 0.26.0 |
| Changes by hand (a device switched off, a level) survive a restart | ✅ 0.27.1 |
| A valve CozyNomics closed that then reports its own off setpoint is not taken for a hand change | ✅ 0.24.1 |
| An AC switched off on its remote just after a CozyNomics command counts as switched off by hand | ✅ 0.29.0 |
| A device switched off by hand starts nothing else: what else was running carries on, otherwise the room stops heating | ✅ 0.35.1 |
| Full blast from a device (an AC remote) leaves the room at the "until" temperature | ✅ 0.29.0 |
| Full blast never counts on the boiler while the house heat source is AC only | ✅ 0.35.2 |
| No window detection from a drop on an AC's own reading | ✅ 0.29.0 |
| HomeKit-safe device controls for each AC and valve (mode and target only) | ✅ 0.3.1 |
| Radiators shown as they really are, with a power (%) settable by hand | ✅ 0.6.0 |
| Open windows from sensors (with delays) or a sudden temperature drop | ✅ 0.3.1 |
| A shower's steam clearing isn't mistaken for an open window | ✅ 0.12.0 |
| Flags heating that doesn't warm a room; ignores silent sensors | ✅ 0.3.1 |
| Boiler flow temperature (Plugwise External Control), with minimum on/off times | ✅ 0.3.1 |
| Radiator base under the AC: both heat a room together, the AC first | ✅ 0.3.1 |
| Boiler guard: no boiler heat while a room with a manual radiator is warm enough | ✅ 0.3.1 |
| Sidebar overview page: every room's setup and decision on one screen | ✅ 0.3.1 |
| Sidebar page leads with cost: price gap, the coming day, the last 14 days | ✅ 0.4.0 |
| Preferences on the sidebar page, previewed on the coming day's cost | ✅ 0.4.0 |
| Pause schedules: by hand, or while flags such as Away are on | ✅ 0.20.0 |
| Manual radiators: one set-and-leave setting, revised at most weekly | ✅ 0.4.0 |
| Manual radiators know what they're set to (0 % = off: the room's other sources only) | ✅ 0.7.0 |
| No radiator base under the AC while a manual radiator room is already warm enough | ✅ 0.25.0 |
| The radiator base under the AC ends at the target | ✅ 0.25.0 |
| Costs after solar, past and coming day: the panels pay for the AC first, hour by hour | ✅ 0.9.0 |
| Rooms as their own HA devices, on `DataUpdateCoordinator` | ⏳ step 2 |
| Thermostat presets (comfort, eco, sleep, away, boost) | ⏳ step 3 |
| Per-device control mode: direct, advisory, none | ⏳ step 4 |
| Measured heat cost per source, from the house's own meters | ✅ 0.4.0 |
| Radiator base under the AC chosen from the coming day's price gap | ✅ 0.4.0 |
| Cost model: AC versus boiler by price, the AC top-up | ⏳ step 5 |
| Blueprints: room schedule, Away, presence, warm-up on return, alerts, attention, gas split | ✅ |
| An ESPHome thermostat example | ⏳ step 7 |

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
   A room with a thermostat CozyNomics created can also get a **Linked wall
   thermostat** (see below).
4. Tick **Has a radiator that must be opened by hand** for a radiator that
   isn't smart yet.
5. If you picked more than one temperature sensor, the last form calibrates
   them (see below).

### The room's temperature

A room can have several thermometers: a wall sensor, the AC's own sensor, a
radiator valve's sensor. Pick all of them under **Temperature sensors**
(sensors and climate entities both work; for a climate entity its current
temperature is used). The **Calibrate** form then shows what each reads now,
and asks for each:

- **Weight**: its share of the room's temperature. 0 keeps it out of the
  average (handy for a valve that sits next to a hot radiator).
- **Correction**: added to its reading. If a sensor reads 18.6 °C while the
  room is 18.0 °C, enter −0.6.

The result is `sensor.cozynomics_<room>_temperature`, which the room's
thermostat shows and the decision loop works with. Its attributes list every
source with its reading, weight and correction. Unavailable sensors are left
out until they come back.

### A wall thermostat linked to the room

The plan for every room is a thermostat on the wall. A room can link one to
the thermostat CozyNomics created for it, so the two act as one:

- The room's setpoint, from a schedule, the Home app or a dashboard, shows on
  the wall thermostat. Turning the wall thermostat to a new setpoint sets the
  room, and turns a room that was off back on.
- Only setpoints are shared, never on or off. Switching the room off leaves
  the wall thermostat in its own mode, at the standby temperature (the
  boiler's valve standby), so it doesn't heat the room by itself. Switching
  the wall thermostat off leaves the room as it is; what that means for the
  device itself still holds (a Plugwise Emma switched off stops the boiler).
- When the wall thermostat is the boiler's own thermostat, CozyNomics leaves
  it alone while it holds it lowered (heat source AC only).
- If Home Assistant stops, the wall thermostat keeps the last setpoint. One
  that drives heat itself, like the Emma, keeps the room warm. At startup, a
  setpoint someone put on it meanwhile becomes the room's.

A Plugwise Emma with External Control still fires the boiler on its own
while its room is below its setpoint: it only follows Home Assistant while it
has no heat demand of its own.
So whenever the boiler's own thermostat calls for heat, the radiator valves of
its room (the room whose thermostat or linked wall thermostat it is) open,
whatever CozyNomics would choose: the hot water always has somewhere to go,
and it goes to the room that asked.

### Changing a device by hand

You can still change an AC or a radiator valve directly, from a dashboard,
the AC's remote or the valve's knob. CozyNomics notices, and:

- the room's thermostat takes that device's mode and target, so it always
  shows what is happening;
- that device alone serves the room until the room's thermostat gets a new
  target from anywhere else (a schedule, the Home app, a dashboard), or the
  room is switched off. Then CozyNomics is in charge again.

A radiator valve under position control is the exception to "alone": its
setpoint becomes the room's target and the room heats with its radiators
only, but CozyNomics still sets how far they open, and closes them once
the room is warm (frost standby, or fully off for a room set to Off). The
valve's own temperature regulation is never used then.

The room's reasoning sensor says when a room is following a device set by
hand.

### Device controls

Every AC and radiator valve a room uses also gets a plain thermostat of its
own, `climate.cozynomics_<device>` (for `climate.office_ac`:
`climate.cozynomics_office_ac`). It shows the device's mode, target, current
temperature and action, and offers only off, heat, cool, heat/cool and auto
and a target temperature: no fan, no swing, no dry. That makes it safe to
share with HomeKit in place of the device's own entity. A change made through
it is a change by hand, as described above.

A radiator valve whose opening CozyNomics sets (position control, see
Radiator valves) reports itself idle at a 35 °C setpoint while its radiator
heats, so its control shows the radiator as it really is instead: the room's
heating target and temperature, **heating** whenever CozyNomics holds the
valve open, idle when it is closed, and off when the room is off. Setting its
target is the same as turning the valve itself: it becomes the room's target
and the room heats with its radiators only, still by opening.

Each such radiator also gets its **power**,
`fan.cozynomics_<valve>_power` (for `climate.office_radiator_valve`:
`fan.cozynomics_office_radiator_valve_power`, named "Office radiator power" under the room):
how far the valve is open, as a fan speed in steps of 5 %, so the Home app
shows it as a fan with a speed slider. Setting it is a change by hand like
setting a target: the radiator is held at that opening whatever the room
needs, until the next schedule change, or the one after it when that comes
within the room's override window (2 hours by default). An opening above the
room's maximum opening is honoured, since that's what was asked. Off holds
the radiator closed; on without a speed opens it to the room's maximum; the
preset **auto** gives it back to CozyNomics straight away. Away and switching
the room off end it, an open window pauses it, and a new target on the
radiator replaces it. The room's gas meter counts the opening CozyNomics
holds, not the valve's own (idle) action.

### Open windows

A room pauses while a window is open, and its valves fall back to their
standby temperature, so it stays frost-safe. Two ways to notice:

- **Window sensors** (Window and door sensors in the room). A window counts
  as open after it has been open for 30 s, so walking through a door doesn't
  pause the room. Heating resumes once every window has been shut for 60 s.
- **A sudden temperature drop**, for rooms without sensors: tick **Detect
  open windows from a temperature drop**. Falling at 3 °C per hour or faster,
  by at least 1 °C over the last 15 minutes, pauses the room until the
  temperature stops falling, or for 30 minutes at most, and then it rests
  15 minutes before it pauses again. Rooms being cooled are left out. These
  values follow established products: the 3 °C per hour and "until it stops
  falling" from Versatile Thermostat's auto window detection, the 30-minute
  pause from Danfoss Eco and Link, the 15-minute rest from tado°. The 1 °C
  sits between Danfoss Eco (0.5 °C in 3 minutes, measured at the radiator)
  and FRITZ!DECT (1.1 °C in 2 minutes), so that one 0.5 °C step of an AC's
  sensor isn't mistaken for a window.
- **Hot water in use.** A shower or bath fills a small room with warm steam:
  its temperature jumps several degrees, then falls just as fast once the
  steam clears, which looks exactly like an open window. Add the sensors that
  say so under **Hot water in use** in the room's devices (a shower detected
  from humidity, for example). While one is on, and for 30 minutes after the
  last one turns off, a falling temperature doesn't pause the room. The
  room's temperature itself is left as measured: it really is warmer.
- **No room sensor.** A room whose only temperature is its AC's own reading
  (the AC itself, or a sensor of the AC's device) never pauses on a drop: an
  AC reads its intake air, which falls by degrees within minutes once the AC
  stops blowing. Give such a room a sensor of its own to use drop detection.

After a window has been open for 2 hours the room is heated again anyway. All
of these are house-wide settings under **Open windows** in the options; the
delays and the 2 hours can also be set per room.

### Safety checks

- **Silent sensors.** CozyNomics learns how often each temperature sensor
  checks in, and leaves a sensor out of its room's temperature once it has
  been unseen for twice its usual longest gap (at least an hour; 3 hours
  until two days of check-ins are in). So a sensor with a flat battery can't
  keep a room heating on its last reading. With no sensor left, the room
  stops calling, its valves go to standby, and its reasoning names the
  sensor. "Seen" counts every message the device sends, not only a changed
  value: Home Assistant drops a repeated MQTT value, so a steady room would
  otherwise look silent. For Zigbee2MQTT devices, turn on Zigbee2MQTT's
  "last seen" option and enable each sensor device's *Last seen* entity
  (disabled by default).
- **Heating that doesn't warm the room.** A room that is heated (or cooled)
  for an hour without getting 0.3 °C warmer (or cooler) is flagged: its
  attention sensor turns on and its reasoning says what's wrong. Nothing is
  switched off for it. Both numbers are in the options.

To change a room later, open it from the integration page and choose
**Reconfigure**. A menu asks what to change: *Name and areas*, *Devices*,
*Temperature sensors* (how much each counts) or *Room settings* (size, valves,
windows, schedules). Saving that one form is done. Changes apply right away,
without a restart. Adding a room walks through the same forms in turn, with
**Next** until the last.

### Upgrading from 0.1

The old sidebar panel stored its configuration in `.storage/cozynomics.config`.
On the first start of 0.2 it is imported into the config entry (house-wide
settings into the options, rooms and compressor groups into subentries) and
the old file is removed. Rooms keep their ids, so their entities keep their
entity ids.

A few settings no longer exist and are dropped, with a warning in the log:

- **Schedules and "off" slots.** Use a `schedule` helper or an automation that
  writes the room's scheduled temperature, or the *room schedule* blueprint
  (see Blueprints).
- **Notification rules.** Use an automation that triggers on the
  `cozynomics_decision` event or on a room's attention binary sensor, and
  notifies whoever you like.
- **Per-indoor-unit power sensors.** They return with the learning step.

### Sharing rooms with HomeKit

The room thermostat (`climate.cozynomics_<room>`) has a mode (off, heat, cool,
auto) and a target temperature, and nothing else. It has no fan mode or swing,
so the Home app has no fan to switch on by accident. Its `hvac_action` shows
whether CozyNomics is heating or cooling the room right now.

A room with an AC has two setpoints, like a Plugwise Emma: a heating
setpoint and a cooling setpoint, always shown together. **Heat** heats up to
the heating setpoint, **Cool** cools down to the cooling setpoint, and
**Heat/Cool** does both, with nothing running in between (the Home app calls
it Auto). A room that can only heat keeps one setpoint, with Heat and Auto.

In the HomeKit Bridge options, include the room thermostats and leave out the
AC units' own climate entities. Keep the AC units' fan, vane and night mode
entities in the bridge if you want those in the Home app.

Each room's **Full blast** switch (`switch.cozynomics_<room>_full_blast`)
shows in the Home app as a switch. Its **Auto level**
(`select.cozynomics_<room>_auto_level`, rooms with an AC or an electric heater
only) shows as one accessory with three switches, "1 gentle", "2 normal" and
"3 strong", of which one is on. The room thermostat's fan modes carry the same
levels for dashboards, but under names the bridge doesn't turn into a fan,
so the Home app's thermostat stays fan-free. Include
them in the bridge too if you want them there; as with every accessory, set
the names in Home Assistant before adding them.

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

### Boilers with a flow temperature input (Plugwise External Control, OpenTherm)

With **Set the boiler's flow temperature**, CozyNomics writes a flow
temperature (55 °C by default) to a number entity while rooms need heat, and 0
when they don't. On a Plugwise Emma or Anna with External Control that number
is `number.<thermostat>_external_heat_demand`. 0 hands the boiler back to the
thermostat, and so does a value that isn't rewritten in time (900 s by
default on the thermostat), so if CozyNomics stops, the thermostat heats the
house on its own again. CozyNomics rewrites it every 5 minutes. External
Control switches off the thermostat's own anti-cycling, so CozyNomics keeps
the burner on and off for at least 10 minutes each. The thermostat's own
setpoint is left alone; switching to this strategy from **Raise the
thermostat's setpoint** puts back the setpoint it had.

### Radiator valves

Add a room's valves under **Smart radiators**. While the room needs boiler heat
a valve gets the room's target; otherwise it gets the **valve standby
temperature** (12 °C), never off, so it still protects the room if CozyNomics
stops. A valve heating on its own also makes the boiler fire.

A valve's own sensor sits next to the radiator and reads warm. A valve that
accepts an external reading can be given the room's temperature instead:
turn on **Give radiator valves the room temperature** per room under
Advanced. It is off by default, because under position control (below)
CozyNomics sets the opening itself and the reading only matters for frost
standby and for a valve someone turns by hand. With it off, CozyNomics
puts the valve back on its own sensor, so the valve's own reading stays
visible for calibration. Supported today: SONOFF TRVZB in Zigbee2MQTT.

**Position control.** Set **How radiator valves are driven** (boiler
settings, or per room under Advanced) to *Position*, and CozyNomics decides how
far each valve opens instead of letting it regulate itself. A room that needs
heat opens its valves in proportion to how far it is below its target: fully
open 2 °C below (**Fully open at**), never less than 20 % while it calls
(**Smallest opening**), in steps of 5 %. A room that doesn't need heat closes
its valves, so the boiler can heat a single room while the rest stay shut.

**Coasting on stored heat.** A radiator keeps heating after its valve
closes, so a radiator-heated room that is warming fast enough to reach its
target on that stored heat stops calling early instead of overshooting.
**Radiators stay warm for** (10 minutes by default; 0 turns it off) sets how
far ahead CozyNomics looks: a room warming 3 °C an hour stops half a degree
short. A radiator's heat fades within minutes once its valve closes, so keep
this short; a long value makes a room stop well short and start again.
Rooms an AC is serving don't coast, since an AC's heat stops at once.
**Fully open at**, **Smallest opening** and **Radiators stay warm for** can
also be set per room (room settings, Advanced; empty follows the boiler). A
small room with a big radiator, or one that is aired all the time, may want
its valves fully open until closer to the target.
An open valve's own regulation (`smart_temperature_control`) is switched
off, its setpoint is pushed to its maximum so it keeps calling, and its
opening and closing degree both hold the chosen opening; a
closed one goes back to the standby temperature at full opening, so it is
shut above 12 °C and still protects the room below it, also if CozyNomics
stops. Valves that can't take a position stay thermostatic.

**Valves off instead of standby.** A room that is aired all the time (a
bathroom with its window open, say) wastes heat at standby. Set **Radiator
valves while no heat is needed** (room, Advanced) to *Off*, and its valves
switch off whenever the room needs no heat, and back on when it does. Off
has no frost protection.

Adding another valve family is one entry in
`valves.EXTERNAL_SENSOR_PROFILES` or `valves.POSITION_PROFILES`.

### Radiator and AC together

In Auto, a room with both an AC and controlled radiator valves is heated by
both. The AC heats to the target, because it's usually the cheaper source.
While the room calls, its valves are held a little open as a base: radiator
warmth lingers after the AC stops and feels better than the AC alone.

How far is not a setting: CozyNomics chooses it from what the AC's heat
costs next to the boiler's over the coming day (`cost.radiator_base`),
weighed by three preferences on the CozyNomics page:

- **Mix in the radiator while prices are within** (default 10 %, per room):
  when gas heat costs only a little more than AC heat, the radiator helps a
  bit, fully open at equal prices and closing as the gap grows to this.
- **Radiator warmth is worth** (default 0 %, per room): how much more you'd
  pay to make the radiator a main source. It adds to the mixing range.
- **Round up to the smallest opening from** (default 10 %): below a room's
  smallest useful opening (`valve_min_opening`, 20 % by default, set in Home
  Assistant) a radiator adds little warmth. An opening up to this much under
  it opens to it anyway; further under, the valve stays shut.

The opening is 1 − gap ÷ (mixing range + radiator value). With AC heat 25 %
cheaper and a reach of 40 + 10 %, the valves open half (1 − 25/50). With
AC heat 37 % cheaper and the defaults, they stay shut. Once gas is the
cheaper heat, rooms with both heat with gas alone. Value radiators in the
rooms where you want them (a living room), not where you don't (a bedroom).
Without prices the base is 30 %. Prices for
the coming day come from the price sensor's forecast where it has one (Nord
Pool, ENTSO-E, Tibber and the like), else today's price. The ratio itself is
measured once there is enough data (see *What heat really costs*). A room's
Reasoning says which base it got and why. Valves that can't take a position
are set 1 °C under the target instead. For AC only, set the room's mode.

The base is warmth on the way up. It ends once the room reaches its target,
or once the radiator's stored heat will carry it there (the room's radiator
coast time), even while the AC stays on above the target. It comes back
only when the room falls a comfort band short again.

**Night** (general settings, Night: an on/off entity that is on at night,
such as a Schedule helper with the night's hours; none means no night) gives
the radiators cooler water: with the flow temperature strategy, the boiler is
asked for the **night flow temperature** (boiler settings, 40 °C by default)
instead of the day one, so a radiator next to a bed doesn't get too hot to
touch. Full blast still gets the day temperature.

**Quiet nights** (general settings, Night, off by default): at night the AC
doesn't heat, so its outdoor unit stays quiet. Rooms with radiators or
heaters use those; rooms with only an AC wait. Not a hard rule: a room that
falls 2 °C (settable) below its target still gets its AC, and so does a room
with nothing else to heat it once it drops below the heat source floor. An
AC turned on by hand, full blast and cooling are never quieted.

**Empty rooms** (room devices: **Occupancy**): pick one on/off entity that
is on while someone is in the room. Make it in Home Assistant, where all the
"when is a room empty" choices live: a group of the room's presence and
motion sensors, or a template binary sensor with a delay before it turns
off (say 20 minutes) and the hours it should count (presence sensing is
weakest while someone sleeps). While it is off, the room is only heated to
17 °C and only cooled above 28 °C (house defaults, rooms can set their own).
The moment it is on again, the room's own targets apply. This changes
nothing on the room's thermostat or schedule, so it never counts as a hand
change; a hand change on a device still wins. An entity that is unavailable
or unknown counts as occupied.

**Largest opening** (`valve_max_opening`, boiler settings, rooms can set
their own) caps how far a room's valves open in normal use, for a radiator
that gets too hot to sit next to (a bed, a cot). Full blast still opens them
fully. **Largest opening at night** (`valve_max_opening_night`) sets a
different cap for the night window; empty keeps the day's.

When the AC can't heat (offline, or its outdoor unit is cooling for another
room), the radiator heats the room on its own, as before. A room without an
AC uses its radiator; a room without radiators uses its AC.

### What heat really costs

Everything CozyNomics weighs is in **euros per degree-hour**: what it costs
to keep a room one degree warmer (or cooler) than the outside for an hour.
Each room has its own figure for every *heat channel* it has (radiator
heating, AC heating, AC cooling, electric heater; `channels.py`), because
rooms differ a lot: a small room with a big radiator heats cheaply, a room
with an outside wall doesn't.

**Room meters** (`meters.py`). A house has one gas meter and one meter per AC
outdoor unit, so CozyNomics keeps a meter per room and channel and splits the
house's meters as they run: an outdoor unit's power over the indoor units
that are heating or cooling at that moment, each rise of the heating gas
meter over the radiators that were heating (by valve opening times room
volume; a manual radiator at what it is set to). Radiators outside your
rooms take their part too (**Space heated by other radiators**, boiler
settings). The meters are sensors (`sensor.cozynomics_<room>_<channel>_energy`
or `_gas`), so Home Assistant keeps their history.

**The fit** (`heat_yield.py`). For each room and day, the degree-hours (how
much warmer the room was than outside, hour by hour) are explained by what
each of its channels used, the warmth of its neighbours, and a constant for
the sun, people and appliances:

    room degree-hours ≈ Σ a × fuel per channel + Σ k × neighbour degree-hours + c

`a` is what one m³ of gas or one kWh bought this room: the boiler's real
efficiency, the AC's real COP, the radiator's size, all in it. `k` is how much
of a neighbouring room's warmth comes through: name the **Rooms beside it**
and the **Rooms above or below it** in a room's settings, or leave both empty
for the rest of the house as a whole; CozyNomics learns each pair. Before
measuring, rooms beside each other are assumed to give 30 % of a room's
warmth between them, and a floor or ceiling only 2 % each. A neighbour
whose sensor is newer than the room's history is backfilled as the outside
temperature plus its usual difference, so the room keeps its older days. A
sensor that reads a constant bit off ends up in `c`. Heating days are below 15 °C outside; cooling days (AC
cooling, shown for information) from 18 °C. Whole days are compared, so
warmth the radiator water gives off after the boiler stops counts for the gas.

**Starting estimates.** Every channel starts from a textbook value (a 90 %
boiler, an AC with a COP of 3, in a house losing 200 W per °C), settable as
**Starting estimates** in the house settings, in degree-hours of the whole
house per m³ or kWh. It counts as two weeks of measurements and fades out
over the learning period, faster where measurements pile up, so a new install
weighs its sources from day one and moves to what it measures. Sources that
were always used together keep the estimates' split.

**Older history.** A room's **Older AC energy sensor** (room settings) lets
an AC energy sensor from before CozyNomics count. **Radiator before
CozyNomics** says what the radiator did then: off (no gas, so those days
measure the AC alone), on (its share of the heating gas by volume), or
unknown (those days don't count for the room).

A room's figure is its fuel price × the share of its warmth it pays for
itself ÷ `a`. Each room decides on its own figures; the house figure is the
rooms', weighted by volume. The sidebar shows the house figures on the cost
card and each room's under **Cost per degree-hour**. The diagnostic sensor
**AC heat cost vs gas** (`sensor.cozynomics_ac_heat_cost_vs_gas`) has the
house ratio over the coming day, every room's, and the figures and
neighbour couplings as attributes.

### Solar panels

The panels' electricity is free, so every cost comes twice on the CozyNomics
page: **if all bought**, and **after solar** (`solar.py`).

**The past.** Hour by hour, what the panels made goes to the electric heat
first (the AC, then electric heaters), up to what each used that hour; that
part costs nothing. Matching per hour matters: an AC that heats at night
gets nothing from the panels, however sunny the afternoon was. The panels
are read from the Energy dashboard's solar sources (their power sensor where
they have one, since an energy meter often counts in steps of 0.1 kWh), or
from **Solar power or energy sensors** in the house settings.

**The coming day.** CozyNomics learns what your panels make under the
weather a forecast *expected*, not the weather there turned out to be, so a
forecast that tends to be off is learned along with it (`forecast_record.py`).
Weather models differ a lot in that: in one grey Dutch week, ECMWF saw both
sunny days coming while KNMI's model and the met.no weather entity said
100 % cloud every day. So CozyNomics follows several:

- **Open-Meteo models** (**Weather models to learn from**, house settings;
  ECMWF, ICON and met.no by default): their cloud cover and sunlight (W/m²),
  read every hour from Open-Meteo, free and without an account. The home's
  position is sent rounded to about a km.
- **The weather entity's** cloud cover.

For each, the value forecast about a day before every hour is kept as a
diagnostic sensor (such as `sensor.cozynomics_expected_ecmwf_clouds` and `_ecmwf_sunlight`), whose
history is what it learns from. Open-Meteo also keeps its models' past
day-ahead forecasts, so CozyNomics fetches those to fill the time before
its sensors existed (backfill) and to learn from months of history on day
one. If you recorded the weather entity's forecast before (a sensor that
shows each hour the cloud cover the forecast gave for it), pick it as
**Earlier cloud cover forecasts**.

Each forecast gets its own model: by cloud cover, each daylight hour's
production next to what a clear sky gives at that sun position, in cloud
bands (0–25 %, …, 98–100 %); by sunlight, a share of the forecast W/m².
Recent weeks count most. Every model is scored on how far off it would have
been on each past day, fitted without that day, and the coming day uses the
best. The page lists every forecast's score next to guessing an average
day. The expected kWh per hour then pays for the AC's expected use hour by
hour, and the preferences preview shows its cost after solar too.

### Boiler guard

A boiler heats every radiator whose valve is open, not only the ones
CozyNomics controls, so firing it for one room also heats rooms whose
radiators can't be shut yet (a **manual radiator**). **Keep the boiler off
above** (boiler settings, or per room under Advanced) stops that from
overheating them: while a room with a manual radiator is warmer than this,
CozyNomics doesn't ask the boiler for heat, and rooms that still need heat
use their AC. It stops applying to a room once its radiators are controlled
(manual radiator switched off), or while its manual radiator is set to 0 %. The boiler's own thermostat still wins: when
it calls for heat for its own room, the boiler fires anyway. The guard lifts
once the room is 0.3 °C under the limit. The boiler status sensor's `guard`
attribute says why the boiler is held off.

A radiator base under a heating AC (see the cost preferences) is extra
warmth, so it is held to a stricter rule: it only fires the boiler while
every room with a manual radiator (not set to 0 %) still wants warmth. Such a
room counts as warm enough once it is within its comfort band of its own
target while it is on, of what its schedule asks for while it is off, or of
**Manual radiator rooms are warm enough at** (boiler settings, 19 °C by
default; rooms can set their own) when it is off without a schedule, or in a
schedule slot that is itself off. The
room's reasoning then says "no radiator base" and why. Rooms that only have
radiators still use the boiler as usual.

**Making room for the boiler.** A room that only radiators heat (a bathroom,
say) gets little boiler time when a manual-radiator room is already near its
limit. So, within **Make room this long before a slot** (90 minutes by
default) before a schedule slot asks such a room for more warmth than it has,
and while the boiler is heating such a room, a room with a manual radiator
may drop below its target by **Make room for the boiler by** (boiler
settings, 1 °C by default; rooms can set their own; 0 turns it off). Its AC
heats less, and the boiler can run that much longer before the guard stops
it. Upcoming slots are read from the Scheduler integration's schedules that
write a room's scheduled temperature or preset. The room's reasoning says
"allowed down to … to make room for the bathroom".

### Auto level and the Full blast switch

Like a car's climate control, each room has two controls beside its setpoint.
Both are temporary. A schedule can set the level too (**Scheduled auto
level**, see Schedules); until one does, a room is on 2.

**Auto level** (`select.cozynomics_<room>_auto_level`): how hard the room's
noisy sources, the AC and electric heaters, work toward the setpoint. A room
with neither has no level. The room thermostat offers the same three levels
as its fan modes, so a dashboard tile can set the level right under the
setpoint (tile card feature "Climate fan modes"), as with an AC's fan. When
the room calls for heat or cooling doesn't change, and radiators and the
boiler always run as normal: a radiator is gentle by nature.

| Level | AC and smart heaters | Plug-in heaters |
|---|---|---|
| 1, gentle | set 1 °C past the temperature the unit measures itself (never past the target), creeping up, so they stay quiet | as normal |
| 2, normal | the target | as normal |
| 3, strong | 2 °C past the target while the room is more than 0.5 °C behind | join in once the room is more than 1 °C behind |

A level can also set the AC fan (**AC fan at level 1/2/3**, general settings,
Room defaults). By default level 1 puts it on Quiet and levels 2 and 3 leave
it alone. That goes above the schedule's fan (Scheduled AC fan): once the
room leaves level 1, its ACs get the schedule's fan again, or the fan they
had before. A fan you change by hand stays until the level changes. Pick
*Leave alone* for a level to let the schedule decide. Full blast has its own
(**AC fan on full blast**, High by default): a room on full blast, however it
started, runs its ACs' fan at that, and gets its level's fan back afterwards.

The AC's night mode works the same way (**AC night mode at level 1/2/3**,
**AC night mode on full blast**), for ACs with a night mode select. The
levels leave it alone by default; full blast switches it **Off**, so the AC
can run flat out. When full blast ends, the AC gets back the night mode it
had: the schedule's, or the one a person (or an automation) had set. Switching
night mode on by hand during full blast is fine: it stays on, full blast
carries on, and that choice is what remains afterwards.

While a level or full blast sets the AC fan or night mode, the room's
scheduled setting select (`select.cozynomics_<room>_scheduled_ac_night_mode`,
`..._scheduled_ac_fan_mode`) shows `held_by_level: true` and the value in
`level_value`. Your own automations that set the same thing (night mode by
time of day, or when the bedroom is dark) can check it and leave the room
alone meanwhile, and act again when it goes back to false.

**Full blast** (`switch.cozynomics_<room>_full_blast`): everything the room
has, as with a setpoint past the limits (below), until the room is within
1 °C of its setpoint or past the Full blast "until" temperature (21 °C
heating, 18 °C cooling), whichever comes first. Then the switch turns itself
off. Switched on when the room is already that close, it does nothing. A new
setpoint doesn't stop it; switching it off does.

Full blast never counts on the boiler while the house heat source is **AC
only**: the room gets its AC (and heaters) at full, and the radiators stay
out of it, unless AC only itself would let them help (the room below the
heat source floor, or its AC unavailable).

Both end at the next schedule change, like a change by hand: one set shortly
before a schedule change (2 hours by default) lasts through the block after
it. The room is then back on level 2 without full blast. Switching the room
off and a restart also end them.

### Electric space heaters

A room can list **Electric heaters** with its devices: smart heaters (climate
entities), or the smart plug or switch a plain heater is plugged into. Their
total power (W) goes under the room's settings, for the cost estimates.
CozyNomics switches them on, heating to the room's target, and off again:

- **When they are the cheapest heat.** A heater turns a kWh of electricity
  into a kWh of heat. With the prices in the house settings, CozyNomics
  compares a kWh of heat from each source (`cost.py`): gas ÷ (9.77 kWh/m³ ×
  90 % boiler efficiency), electricity ÷ 3 for an AC, electricity ÷ 1 for a
  heater. These are estimates, because heaters have no measurement yet (see
  *What heat really costs*). With fixed prices that's rarely the heater; with very cheap or
  negative dynamic prices it can be.
- **When nothing else can heat the room**, such as the AC being offline, or
  the AC lost to another room on the same outdoor unit and there's no
  radiator.
- **On full blast heating**, every available heater, always.
- **Electric heaters only**, as the room's heat source.

A heater switched on by hand is followed like any other device, and helps a
device set by hand when switched on after it. Heat source Boiler only, an
open window or the room switching off turns heaters CozyNomics (or anyone) switched on back off.

### Manual radiators: set once, leave it

CozyNomics never asks you to open or close a manual radiator as heat comes and
goes. Instead each room with a manual radiator gets one advised valve setting,
`sensor.<room>_radiator_setting` (in %). Set the valve there once and leave
it; the boiler and the room's other heat sources do the rest.

**What it is set to.** Every manual radiator also has
`number.cozynomics_<room>_radiator_set_to` (**Radiator set to**, on the room's
device): what the valve is really at, 0 % for off. Keep it up to date when you
turn the valve, so CozyNomics knows where the boiler's heat goes (room meters,
boiler guard, which rooms the boiler can heat). A radiator at 0 % is off: the
room is heated by its AC or other sources only, but the weekly advice and the
emergency below still run, so a room its AC can't keep warm is told to turn
the radiator on. Setting it by hand also makes it the advice: your choice
stands until a review or an emergency asks for something else. Until you set
it, CozyNomics assumes 50 % and a notification asks you once.

CozyNomics looks back at most once a week, and only changes the advice when
the week clearly asks for it, one step from what the radiator is set to:

- **one step down** (25 %) when the room got too warm while the boiler ran
  with the radiator open (more than 30 % of that time, with at least 3 hours
  of boiler time), or
  when it asked for heat less than 5 % of the time it was on;
- **one step up** when it asked for heat at least 30 % of the time and stayed
  more than 0.5 °C below its target for at least 30 % of that, so the
  radiator can help the AC or the other radiators out.

A week needs at least a day with the room switched on to count; otherwise it
runs on. The advice never goes below 25 % by itself, so the radiator keeps
the room frost-safe; only you can set it lower (off). Advice you don't follow
is withdrawn once a week shows the setting the radiator is at works. Each change shows once as a notification (replacing the last one
for that room), as a `cozynomics_radiator_advice` event with the advice, and
as a `cozynomics_alert` event (see Alerts below). The sensor's
attributes say why, since when, and when the next review is.

**Emergency.** If a room stays more than 2 °C below its target for 3 hours
while asking for heat, CozyNomics raises the advice a step straight away and
sends it as an urgent alert (see Alerts below). This shows at most once
every 3 days per room.

### Room modes and frost protection

Each room with a climate thermostat has a **Room mode**
(`select.cozynomics_<room>_room_mode`): *Off*, *Heat*, *Cool*, *Auto* or
*Frost protection* (Cool only where an AC can cool). The room's thermostat
shows the mode, and both off modes show as Off there, so the Home app shows a
room in frost protection as off.

- **Frost protection** runs nothing, but leaves the radiator valves on at the
  **frost protection temperature** (the boiler's valve standby), even in a
  room whose valves go off while idle. If Home Assistant stops, the valves
  still open by themselves below it. CozyNomics also watches the room: once
  it drops below that temperature, the room turns on and heats to
  **Frost protection heats up by** (2 °C, Defaults) above it with the
  cheapest source, then goes back to frost protection with its old setpoint.
  A valve sitting at that standby no longer fires the boiler by itself while
  CozyNomics guards the room (it has a temperature).
  While the boiler runs for another room anyway, a room in frost protection
  within **Frost protection joins the boiler within** (1 °C) of its frost
  protection temperature turns on too, on its radiators only, until it is
  2 °C above it or the other rooms are done: one longer burn instead of
  another short one a little later. A room that uses heat always shows on.
  Only cost counts in frost protection: no radiator base under the AC for
  comfort, and gas heat counts as cheaper than usual (the boiler runs on
  cooler water, about 10 % more heat per m³ at 35 °C than at 55 °C). If a
  room still drops below **Frost protection emergency below** (2 °C), its
  frost heating not keeping up, it goes full blast: every heat source, the
  boiler at its normal water temperature, until it is back at 7 °C. Every
  other room in frost protection below 7 °C joins that emergency until it
  is back at 7 °C too. The room that started it sends an urgent alert (see
  Alerts below).
  Frost protection has two stages. For the first **Frost protection starts
  warmer for** (24 h, Defaults) after a room goes to it, with Away mostly,
  it is kept at **Frost protection temperature at first** (12 °C), so coming
  home soon finds the house only a bit cool. After that it goes down to the
  frost protection temperature itself. The valves hold whichever applies, so
  it holds if Home Assistant stops too, and so does the room's linked wall
  thermostat. A room can set its own hours (Room settings), such as 0 for a
  room a schedule puts in frost protection every night. The start time is
  kept across a restart.
  While frost protection is all that needs the boiler, the boiler gets cool
  water: the **frost protection flow temperature** (35 °C), rising to the
  **hard frost** one (45 °C) as the outside goes from 0 to −10 °C. That is
  enough for a room held at frost level, and keeps a condensing boiler at its
  most efficient. Any other room needing heat brings the normal flow
  temperature back.
- **Off** switches everything off, the radiator valves too: no frost
  protection.

Switching the thermostat off (the Home app, a dashboard) picks the room's
**Thermostat off means** (room, Advanced): Frost protection unless set to Off.

### Schedules, presets and changes by hand

A schedule (the Scheduler integration, an automation) doesn't write a room's
thermostat. It writes the room's **Scheduled temperature**
(`number.cozynomics_<room>_scheduled_temperature`, plus
`..._scheduled_cooling_temperature` for rooms with an AC), or picks a preset
with **Scheduled preset** (`select.cozynomics_<room>_scheduled_preset`). That
way CozyNomics can tell a schedule from a person.

**Presets** are named in the house settings (Defaults → Presets; Comfort, Eco
and Sleep to start with). Each room has its own temperatures for them, on the
room's device page (`number.cozynomics_<room>_comfort_temperature`, ...).
Changing the temperature of the preset a room is on moves the room along.

A schedule can also switch a room off: **Scheduled preset** offers *Frost
protection* and *Off* after the presets. The next scheduled temperature or
preset turns the room back on, in the mode it had (or Heat), like any
schedule change: a room switched off by hand just before it stays off
through that block.

**Other room settings** can be scheduled too. Each one is a
`select.cozynomics_<room>_scheduled_<setting>` entity on the room's device;
a schedule slot picks a value there, next to (or instead of) a temperature.
So far:

- **Scheduled AC fan** (`..._scheduled_ac_fan_mode`, rooms with an AC): the
  fan speeds the room's ACs offer (Auto, Quiet, ...). A night slot can pick
  Quiet and a day slot Auto.
- **Scheduled AC night mode** (`..._scheduled_ac_night_mode`, rooms whose
  AC has a night mode select on its own device, such as the CN105 boards'
  "Night mode": Off, Level 1, Level 2). An AC forgets its night mode when
  switched off, so CozyNomics gives it again every time the AC starts
  (unless a change by hand holds the schedule back).
- **Scheduled auto level** (`..._scheduled_auto_level`, rooms with an AC or
  a heater): the room's level (1 gentle, 2 normal, 3 strong; see Auto level).
  A level set by hand goes back to this one, not to 2.

A scheduled setting reaches the room's devices once, when the schedule writes
it. A device that is offline, or (for the AC fan) switched off, gets it as
soon as it runs; the entity's `waiting_for` attribute lists those. After
that the device is yours: change the fan by hand (remote, app, dashboard)
and it stays that way until the schedule sets it again, and through that
write too if you changed it within the override window before it (the same
rule as for temperatures, below): the write after that applies. The entity's
`held_by_hand` attribute shows when that is the case. A change counts as by
hand when the device's value moves while it runs, other than by CozyNomics.
Each setting has its own hold: a slot that only sets the fan doesn't end a
temperature set by hand, and a temperature slot doesn't end a fan set by
hand. A level set by hand ends at either, as before. New settings are added
in `scheduled_settings.py`.

**Changes by hand** (on the room's thermostat, or on one of its devices) hold
until the next schedule change. A change made shortly before a schedule change
(**Hand changes before a schedule change**, 2 hours by default, per room in
its advanced settings) also holds through that next block, and ends at the
change after it. A device changed by hand stays the room's only device for as
long.

Turn a **second device** on by hand in that time (the AC, after turning the
radiator up) and both are used. The first one leads: it stays as you set it
and heats to the room's target. The second one helps, in the mode you set it
to: CozyNomics runs it from the moment you turn it on until the room reaches
its target, and after that only when the room falls more than its comfort
band short. Switch a helper off to drop it; switch the leading device off and
the first helper leads. Pausing schedules holds every schedule back; when the
pause ends, each room takes what its schedule asks for at that moment.

### Full blast

A setpoint past the house's limits asks for all a room can get, now:

- **Heating:** set a room's thermostat, or one of its devices (an AC, a
  radiator valve's knob), above **Full blast heating above** (23 °C) and every
  heat source in the room goes to full: the AC at its highest setting, the
  radiator valves wide open, the boiler firing. That lasts until the room
  reaches **Full blast heating until** (21 °C).
- **Cooling:** set a room's cooling setpoint, or its AC in cool mode, below
  **Full blast cooling below** (17 °C) and the AC runs at its coldest until
  the room is down to **Full blast cooling until** (18 °C). A low *heating*
  setpoint (a night setback) never counts.

The setpoint goes straight back to the limit, so from there the room carries
on to it as normal. Set past the limit on a device instead (an AC's remote,
a valve's knob), the room goes back to the "until" temperature: a remote
often still holds an old high setting, and pressing On shouldn't keep the room
at 23 °C all day (**Full blast from a device ends at the until temperature**,
on by default). A room already past the "until" temperature doesn't go
full blast; its setpoint just goes back. A new setpoint by hand, an open
window or switching the room off ends it. Full blast beats the house
heat source; the boiler guard still holds. It is a flag on the room's
decision that CozyNomics uses elsewhere too: a room on full blast wins a
shared outdoor unit. The room's Status sensor shows it as the `full_blast`
attribute (`heat` or `cool`). Set the limits to 35 and 10 to turn it off.

### Heat source for the whole house

`select.cozynomics_heat_source` picks which source may heat the house:
**Auto** (each room chooses, as usual), **AC only** or **Boiler only**. Use
it to compare real costs on test days, or while a boiler or an AC is broken.
It beats each room's own mode and preset, and changes by hand keep working.

* **AC only**: rooms heat with their AC, the boiler gets no demand, valves
  go to their idle state, and the boiler's own thermostat is lowered to
  **Thermostat while AC only** (boiler settings, empty leaves it alone), so
  its own room calling doesn't fire the boiler, and given back afterwards. Rooms
  without an AC get no heat.
* **Boiler only**: rooms heat with their radiators, without the AC base, and
  every AC is held off. The boiler guard for manual radiators is set aside.

A room colder than **Lowest temperature with one heat source** (16 °C by
default), or whose chosen source is unavailable, goes back to choosing for
itself until that changes; its status says why. The select's history is the
record of which days ran on what.

Each room thermostat's source preset (auto / ac / boiler) follows it: on AC
only every room shows **ac**, on Boiler only **boiler**. A change to a room's
preset meanwhile shows for a moment, then goes back, also from the Home app.
The room's own choice is kept (attribute `room_preset_mode`, through
restarts) and comes back when the house returns to Auto. A room that can't
use the house's source (no AC on AC only) keeps showing its own choice,
locked the same way.

### Pausing schedules

`switch.cozynomics_pause_schedules` holds every schedule back. Schedules
still write the rooms' scheduled temperatures, presets and off modes, but
CozyNomics only remembers them: each room keeps the mode and target it has,
so a room someone switched off stays off. When the pause ends, every room
takes what its schedule asks for at that moment, as at a schedule change (a
room the schedule wants warm comes back on), and changes by hand made in
between end. Scheduled settings such as the AC fan aren't held back.

Switch it by hand, or name on/off entities under **Pause schedules while**
(Defaults): an Away input_boolean, a holiday switch, a guest mode. While any
of them is on the switch is on and can't be switched off; when the last one
goes off, schedules resume, unless they were paused by hand as well (then
they wait for the switch). A flag that turns unavailable, during a restart
say, keeps the pause as it was. A pause by hand survives a restart. The
switch's `paused_by` attribute lists the flags holding it.

#### Away from home

CozyNomics has no Away mode of its own: being away is a scene of the house.
A scene that switches the room thermostats off stops every room in its own
off mode (frost protection unless the room says otherwise), and a room that
is off puts its linked wall thermostat at standby. Name the Away flag under
**Pause schedules while** so no schedule switches a room back on meanwhile.
Automations that shouldn't run while away check the same flag.

The *away from home* blueprint does all of this (see Blueprints): it switches
the rooms off, activates your scenes, and when you're back gives the rooms
without a schedule the mode they had. The *away flag from presence* blueprint
switches the flag, and *warm up on return* puts rooms that came back cold on
full blast.

With **Set the boiler's flow temperature**, switching the boiler's own
thermostat off also keeps CozyNomics from using the boiler: rooms that need
heat use their AC.

### The CozyNomics page

CozyNomics adds a page to the sidebar (admins only). It opens on cost, since
that is what CozyNomics is for: what the AC's heat costs next to gas heat
over the coming day (measured or estimated, and the radiator base that
follows), what the coming day will cost from the weather forecast if gas or
the AC supplied all the heat, what heating cost each of the last 14 days at
today's prices (with a table view), and how far the measurement is
(`projection.py`).

Then **Your preferences**: how CozyNomics weighs cost against comfort
(`tuning.py`). These are preferences, not thresholds: each says what
something is worth to you, and CozyNomics keeps deciding from the prices and
measurements of the moment. A preference can be set for the house and,
where it makes sense, per room (a room without its own value follows the
house). Moving a slider previews the coming day hour by
hour, the current projection and the new one as two lines, with the
difference in cost, before you save. Hardware (rooms, the boiler, outdoor
units) stays in Home Assistant's settings; preferences live here, stored by
CozyNomics. Adding one is an entry in `tuning.SETTINGS`: the page draws it.

Below that, every room on one screen: its temperature and
target, what heats or cools it and why, and how
it is set up (thermostat, ACs and their outdoor unit, radiators, windows,
temperature sensors). Below that the boiler and the outdoor units. Tap a
device to open it; settings stay in Home Assistant's own dialogs, which
**Settings** on the page opens.

### Learning from history

CozyNomics is useful straight after install and gets more accurate on its own.

Every install has a **trusted-from** date: from then on, the sensors
CozyNomics uses are set up and recorded, so their data counts fully. It
defaults to the day after you add CozyNomics; set it under **Configure →
House-wide settings → Learning from history**, for example to the day you
finished adding the sensors below.

Before that date, the `backfill` package uses whatever Home Assistant already
has, best source first, hour by hour:

1. the entity's own long-term statistics (kept forever for any sensor with a
   state class),
2. its recorded states (as far back as the recorder keeps them),
3. a stand-in entity, such as the weather entity's temperature for an outdoor
   sensor that did not exist yet.

Backfilled data never counts for more than half of a trusted sample (less for
a recorded state or a stand-in). Its weight fades to nothing over the
**learning period** (182 days by default), and faster wherever trusted data
already covers what is being estimated. Once the period is over CozyNomics
uses only its own trusted data; nothing has to be removed by hand. The
**Learning progress** sensor (`sensor.cozynomics_learning_progress`) shows how
far along it is.

All history reads go through `history.py` (`async_series`), which applies this
rule; every gap filler or estimate for older data lives in `backfill/`.

### Sensors that make CozyNomics better

CozyNomics works with what you configure, but it learns faster and estimates
costs better when Home Assistant keeps **long-term statistics** for these.
Long-term statistics need a `state_class`; where a device's own sensor has
none, a template helper (Settings → Devices & services → Helpers → Template →
Sensor) with state class *Measurement* wraps it. Tag them all with one label
(this house uses *CozyNomics data*) so they are easy to find.

The entity ids are the ones in the house CozyNomics was built for; use your
own names.

**Boiler** (here a Plugwise Emma Wired Pro over OpenTherm, in Zigbee2MQTT)

| Sensor | What it records | How |
|---|---|---|
| `sensor.boiler_flow_temperature` | Flow (supply) water temperature, °C | Template wrapper around the thermostat's flow temperature |
| `sensor.boiler_flow_setpoint` | The flow temperature the boiler is asked for, °C | Template wrapper, only available while > 0, so its mean is the setpoint during demand |
| `sensor.boiler_hot_water_temperature` | Domestic hot water temperature, °C | Template wrapper |
| `sensor.boiler_heat_demand` | Heat demand, 0 or 100 (its hourly mean is the duty cycle in %) | Template: 100 while the OpenTherm CH setpoint is above 0. Not the climate entity's `hvac_action`, which flaps every few seconds |
| `sensor.living_room_thermostat_setpoint` | The wall thermostat's setpoint, °C | Template wrapper around the climate entity's `temperature` attribute |

**Gas, split between heating and hot water**

| Entity | What it does | How |
|---|---|---|
| `select.gas_use` | Which tariff the gas meter counts into: `space_heating` or `hot_water_other` | A Utility Meter helper "Gas use" on the gas meter (`sensor.slimmelezer_gas_consumed`) with those two tariffs |
| `sensor.gas_use_space_heating` | Gas used for heating, m³ | Created by that Utility Meter |
| `sensor.gas_use_hot_water` | Gas used for everything else (hot water, here; cooking is electric), m³ | Created by that Utility Meter |
| `automation.gas_use_switch_tariff_on_boiler_heat_demand` | Switches the tariff on `sensor.boiler_heat_demand`; after demand ends it waits for the next gas reading before switching back | The *split gas into heating and hot water* blueprint. Hot water drawn during a heat call counts as heating |

**Air conditioners** (one set per indoor unit: `living_room`, `office`, `master_bedroom`, `child_room`)

| Sensor | What it records | How |
|---|---|---|
| `sensor.<room>_ac_setpoint` | The AC's target temperature while it is on, °C | Template wrapper, unavailable while the unit is off |
| `sensor.<room>_ac_heating` | 100 while the unit heats, else 0 | Template on the climate entity's `hvac_action` |
| `sensor.<room>_ac_cooling` | 100 while the unit cools, else 0 | Template on the climate entity's `hvac_action` |
| `sensor.outdoor_unit_ac_input_power` | Power of the shared outdoor unit, W | Template: the AC circuit's plug power minus the indoor units' input power, at least 0 |
| `sensor.outdoor_unit_ac_energy_usage` | Energy of the outdoor unit, kWh | Integral helper on the power sensor above |

The units' compressor frequency, input power, room and outdoor temperature
already had statistics through the ESPHome CN105 firmware.

**Prices**

| Sensor | What it records | How |
|---|---|---|
| `sensor.gas_price` | Gas price, €/m³ | Template with the contract price. When a price changes, edit the value, so history keeps each price |
| `sensor.electricity_price_tariff_1` | Electricity price, normal tariff, €/kWh | Same |
| `sensor.electricity_price_tariff_2` | Electricity price, low tariff, €/kWh | Same |
| `sensor.electricity_export_price` | What exported solar earns, €/kWh | Same |

With a dynamic contract, use your provider's price sensor instead.

**Weather**

| Entity | What it records | How |
|---|---|---|
| `sensor.outdoor_wind_speed` | Wind speed, km/h | Template on the weather entity's `wind_speed` attribute |
| `sensor.outdoor_cloud_coverage` | Cloud cover now, % | Template on the weather entity's `cloud_coverage` attribute |
| `automation.weather_forecast_snapshot_day_ahead` | Each day at 18:00, stores the next 30 hours of the hourly forecast | Automation writing into `input_text.forecast_snapshot_cloud_cover` and `input_text.forecast_snapshot_temperature` |
| `sensor.cloud_cover_forecast_day_ahead` | What yesterday's forecast said about cloud cover for this hour, % | Template reading the snapshot, so forecast and actual line up hour by hour in statistics |
| `sensor.outdoor_temperature_forecast_day_ahead` | Same for the outside temperature, °C | Same |

For the outside temperature itself, this house uses the AC outdoor unit's
sensor (`sensor.living_room_ac_outside_air_temp`) and the weather entity only
as a stand-in.

**Recorder.** Long-term statistics are kept forever, but recorded states only
for `purge_keep_days` (10 by default). A longer window (this house uses 30)
gives backfill more to work with for sensors without a state class.

---

## How it's configured

| Where | What |
|---|---|
| Entry options, `general` | Outside temperature, weather entity, gas and electricity meters and prices, default comfort band and window timeout |
| Entry options, `boiler` | Whether CozyNomics manages the boiler, its protocol, its climate entity and optional telemetry |
| Subentry `room` | Name, areas, thermostat, temperature sensors and their calibration, windows, AC units, smart radiators, manual radiator, source mode, floor area and ceiling height, overrides |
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
roomtemp.py       a room's temperature, blended and calibrated from its sensors
overrides.py      telling a person's device change from CozyNomics' own
windows.py        open windows from sensors and from a sudden temperature drop
auto_level.py     how eagerly a room works toward its setpoint
coast.py          radiator rooms stop early when stored heat will finish the job
heaters.py        electric space heaters: smart ones and smart plugs
cost.py           what heat costs from each source, and the radiator base
heat_yield.py     measuring what gas and AC electricity really buy
projection.py     what heating cost lately, will cost the coming day, and what-if
tuning.py         the preferences tuned on the CozyNomics page
full_blast.py     setpoints past the limits: heat or cool at full for a while
guard.py          keeping the boiler off while a room with a manual radiator is warm
manual_radiator.py the set-and-leave setting for each manual radiator
schedule_pause.py pausing schedules, by hand or by flags such as Away
overview.py       the sidebar page: its websocket feed and registration
panel/            the sidebar page itself (a plain web component)
history.py        reads history: trusted data from the trusted-from date, backfill before it
backfill/         older data Home Assistant already has, weighted below trusted data
samples.py        the shapes history is passed around in
climate.py        virtual thermostats
linked_thermostat.py  a wall thermostat linked to a virtual one
device_control.py mode-and-target controls for each AC and valve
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
2. **Window pause.** An open window, or a sudden temperature drop, pauses
   the room (see "Open windows").
3. **Source routing.** Boiler or AC. The thermostat's preset (`ac`, `boiler`,
   `auto`) wins; otherwise the room's configured mode decides. In `auto`, heat
   goes to the AC, with a radiator base where the room has controlled valves
   (`radiator_assist`), and to the radiator when the AC can't; cooling is
   always AC. The boiler guard (`guard.py`) can hold the boiler off. The cost
   model (step 5) replaces this rule without changing anything after it.
4. **Arbitration.** Rooms sharing a compressor group can't heat and cool at
   once; the side with fewer rooms loses and falls back to the boiler if it can.
5. **Drivers.** Command the AC units, radiator valves and the boiler
   (`drivers.py`). An AC serving a room is switched on once and left running
   at the room's target: an inverter AC modulates down by itself, which costs
   less than stopping and restarting it, and its heat is gone once it's off.
   CozyNomics doesn't steer its setpoint (auto levels 1 and 3 aside) and only
   switches it off when the room overshoots its target by `ac_hold_release`
   (default 2 °C, Room defaults), another source takes over, or the room is
   switched off. A unit resting at its own setpoint doesn't count as heating
   that fails to warm the room.

### Reasoning and automations

Whenever a room's decision changes, CozyNomics fires a `cozynomics_decision`
event under a fresh context, and reuses that context for the device commands
it causes. The Logbook shows those as "triggered by CozyNomics" with the
reason. The event carries the room, source, direction, target, current
temperature, window state and whether the room is blocked, so automations
can react to it.

Example: tell everyone when a room is blocked (it wants heat or cooling and
nothing can give it).

```yaml
triggers:
  - trigger: event
    event_type: cozynomics_decision
    event_data:
      blocked: true
actions:
  - action: notify.notify
    data:
      message: "{{ trigger.event.data.room_name }}: {{ trigger.event.data.reason }}"
```

### Alerts

When something needs a person, CozyNomics shows a notification in Home
Assistant and fires a `cozynomics_alert` event. It doesn't send pushes
itself: who hears an alert, on which phone and how loud, is up to an
automation, next to the rest of the house's notifications. The event data:
`kind` (`frost_emergency`, `radiator_advice`, `ac_not_off`), `urgent` (a
person is needed now), `room_id`, `room_name`, `title`, `message`,
`entity_id` (what to act on, such as the room's *Radiator set to* setting)
and `url`: the Home Assistant page to open for it, the device page with
that setting (or the room's). The notification in Home Assistant links to
it; put it in a push as `url` (iPhone) and `clickAction` (Android) to open
it on tap.

Example: urgent alerts as a critical push (plays even on silent):

```yaml
triggers:
  - trigger: event
    event_type: cozynomics_alert
    event_data:
      urgent: true
actions:
  - action: notify.mobile_app_your_phone
    data:
      title: "{{ trigger.event.data.title }}"
      message: "{{ trigger.event.data.message }}"
      data:
        url: "{{ trigger.event.data.url }}"
        clickAction: "{{ trigger.event.data.url }}"
        push:
          sound: {name: default, critical: 1, volume: 1.0}
        ttl: 0
        priority: high
```

The *alerts to phones* blueprint (see Blueprints) does this for you.

### Blueprints

What CozyNomics leaves to Home Assistant (when, how warm, who gets told,
what Away means) comes with blueprints, so you don't start from an empty
automation. Each one works for any house: you pick your own rooms, flags and
phones.

| Blueprint | What it does |
|---|---|
| [Room schedule from a Schedule helper](blueprints/automation/cozynomics/room_schedule.yaml) | One temperature or preset while a Schedule helper is on, another while it is off. A block's additional data (`temperature`, `cooling_temperature`, `preset`) wins, so one schedule can hold several temperatures. Writes the room's scheduled temperature or preset, so changes by hand keep working. |
| [Away from home](blueprints/automation/cozynomics/away_from_home.yaml) | While an Away flag is on: rooms off (each to its own off mode) and your scenes on. Afterwards, scheduled rooms follow their schedule and the others get their mode back. Remembers the rooms in a text helper, so a restart loses nothing. |
| [Away flag from presence](blueprints/automation/cozynomics/away_from_presence.yaml) | Switches the Away flag on once everyone has been gone a while (30 minutes), and off when someone is home, with room for your own actions (a notification). |
| [Warm up on return](blueprints/automation/cozynomics/warm_up_on_return.yaml) | When Away ends, puts rooms colder than 17 °C on full blast. |
| [Alerts to phones](blueprints/automation/cozynomics/alert_notifications.yaml) | Sends `cozynomics_alert` events to phones, all or only urgent ones, by kind; urgent ones as critical alerts. A tap opens the setting to change, or a page of your own. |
| [Room needs attention](blueprints/automation/cozynomics/attention_notifications.yaml) | Tells phones when a room's *Attention needed* sensor has been on for a while (30 minutes), with the reason, and clears it once solved. |
| [Split gas into heating and hot water](blueprints/automation/cozynomics/gas_heating_split.yaml) | Switches a Utility Meter's tariff on the boiler's heat demand, so CozyNomics learns from the gas used for heating alone. |

Import one under **Settings › Automations & scenes › Blueprints › Import
blueprint** with its link on GitHub, then create an automation from it. They
need Home Assistant 2024.10 or later. `tests/test_blueprints.py` runs each
one as a real automation.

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
