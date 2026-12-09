"""Scheduled room settings: a schedule slot sets the AC fan, and more."""

from __future__ import annotations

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
