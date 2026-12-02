"""The sidebar overview: what the page is sent."""

from __future__ import annotations

import json
from types import SimpleNamespace

from homeassistant.core import HomeAssistant

from custom_components.cozynomics.overview import build_overview

from .test_decision_loop import (
    AC,
    VALVE,
    Services,
    _ac,
    _coordinator,
    _emma,
    _emma_boiler,
    _room,
    _room_temp,
    _run,
    _thermostat,
    _valve,
)


async def test_overview_shows_setup_and_decisions(hass: HomeAssistant) -> None:
    Services(hass)
    coordinator = await _coordinator(
        hass,
        _room(radiator_entities=[VALVE], ac_entities=[AC]),
        _room(room_id="living", name="Living room", mode="off", manual_radiator=True),
        boiler=_emma_boiler(boiler_off_above=21),
    )
    _thermostat(hass, 21)
    _room_temp(hass, 19.0)
    _valve(hass)
    _ac(hass)
    _emma(hass)
    await _run(hass, coordinator)
    entry = SimpleNamespace(
        entry_id="entry",
        runtime_data=SimpleNamespace(config=coordinator._config, coordinator=coordinator),
    )

    overview = build_overview(hass, entry)

    json.dumps(overview)  # goes over the websocket as is
    room, living = overview["rooms"]
    assert room["ac_entities"] == [{"entity_id": AC, "outdoor_unit": None}]
    assert room["decision"]["source"] == "ac"
    assert room["decision"]["radiator_assist"] == 30
    assert room["boiler_off_above"] is None
    assert living["boiler_off_above"] == 21
    assert overview["boiler"]["enabled"] is True
    assert overview["boiler"]["room_ids"] == ["room"]
