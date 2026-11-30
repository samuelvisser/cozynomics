"""A radiator should warm its room once both it and the boiler are calling
for heat; with everything off, the room should just drift toward outside
temperature. These two cases are the pattern to copy for testing a new
device type's tick() logic in isolation, without needing MQTT or the other
subsystems running."""

from cn_simulator.config import Config, RoomConfig
from cn_simulator.house import House, RoomState
from cn_simulator.registry import Registry
from cn_simulator.subsystems import rooms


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


def test_setpoint_starts_on_the_schedule():
    """At simulated midnight (now=0) the schedule's default day window
    (07:00-22:00) hasn't started yet, so the thermostat should come up on
    the night temperature."""
    cfg = _cfg()
    house = House(outside_temp=5.0)
    house.rooms["test_room"] = RoomState(temp=15.0)
    reg = Registry()
    rooms.build(cfg, house, reg)

    assert reg.numbers["test_room_setpoint"].value == cfg.thermostat.night_temp


def test_setpoint_jumps_at_a_schedule_transition():
    cfg = _cfg()
    house = House(outside_temp=5.0)
    house.rooms["test_room"] = RoomState(temp=15.0)
    reg = Registry()
    rooms.build(cfg, house, reg)

    day_seconds = cfg.simulation.day_length_minutes * 60
    just_before_day = day_seconds * 0.29  # a hair before the 07:00 default
    just_after_day = day_seconds * 0.30

    rooms.tick(cfg, house, reg, now=just_before_day, dt=5.0)
    assert reg.numbers["test_room_setpoint"].value == cfg.thermostat.night_temp

    rooms.tick(cfg, house, reg, now=just_after_day, dt=5.0)
    assert reg.numbers["test_room_setpoint"].value == cfg.thermostat.day_temp


def test_manual_override_holds_until_the_next_transition():
    cfg = _cfg()
    house = House(outside_temp=5.0)
    house.rooms["test_room"] = RoomState(temp=15.0)
    reg = Registry()
    rooms.build(cfg, house, reg)

    day_seconds = cfg.simulation.day_length_minutes * 60
    mid_night = day_seconds * 0.1  # still well within the night window

    rooms.tick(cfg, house, reg, now=mid_night, dt=5.0)
    reg.numbers["test_room_setpoint"].value = 23.5  # e.g. someone bumped it by hand

    # Ticking again without crossing a transition must leave the override alone.
    rooms.tick(cfg, house, reg, now=mid_night + 5.0, dt=5.0)
    assert reg.numbers["test_room_setpoint"].value == 23.5

    # Crossing into the day window snaps it back to the schedule.
    just_after_day = day_seconds * 0.30
    rooms.tick(cfg, house, reg, now=just_after_day, dt=5.0)
    assert reg.numbers["test_room_setpoint"].value == cfg.thermostat.day_temp


def test_valve_regulates_on_its_own_warm_sensor_until_fed_externally():
    """Without an external reading the valve sees the room as warmer than it
    is and stops calling early; once fed the room's real temperature, it
    keeps calling until the room itself is at target."""
    cfg = _cfg()
    house = House(outside_temp=5.0)
    house.rooms["test_room"] = RoomState(temp=20.0)
    reg = Registry()
    rooms.build(cfg, house, reg)
    valve = reg.climates["test_room_radiator"]
    valve.mode = "heat"
    valve.target_temp = 21.0

    rooms.tick(cfg, house, reg, now=0.0, dt=5.0)
    assert house.rooms["test_room"].radiator_calling is False
    assert valve.current_temp > house.rooms["test_room"].temp

    reg.numbers["test_room_radiator_external_temperature_input"].value = 20.0
    rooms.tick(cfg, house, reg, now=0.0, dt=5.0)
    assert house.rooms["test_room"].radiator_calling is True
    assert valve.current_temp == 20.0


def test_valve_is_its_own_device():
    cfg = _cfg()
    house = House(outside_temp=5.0)
    house.rooms["test_room"] = RoomState(temp=15.0)
    reg = Registry()
    rooms.build(cfg, house, reg)

    assert reg.climates["test_room_radiator"].device_id == "test_room_valve"
    assert reg.numbers["test_room_radiator_external_temperature_input"].device_id == "test_room_valve"
