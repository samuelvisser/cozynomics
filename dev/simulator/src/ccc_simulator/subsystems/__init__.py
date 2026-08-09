"""Each module in this package owns one simulated subsystem: it registers
the MQTT entities it needs (`build`) and advances its slice of `House`
state by one tick (`tick`). `app.py` runs every subsystem's `build()` once
at startup and every `tick()` once per simulation step, both in `SUBSYSTEMS`
order — order matters wherever one subsystem reads state another just
wrote (rooms sets radiator demand before boiler reacts to it; solar and
rooms both need to run before meters can net them against each other).

To add a new simulated device or condition:

1. Write a module here exposing:
     build(cfg: Config, house: House, reg: Registry) -> None
     tick(cfg: Config, house: House, reg: Registry, now: float, dt: float) -> None
2. Add whatever new fields it needs to share with other subsystems to
   `House` in ../house.py, and whatever it should be tunable via to a new
   section in ../config.py + config.yaml.
3. Add the module to SUBSYSTEMS below, in the right spot relative to
   whatever it reads from or writes to.
"""

from __future__ import annotations

from . import boiler, meters, outside, rooms, solar

SUBSYSTEMS = [outside, rooms, boiler, solar, meters]
