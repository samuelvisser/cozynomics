"""Pausing schedules: hold every schedule back for a while.

`switch.cozynomics_pause_schedules` pauses them. A person can switch it on
and off, and the general option `schedule_pause_entities` names on/off
entities that switch it on by themselves: an Away input_boolean, a holiday
switch, a guest mode, anything. While any of those is on the switch can't be
switched off; once the last one goes off, schedules resume, unless a person
had paused them as well.

While paused, schedules still write the rooms' scheduled temperatures,
presets and off modes, but CozyNomics only remembers them: each room keeps
the mode and target it has, so a room someone switched off stays off. When
the pause ends, every room takes what its schedule asks for now, as at a
schedule change (coordinator.py), and changes by hand made in between end.

Nothing else about being away is CozyNomics' business. A scene that switches
the room thermostats off stops the rooms (each in its own off mode, frost
protection by default), and a room that is off already puts its linked wall
thermostat at standby (linked_thermostat.py).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable

from homeassistant.const import STATE_OFF, STATE_ON
from homeassistant.core import CALLBACK_TYPE, Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.event import async_track_state_change_event


class SchedulePause:
    """Whether schedules are paused now (by hand or by a flag), and a call
    when they resume."""

    def __init__(
        self,
        hass: HomeAssistant,
        on_resume: Callable[[], Awaitable[None]],
        on_change: Callable[[], None],
    ) -> None:
        self._hass = hass
        self._on_resume = on_resume
        self._on_change = on_change
        self._entities: tuple[str, ...] = ()
        # Each entity's last clear answer: a flag that becomes unavailable
        # (a restart, a lost device) keeps the pause as it was.
        self._on: dict[str, bool] = {}
        self._unsub: CALLBACK_TYPE | None = None
        # Paused by a person (the switch), apart from any flag.
        self.by_hand = False

    @property
    def active(self) -> bool:
        return self.by_hand or self.flagged

    @property
    def flagged(self) -> bool:
        return any(self._on.values())

    @property
    def flags_on(self) -> list[str]:
        """The flags holding the pause now."""
        return [e for e, on in self._on.items() if on]

    @callback
    def set_by_hand(self, paused: bool) -> None:
        """A person paused or resumed schedules. Resuming while a flag holds
        the pause is refused."""
        if not paused and self.flagged:
            names = ", ".join(self._name(e) for e in self.flags_on)
            raise ServiceValidationError(f"Schedules stay paused while {names} is on")
        was_active = self.active
        self.by_hand = paused
        self._changed(was_active)

    @callback
    def watch(self, entities: Iterable[str]) -> None:
        """Follow these entities (the general option); a no-op when they
        haven't changed. A pause that ends because an entity left the list
        resumes the schedules too."""
        wanted = tuple(dict.fromkeys(entities))
        if wanted == self._entities and (self._unsub is not None or not wanted):
            return
        was_active = self.active
        self.stop()
        self._entities = wanted
        self._on = {e: v for e, v in self._on.items() if e in wanted}
        for entity_id in wanted:
            self._read(entity_id)
        if wanted:
            self._unsub = async_track_state_change_event(self._hass, list(wanted), self._handle)
        self._changed(was_active)

    @callback
    def stop(self) -> None:
        if self._unsub is not None:
            self._unsub()
            self._unsub = None

    def _name(self, entity_id: str) -> str:
        state = self._hass.states.get(entity_id)
        return state.name if state is not None else entity_id

    def _read(self, entity_id: str) -> None:
        state = self._hass.states.get(entity_id)
        if state is not None and state.state in (STATE_ON, STATE_OFF):
            self._on[entity_id] = state.state == STATE_ON

    @callback
    def _handle(self, event: Event[EventStateChangedData]) -> None:
        was_active = self.active
        self._read(event.data["entity_id"])
        self._changed(was_active)

    @callback
    def _changed(self, was_active: bool) -> None:
        if was_active == self.active:
            return
        self._on_change()
        if was_active:
            self._hass.async_create_task(self._on_resume(), "cozynomics_schedules_resume")
