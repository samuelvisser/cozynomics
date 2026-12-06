"""A physical thermostat linked to a room's virtual thermostat.

The end state of a CozyNomics house is a thermostat on the wall of every
room. Until a room has one, CozyNomics creates a virtual thermostat for it
(climate.py). A room can also link a physical thermostat to that virtual one,
so the two act as one:

- The room's setpoint (from a schedule, the Home app or a dashboard) is shown
  on the physical thermostat.
- A person turning the physical thermostat to a new setpoint sets the room.
- Only setpoints are shared, never the mode. Switching the room off leaves the
  physical thermostat in its own mode and puts it at the house's standby
  temperature, so it doesn't heat the room on its own. Switching the physical
  thermostat off changes nothing in the room: whatever that means for the
  device (a Plugwise Emma switched off stops the boiler) still holds.
- If Home Assistant goes down, the physical thermostat keeps the last
  setpoint and, if it can drive heat itself (an Emma fires the boiler), keeps
  the room at it.

`ThermostatLink` holds the device side of this: what to send and how to read
it. The virtual thermostat decides when (climate.py).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from homeassistant.components.climate import ClimateEntityFeature
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant, State

from .decision import float_attr
from .drivers import fit_to_device
from .const import DIRECTION_COOL, DIRECTION_HEAT
from .overrides import OWN_COMMANDS

# Setpoints closer than this are the same (devices round to their step).
_SAME = 0.05


def _close(a: float | None, b: float | None) -> bool:
    if a is None or b is None:
        return a is b
    return abs(a - b) < _SAME


@dataclass(frozen=True)
class Setpoints:
    """A thermostat's setpoints: the heating one (or its only one), and the
    cooling one when it has a range."""

    heat: float | None
    cool: float | None = None

    def same_as(self, other: Setpoints | None) -> bool:
        return other is not None and _close(self.heat, other.heat) and _close(self.cool, other.cool)


def _as_float(value: Any) -> float | None:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def available(state: State | None) -> bool:
    return state is not None and state.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN)


class ThermostatLink:
    """One physical thermostat, as a room's virtual thermostat drives it."""

    def __init__(self, hass: HomeAssistant, entity_id: str) -> None:
        self.hass = hass
        self.entity_id = entity_id
        # What CozyNomics last sent, so the device reporting it back isn't
        # taken for a person's change.
        self._sent: Setpoints | None = None

    @property
    def state(self) -> State | None:
        return self.hass.states.get(self.entity_id)

    def ranged(self, state: State | None = None) -> bool:
        """Whether the device only takes a heating and a cooling setpoint (a
        Plugwise Emma in Zigbee2MQTT)."""
        state = state or self.state
        features = int(state.attributes.get("supported_features") or 0) if state else 0
        return bool(features & ClimateEntityFeature.TARGET_TEMPERATURE_RANGE) and not (
            features & ClimateEntityFeature.TARGET_TEMPERATURE
        )

    def read(self, state: State | None = None) -> Setpoints | None:
        """The device's setpoints, or None when it has none to show."""
        state = state or self.state
        if not available(state):
            return None
        if self.ranged(state):
            heat = _as_float(state.attributes.get("target_temp_low"))
            cool = _as_float(state.attributes.get("target_temp_high"))
            return Setpoints(heat, cool) if heat is not None else None
        heat = _as_float(state.attributes.get("temperature"))
        return Setpoints(heat) if heat is not None else None

    def is_echo(self, state: State) -> bool:
        """Whether a new state is CozyNomics' own doing: its context, or the
        setpoints it last sent."""
        if OWN_COMMANDS.is_own(state.context):
            return True
        return (shown := self.read(state)) is not None and shown.same_as(self._sent)

    def fitted(self, wanted: Setpoints) -> Setpoints:
        """`wanted` as the device can take it: its step and limits, and a
        cooling setpoint never below the heating one."""
        heat = (
            fit_to_device(self.hass, self.entity_id, wanted.heat, DIRECTION_HEAT)
            if wanted.heat is not None
            else None
        )
        if not self.ranged():
            return Setpoints(heat)
        cool = wanted.cool
        if cool is None:
            cool = float_attr(self.hass, self.entity_id, "target_temp_high")
        if cool is not None:
            cool = fit_to_device(self.hass, self.entity_id, cool, DIRECTION_COOL)
            if heat is not None and cool < heat:
                cool = heat
        return Setpoints(heat, cool)

    async def async_send(self, wanted: Setpoints) -> bool:
        """Put `wanted` on the device; False when it already shows it or
        can't be reached."""
        if not available(self.state) or wanted.heat is None:
            return False
        target = self.fitted(wanted)
        if target.same_as(self.read()):
            self._sent = target
            return False
        if self.ranged():
            data: dict[str, Any] = {"target_temp_low": target.heat, "target_temp_high": target.cool}
        else:
            data = {"temperature": target.heat}
        self._sent = target
        OWN_COMMANDS.expect(self.entity_id, target=target.heat)
        await self.hass.services.async_call(
            "climate",
            "set_temperature",
            {"entity_id": self.entity_id, **data},
            blocking=True,
            context=OWN_COMMANDS.context(),
        )
        return True
