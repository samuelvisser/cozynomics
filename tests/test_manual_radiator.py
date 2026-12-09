"""Manual radiators: one setting, left alone, revised rarely."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import async_capture_events

from custom_components.cozynomics.alerts import EVENT_ALERT
from custom_components.cozynomics.decision import RoomDecision
from custom_components.cozynomics.manual_radiator import (
    ADVICE_START,
    EVENT_RADIATOR_ADVICE,
    RadiatorAdvisor,
)

T0 = datetime(2026, 12, 2, 8, 0, tzinfo=UTC)
STEP = timedelta(minutes=5)


def _room(current: float, target: float = 20.0, *, heat: bool = False, source=None) -> RoomDecision:
    return RoomDecision(
        room_id="living",
        name="Living room",
        mode="auto",
        target=target,
        current=current,
        direction="heat" if heat else None,
        source=source,
        manual_radiator=True,
    )


def _run(advisor: RadiatorAdvisor, start: datetime, hours: float, decision, firing=False, **kw):
    now = start
    for _ in range(int(hours * 60 / STEP.total_seconds() * 60)):
        advisor.update([decision], firing, now, **kw)
        now += STEP
    return now


async def test_starts_at_a_setting_and_says_so_once(hass: HomeAssistant) -> None:
    events = async_capture_events(hass, EVENT_RADIATOR_ADVICE)
    advisor = RadiatorAdvisor(hass)
    _run(advisor, T0, 6 * 24, _room(20.0, heat=True), firing=True)
    await hass.async_block_till_done()
    assert advisor.rooms["living"].setting == ADVICE_START
    assert len(events) == 1  # the first advice only, nothing per heat call


async def test_no_change_before_a_week(hass: HomeAssistant) -> None:
    advisor = RadiatorAdvisor(hass)
    # Hardly ever asks for heat, but only for six days.
    _run(advisor, T0, 6 * 24, _room(21.0))
    assert advisor.rooms["living"].setting == 50


async def test_rarely_asking_for_heat_steps_down_once_a_week(hass: HomeAssistant) -> None:
    events = async_capture_events(hass, EVENT_RADIATOR_ADVICE)
    advisor = RadiatorAdvisor(hass)
    end = _run(advisor, T0, 7 * 24 + 1, _room(21.0))
    assert advisor.rooms["living"].setting == 25
    assert "only 0%" in advisor.rooms["living"].reason
    # The lowest setting stays: the radiator keeps the room frost-safe.
    _run(advisor, end, 7 * 24 + 1, _room(21.0))
    await hass.async_block_till_done()
    assert advisor.rooms["living"].setting == 25
    assert [e.data["setting"] for e in events] == [50, 25]


async def test_too_warm_while_the_boiler_runs_steps_down(hass: HomeAssistant) -> None:
    advisor = RadiatorAdvisor(hass)
    end = _run(advisor, T0, 3.5 * 24, _room(19.8, heat=True, source="ac"), firing=True)
    _run(advisor, end, 3.6 * 24, _room(21.0), firing=True)  # overshoots on the boiler
    assert advisor.rooms["living"].setting == 25
    assert "too warm" in advisor.rooms["living"].reason


async def test_often_cold_steps_up(hass: HomeAssistant) -> None:
    advisor = RadiatorAdvisor(hass)
    _run(advisor, T0, 7 * 24 + 1, _room(19.0, heat=True, source="ac"))
    assert advisor.rooms["living"].setting == 75
    assert "below its target" in advisor.rooms["living"].reason


def _urgent(events: list) -> list:
    return [e for e in events if e.data["urgent"]]


async def test_emergency_alerts_rarely(hass: HomeAssistant) -> None:
    events = async_capture_events(hass, EVENT_ALERT)
    advisor = RadiatorAdvisor(hass)
    cold = _room(17.5, heat=True, source="ac")
    end = _run(advisor, T0, 2.5, cold)
    assert advisor.rooms["living"].setting == 50  # not yet: not for long enough
    end = _run(advisor, end, 1, cold)
    await hass.async_block_till_done()
    assert advisor.rooms["living"].setting == 75
    assert len(_urgent(events)) == 1 and "further, to 75%" in _urgent(events)[0].data["message"]
    assert _urgent(events)[0].data["urgent"] and _urgent(events)[0].data["kind"] == "radiator_advice"
    # Still cold the next day: no new message yet.
    _run(advisor, end, 24, cold)
    await hass.async_block_till_done()
    assert len(_urgent(events)) == 1


async def test_restored_after_a_restart(hass: HomeAssistant, hass_storage) -> None:
    advisor = RadiatorAdvisor(hass)
    _run(advisor, T0, 7 * 24 + 1, _room(21.0))
    await advisor._store.async_save(
        {"rooms": {k: v.__dict__ for k, v in advisor.rooms.items()}}
    )
    again = RadiatorAdvisor(hass)
    await again.async_load()
    assert again.rooms["living"].setting == 25
    assert again.rooms["living"].told


async def test_sensor_shows_the_setting(hass: HomeAssistant) -> None:
    from homeassistant.config_entries import ConfigSubentryData
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    from custom_components.cozynomics.const import (
        DEFAULT_BOILER,
        DOMAIN,
        OPT_BOILER,
        OPT_GENERAL,
        SUBENTRY_ROOM,
    )
    from custom_components.cozynomics.migration import CONFIG_ENTRY_VERSION

    entry = MockConfigEntry(
        domain=DOMAIN,
        version=CONFIG_ENTRY_VERSION,
        unique_id=DOMAIN,
        options={OPT_GENERAL: {}, OPT_BOILER: dict(DEFAULT_BOILER)},
        subentries_data=[
            ConfigSubentryData(
                data={
                    "room_id": "living",
                    "name": "Living room",
                    "current_temp_entity": "sensor.living_temperature",
                    "manual_radiator": True,
                },
                subentry_type=SUBENTRY_ROOM,
                title="Living room",
                unique_id="living",
            )
        ],
    )
    entry.add_to_hass(hass)
    hass.states.async_set("sensor.living_temperature", "19.0")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await entry.runtime_data.coordinator.async_run_once()
    await hass.async_block_till_done()
    state = hass.states.get("sensor.living_room_radiator_setting")
    assert state is not None and state.state == "50"
    assert "next_review" in state.attributes

    # What the radiator is set to: a number the person keeps up to date.
    number = "number.cozynomics_living_radiator_set_to"
    assert hass.states.get(number).state == "50"
    await hass.services.async_call(
        "number", "set_value", {"entity_id": number, "value": 0}, blocking=True
    )
    await hass.async_block_till_done()
    assert hass.states.get(number).state == "0"
    assert hass.states.get("sensor.living_room_radiator_setting").state == "0"
    assert entry.runtime_data.coordinator.room_decisions["living"].manual_setting == 0


async def test_set_by_hand_becomes_the_advice(hass: HomeAssistant) -> None:
    advisor = RadiatorAdvisor(hass)
    end = _run(advisor, T0, 1, _room(20.0))
    advisor.set_current("living", 0, end)
    advice = advisor.rooms["living"]
    assert (advice.current, advice.setting, advice.base) == (0, 0, 0)
    assert advice.reason == "set by hand"
    assert advice.is_off


async def test_an_off_radiator_still_gets_the_emergency(hass: HomeAssistant) -> None:
    events = async_capture_events(hass, EVENT_ALERT)
    advisor = RadiatorAdvisor(hass)
    advisor.set_current("living", 0, T0)
    cold = _room(17.5, heat=True, source="ac")
    _run(advisor, T0, 3.5, cold)
    await hass.async_block_till_done()
    advice = advisor.rooms["living"]
    assert advice.setting == 25 and advice.current == 0  # advised, not yet done
    assert len(_urgent(events)) == 1 and "on, to 25%" in _urgent(events)[0].data["message"]


async def test_an_off_radiator_is_advised_on_when_the_room_stays_cold(
    hass: HomeAssistant,
) -> None:
    advisor = RadiatorAdvisor(hass)
    advisor.set_current("living", 0, T0)
    _run(advisor, T0, 7 * 24 + 1, _room(19.0, heat=True, source="ac"))
    assert advisor.rooms["living"].setting == 25


async def test_an_off_radiator_is_not_too_warm_from_the_boiler(hass: HomeAssistant) -> None:
    advisor = RadiatorAdvisor(hass)
    advisor.set_current("living", 25, T0)
    end = _run(advisor, T0, 3.5 * 24, _room(19.8, heat=True, source="ac"), firing=True)
    advisor.set_current("living", 0, end)
    # Warm while the boiler runs, but the radiator is off: not its doing,
    # and there's nothing lower to advise anyway.
    _run(advisor, end, 7 * 24 + 1, _room(21.0), firing=True)
    advice = advisor.rooms["living"]
    assert advice.boiler == 0
    assert advice.setting == 0


async def test_unfollowed_advice_is_withdrawn_when_the_setting_works(
    hass: HomeAssistant,
) -> None:
    advisor = RadiatorAdvisor(hass)
    advisor.set_current("living", 50, T0)
    end = _run(advisor, T0, 7 * 24 + 1, _room(19.0, heat=True, source="ac"))
    assert advisor.rooms["living"].setting == 75  # advised up, never done
    # A week that asks for nothing new: the advice falls back to what it's at.
    _run(advisor, end, 7 * 24 + 1, _room(20.0, heat=True, source="ac"))
    advice = advisor.rooms["living"]
    assert (advice.setting, advice.current) == (50, 50)


async def test_older_stores_assume_the_advice_was_followed(
    hass: HomeAssistant, hass_storage
) -> None:
    hass_storage["cozynomics.manual_radiators"] = {
        "version": 1,
        "key": "cozynomics.manual_radiators",
        "data": {"rooms": {"living": {"setting": 75, "told": True}}},
    }
    advisor = RadiatorAdvisor(hass)
    await advisor.async_load()
    assert advisor.current_setting("living") == 75
