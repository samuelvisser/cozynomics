"""Scheduled room settings: a schedule slot sets the AC fan, and more."""

from __future__ import annotations

from datetime import timedelta

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import async_mock_service

from custom_components.cozynomics.scheduled_settings import SETTINGS, display, match

from .test_schedule import AC, SCHEDULED, _number, _setup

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
