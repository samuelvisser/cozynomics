"""Scheduled room settings: a schedule slot sets the AC fan, and more."""

from __future__ import annotations

from datetime import timedelta

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import async_mock_service

from custom_components.cozynomics.scheduled_settings import SETTINGS, display, match

from .test_schedule import AC, SCHEDULED, THERMOSTAT, _number, _setup

FAN = "select.cozynomics_bedroom_scheduled_ac_fan_mode"
FAN_MODES = ["auto", "low", "medium", "high", "middle", "quiet"]


def _ac(hass: HomeAssistant, state: str = "heat", fan: str = "middle") -> None:
    hass.states.async_set(
        AC, state, {"temperature": 20, "target_temp_step": 1, "fan_modes": FAN_MODES, "fan_mode": fan}
    )


def _mock(hass: HomeAssistant):
    """Mock the AC's services (after setup, which registers the real ones)."""
    async_mock_service(hass, "climate", "set_hvac_mode")
    async_mock_service(hass, "climate", "set_temperature")
    return async_mock_service(hass, "climate", "set_fan_mode")


async def _pick(hass: HomeAssistant, option: str) -> None:
    await hass.services.async_call(
        "select", "select_option", {"entity_id": FAN, "option": option}, blocking=True
    )
    await hass.async_block_till_done()


def test_values_match_the_device_spelling() -> None:
    assert display("quiet") == "Quiet"
    assert match("Quiet", FAN_MODES) == "quiet"
    assert match("turbo", FAN_MODES) is None
    assert "ac_fan_mode" in SETTINGS


async def test_the_schedule_sets_the_ac_fan(hass: HomeAssistant) -> None:
    await _setup(hass)
    fan_calls = _mock(hass)
    _ac(hass)
    await hass.async_block_till_done()
    entry = hass.config_entries.async_entries("cozynomics")[0]
    coordinator = entry.runtime_data.coordinator
    await coordinator.async_run_once()
    await hass.async_block_till_done()

    state = hass.states.get(FAN)
    assert state is not None
    assert state.attributes["options"] == [display(m) for m in FAN_MODES]

    await _pick(hass, "Quiet")
    assert [c.data for c in fan_calls] == [{"entity_id": AC, "fan_mode": "quiet"}]
    assert hass.states.get(FAN).state == "Quiet"
    assert hass.states.get(FAN).attributes["waiting_for"] == []

    # A person changes the fan by hand: left alone until the next slot.
    _ac(hass, fan="high")
    await coordinator.async_run_once()
    await hass.async_block_till_done()
    assert len(fan_calls) == 1

    await _pick(hass, "Auto")
    assert fan_calls[-1].data == {"entity_id": AC, "fan_mode": "auto"}


async def test_an_ac_that_is_off_gets_it_once_it_runs(hass: HomeAssistant) -> None:
    await _setup(hass)
    fan_calls = _mock(hass)
    _ac(hass, state="off")
    await hass.async_block_till_done()
    coordinator = hass.config_entries.async_entries("cozynomics")[0].runtime_data.coordinator
    await coordinator.async_run_once()  # the select learns the AC's fan modes

    await _pick(hass, "Quiet")
    assert fan_calls == []
    assert hass.states.get(FAN).attributes["waiting_for"] == [AC]

    _ac(hass, state="heat")
    await coordinator.async_run_once()
    await hass.async_block_till_done()
    assert [c.data["fan_mode"] for c in fan_calls] == ["quiet"]
    assert hass.states.get(FAN).attributes["waiting_for"] == []


async def test_a_fan_slot_does_not_end_a_temperature_set_by_hand(hass: HomeAssistant) -> None:
    await _setup(hass)
    _mock(hass)
    _ac(hass)
    coordinator = hass.config_entries.async_entries("cozynomics")[0].runtime_data.coordinator
    await _number(hass, SCHEDULED, 19)
    coordinator.schedule.manual_change("bedroom", coordinator.schedule.room("bedroom").last_change)
    await _pick(hass, "Quiet")
    assert coordinator.schedule.hold("bedroom") is not None


# -- Changes by hand and the override window (schedule.py) -----------------------


async def _cycle(hass: HomeAssistant, coordinator) -> None:
    await coordinator.async_run_once()
    await hass.async_block_till_done()


async def _settled_on_quiet(hass: HomeAssistant, freezer):
    """The schedule set Quiet and the AC took it, a while ago."""
    await _setup(hass)
    fan_calls = _mock(hass)
    _ac(hass)
    coordinator = hass.config_entries.async_entries("cozynomics")[0].runtime_data.coordinator
    await _cycle(hass, coordinator)
    await _pick(hass, "Quiet")
    _ac(hass, fan="quiet")  # the AC reports it
    freezer.tick(timedelta(minutes=10))
    await _cycle(hass, coordinator)
    return coordinator, fan_calls


async def test_a_fan_set_by_hand_just_before_a_slot_holds_through_it(
    hass: HomeAssistant, freezer
) -> None:
    coordinator, fan_calls = await _settled_on_quiet(hass, freezer)

    _ac(hass, fan="high")  # a person, on the remote
    await _cycle(hass, coordinator)
    assert hass.states.get(FAN).attributes["held_by_hand"]

    freezer.tick(timedelta(hours=1))  # within the 2 hours before the next slot
    await _pick(hass, "Auto")
    assert [c.data["fan_mode"] for c in fan_calls] == ["quiet"]  # left alone
    assert hass.states.get(FAN).state == "Auto"

    freezer.tick(timedelta(hours=8))  # the slot after that applies
    await _pick(hass, "Quiet")
    assert [c.data["fan_mode"] for c in fan_calls] == ["quiet", "quiet"]
    assert not hass.states.get(FAN).attributes["held_by_hand"]


async def test_a_fan_set_by_hand_long_before_a_slot_ends_there(
    hass: HomeAssistant, freezer
) -> None:
    coordinator, fan_calls = await _settled_on_quiet(hass, freezer)

    _ac(hass, fan="high")
    await _cycle(hass, coordinator)
    freezer.tick(timedelta(hours=3))  # outside the window
    await _pick(hass, "Auto")
    assert [c.data["fan_mode"] for c in fan_calls] == ["quiet", "auto"]


async def test_the_window_is_the_rooms_own(hass: HomeAssistant, freezer) -> None:
    coordinator, fan_calls = await _settled_on_quiet(hass, freezer)
    room = coordinator._room("bedroom")
    room["override_window_hours"] = 0.5

    _ac(hass, fan="high")
    await _cycle(hass, coordinator)
    freezer.tick(timedelta(hours=1))
    await _pick(hass, "Auto")
    assert [c.data["fan_mode"] for c in fan_calls] == ["quiet", "auto"]


async def test_what_cozynomics_sent_is_no_change_by_hand(hass: HomeAssistant, freezer) -> None:
    coordinator, _ = await _settled_on_quiet(hass, freezer)
    assert not hass.states.get(FAN).attributes["held_by_hand"]

    # A unit that never took the value: no person changed anything either.
    await _pick(hass, "Auto")
    freezer.tick(timedelta(minutes=5))
    await _cycle(hass, coordinator)
    assert not hass.states.get(FAN).attributes["held_by_hand"]


async def test_a_change_while_off_is_not_by_hand(hass: HomeAssistant, freezer) -> None:
    coordinator, _ = await _settled_on_quiet(hass, freezer)
    _ac(hass, state="off", fan="quiet")
    await _cycle(hass, coordinator)
    _ac(hass, state="off", fan="auto")  # the unit resets itself while off
    await _cycle(hass, coordinator)
    _ac(hass, state="heat", fan="auto")
    await _cycle(hass, coordinator)
    assert not hass.states.get(FAN).attributes["held_by_hand"]


# -- The AC fan an auto level asks for (auto_level.LEVEL_SETTINGS) ----------------


async def _level(hass: HomeAssistant, coordinator, value: int) -> None:
    await coordinator.async_set_auto_level("bedroom", value)
    await hass.async_block_till_done()


async def test_level_1_puts_the_fan_on_quiet_and_gives_it_back(hass: HomeAssistant) -> None:
    await _setup(hass)
    fan_calls = _mock(hass)
    _ac(hass, fan="auto")
    coordinator = hass.config_entries.async_entries("cozynomics")[0].runtime_data.coordinator
    await _cycle(hass, coordinator)
    assert fan_calls == []  # level 2 leaves the fan alone

    await _level(hass, coordinator, 1)
    assert [c.data["fan_mode"] for c in fan_calls] == ["quiet"]
    _ac(hass, fan="quiet")
    await _cycle(hass, coordinator)
    assert len(fan_calls) == 1  # once

    await _level(hass, coordinator, 2)  # no schedule: the fan it had
    assert [c.data["fan_mode"] for c in fan_calls] == ["quiet", "auto"]


async def test_the_level_goes_above_the_schedule_and_hands_back(
    hass: HomeAssistant, freezer
) -> None:
    coordinator, fan_calls = await _settled_on_quiet(hass, freezer)
    await _pick(hass, "Auto")
    _ac(hass, fan="auto")
    freezer.tick(timedelta(minutes=10))
    await _cycle(hass, coordinator)

    await _level(hass, coordinator, 1)
    assert fan_calls[-1].data["fan_mode"] == "quiet"
    _ac(hass, fan="quiet")
    freezer.tick(timedelta(minutes=10))
    await _pick(hass, "High")  # the schedule meanwhile: kept for later
    assert fan_calls[-1].data["fan_mode"] == "quiet"

    await _level(hass, coordinator, 2)
    assert fan_calls[-1].data["fan_mode"] == "high"


async def test_a_fan_set_by_hand_on_level_1_stays_until_the_level_changes(
    hass: HomeAssistant, freezer
) -> None:
    await _setup(hass)
    fan_calls = _mock(hass)
    _ac(hass, fan="auto")
    coordinator = hass.config_entries.async_entries("cozynomics")[0].runtime_data.coordinator
    await _cycle(hass, coordinator)
    await _level(hass, coordinator, 1)
    _ac(hass, fan="quiet")
    freezer.tick(timedelta(minutes=10))
    await _cycle(hass, coordinator)

    _ac(hass, fan="high")  # a person
    freezer.tick(timedelta(minutes=10))
    await _cycle(hass, coordinator)
    assert [c.data["fan_mode"] for c in fan_calls] == ["quiet"]


async def test_the_level_fan_is_a_setting(hass: HomeAssistant) -> None:
    from custom_components.cozynomics.auto_level import level_settings

    assert level_settings({"level_ac_fan_mode_1": "quiet"}, 1) == {"ac_fan_mode": "quiet"}
    assert level_settings({"level_ac_fan_mode_1": "none"}, 1) == {}
    assert level_settings({"level_ac_fan_mode_3": "High"}, 3) == {"ac_fan_mode": "High"}
    assert level_settings({"level_ac_fan_mode_full_blast": "high"}, "full_blast") == {
        "ac_fan_mode": "high"
    }


async def test_full_blast_puts_the_fan_on_high_and_gives_it_back(hass: HomeAssistant) -> None:
    from custom_components.cozynomics.full_blast import FullBlast
    from homeassistant.util import dt as dt_util

    await _setup(hass)
    await _room_on(hass)  # full blast needs the room on
    fan_calls = _mock(hass)
    _ac(hass, fan="auto")
    coordinator = hass.config_entries.async_entries("cozynomics")[0].runtime_data.coordinator
    await _cycle(hass, coordinator)
    assert fan_calls == []

    coordinator.full_blasts["bedroom"] = FullBlast("heat", dt_util.utcnow())
    await _cycle(hass, coordinator)
    assert [c.data["fan_mode"] for c in fan_calls] == ["high"]
    _ac(hass, fan="high")
    await _cycle(hass, coordinator)
    assert len(fan_calls) == 1  # once

    del coordinator.full_blasts["bedroom"]  # over: the fan it had
    await _cycle(hass, coordinator)
    assert [c.data["fan_mode"] for c in fan_calls] == ["high", "auto"]


async def test_after_full_blast_the_schedules_fan_beats_an_unchosen_level(
    hass: HomeAssistant,
) -> None:
    """Ending full blast isn't a level change: the schedule's fan applies,
    even with the room's level asking for another. A level a person picks
    does beat the schedule."""
    from homeassistant.util import dt as dt_util

    from custom_components.cozynomics.full_blast import FullBlast

    await _setup(hass, level_ac_fan_mode_2="auto")
    await _room_on(hass)  # full blast needs the room on
    fan_calls = _mock(hass)
    _ac(hass, fan="auto")
    coordinator = hass.config_entries.async_entries("cozynomics")[0].runtime_data.coordinator
    await _cycle(hass, coordinator)
    await _pick(hass, "Quiet")
    assert [c.data["fan_mode"] for c in fan_calls] == ["quiet"]
    _ac(hass, fan="quiet")
    await _cycle(hass, coordinator)

    coordinator.full_blasts["bedroom"] = FullBlast("heat", dt_util.utcnow())
    await _cycle(hass, coordinator)
    _ac(hass, fan="high")
    await _cycle(hass, coordinator)
    del coordinator.full_blasts["bedroom"]
    await _cycle(hass, coordinator)
    assert [c.data["fan_mode"] for c in fan_calls] == ["quiet", "high", "quiet"]

    _ac(hass, fan="quiet")
    await _cycle(hass, coordinator)
    # Picking the level the room is on anyway ends the change by hand:
    # the schedule's fan stays.
    await coordinator.async_set_auto_level("bedroom", 2)
    await _cycle(hass, coordinator)
    assert fan_calls[-1].data["fan_mode"] == "quiet"

    coordinator.scheduled_levels["bedroom"] = 1
    await coordinator.async_set_auto_level("bedroom", 2)  # a person picks 2 over the schedule's 1
    await _cycle(hass, coordinator)
    assert fan_calls[-1].data["fan_mode"] == "auto"


async def _room_on(hass: HomeAssistant) -> None:
    await hass.services.async_call(
        "climate", "set_hvac_mode", {"entity_id": THERMOSTAT, "hvac_mode": "heat"}, blocking=True
    )
    await hass.async_block_till_done()


# -- Night mode: a select on the AC's own device ---------------------------------

NIGHT = "select.cozynomics_bedroom_scheduled_ac_night_mode"
AC_NIGHT = "select.bedroom_ac_clim3_night_mode"


def _register_ac_with_night_mode(hass: HomeAssistant) -> None:
    """The AC and its "CLIM3_Night mode" select on one device, as ESPHome
    registers them."""
    from homeassistant.helpers import device_registry as dr
    from homeassistant.helpers import entity_registry as er
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    board = MockConfigEntry(domain="esphome")
    board.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=board.entry_id, identifiers={("esphome", "clim3")}
    )
    registry = er.async_get(hass)
    registry.async_get_or_create(
        "climate", "esphome", "clim3", device_id=device.id, suggested_object_id="bedroom_ac"
    )
    registry.async_get_or_create(
        "select", "esphome", "clim3_night", device_id=device.id,
        suggested_object_id="bedroom_ac_clim3_night_mode", original_name="CLIM3_Night mode",
    )


def _night(hass: HomeAssistant, level: str) -> None:
    hass.states.async_set(AC_NIGHT, level, {"options": ["Off", "Level 1", "Level 2"]})


async def test_night_mode_is_set_and_given_again_each_start(hass: HomeAssistant) -> None:
    _register_ac_with_night_mode(hass)
    await _setup(hass)
    select_calls = async_mock_service(hass, "select", "select_option")
    _mock(hass)
    _ac(hass)
    _night(hass, "Off")
    coordinator = hass.config_entries.async_entries("cozynomics")[0].runtime_data.coordinator
    await coordinator.async_run_once()
    await hass.async_block_till_done()
    assert hass.states.get(NIGHT).attributes["options"] == ["Off", "Level 1", "Level 2"]

    # select.select_option is mocked now: set the CozyNomics select directly.
    await coordinator.async_scheduled_setting("bedroom", "ac_night_mode", "Level 2")
    await hass.async_block_till_done()
    assert [c.data for c in select_calls] == [{"entity_id": AC_NIGHT, "option": "Level 2"}]
    _night(hass, "Level 2")

    # Switched off: the unit forgets it. Back on: it gets it again.
    _ac(hass, state="off")
    _night(hass, "Off")
    await coordinator.async_run_once()
    assert len(select_calls) == 1
    _ac(hass, state="heat")
    await coordinator.async_run_once()
    await hass.async_block_till_done()
    assert select_calls[-1].data == {"entity_id": AC_NIGHT, "option": "Level 2"}
    assert len(select_calls) == 2


async def test_no_night_mode_select_means_no_scheduled_night_mode(hass: HomeAssistant) -> None:
    await _setup(hass)
    assert hass.states.get(NIGHT) is None
    assert hass.states.get(FAN) is not None


async def test_full_blast_switches_night_mode_off_and_gives_it_back(
    hass: HomeAssistant,
) -> None:
    """Full blast turns the AC's night mode off for as long as it lasts;
    afterwards the AC gets the schedule's night mode again."""
    from homeassistant.util import dt as dt_util

    from custom_components.cozynomics.full_blast import FullBlast

    _register_ac_with_night_mode(hass)
    await _setup(hass)
    await _room_on(hass)  # full blast needs the room on
    select_calls = async_mock_service(hass, "select", "select_option")
    _mock(hass)
    _ac(hass)
    _night(hass, "Off")
    coordinator = hass.config_entries.async_entries("cozynomics")[0].runtime_data.coordinator
    await coordinator.async_run_once()
    await coordinator.async_scheduled_setting("bedroom", "ac_night_mode", "Level 2")
    await hass.async_block_till_done()
    _night(hass, "Level 2")
    await coordinator.async_run_once()

    coordinator.full_blasts["bedroom"] = FullBlast("heat", dt_util.utcnow())
    await coordinator.async_run_once()
    await hass.async_block_till_done()
    assert select_calls[-1].data == {"entity_id": AC_NIGHT, "option": "Off"}
    _night(hass, "Off")
    await coordinator.async_run_once()
    assert len(select_calls) == 2

    del coordinator.full_blasts["bedroom"]
    await coordinator.async_run_once()
    await hass.async_block_till_done()
    assert [c.data["option"] for c in select_calls] == ["Level 2", "Off", "Level 2"]


async def test_night_mode_set_by_hand_comes_back_after_full_blast(
    hass: HomeAssistant, freezer
) -> None:
    """A night mode a person chose (the schedule said Off) is the one that
    comes back. Switching it on during full blast is fine: full blast goes
    on, and their choice stays."""
    from homeassistant.util import dt as dt_util

    from custom_components.cozynomics.full_blast import FullBlast

    _register_ac_with_night_mode(hass)
    await _setup(hass)
    await _room_on(hass)  # full blast needs the room on
    select_calls = async_mock_service(hass, "select", "select_option")
    _mock(hass)
    _ac(hass)
    _night(hass, "Off")
    coordinator = hass.config_entries.async_entries("cozynomics")[0].runtime_data.coordinator
    await coordinator.async_run_once()
    await coordinator.async_scheduled_setting("bedroom", "ac_night_mode", "Off")
    await hass.async_block_till_done()
    await coordinator.async_run_once()
    _night(hass, "Level 2")  # a person (or the darkness automation)
    await coordinator.async_run_once()
    assert coordinator.scheduled_settings.held("bedroom", "ac_night_mode")
    calls = len(select_calls)

    coordinator.full_blasts["bedroom"] = FullBlast("heat", dt_util.utcnow())
    await coordinator.async_run_once()
    await hass.async_block_till_done()
    assert select_calls[-1].data["option"] == "Off"
    _night(hass, "Off")
    freezer.tick(timedelta(minutes=3))
    await coordinator.async_run_once()

    # Switched on again by hand during full blast: left alone.
    _night(hass, "Level 1")
    freezer.tick(timedelta(minutes=1))
    await coordinator.async_run_once()
    await hass.async_block_till_done()
    assert "bedroom" in coordinator.full_blasts
    assert len(select_calls) == calls + 1

    # Full blast ends: their latest choice stays.
    del coordinator.full_blasts["bedroom"]
    await coordinator.async_run_once()
    await hass.async_block_till_done()
    assert len(select_calls) == calls + 1

    # Without the change during full blast, the pre-full-blast choice returns.
    coordinator.full_blasts["bedroom"] = FullBlast("heat", dt_util.utcnow())
    await coordinator.async_run_once()
    await hass.async_block_till_done()
    assert select_calls[-1].data["option"] == "Off"
    _night(hass, "Off")
    freezer.tick(timedelta(minutes=3))
    await coordinator.async_run_once()
    del coordinator.full_blasts["bedroom"]
    await coordinator.async_run_once()
    await hass.async_block_till_done()
    assert select_calls[-1].data["option"] == "Level 1"


async def test_the_select_shows_when_a_level_holds_the_setting(hass: HomeAssistant) -> None:
    """Automations can see that full blast (or a level) sets night mode now."""
    from homeassistant.util import dt as dt_util

    from custom_components.cozynomics.full_blast import FullBlast

    _register_ac_with_night_mode(hass)
    await _setup(hass)
    await _room_on(hass)  # full blast needs the room on
    async_mock_service(hass, "select", "select_option")
    _mock(hass)
    _ac(hass)
    _night(hass, "Level 2")
    coordinator = hass.config_entries.async_entries("cozynomics")[0].runtime_data.coordinator
    await coordinator.async_run_once()
    await hass.async_block_till_done()
    attributes = hass.states.get(NIGHT).attributes
    assert attributes["held_by_level"] is False
    assert attributes["level_value"] is None

    coordinator.full_blasts["bedroom"] = FullBlast("heat", dt_util.utcnow())
    await coordinator.async_run_once()
    await hass.async_block_till_done()
    attributes = hass.states.get(NIGHT).attributes
    assert attributes["held_by_level"] is True
    assert attributes["level_value"] == "off"

    del coordinator.full_blasts["bedroom"]
    await coordinator.async_run_once()
    await hass.async_block_till_done()
    assert hass.states.get(NIGHT).attributes["held_by_level"] is False
