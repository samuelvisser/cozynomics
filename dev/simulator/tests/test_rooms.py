"""A radiator should warm its room once both it and the boiler are calling
for heat; with everything off, the room should just drift toward outside
temperature. These two cases are the pattern to copy for testing a new
device type's tick() logic in isolation, without needing MQTT or the other
subsystems running."""

from ccc_simulator.config import Config, RoomConfig
from ccc_simulator.house import House, RoomState
from ccc_simulator.registry import Registry
from ccc_simulator.subsystems import rooms


def _cfg() -> Config:
    return Config(
        rooms={"test_room": RoomConfig(name="Test Room", radiator=True, ac=False, initial_temp=15.0)}
    )


def test_room_warms_when_radiator_and_boiler_are_both_calling():
    cfg = _cfg()
    house = House(outside_temp=5.0)
    house.rooms["test_room"] = RoomState(temp=15.0)
    house.boiler_flame = True  # pretend the boiler is already firing
    reg = Registry()
    rooms.build(cfg, house, reg)

    reg.climates["test_room_radiator"].mode = "heat"
    reg.climates["test_room_radiator"].target_temp = 21.0

    start_temp = house.rooms["test_room"].temp
    for _ in range(20):
        rooms.tick(cfg, house, reg, now=0.0, dt=5.0)

    assert house.rooms["test_room"].temp > start_temp
    assert house.rooms["test_room"].radiator_calling is True


def test_room_drifts_toward_outside_when_idle():
    cfg = _cfg()
    house = House(outside_temp=5.0)
    house.rooms["test_room"] = RoomState(temp=15.0)
    reg = Registry()
    rooms.build(cfg, house, reg)

    for _ in range(50):
        rooms.tick(cfg, house, reg, now=0.0, dt=5.0)

    assert 5.0 < house.rooms["test_room"].temp < 15.0
