"""The decision loop end to end: room states in, device commands out.

Devices are plain states set in the test; their services are mocked, so each
test asserts on the commands CozyNomics sends.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from homeassistant.config_entries import ConfigSubentryData
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_capture_events,
    async_mock_service,
)

from custom_components.cozynomics.config_model import RuntimeConfig
from custom_components.cozynomics.const import (
    BOILER_DEMAND_THERMOSTAT_SETPOINT,
    DEFAULT_BOILER,
    DOMAIN,
    OPT_BOILER,
    SUBENTRY_COMPRESSOR_GROUP,
    SUBENTRY_ROOM,
)
from custom_components.cozynomics.coordinator import CozyNomicsCoordinator

THERMOSTAT = "climate.room_thermostat"
SENSOR = "sensor.room_temperature"
AC = "climate.room_ac"
VALVE = "climate.room_valve"
VALVE_INPUT = "number.room_valve_external_temperature_input"
VALVE_SELECT = "select.room_valve_temperature_sensor_select"
VALVE_OPENING = "number.room_valve_valve_opening_degree"
VALVE_CLOSING = "number.room_valve_valve_closing_degree"
VALVE_PID = "switch.room_valve_smart_temperature_control"
EMMA = "climate.living_room_thermostat"


class Services:
    """Mocked device services, recording every call."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.calls: dict[str, list[ServiceCall]] = {
            f"{domain}.{service}": async_mock_service(hass, domain, service)
            for domain, service in (
                ("climate", "set_hvac_mode"),
                ("climate", "set_temperature"),
                ("number", "set_value"),
                ("select", "select_option"),
                ("switch", "turn_off"),
            )
        }

    def to(self, service: str, entity_id: str) -> list[dict[str, Any]]:
        return [c.data for c in self.calls[service] if c.data["entity_id"] == entity_id]

    def clear(self) -> None:
        for calls in self.calls.values():
            calls.clear()


def _room(**data: Any) -> ConfigSubentryData:
    room = {
        "room_id": "room",
        "name": "Room",
        "thermostat_source": "existing",
        "thermostat_entity": THERMOSTAT,
        "current_temp_entity": SENSOR,
        **data,
    }
    return ConfigSubentryData(
        data=room, subentry_type=SUBENTRY_ROOM, title=room["name"], unique_id=room["room_id"]
    )


def _emma_boiler(**overrides: Any) -> dict[str, Any]:
    return {
        **DEFAULT_BOILER,
        "enabled": True,
        "climate_entity": EMMA,
        "demand_strategy": BOILER_DEMAND_THERMOSTAT_SETPOINT,
        **overrides,
    }


async def _coordinator(
    hass: HomeAssistant, *subentries: ConfigSubentryData, boiler: dict[str, Any] | None = None
) -> CozyNomicsCoordinator:
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        options={OPT_BOILER: boiler or dict(DEFAULT_BOILER)},
        subentries_data=list(subentries),
    )
    coordinator = CozyNomicsCoordinator(hass, RuntimeConfig(entry))
    await coordinator.async_setup()
    return coordinator


async def _run(hass: HomeAssistant, coordinator: CozyNomicsCoordinator) -> None:
    await coordinator.async_run_once()
    await hass.async_block_till_done()


def _thermostat(hass: HomeAssistant, target: float, mode: str = "auto") -> None:
    hass.states.async_set(THERMOSTAT, mode, {"temperature": target})


def _room_temp(hass: HomeAssistant, value: float) -> None:
    hass.states.async_set(SENSOR, str(value))


def _ac(hass: HomeAssistant, mode: str = "off", target: float = 20, step: float = 1) -> None:
    hass.states.async_set(
        AC,
        mode,
        {"temperature": target, "target_temp_step": step, "min_temp": 16, "max_temp": 31},
    )


def _emma(hass: HomeAssistant, mode: str = "heat", own: float = 20.0, target: float = 15.0) -> None:
    hass.states.async_set(
        EMMA,
        mode,
        {
            "temperature": target,
            "current_temperature": own,
            "min_temp": 5,
            "max_temp": 30,
            "target_temp_step": 0.5,
        },
    )


def _valve(hass: HomeAssistant, action: str = "idle", target: float = 12.0) -> None:
    hass.states.async_set(
        VALVE,
        "heat",
        {"temperature": target, "hvac_action": action, "min_temp": 4, "max_temp": 35},
    )


def _register_trvzb(hass: HomeAssistant, *, position: bool = False) -> None:
    """A valve shaped like a SONOFF TRVZB in Zigbee2MQTT: a climate entity
    with an external temperature input and a sensor selector on its device."""
    entry = MockConfigEntry(domain="mqtt")
    entry.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={("mqtt", "trvzb")}
    )
    registry = er.async_get(hass)
    for domain, object_id in (
        ("climate", "room_valve"),
        ("number", "room_valve_external_temperature_input"),
        ("select", "room_valve_temperature_sensor_select"),
        *(
            (
                ("number", "room_valve_valve_opening_degree"),
                ("number", "room_valve_valve_closing_degree"),
                ("switch", "room_valve_smart_temperature_control"),
            )
            if position
            else ()
        ),
    ):
        registry.async_get_or_create(
            domain,
            "mqtt",
            f"0xtrvzb_{object_id}_zigbee2mqtt",
            suggested_object_id=object_id,
            device_id=device.id,
            config_entry=entry,
        )
    hass.states.async_set(VALVE_INPUT, "0", {"min": 0, "max": 99.9})
    hass.states.async_set(
        VALVE_SELECT, "local_temperature", {"options": ["local_temperature", "remote_temperature"]}
    )
    if position:
        hass.states.async_set(VALVE_OPENING, "100", {"min": 0, "max": 100})
        hass.states.async_set(VALVE_CLOSING, "100", {"min": 0, "max": 100})
        hass.states.async_set(VALVE_PID, "on")


@pytest.fixture
def services(hass: HomeAssistant) -> Services:
    return Services(hass)


# -- Airco ------------------------------------------------------------------------


async def test_ac_stays_on_at_target_and_modulates(
    hass: HomeAssistant, services: Services
) -> None:
    """An inverter AC is switched on once and left running at the room's
    target: its own control slows it down. CozyNomics neither cycles it nor
    steers its setpoint, and only lets go once the room overshoots its
    target by the release margin (2 °C by default)."""
    coordinator = await _coordinator(hass, _room(ac_entities=[AC]))
    _thermostat(hass, 21)
    _ac(hass)

    _room_temp(hass, 20.0)
    await _run(hass, coordinator)
    assert services.to("climate.set_hvac_mode", AC) == [{"entity_id": AC, "hvac_mode": "heat"}]
    assert services.to("climate.set_temperature", AC) == [{"entity_id": AC, "temperature": 21}]

    _ac(hass, "heat", 21)
    services.clear()
    # Across the band and past the target, and back below it again.
    for temp in (21.0, 21.5, 22.0, 22.9, 20.8, 20.5):
        _room_temp(hass, temp)
        await _run(hass, coordinator)
        assert coordinator.room_decisions["room"].direction == "heat"
    assert services.to("climate.set_hvac_mode", AC) == []
    assert services.to("climate.set_temperature", AC) == []

    _room_temp(hass, 23.0)
    await _run(hass, coordinator)
    assert services.to("climate.set_hvac_mode", AC) == [{"entity_id": AC, "hvac_mode": "off"}]


async def test_room_runs_on_its_ac_when_its_sensor_drops_out(
    hass: HomeAssistant, services: Services
) -> None:
    """A room whose only sensor is gone reads its AC instead of leaving the
    room unheated, and says so."""
    coordinator = await _coordinator(hass, _room(ac_entities=[AC]))
    _thermostat(hass, 21)
    hass.states.async_set(
        AC, "off", {"temperature": 20, "target_temp_step": 1, "current_temperature": 19.0}
    )
    hass.states.async_set(SENSOR, "unavailable")
    await _run(hass, coordinator)
    decision = coordinator.room_decisions["room"]
    assert decision.current == pytest.approx(19.0)
    assert services.to("climate.set_hvac_mode", AC) == [{"entity_id": AC, "hvac_mode": "heat"}]
    assert "temperature from" in decision.reason


async def test_a_held_ac_resting_is_no_heating_problem(
    hass: HomeAssistant, services: Services, freezer
) -> None:
    """A room an AC holds may sit just under its target for hours (the unit
    reads warmer than the room); while the unit says it is satisfied, that
    isn't heating that fails to warm the room."""
    coordinator = await _coordinator(hass, _room(ac_entities=[AC]))
    _thermostat(hass, 21)
    _ac(hass)
    _room_temp(hass, 20.0)
    await _run(hass, coordinator)

    for _ in range(3):
        freezer.tick(timedelta(minutes=35))
        hass.states.async_set(
            AC, "heat", {"temperature": 21, "target_temp_step": 1, "hvac_action": "idle"},
            force_update=True,
        )
        hass.states.async_set(SENSOR, "20.0", force_update=True)
        _thermostat(hass, 21)
        await _run(hass, coordinator)
        assert coordinator.room_decisions["room"].problem is None

    # Running flat out for over an hour without warming the room is one.
    for _ in range(3):
        freezer.tick(timedelta(minutes=35))
        hass.states.async_set(
            AC, "heat", {"temperature": 21, "target_temp_step": 1, "hvac_action": "heating"},
            force_update=True,
        )
        hass.states.async_set(SENSOR, "20.0", force_update=True)
        await _run(hass, coordinator)
    assert coordinator.room_decisions["room"].problem is not None


async def test_ac_target_rounds_up_for_heat_and_down_for_cool(
    hass: HomeAssistant, services: Services
) -> None:
    coordinator = await _coordinator(hass, _room(ac_entities=[AC]))
    _ac(hass)

    _thermostat(hass, 20.5)
    _room_temp(hass, 19.0)
    await _run(hass, coordinator)
    assert services.to("climate.set_temperature", AC)[-1]["temperature"] == 21

    coordinator = await _coordinator(hass, _room(ac_entities=[AC]))
    services.clear()
    _thermostat(hass, 22.5)
    _room_temp(hass, 25.0)
    await _run(hass, coordinator)
    assert services.to("climate.set_hvac_mode", AC)[-1]["hvac_mode"] == "cool"
    assert services.to("climate.set_temperature", AC)[-1]["temperature"] == 22


async def test_room_off_switches_off_any_running_ac(hass: HomeAssistant, services: Services) -> None:
    """A room switched off runs none of its ACs, also one CozyNomics no
    longer knew it had switched on (it missed an off command, say)."""
    coordinator = await _coordinator(hass, _room(ac_entities=[AC]))
    _thermostat(hass, 21, mode="off")
    _room_temp(hass, 18.0)
    _ac(hass, "heat", 24)

    await _run(hass, coordinator)
    assert services.to("climate.set_hvac_mode", AC)[-1]["hvac_mode"] == "off"
    assert services.to("climate.set_temperature", AC) == []


async def test_ac_stays_ours_until_it_reports_off(hass: HomeAssistant, services: Services) -> None:
    """An AC that misses the off command is switched off again next cycle."""
    coordinator = await _coordinator(hass, _room(ac_entities=[AC]))
    _thermostat(hass, 21, mode="heat")
    _room_temp(hass, 18.0)
    _ac(hass, "heat", 21)
    await _run(hass, coordinator)  # heating: CozyNomics drives it

    # Warm enough: released, but the unit doesn't take the command.
    _room_temp(hass, 24.0)
    services.clear()
    await _run(hass, coordinator)
    assert services.to("climate.set_hvac_mode", AC)[-1]["hvac_mode"] == "off"
    services.clear()
    await _run(hass, coordinator)
    assert services.to("climate.set_hvac_mode", AC)[-1]["hvac_mode"] == "off"

    _ac(hass, "off", 21)
    services.clear()
    await _run(hass, coordinator)
    assert services.to("climate.set_hvac_mode", AC) == []


AC_STAGE = "sensor.room_ac_stage"


def _register_cn105_ac(hass: HomeAssistant) -> None:
    """An AC shaped like a Mitsubishi unit on an ESPHome CN105 board: a
    climate entity with a Stage sensor on its device."""
    entry = MockConfigEntry(domain="esphome")
    entry.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={("esphome", "clim")}
    )
    registry = er.async_get(hass)
    for domain, object_id, unique_id in (
        ("climate", "room_ac", "AA:BB/0/climate/CLIM"),
        ("sensor", "room_ac_stage", "AA:BB/0/text_sensor/CLIM_Stage"),
    ):
        registry.async_get_or_create(
            domain,
            "esphome",
            unique_id,
            suggested_object_id=object_id,
            device_id=device.id,
            config_entry=entry,
        )


async def test_an_ac_that_says_off_but_runs_gets_off_again(
    hass: HomeAssistant, services: Services, freezer
) -> None:
    """An "off" the unit never took: the climate entity shows off while the
    unit's own Stage sensor says it runs. Once that has lasted the confirm
    time, "off" is sent again, then less and less often, until it stops."""
    _register_cn105_ac(hass)
    coordinator = await _coordinator(hass, _room(ac_entities=[AC]))
    _thermostat(hass, 15, mode="heat")
    _room_temp(hass, 19.4)
    _ac(hass, "off", 19)
    hass.states.async_set(AC_STAGE, "GENTLE")

    await _run(hass, coordinator)
    assert services.to("climate.set_hvac_mode", AC) == []  # not yet: it may be stopping

    sent = []
    for _ in range(12):  # six minutes
        freezer.tick(timedelta(seconds=30))
        services.clear()
        await _run(hass, coordinator)
        calls = services.to("climate.set_hvac_mode", AC)
        assert all(call["hvac_mode"] == "off" for call in calls)
        sent.append(bool(calls))
    # After 60 s, then waiting 60 s, 120 s, 240 s between tries.
    assert [i for i, s in enumerate(sent) if s] == [1, 3, 7]

    # It stopped: no more tries.
    hass.states.async_set(AC_STAGE, "IDLE")
    for _ in range(20):
        freezer.tick(timedelta(seconds=30))
        services.clear()
        await _run(hass, coordinator)
        assert services.to("climate.set_hvac_mode", AC) == []


async def test_an_ac_that_keeps_running_raises_an_urgent_alert(
    hass: HomeAssistant, services: Services, freezer
) -> None:
    """Still running after the longest wait between tries: an urgent alert
    (for the phone automation), once. It is taken down when the unit stops."""
    from homeassistant.components import persistent_notification

    _register_cn105_ac(hass)
    alerts: list[dict[str, Any]] = []
    hass.bus.async_listen("cozynomics_alert", lambda event: alerts.append(event.data))
    coordinator = await _coordinator(hass, _room(ac_entities=[AC]))
    _thermostat(hass, 15, mode="heat")
    _room_temp(hass, 19.4)
    _ac(hass, "off", 19)
    hass.states.async_set(AC_STAGE, "GENTLE")

    # Tries at 1, 2, 4, 8, 16 and 31 minutes; the last one followed the
    # longest (15-minute) wait.
    for _ in range(62):
        await _run(hass, coordinator)
        freezer.tick(timedelta(seconds=30))
    assert alerts == []
    await _run(hass, coordinator)
    assert [a["kind"] for a in alerts] == ["ac_not_off"]
    assert alerts[0]["urgent"] is True
    assert alerts[0]["room_id"] == "room"
    notifications = persistent_notification._async_get_or_create_notifications(hass)
    assert any("ac_not_off" in key for key in notifications)

    # It keeps trying, without alerting again.
    for _ in range(40):
        freezer.tick(timedelta(seconds=30))
        await _run(hass, coordinator)
    assert len(alerts) == 1
    assert services.to("climate.set_hvac_mode", AC)

    hass.states.async_set(AC_STAGE, "IDLE")
    freezer.tick(timedelta(seconds=30))
    await _run(hass, coordinator)
    notifications = persistent_notification._async_get_or_create_notifications(hass)
    assert not any("ac_not_off" in key for key in notifications)


async def test_an_ac_that_stops_after_off_is_left_alone(
    hass: HomeAssistant, services: Services, freezer
) -> None:
    """A good "off": the Stage sensor settles within seconds and nothing is
    sent again. A unit with no such sensor is trusted as before."""
    _register_cn105_ac(hass)
    coordinator = await _coordinator(hass, _room(ac_entities=[AC]))
    _thermostat(hass, 15, mode="heat")
    _room_temp(hass, 19.4)
    _ac(hass, "off", 19)
    hass.states.async_set(AC_STAGE, "LOW")
    await _run(hass, coordinator)
    freezer.tick(timedelta(seconds=10))
    hass.states.async_set(AC_STAGE, "IDLE")
    for _ in range(10):
        freezer.tick(timedelta(seconds=30))
        await _run(hass, coordinator)
    assert services.to("climate.set_hvac_mode", AC) == []

    hass.states.async_set(AC_STAGE, "unavailable")
    for _ in range(10):
        freezer.tick(timedelta(seconds=30))
        await _run(hass, coordinator)
    assert services.to("climate.set_hvac_mode", AC) == []


async def test_ac_released_when_the_thermostat_turns_off(
    hass: HomeAssistant, services: Services
) -> None:
    coordinator = await _coordinator(hass, _room(ac_entities=[AC]))
    _thermostat(hass, 21)
    _room_temp(hass, 19.0)
    _ac(hass)
    await _run(hass, coordinator)

    _ac(hass, "heat", 21)
    _thermostat(hass, 21, mode="off")
    services.clear()
    await _run(hass, coordinator)
    assert services.to("climate.set_hvac_mode", AC) == [{"entity_id": AC, "hvac_mode": "off"}]


async def test_an_ac_offline_at_release_is_switched_off_once_back(
    hass: HomeAssistant, services: Services
) -> None:
    """Right after a restart the AC can still be unavailable when its room no
    longer needs it. CozyNomics keeps it as its own and switches it off once
    it's back, instead of forgetting it and leaving it running."""
    coordinator = await _coordinator(hass, _room(ac_entities=[AC]))
    _thermostat(hass, 21)
    _room_temp(hass, 19.0)
    _ac(hass)
    await _run(hass, coordinator)

    hass.states.async_set(AC, "unavailable")
    _thermostat(hass, 18, mode="heat")  # satisfied now
    services.clear()
    await _run(hass, coordinator)
    assert services.to("climate.set_hvac_mode", AC) == []

    _ac(hass, "heat", 21)
    await _run(hass, coordinator)
    assert services.to("climate.set_hvac_mode", AC) == [{"entity_id": AC, "hvac_mode": "off"}]


async def test_shared_outdoor_unit_never_heats_and_cools_at_once(
    hass: HomeAssistant, services: Services
) -> None:
    other_ac, other_thermostat, other_sensor = (
        "climate.other_ac",
        "climate.other_thermostat",
        "sensor.other_temperature",
    )
    coordinator = await _coordinator(
        hass,
        _room(ac_entities=[AC]),
        ConfigSubentryData(
            data={
                "room_id": "other",
                "name": "Other",
                "thermostat_source": "existing",
                "thermostat_entity": other_thermostat,
                "current_temp_entity": other_sensor,
                "ac_entities": [other_ac],
            },
            subentry_type=SUBENTRY_ROOM,
            title="Other",
            unique_id="other",
        ),
        ConfigSubentryData(
            data={"name": "Multi-split", "ac_entities": [AC, other_ac]},
            subentry_type=SUBENTRY_COMPRESSOR_GROUP,
            title="Multi-split",
        ),
    )
    _thermostat(hass, 21)
    _room_temp(hass, 19.0)  # wants heat
    hass.states.async_set(other_thermostat, "auto", {"temperature": 21})
    hass.states.async_set(other_sensor, "24")  # wants cool
    _ac(hass)
    hass.states.async_set(other_ac, "off", {"temperature": 20})

    await _run(hass, coordinator)
    modes = {
        call.data["hvac_mode"]
        for call in services.calls["climate.set_hvac_mode"]
        if call.data["hvac_mode"] != "off"
    }
    assert len(modes) == 1


# -- Radiator valves and the boiler -------------------------------------------


async def test_valve_heats_and_emma_fires(hass: HomeAssistant, services: Services) -> None:
    _register_trvzb(hass)
    coordinator = await _coordinator(
        hass, _room(radiator_entities=[VALVE], feed_valve_temperature=True), boiler=_emma_boiler()
    )
    _thermostat(hass, 21)
    _room_temp(hass, 19.0)
    _valve(hass)
    _emma(hass, own=20.0)

    await _run(hass, coordinator)

    assert services.to("climate.set_temperature", VALVE) == [{"entity_id": VALVE, "temperature": 21}]
    assert services.to("number.set_value", VALVE_INPUT) == [{"entity_id": VALVE_INPUT, "value": 19.0}]
    assert services.to("select.select_option", VALVE_SELECT) == [
        {"entity_id": VALVE_SELECT, "option": "remote_temperature"}
    ]
    # Emma raised to its own temperature plus the offset, and never switched mode.
    assert services.to("climate.set_temperature", EMMA) == [{"entity_id": EMMA, "temperature": 21.5}]
    assert services.to("climate.set_hvac_mode", EMMA) == []
    assert coordinator.boiler_status.firing is True
    assert coordinator.boiler_status.setpoint == 21.5


async def test_satisfied_room_puts_valve_and_emma_on_standby(
    hass: HomeAssistant, services: Services
) -> None:
    _register_trvzb(hass)
    coordinator = await _coordinator(
        hass, _room(radiator_entities=[VALVE]), boiler=_emma_boiler(standby_setpoint=15)
    )
    _thermostat(hass, 21)
    _room_temp(hass, 21.0)
    _valve(hass, target=21)
    _emma(hass, target=21.5)

    await _run(hass, coordinator)

    assert services.to("climate.set_temperature", VALVE) == [{"entity_id": VALVE, "temperature": 12}]
    assert services.to("climate.set_hvac_mode", VALVE) == []  # standby, never off
    assert services.to("climate.set_temperature", EMMA) == [{"entity_id": EMMA, "temperature": 15}]
    assert coordinator.boiler_status.firing is False


async def test_emma_setpoint_only_rises_while_demand_lasts_and_is_capped(
    hass: HomeAssistant, services: Services
) -> None:
    coordinator = await _coordinator(hass, _room(radiator_entities=[VALVE]), boiler=_emma_boiler())
    _thermostat(hass, 21)
    _room_temp(hass, 19.0)
    _valve(hass)

    _emma(hass, own=20.0)
    await _run(hass, coordinator)
    assert coordinator.boiler_status.setpoint == 21.5

    _emma(hass, own=19.6, target=21.5)  # its room cooled a little: hold, don't lower
    await _run(hass, coordinator)
    assert coordinator.boiler_status.setpoint == 21.5

    _emma(hass, own=22.8, target=21.5)  # its room warmed: rise, up to the cap
    await _run(hass, coordinator)
    assert coordinator.boiler_status.setpoint == 23


async def test_valve_heating_on_its_own_counts_as_demand(
    hass: HomeAssistant, services: Services
) -> None:
    """A valve below its standby setpoint opens by itself; Emma must fire for it."""
    coordinator = await _coordinator(hass, _room(radiator_entities=[VALVE]), boiler=_emma_boiler())
    _thermostat(hass, 21, mode="off")
    _room_temp(hass, 10.0)
    _valve(hass, action="heating")
    _emma(hass, own=20.0)

    await _run(hass, coordinator)
    assert coordinator.boiler_status.valve_entities == [VALVE]
    assert services.to("climate.set_temperature", EMMA) == [{"entity_id": EMMA, "temperature": 21.5}]


async def test_valve_stuck_on_heating_above_its_setpoint_is_no_demand(
    hass: HomeAssistant, services: Services
) -> None:
    """A TRVZB at its 5 °C standby can keep reporting heating in a warm
    room. That isn't a call for heat, so the boiler stays off."""
    coordinator = await _coordinator(hass, _room(radiator_entities=[VALVE]), boiler=_emma_boiler())
    _thermostat(hass, 21, mode="off")
    _room_temp(hass, 21.0)
    hass.states.async_set(
        VALVE,
        "heat",
        {
            "temperature": 5,
            "current_temperature": 21.6,
            "hvac_action": "heating",
            "min_temp": 4,
            "max_temp": 35,
        },
    )
    _emma(hass, own=20.0)

    await _run(hass, coordinator)
    assert coordinator.boiler_status.valve_entities == []
    assert not coordinator.boiler_status.firing


async def test_emma_switched_off_by_hand_hands_heat_to_the_ac(
    hass: HomeAssistant, services: Services
) -> None:
    coordinator = await _coordinator(
        hass, _room(radiator_entities=[VALVE], ac_entities=[AC]), boiler=_emma_boiler()
    )
    _thermostat(hass, 21)
    _room_temp(hass, 19.0)
    _valve(hass)
    _ac(hass)
    _emma(hass, mode="off")

    await _run(hass, coordinator)

    assert services.to("climate.set_temperature", EMMA) == []
    assert services.to("climate.set_hvac_mode", EMMA) == []
    assert services.to("climate.set_hvac_mode", AC) == [{"entity_id": AC, "hvac_mode": "heat"}]


async def test_valve_without_external_input_is_still_driven(
    hass: HomeAssistant, services: Services
) -> None:
    coordinator = await _coordinator(hass, _room(radiator_entities=[VALVE]), boiler=_emma_boiler())
    _thermostat(hass, 21)
    _room_temp(hass, 19.0)
    _valve(hass)
    _emma(hass)

    await _run(hass, coordinator)
    assert services.to("climate.set_temperature", VALVE) == [{"entity_id": VALVE, "temperature": 21}]
    assert services.calls["number.set_value"] == []


async def test_external_reading_is_not_resent_while_unchanged(
    hass: HomeAssistant, services: Services
) -> None:
    _register_trvzb(hass)
    coordinator = await _coordinator(
        hass, _room(radiator_entities=[VALVE], feed_valve_temperature=True), boiler=_emma_boiler()
    )
    _thermostat(hass, 21)
    _room_temp(hass, 19.0)
    _valve(hass)
    _emma(hass)

    await _run(hass, coordinator)
    hass.states.async_set(VALVE_INPUT, "19.0", {"min": 0, "max": 99.9})
    await _run(hass, coordinator)
    assert len(services.to("number.set_value", VALVE_INPUT)) == 1

    _room_temp(hass, 19.3)
    await _run(hass, coordinator)
    assert services.to("number.set_value", VALVE_INPUT)[-1]["value"] == 19.3


async def test_a_valve_not_fed_goes_back_to_its_own_sensor(
    hass: HomeAssistant, services: Services
) -> None:
    _register_trvzb(hass)
    coordinator = await _coordinator(hass, _room(radiator_entities=[VALVE]), boiler=_emma_boiler())
    _thermostat(hass, 21)
    _room_temp(hass, 19.0)
    _valve(hass)
    _emma(hass)
    hass.states.async_set(
        VALVE_SELECT, "remote_temperature",
        {"options": ["local_temperature", "remote_temperature"]},
    )
    await _run(hass, coordinator)
    assert services.to("number.set_value", VALVE_INPUT) == []
    assert services.to("select.select_option", VALVE_SELECT) == [
        {"entity_id": VALVE_SELECT, "option": "local_temperature"}
    ]


# -- Radiator valves under position control --------------------------------------


async def _position_room(hass: HomeAssistant, **room: Any) -> CozyNomicsCoordinator:
    _register_trvzb(hass, position=True)
    coordinator = await _coordinator(
        hass,
        _room(radiator_entities=[VALVE], **room),
        boiler=_emma_boiler(valve_control="position"),
    )
    _thermostat(hass, 21)
    _valve(hass)
    _emma(hass, own=20.0)
    return coordinator


async def test_cold_room_opens_its_valve_fully(hass: HomeAssistant, services: Services) -> None:
    coordinator = await _position_room(hass)
    _room_temp(hass, 19.0)

    await _run(hass, coordinator)

    assert services.to("switch.turn_off", VALVE_PID) == [{"entity_id": VALVE_PID}]
    assert services.to("number.set_value", VALVE_OPENING) == []  # already at 100
    assert services.to("number.set_value", VALVE_CLOSING) == [
        {"entity_id": VALVE_CLOSING, "value": 0.0}
    ]
    assert services.to("climate.set_temperature", VALVE) == [{"entity_id": VALVE, "temperature": 35}]
    assert coordinator.boiler_status.firing is True


async def test_valve_opens_less_close_to_the_target(hass: HomeAssistant, services: Services) -> None:
    coordinator = await _position_room(hass)
    # 0.4 below, fully open at 2 below: 20 % + 80 % x 0.2 = 36 %, rounded to 35 %
    _room_temp(hass, 20.6)

    await _run(hass, coordinator)

    assert services.to("number.set_value", VALVE_OPENING) == [
        {"entity_id": VALVE_OPENING, "value": 35.0}
    ]
    assert services.to("number.set_value", VALVE_CLOSING) == [
        {"entity_id": VALVE_CLOSING, "value": 65.0}
    ]
    assert services.to("climate.set_temperature", VALVE) == [{"entity_id": VALVE, "temperature": 35}]


async def test_warm_room_closes_to_frost_protection(hass: HomeAssistant, services: Services) -> None:
    coordinator = await _position_room(hass)
    hass.states.async_set(VALVE_OPENING, "40", {"min": 0, "max": 100})
    hass.states.async_set(VALVE_CLOSING, "60", {"min": 0, "max": 100})
    _room_temp(hass, 21.5)

    await _run(hass, coordinator)

    # Back to fully open at the standby temperature: shut above it, open below it.
    assert services.to("number.set_value", VALVE_OPENING) == [
        {"entity_id": VALVE_OPENING, "value": 100.0}
    ]
    assert services.to("number.set_value", VALVE_CLOSING) == [
        {"entity_id": VALVE_CLOSING, "value": 100.0}
    ]
    assert services.to("climate.set_temperature", VALVE) == []  # already at standby
    assert services.to("climate.set_hvac_mode", VALVE) == []  # never off
    assert coordinator.boiler_status.firing is False


async def test_room_can_keep_its_valves_thermostatic(hass: HomeAssistant, services: Services) -> None:
    coordinator = await _position_room(hass, valve_control="thermostatic")
    _room_temp(hass, 19.0)

    await _run(hass, coordinator)

    assert services.to("number.set_value", VALVE_OPENING) == []
    assert services.to("climate.set_temperature", VALVE) == [{"entity_id": VALVE, "temperature": 21}]


async def test_valve_without_position_control_stays_thermostatic(
    hass: HomeAssistant, services: Services
) -> None:
    _register_trvzb(hass)
    coordinator = await _coordinator(
        hass, _room(radiator_entities=[VALVE]), boiler=_emma_boiler(valve_control="position")
    )
    _thermostat(hass, 21)
    _room_temp(hass, 19.0)
    _valve(hass)
    _emma(hass)

    await _run(hass, coordinator)

    assert services.to("climate.set_temperature", VALVE) == [{"entity_id": VALVE, "temperature": 21}]


async def test_a_room_sets_its_own_full_open_distance(
    hass: HomeAssistant, services: Services
) -> None:
    """A bathroom with its window always open opens fully until 1 °C below,
    while the boiler setting stays at 2 °C."""
    coordinator = await _position_room(hass, valve_full_open_below=1.0)
    # 0.4 below, fully open at 1 below: 20 % + 80 % x 0.4 = 52 %, rounded to 50 %
    _room_temp(hass, 20.6)

    await _run(hass, coordinator)

    assert services.to("number.set_value", VALVE_OPENING) == [
        {"entity_id": VALVE_OPENING, "value": 50.0}
    ]


def test_room_valve_settings_follow_the_boiler_unless_set() -> None:
    from custom_components.cozynomics.config_model import (
        normalise_room,
        with_room_overrides,
    )

    boiler = {"valve_full_open_below": 2.0, "valve_min_opening": 20.0, "valve_coast_minutes": 10.0}
    room = normalise_room("bathroom", {"name": "Bathroom", "valve_full_open_below": 1, "valve_coast_minutes": 0})
    assert room is not None
    merged = with_room_overrides(boiler, room)
    assert merged["valve_full_open_below"] == 1.0
    assert merged["valve_coast_minutes"] == 0.0  # 0 is a setting, not "follow"
    assert merged["valve_min_opening"] == 20.0
    assert boiler["valve_full_open_below"] == 2.0  # the boiler's own stay


def test_valve_opening_curve() -> None:
    from custom_components.cozynomics.drivers import valve_opening

    boiler = {"valve_full_open_below": 1.0, "valve_min_opening": 20}
    assert valve_opening(None, 19, boiler) == 0
    assert valve_opening(21, None, boiler) == 100
    assert valve_opening(21, 19, boiler) == 100
    assert valve_opening(21, 20.5, boiler) == 60
    assert valve_opening(21, 21, boiler) == 20
    assert valve_opening(21, 21.3, boiler) == 20  # still held on heat in the band

    # A room next to a bed: never more than 30 %, from 20 % up to it.
    capped = {**boiler, "valve_max_opening": 30}
    assert valve_opening(21, 19, capped) == 30
    assert valve_opening(21, None, capped) == 30
    assert valve_opening(21, 20.5, capped) == 25
    assert valve_opening(21, 21, capped) == 20
    # A cap under the smallest opening wins.
    assert valve_opening(21, 21, {**boiler, "valve_max_opening": 10}) == 10


async def test_valve_is_not_fed_its_own_reading(hass: HomeAssistant, services: Services) -> None:
    """A room measured only by its valve (a bathroom) must not echo the
    valve's reading back as the external one: it would freeze there."""
    _register_trvzb(hass)
    own = "sensor.room_valve_local_temperature"
    registry = er.async_get(hass)
    device_id = registry.async_get(VALVE).device_id
    registry.async_get_or_create(
        "sensor", "mqtt", "0xtrvzb_local_temperature", suggested_object_id="room_valve_local_temperature",
        device_id=device_id,
    )
    hass.states.async_set(own, "19.0")
    coordinator = await _coordinator(
        hass, _room(radiator_entities=[VALVE], current_temp_entity=own), boiler=_emma_boiler()
    )
    _thermostat(hass, 21)
    _valve(hass)
    _emma(hass)

    await _run(hass, coordinator)

    assert services.to("number.set_value", VALVE_INPUT) == []
    assert services.to("select.select_option", VALVE_SELECT) == []
    assert services.to("climate.set_temperature", VALVE) == [{"entity_id": VALVE, "temperature": 21}]


async def test_emma_returns_to_the_households_setpoint(
    hass: HomeAssistant, services: Services
) -> None:
    """Without a standby setpoint, Emma goes back to what it was set to before
    demand raised it, and is then left alone."""
    coordinator = await _coordinator(hass, _room(radiator_entities=[VALVE]), boiler=_emma_boiler())
    _thermostat(hass, 21)
    _room_temp(hass, 19.0)
    _valve(hass)
    _emma(hass, own=19.0, target=19.0)

    await _run(hass, coordinator)
    assert services.to("climate.set_temperature", EMMA) == [{"entity_id": EMMA, "temperature": 20.5}]

    services.clear()
    _emma(hass, own=19.5, target=20.5)
    _room_temp(hass, 21.0)
    await _run(hass, coordinator)
    assert services.to("climate.set_temperature", EMMA) == [{"entity_id": EMMA, "temperature": 19.0}]

    services.clear()
    _emma(hass, own=19.5, target=18.0)  # the household lowers it later
    await _run(hass, coordinator)
    assert services.to("climate.set_temperature", EMMA) == []


# -- Radiator plus AC ---------------------------------------------------------------


async def _hybrid_room(
    hass: HomeAssistant, *, position: bool = True, boiler: dict[str, Any] | None = None, **room: Any
) -> CozyNomicsCoordinator:
    _register_trvzb(hass, position=position)
    coordinator = await _coordinator(
        hass,
        _room(radiator_entities=[VALVE], ac_entities=[AC], **room),
        boiler=boiler or _emma_boiler(valve_control="position"),
    )
    _thermostat(hass, 21)
    _room_temp(hass, 19.0)
    _valve(hass)
    _ac(hass)
    _emma(hass, own=20.0)
    return coordinator


async def test_ac_heats_with_a_radiator_base(hass: HomeAssistant, services: Services) -> None:
    coordinator = await _hybrid_room(hass)

    await _run(hass, coordinator)

    decision = coordinator.room_decisions["room"]
    assert decision.source == "ac"
    assert decision.radiator_assist == 30
    assert services.to("climate.set_hvac_mode", AC) == [{"entity_id": AC, "hvac_mode": "heat"}]
    assert services.to("number.set_value", VALVE_OPENING) == [
        {"entity_id": VALVE_OPENING, "value": 30.0}
    ]
    assert coordinator.boiler_status.room_ids == ["room"]
    assert coordinator.boiler_status.firing is True


async def test_the_radiator_base_ends_at_the_target(
    hass: HomeAssistant, services: Services
) -> None:
    coordinator = await _hybrid_room(hass)
    await _run(hass, coordinator)
    assert coordinator.room_decisions["room"].radiator_assist == 30

    # At the target the AC holds on (up to target + ac_hold_release), but
    # the radiator base is done.
    _ac(hass, mode="heat", target=21)
    _room_temp(hass, 21.0)
    await _run(hass, coordinator)
    decision = coordinator.room_decisions["room"]
    assert decision.source == "ac"
    assert decision.radiator_assist is None
    assert "the radiator base is done" in decision.note

    # Still done within the comfort band below the target...
    _room_temp(hass, 20.7)
    await _run(hass, coordinator)
    assert coordinator.room_decisions["room"].radiator_assist is None

    # ...and back once the room falls a band short.
    _room_temp(hass, 20.5)
    await _run(hass, coordinator)
    assert coordinator.room_decisions["room"].radiator_assist == 30


async def test_a_room_caps_its_radiator(
    hass: HomeAssistant, services: Services
) -> None:
    coordinator = await _hybrid_room(hass, valve_max_opening=20)

    await _run(hass, coordinator)

    decision = coordinator.room_decisions["room"]
    assert decision.source == "ac" and decision.radiator_assist == 20  # 30, capped
    assert services.to("number.set_value", VALVE_OPENING)[-1]["value"] == 20.0


async def test_the_radiator_base_follows_the_price_gap(
    hass: HomeAssistant, services: Services
) -> None:
    """Pure cost (the default): no radiator under a cheaper AC. Radiator
    warmth valued in this room: a base as far as the gap allows. Gas
    cheaper: gas only."""
    coordinator = await _hybrid_room(hass)
    general = coordinator._config.data["general"]
    general.update(
        electricity_price_source="static", electricity_static_price=0.30,
        gas_price_source="static", gas_static_price=1.40,
    )  # AC heat at 0.10 €/kWh, gas heat at 0.159: 63 %

    await _run(hass, coordinator)

    decision = coordinator.room_decisions["room"]
    assert decision.source == "ac" and decision.radiator_assist is None
    assert coordinator.boiler_status.room_ids == []

    await coordinator.tuning.async_save(rooms={"room": {"radiator_value": 60}})
    await _run(hass, coordinator)
    decision = coordinator.room_decisions["room"]
    # Gas heat costs 59 % more (1/0.63): 1 - 59/(60 + 10) = 16 %, rounded up
    # to the smallest opening (20 %, 10 % margin).
    assert decision.source == "ac" and decision.radiator_assist == 20
    assert "gas heat costs 159% of AC heat here, estimated" in decision.note

    general.update(electricity_static_price=0.50)  # 105 %: gas is cheaper
    await _run(hass, coordinator)
    decision = coordinator.room_decisions["room"]
    assert decision.source == "boiler" and decision.radiator_assist is None


def test_radiator_base_from_the_cost_ratio() -> None:
    from custom_components.cozynomics.cost import prefers_gas, radiator_base

    assert radiator_base(None) == 30  # no prices: a modest base
    assert radiator_base(0.6) == 0  # pure cost: AC heat is cheaper
    # The gap is gas heat's extra cost over AC heat, as the preferences say.
    assert radiator_base(0.6, radiator_value=40) == 0  # gas 67 % dearer, worth 40 %
    assert radiator_base(0.6, radiator_value=80) == 15  # 1 - 67/80
    assert radiator_base(0.95, radiator_value=25) == 80  # 1 - 5.3/25
    assert radiator_base(1.1) == 100
    # Close prices mix a little even at 0 %: 5 % apart within a 10 % range.
    assert radiator_base(0.95, mix_band=10) == 45  # 1 - 5.3/10
    assert radiator_base(0.8, radiator_value=40, mix_band=10) == 50  # 1 - 25/50
    # The bedroom on 2026-12-12: AC heat at 54 % of gas heat, so gas heat
    # costs 85 % more, beyond 40 % + 15 %: shut (it opened 20 % when the gap
    # was wrongly taken as 46 %, AC's saving over gas).
    assert radiator_base(0.54, radiator_value=40, mix_band=15, min_opening=20, min_opening_margin=10) == 0
    # Below the smallest useful opening (20 %): up to 10 % under it opens to
    # it, further under stays shut.
    assert radiator_base(0.85, mix_band=20, min_opening=20, min_opening_margin=10) == 20  # 12 %
    assert radiator_base(0.89, mix_band=15, min_opening=20, min_opening_margin=10) == 20  # 18 %
    assert radiator_base(0.875, mix_band=15, min_opening=20, min_opening_margin=10) == 0  # 5 %
    assert radiator_base(0.89, mix_band=15, min_opening=20) == 0  # no margin
    assert prefers_gas(1.0) and not prefers_gas(0.99) and not prefers_gas(None)


async def test_thermostatic_valve_base_sits_under_the_target(
    hass: HomeAssistant, services: Services
) -> None:
    coordinator = await _hybrid_room(hass, position=False, boiler=_emma_boiler())

    await _run(hass, coordinator)

    assert services.to("climate.set_temperature", VALVE) == [{"entity_id": VALVE, "temperature": 20}]
    assert services.to("climate.set_hvac_mode", AC) == [{"entity_id": AC, "hvac_mode": "heat"}]


async def test_without_the_ac_the_radiator_heats_alone(
    hass: HomeAssistant, services: Services
) -> None:
    coordinator = await _hybrid_room(hass)
    hass.states.async_set(AC, "unavailable")

    await _run(hass, coordinator)

    decision = coordinator.room_decisions["room"]
    assert decision.source == "boiler"
    assert decision.radiator_assist is None
    assert services.to("number.set_value", VALVE_OPENING) == []  # fully open, already at 100


# -- Boiler guard -------------------------------------------------------------------

GUARD = "sensor.living_room_temperature"


async def _guarded(hass: HomeAssistant, **living: Any) -> CozyNomicsCoordinator:
    """The hybrid room, plus a living room with a manual radiator."""
    _register_trvzb(hass, position=True)
    coordinator = await _coordinator(
        hass,
        _room(radiator_entities=[VALVE], ac_entities=[AC]),
        _room(
            room_id="living",
            name="Living room",
            manual_radiator=True,
            current_temp_entity=GUARD,
            # Out of the way of the guard's own tests (see the radiator base
            # tests below).
            **{"mode": "off", "manual_warm_enough": 25.0, **living},
        ),
        boiler=_emma_boiler(valve_control="position", boiler_off_above=21),
    )
    _thermostat(hass, 21)
    _room_temp(hass, 19.0)
    _valve(hass)
    _ac(hass)
    _emma(hass, own=21.4, target=15)  # the Emma's own room doesn't call
    hass.states.async_set(GUARD, "21.4")
    return coordinator


async def test_warm_manual_radiator_room_keeps_the_boiler_off(
    hass: HomeAssistant, services: Services
) -> None:
    coordinator = await _guarded(hass)

    await _run(hass, coordinator)

    decision = coordinator.room_decisions["room"]
    assert decision.source == "ac"
    assert decision.radiator_assist is None
    assert "Living room is 21.4°C, above 21.0°C" in decision.note
    assert services.to("climate.set_hvac_mode", AC) == [{"entity_id": AC, "hvac_mode": "heat"}]
    assert services.to("climate.set_temperature", EMMA) == []
    assert coordinator.boiler_status.firing is False
    assert coordinator.boiler_status.guard

    # Still on just under the limit; released 0.3 below it.
    hass.states.async_set(GUARD, "20.9")
    await _run(hass, coordinator)
    assert coordinator.boiler_guard is not None
    hass.states.async_set(GUARD, "20.7")
    await _run(hass, coordinator)
    assert coordinator.boiler_guard is None
    assert coordinator.room_decisions["room"].radiator_assist == 30


async def test_room_sets_its_own_boiler_limit(hass: HomeAssistant, services: Services) -> None:
    coordinator = await _guarded(hass, boiler_off_above=22)

    await _run(hass, coordinator)

    assert coordinator.boiler_guard is None


async def test_controlled_radiators_lift_the_guard(
    hass: HomeAssistant, services: Services
) -> None:
    coordinator = await _guarded(hass)
    room = next(r for r in coordinator._config.data["rooms"] if r["id"] == "living")
    room["manual_radiator"] = False

    await _run(hass, coordinator)

    assert coordinator.boiler_guard is None


async def test_guard_gives_way_to_the_emmas_own_call(
    hass: HomeAssistant, services: Services
) -> None:
    coordinator = await _guarded(hass)
    _emma(hass, own=21.4, target=22)  # the Emma wants heat for its own room

    await _run(hass, coordinator)

    assert coordinator.boiler_guard is None
    assert coordinator.room_decisions["room"].radiator_assist == 30


# -- The radiator base and manual radiators ---------------------------------------------


async def test_warm_manual_radiator_room_stops_the_radiator_base(
    hass: HomeAssistant, services: Services
) -> None:
    # Off, no schedule: warm enough within its comfort band of 19 °C.
    coordinator = await _guarded(hass, manual_warm_enough=19.0)
    hass.states.async_set(GUARD, "18.7")

    await _run(hass, coordinator)

    decision = coordinator.room_decisions["room"]
    assert coordinator.boiler_guard is None
    assert decision.source == "ac"
    assert decision.radiator_assist is None
    assert "no radiator base: Living room is already 18.7°C (warm enough at 19.0°C)" in decision.note
    assert coordinator.boiler_status.firing is False

    hass.states.async_set(GUARD, "18.5")  # below the band: the base is back
    await _run(hass, coordinator)
    assert coordinator.assist_hold is None
    assert coordinator.room_decisions["room"].radiator_assist == 30


async def test_warm_enough_follows_the_house_setting(
    hass: HomeAssistant, services: Services
) -> None:
    coordinator = await _guarded(
        hass,
        manual_warm_enough=None,
    )
    coordinator._config.data["boiler"]["manual_warm_enough"] = 18.0
    hass.states.async_set(GUARD, "17.7")

    await _run(hass, coordinator)

    assert coordinator.assist_hold is not None
    assert coordinator.room_decisions["room"].radiator_assist is None


async def test_an_off_manual_room_is_warm_enough_at_its_schedule(
    hass: HomeAssistant, services: Services
) -> None:
    coordinator = await _guarded(hass)  # 25 °C without a schedule
    coordinator.schedule.room("living").targets["low"] = 17.0
    hass.states.async_set(GUARD, "17.0")

    await _run(hass, coordinator)

    assert "warm enough at 17.0°C" in coordinator.assist_hold
    assert coordinator.room_decisions["room"].radiator_assist is None


async def test_an_off_schedule_slot_counts_as_no_schedule(
    hass: HomeAssistant, services: Services
) -> None:
    coordinator = await _guarded(hass, manual_warm_enough=19.0)
    coordinator.schedule.room("living").targets["low"] = 17.0
    coordinator.schedule.room("living").scheduled_off = True  # an off slot since
    hass.states.async_set(GUARD, "18.0")

    await _run(hass, coordinator)

    assert coordinator.assist_hold is None  # 18.0 is short of 19, not of 17
    assert coordinator.room_decisions["room"].radiator_assist == 30


async def test_an_on_manual_room_is_warm_enough_at_its_target(
    hass: HomeAssistant, services: Services
) -> None:
    living = "climate.living_room_cozynomics"
    coordinator = await _guarded(hass, mode="auto", thermostat_entity=living)
    hass.states.async_set(living, "heat", {"temperature": 20.0})
    hass.states.async_set(GUARD, "19.8")

    await _run(hass, coordinator)

    assert "warm enough at 20.0°C" in coordinator.assist_hold
    assert coordinator.room_decisions["room"].radiator_assist is None

    hass.states.async_set(living, "heat", {"temperature": 21.0})
    await _run(hass, coordinator)
    assert coordinator.assist_hold is None


async def test_a_manual_radiator_set_to_off_is_left_out(
    hass: HomeAssistant, services: Services
) -> None:
    coordinator = await _guarded(hass, manual_warm_enough=19.0)
    coordinator.radiator_advice.set_current("living", 0)
    hass.states.async_set(GUARD, "20.0")

    await _run(hass, coordinator)

    assert coordinator.assist_hold is None
    assert coordinator.room_decisions["room"].radiator_assist == 30


# -- Valves while no heat is needed -------------------------------------------------


async def test_room_can_switch_its_valves_off(hass: HomeAssistant, services: Services) -> None:
    coordinator = await _position_room(hass, valve_idle="off")
    _room_temp(hass, 21.5)

    await _run(hass, coordinator)

    assert services.to("climate.set_hvac_mode", VALVE) == [{"entity_id": VALVE, "hvac_mode": "off"}]
    assert services.to("number.set_value", VALVE_OPENING) == []

    # Needs heat again: back on and open.
    services.clear()
    hass.states.async_set(VALVE, "off", {"temperature": 12, "min_temp": 4, "max_temp": 35})
    _room_temp(hass, 19.0)
    await _run(hass, coordinator)
    assert services.to("climate.set_hvac_mode", VALVE) == [{"entity_id": VALVE, "hvac_mode": "heat"}]


# -- Heat/cool range ------------------------------------------------------------------


async def test_range_heats_below_and_cools_above(hass: HomeAssistant, services: Services) -> None:
    coordinator = await _coordinator(hass, _room(ac_entities=[AC]))
    hass.states.async_set(
        THERMOSTAT, "heat_cool", {"target_temp_low": 19, "target_temp_high": 25}
    )
    _ac(hass)

    _room_temp(hass, 22.0)  # in between: nothing
    await _run(hass, coordinator)
    assert coordinator.room_decisions["room"].direction is None
    assert services.to("climate.set_hvac_mode", AC) == []

    _room_temp(hass, 18.0)
    await _run(hass, coordinator)
    decision = coordinator.room_decisions["room"]
    assert (decision.direction, decision.target) == ("heat", 19)
    assert services.to("climate.set_hvac_mode", AC)[-1]["hvac_mode"] == "heat"

    _room_temp(hass, 26.0)
    await _run(hass, coordinator)  # lets go of heat first, never straight to cool
    await _run(hass, coordinator)
    decision = coordinator.room_decisions["room"]
    assert (decision.direction, decision.target) == ("cool", 25)
    assert services.to("climate.set_hvac_mode", AC)[-1]["hvac_mode"] == "cool"


# -- The boiler's own thermostat ---------------------------------------------------------


async def test_ac_only_leaves_the_emma_alone(hass: HomeAssistant, services: Services) -> None:
    """AC only: CozyNomics runs the ACs and leaves the boiler's own
    thermostat as it is (user rule 2027-01-02), also when it is raised."""
    coordinator = await _hybrid_room(hass, boiler=_emma_boiler(valve_control="position"))
    _emma(hass, own=20.0, target=19)
    await _run(hass, coordinator)
    services.clear()

    await coordinator.async_set_heat_source("ac_only")
    await hass.async_block_till_done()
    _emma(hass, own=20.0, target=22)  # raised by hand to run the boiler
    await _run(hass, coordinator)

    assert services.to("climate.set_temperature", EMMA) == []
    assert coordinator.boiler_status.hands_off


async def test_a_thermostat_lowered_by_an_older_version_is_given_back_once(
    hass: HomeAssistant, services: Services
) -> None:
    coordinator = await _hybrid_room(hass, boiler=_emma_boiler(valve_control="position"))
    coordinator.thermostat_restore = 19.0  # restored by the heat source select
    _emma(hass, own=20.0, target=12)
    await coordinator.async_set_heat_source("ac_only")
    await hass.async_block_till_done()
    assert services.to("climate.set_temperature", EMMA) == [{"entity_id": EMMA, "temperature": 19.0}]
    assert coordinator.thermostat_restore is None

    services.clear()
    await _run(hass, coordinator)
    assert services.to("climate.set_temperature", EMMA) == []


async def test_emma_off_keeps_the_boiler_off(hass: HomeAssistant, services: Services) -> None:
    flow = "number.living_room_thermostat_external_heat_demand"
    hass.states.async_set(flow, "0", {"min": 0, "max": 90})
    coordinator = await _hybrid_room(
        hass,
        boiler=_emma_boiler(
            valve_control="position", demand_strategy="flow_setpoint", flow_entity=flow
        ),
    )
    _emma(hass, mode="off")

    await _run(hass, coordinator)

    decision = coordinator.room_decisions["room"]
    assert decision.source == "ac"
    assert decision.radiator_assist is None
    assert services.to("number.set_value", flow) == []


# -- House heat source ------------------------------------------------------------------


async def test_ac_only_heats_with_the_ac_and_hands_the_valves_back(
    hass: HomeAssistant, services: Services
) -> None:
    """Switching to AC only lets go of the valves once: thermostatic again
    at the room's target, so a boiler run by hand heats the room to it.
    After that CozyNomics sends the valves nothing until AC only ends."""
    coordinator = await _hybrid_room(hass)
    await _run(hass, coordinator)
    assert coordinator.room_decisions["room"].radiator_assist == 30
    hass.states.async_set(VALVE_OPENING, "30")  # as the valve reports it
    hass.states.async_set(VALVE_CLOSING, "70")
    services.clear()

    await coordinator.async_set_heat_source("ac_only")
    await hass.async_block_till_done()
    decision = coordinator.room_decisions["room"]
    assert (decision.source, decision.radiator_assist) == ("ac", None)
    assert services.to("number.set_value", VALVE_OPENING)[-1]["value"] == 100.0
    assert services.to("number.set_value", VALVE_CLOSING)[-1]["value"] == 100.0
    assert services.to("climate.set_temperature", VALVE)[-1]["temperature"] == 21.0
    assert coordinator.valve_openings == {VALVE: None}

    services.clear()
    hass.states.async_set(VALVE_OPENING, "100")
    hass.states.async_set(VALVE_CLOSING, "100")
    _valve(hass, action="heating", target=21.0)  # the valve calls for heat itself
    await _run(hass, coordinator)
    for service in ("number.set_value", "climate.set_temperature", "climate.set_hvac_mode"):
        assert services.to(service, VALVE) == []
    assert services.to("number.set_value", VALVE_OPENING) == []
    assert services.to("climate.set_temperature", EMMA) == []
    assert not coordinator.boiler_status.firing

    await coordinator.async_set_heat_source("auto")
    await hass.async_block_till_done()
    assert coordinator.room_decisions["room"].radiator_assist == 30
    assert not coordinator.boiler_status.hands_off


async def test_ac_only_hands_back_the_boiler_demand_once_then_leaves_it(
    hass: HomeAssistant, services: Services
) -> None:
    flow = "number.living_room_thermostat_external_heat_demand"
    hass.states.async_set(flow, "0", {"min": 0, "max": 90})
    coordinator = await _hybrid_room(
        hass,
        boiler=_emma_boiler(
            valve_control="position", demand_strategy="flow_setpoint", flow_entity=flow
        ),
    )
    _emma(hass, own=20.0, target=19)
    await _run(hass, coordinator)
    assert services.to("number.set_value", flow)[-1]["value"] > 0
    hass.states.async_set(flow, "55", {"min": 0, "max": 90})
    services.clear()

    await coordinator.async_set_heat_source("ac_only")
    await hass.async_block_till_done()
    assert services.to("number.set_value", flow) == [{"entity_id": flow, "value": 0.0}]

    # Someone runs the boiler by hand meanwhile: CozyNomics leaves it.
    hass.states.async_set(flow, "60", {"min": 0, "max": 90})
    services.clear()
    await _run(hass, coordinator)
    assert services.to("number.set_value", flow) == []


async def test_ac_only_gives_a_raised_thermostat_back_its_own_setpoint(
    hass: HomeAssistant, services: Services
) -> None:
    """Thermostat setpoint demand: a setpoint CozyNomics raised to fire the
    boiler goes back to the household's when AC only starts."""
    coordinator = await _hybrid_room(hass, boiler=_emma_boiler(valve_control="position"))
    _emma(hass, own=20.0, target=19)
    await _run(hass, coordinator)
    raised = services.to("climate.set_temperature", EMMA)[-1]["temperature"]
    assert raised > 19
    _emma(hass, own=20.0, target=raised)
    services.clear()

    await coordinator.async_set_heat_source("ac_only")
    await hass.async_block_till_done()
    assert services.to("climate.set_temperature", EMMA) == [{"entity_id": EMMA, "temperature": 19.0}]

    services.clear()
    await _run(hass, coordinator)
    assert services.to("climate.set_temperature", EMMA) == []


async def test_ac_only_never_falls_back_on_the_boiler(
    hass: HomeAssistant, services: Services, freezer
) -> None:
    """Below the floor, or with its AC offline, a room on AC only gets no
    boiler heat. It says so, and after a while sends an alert."""
    alerts = async_capture_events(hass, "cozynomics_alert")
    coordinator = await _hybrid_room(hass)
    _room_temp(hass, 15.0)  # below the 16 °C floor
    await coordinator.async_set_heat_source("ac_only")
    await hass.async_block_till_done()
    decision = coordinator.room_decisions["room"]
    assert (decision.source, decision.radiator_assist) == ("ac", None)
    assert "set aside" not in (decision.note or "")

    hass.states.async_set(AC, "unavailable")
    await _run(hass, coordinator)
    decision = coordinator.room_decisions["room"]
    assert decision.source is None and decision.radiator_assist is None
    assert "its AC is unavailable" in decision.problem
    assert decision.blocked
    assert alerts == []

    freezer.tick(timedelta(minutes=11))
    await _run(hass, coordinator)
    await _run(hass, coordinator)
    assert [e.data["kind"] for e in alerts] == ["ac_only_no_heat"]
    assert not coordinator.boiler_status.firing

    _ac(hass)  # back
    await _run(hass, coordinator)
    assert coordinator.room_decisions["room"].problem is None
    assert len(alerts) == 1


async def test_a_room_without_an_ac_gets_no_heat_on_ac_only(
    hass: HomeAssistant, services: Services
) -> None:
    _register_trvzb(hass, position=True)
    coordinator = await _coordinator(
        hass, _room(radiator_entities=[VALVE]), boiler=_emma_boiler(valve_control="position")
    )
    _thermostat(hass, 21)
    _room_temp(hass, 15.0)
    _valve(hass)
    _emma(hass, own=20.0)
    await coordinator.async_set_heat_source("ac_only")
    await hass.async_block_till_done()
    decision = coordinator.room_decisions["room"]
    assert decision.source is None
    assert "it has no AC" in decision.problem
    assert not coordinator.boiler_status.firing


async def test_the_hand_back_is_remembered_over_a_restart(
    hass: HomeAssistant, services: Services
) -> None:
    """A restart on AC only doesn't hand the valves back a second time, over
    what a person has set them to since."""
    coordinator = await _hybrid_room(hass)
    await coordinator.async_set_heat_source("ac_only")
    await hass.async_block_till_done()
    await hass.async_block_till_done()
    assert coordinator._drivers._handed_back

    again = CozyNomicsCoordinator(hass, coordinator._config)
    await again.async_setup()
    assert again._drivers._handed_back
    _valve(hass, target=25.0)  # turned up by hand
    services.clear()
    await again.async_set_heat_source("ac_only")
    await _run(hass, again)
    assert services.to("climate.set_temperature", VALVE) == []


async def test_boiler_only_heats_with_the_radiator_and_keeps_acs_off(
    hass: HomeAssistant, services: Services
) -> None:
    coordinator = await _hybrid_room(hass)
    _ac(hass, mode="heat")  # switched on by something else
    await coordinator.async_set_heat_source("boiler_only")
    await hass.async_block_till_done()
    assert coordinator.room_decisions["room"].source == "boiler"
    assert services.to("climate.set_hvac_mode", AC)[-1] == {"entity_id": AC, "hvac_mode": "off"}


async def test_a_cold_room_sets_the_house_heat_source_aside(
    hass: HomeAssistant, services: Services
) -> None:
    coordinator = await _hybrid_room(hass)
    _room_temp(hass, 15.0)  # below the 16 °C floor
    await coordinator.async_set_heat_source("boiler_only")
    await hass.async_block_till_done()
    decision = coordinator.room_decisions["room"]
    assert decision.source == "ac" and decision.radiator_assist == 30
    assert "set aside" in decision.note


async def test_manual_radiator_rooms_work_with_every_house_heat_source(
    hass: HomeAssistant, services: Services
) -> None:
    """A room without valves (a manual radiator and an AC) follows the
    house heat source like any other room."""
    coordinator = await _coordinator(
        hass, _room(ac_entities=[AC], manual_radiator=True), boiler=_emma_boiler()
    )
    _thermostat(hass, 21)
    _room_temp(hass, 19.0)
    _ac(hass)
    _emma(hass, own=20.0)

    await coordinator.async_set_heat_source("boiler_only")
    await hass.async_block_till_done()
    decision = coordinator.room_decisions["room"]
    assert decision.source == "boiler"
    # No asking to open or close the valve: it has one setting to leave it on.
    assert "radiator" not in decision.reason
    assert coordinator.radiator_advice.rooms["room"].setting == 50

    await coordinator.async_set_heat_source("ac_only")
    await hass.async_block_till_done()
    assert coordinator.room_decisions["room"].source == "ac"


# -- Radiator coasting -------------------------------------------------------------


def test_a_room_coasts_on_stored_heat() -> None:
    from datetime import datetime, timedelta

    from custom_components.cozynomics.coast import RoomTrend, will_coast_to

    trend = RoomTrend()
    start = datetime(2026, 12, 2, 18, 0)
    for minute, temp in ((0, 19.0), (5, 19.2), (10, 19.4), (15, 19.6)):
        trend.add(start + timedelta(minutes=minute), temp)
    rate = trend.rate()
    assert rate is not None and abs(rate - 2.4) < 0.01  # °C per hour
    assert will_coast_to(20.5, 19.6, rate, 30)  # 30 min at 2.4 °C/h: +1.2
    assert not will_coast_to(21.0, 19.6, rate, 30)
    assert not will_coast_to(20.5, 19.6, rate, 0)  # turned off
    assert not will_coast_to(20.5, 19.6, -0.5, 30)  # cooling down


def test_a_fast_warming_room_does_not_stop_far_short() -> None:
    """A bathroom radiator warmed its room 3.7 °C an hour and overshot less
    than half a degree after closing: at the default, a room 1.4 °C short
    keeps heating, and one 0.5 °C short coasts."""
    from custom_components.cozynomics.coast import DEFAULT_COAST_MINUTES, will_coast_to

    assert not will_coast_to(20.0, 18.6, 3.7, DEFAULT_COAST_MINUTES)
    assert will_coast_to(20.0, 19.5, 3.7, DEFAULT_COAST_MINUTES)


async def test_a_radiator_room_stops_calling_while_coasting(
    hass: HomeAssistant, services: Services
) -> None:
    from datetime import timedelta

    from homeassistant.util import dt as dt_util

    coordinator = await _coordinator(hass, _room(radiator_entities=[VALVE]), boiler=_emma_boiler())
    _thermostat(hass, 21)
    _valve(hass)
    _emma(hass)
    _room_temp(hass, 19.0)
    await _run(hass, coordinator)
    assert coordinator.room_decisions["room"].direction == "heat"

    # Warming about 3.5 °C an hour, half a degree short: ten minutes of
    # stored heat do the rest.
    trend = coordinator._trends["room"]
    trend.samples.clear()
    now = dt_util.utcnow()
    for minutes_ago, temp in ((20, 19.3), (10, 19.9)):
        trend.add(now - timedelta(minutes=minutes_ago), temp)
    _room_temp(hass, 20.5)
    await _run(hass, coordinator)
    decision = coordinator.room_decisions["room"]
    assert decision.direction is None
    assert "stored heat" in decision.note


async def test_quiet_nights_keep_the_ac_off_for_heating(
    hass: HomeAssistant, services: Services
) -> None:
    """Quiet nights: radiators heat instead of the AC; a room with only an
    AC waits unless it falls far behind; by day, nothing changes."""
    night = "schedule.night"
    hass.states.async_set(night, "on")
    coordinator = await _hybrid_room(hass)
    coordinator._config.data["general"].update(
        night_quiet_ac=True, night_quiet_ac_margin=2.0, night_entity=night
    )

    await _run(hass, coordinator)  # 19 °C, target 21: 2 °C short, the margin
    decision = coordinator.room_decisions["room"]
    assert decision.source == "ac"  # far enough behind: the AC helps anyway

    _room_temp(hass, 20.0)
    await _run(hass, coordinator)
    decision = coordinator.room_decisions["room"]
    assert decision.source == "boiler" and decision.radiator_assist is None
    assert decision.note.startswith("quiet night: heat comes from the radiator")

    # By day, the AC is back.
    hass.states.async_set(night, "off")
    _room_temp(hass, 20.1)  # a fresh reading
    await _run(hass, coordinator)
    assert coordinator.room_decisions["room"].source == "ac"


def test_quiet_nights_rule() -> None:
    from custom_components.cozynomics.night import quiet_ac_waits

    general = {"night_quiet_ac": True, "night_quiet_ac_margin": 2.0, "heat_source_floor": 16.0}
    wait = lambda **kw: quiet_ac_waits(general, night=kw.pop("night", True), **kw)  # noqa: E731
    assert wait(short=1.0, current=19.0, other_source=False)  # an AC-only room waits
    assert not wait(short=2.0, current=19.0, other_source=False)  # too far behind
    assert not wait(short=1.0, current=15.5, other_source=False)  # below the floor, nothing else
    assert wait(short=1.0, current=15.5, other_source=True)  # the radiator can do it
    assert not wait(short=1.0, current=19.0, other_source=True, night=False)
    assert not quiet_ac_waits({**general, "night_quiet_ac": False}, night=True, short=1, current=19, other_source=True)


def test_a_night_largest_opening() -> None:

    from custom_components.cozynomics.config_model import with_room_overrides
    from custom_components.cozynomics.night import valve_settings

    boiler = {"valve_max_opening": 100, "valve_max_opening_night": None}
    bedroom = with_room_overrides(boiler, {"valve_max_opening": 60, "valve_max_opening_night": 30})
    assert valve_settings(bedroom, night=True)["valve_max_opening"] == 30
    assert valve_settings(bedroom, night=False)["valve_max_opening"] == 60
    # No night value: the day's all night.
    office = with_room_overrides(boiler, {"valve_max_opening": 60})
    assert valve_settings(office, night=True)["valve_max_opening"] == 60


async def test_the_boiler_thermostat_calling_opens_its_rooms_radiators(
    hass: HomeAssistant, services: Services
) -> None:
    """The Emma fires the boiler on its own while its room is below its
    setpoint. Its room's valves open then, even if CozyNomics wants no heat
    there, so the hot water always has somewhere to go."""
    _register_trvzb(hass, position=True)
    coordinator = await _coordinator(
        hass,
        _room(thermostat_entity=EMMA, radiator_entities=[VALVE]),
        boiler=_emma_boiler(valve_control="position", demand_strategy="flow_setpoint",
                            flow_entity="number.flow"),
    )
    hass.states.async_set("number.flow", "0")
    _valve(hass)
    _room_temp(hass, 21.0)  # the room itself is warm enough
    _emma(hass, own=19.0, target=20.0)  # but the Emma's own reading is below its setpoint

    await _run(hass, coordinator)

    assert services.to("number.set_value", VALVE_CLOSING) == [
        {"entity_id": VALVE_CLOSING, "value": 0.0}
    ]
    assert services.to("climate.set_temperature", VALVE) == [{"entity_id": VALVE, "temperature": 35}]


async def test_the_boiler_thermostat_satisfied_leaves_the_valves_to_cozynomics(
    hass: HomeAssistant, services: Services
) -> None:
    _register_trvzb(hass, position=True)
    coordinator = await _coordinator(
        hass,
        _room(thermostat_entity=EMMA, radiator_entities=[VALVE]),
        boiler=_emma_boiler(valve_control="position", demand_strategy="flow_setpoint",
                            flow_entity="number.flow"),
    )
    hass.states.async_set("number.flow", "0")
    _valve(hass, target=35)
    _room_temp(hass, 21.0)
    _emma(hass, own=20.5, target=20.0)

    await _run(hass, coordinator)

    standby = DEFAULT_BOILER["valve_standby_temp"]
    assert services.to("climate.set_temperature", VALVE) == [
        {"entity_id": VALVE, "temperature": standby}
    ]


async def test_manual_radiator_set_to_off_means_ac_only(
    hass: HomeAssistant, services: Services
) -> None:
    """A manual radiator set to 0 % gets no heat from the boiler: the room is
    the AC's, and it doesn't keep the boiler off for being warm."""
    coordinator = await _coordinator(
        hass, _room(ac_entities=[AC], manual_radiator=True), boiler=_emma_boiler()
    )
    _thermostat(hass, 21)
    _room_temp(hass, 19.0)
    _ac(hass)
    _emma(hass, own=20.0)
    coordinator.radiator_advice.set_current("room", 0)

    await coordinator.async_set_heat_source("boiler_only")
    await hass.async_block_till_done()
    decision = coordinator.room_decisions["room"]
    assert decision.manual_setting == 0
    assert not decision.radiator_wired
    assert decision.source != "boiler"

    coordinator.radiator_advice.set_current("room", 50)
    await coordinator.async_run_once()
    assert coordinator.room_decisions["room"].source == "boiler"


async def test_a_manual_radiator_set_to_off_lifts_the_guard(
    hass: HomeAssistant, services: Services
) -> None:
    coordinator = await _guarded(hass)
    coordinator.radiator_advice.set_current("living", 0)

    await _run(hass, coordinator)

    assert coordinator.boiler_guard is None


# -- Empty rooms ------------------------------------------------------------------


async def test_empty_room_heats_to_its_setback_only(
    hass: HomeAssistant, services: Services, freezer
) -> None:
    """A room nobody has been in for a while is only heated to its setback
    temperature; once someone is seen it heats to its own target again."""
    from homeassistant.util import dt as dt_util

    occupied = "binary_sensor.room_occupied"
    freezer.move_to(dt_util.start_of_local_day() + timedelta(hours=12))
    coordinator = await _coordinator(hass, _room(ac_entities=[AC], occupancy_entity=occupied))
    hass.states.async_set(occupied, "off")
    freezer.tick(timedelta(minutes=30))
    _thermostat(hass, 21)
    _ac(hass)
    _room_temp(hass, 18.0)
    await _run(hass, coordinator)

    decision = coordinator.room_decisions["room"]
    assert decision.empty_room is not None
    assert decision.target == 17.0
    assert services.to("climate.set_hvac_mode", AC) == []

    hass.states.async_set(occupied, "on")
    await _run(hass, coordinator)
    assert coordinator.room_decisions["room"].empty_room is None
    assert services.to("climate.set_hvac_mode", AC) == [{"entity_id": AC, "hvac_mode": "heat"}]


# -- Making room for the boiler (boiler_room.py) -------------------------------------

LIVING_THERMOSTAT = "climate.living_thermostat"
BATH_SCHEDULE = "switch.schedule_bathroom"


async def _bath_and_living(hass: HomeAssistant, **living: Any) -> CozyNomicsCoordinator:
    """A bathroom only radiators heat, and a living room with an AC and a
    manual radiator the boiler heats too."""
    _register_trvzb(hass, position=True)
    coordinator = await _coordinator(
        hass,
        _room(room_id="bath", name="Bathroom", radiator_entities=[VALVE]),
        _room(
            room_id="living",
            name="Living room",
            thermostat_entity=LIVING_THERMOSTAT,
            current_temp_entity=GUARD,
            ac_entities=[AC],
            manual_radiator=True,
            **living,
        ),
        boiler=_emma_boiler(valve_control="position", boiler_off_above=21),
    )
    _thermostat(hass, 7, mode="heat")
    _room_temp(hass, 17.5)
    _valve(hass)
    _ac(hass, "heat", 19)
    _emma(hass, own=19.2, target=15)
    hass.states.async_set(LIVING_THERMOSTAT, "heat", {"temperature": 19})
    hass.states.async_set(GUARD, "19.2")
    return coordinator


def _bath_slot(hass: HomeAssistant, minutes: float, value: float = 20) -> None:
    hass.states.async_set(
        BATH_SCHEDULE,
        "on",
        {
            "entities": [
                "select.cozynomics_bath_scheduled_preset",
                "number.cozynomics_bath_scheduled_temperature",
            ],
            "actions": [
                {"service": "select.select_option", "data": {"option": "Frost protection"}},
                {"service": "number.set_value", "data": {"value": value}},
            ],
            "next_slot": 1,
            "next_trigger": (dt_util.now() + timedelta(minutes=minutes)).isoformat(),
        },
    )


async def test_manual_room_makes_room_before_a_boiler_slot(
    hass: HomeAssistant, services: Services
) -> None:
    coordinator = await _bath_and_living(hass)
    _bath_slot(hass, minutes=60)

    await _run(hass, coordinator)

    decision = coordinator.room_decisions["living"]
    assert decision.target == 18
    assert decision.direction is None  # 19.2 °C: warm enough for now
    assert "allowed down to 18°C to make room for the bathroom" in decision.reason

    # Colder: the AC heats it, to the lowered target.
    hass.states.async_set(GUARD, "17.5")
    await _run(hass, coordinator)
    assert services.to("climate.set_temperature", AC)[-1]["temperature"] == 18


async def test_no_room_made_without_a_slot_in_reach(
    hass: HomeAssistant, services: Services
) -> None:
    coordinator = await _bath_and_living(hass)

    _bath_slot(hass, minutes=120)  # beyond the 90 minutes
    await _run(hass, coordinator)
    assert coordinator.room_decisions["living"].target == 19

    _bath_slot(hass, minutes=30, value=17)  # the bathroom is warm enough for it
    await _run(hass, coordinator)
    assert coordinator.room_decisions["living"].target == 19

    hass.states.async_set(BATH_SCHEDULE, "off", dict(hass.states.get(BATH_SCHEDULE).attributes))
    await _run(hass, coordinator)
    assert coordinator.room_decisions["living"].making_room is None


async def test_room_sets_its_own_headroom(hass: HomeAssistant, services: Services) -> None:
    coordinator = await _bath_and_living(hass, boiler_headroom=0)
    _bath_slot(hass, minutes=60)

    await _run(hass, coordinator)

    assert coordinator.room_decisions["living"].target == 19


async def test_manual_room_makes_room_while_the_boiler_heats_the_bathroom(
    hass: HomeAssistant, services: Services
) -> None:
    coordinator = await _bath_and_living(hass)
    _thermostat(hass, 20, mode="heat")  # the bathroom's slot started

    await _run(hass, coordinator)  # the boiler starts for the bathroom
    assert coordinator.boiler_status.room_ids == ["bath"]
    await _run(hass, coordinator)

    decision = coordinator.room_decisions["living"]
    assert decision.target == 18
    assert "while the boiler heats it" in decision.reason
