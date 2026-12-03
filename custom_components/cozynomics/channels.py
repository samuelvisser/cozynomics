"""Heat channels: one heat source working in one direction.

Everything CozyNomics knows about cost is counted per channel: the gas a
room's radiator burns to heat it, the electricity its AC uses to heat it,
the electricity the same AC uses to cool it. Each channel has a fuel (with a
price and a unit) and, per room, a meter (meters.py), a measured warmth per
unit of fuel (heat_yield.py) and so a price per degree-hour (cost.py).

Adding a heat source or a direction is adding a `Channel` to `CHANNELS`.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .const import DIRECTION_COOL, DIRECTION_HEAT, SOURCE_AC, SOURCE_BOILER, SOURCE_HEATER

FUEL_GAS = "gas"
FUEL_ELECTRICITY = "electricity"
FUEL_UNITS = {FUEL_GAS: "m³", FUEL_ELECTRICITY: "kWh"}

# Natural gas in the Netherlands (Groningen equivalent, 35.17 MJ/m³).
GAS_KWH_PER_M3 = 9.77
# The house the starting estimates assume: it loses this many kW of heat
# per degree it is kept above (or below) the outside.
DEFAULT_HEAT_LOSS_KW_PER_K = 0.2


@dataclass(frozen=True, slots=True)
class Channel:
    """One heat source in one direction.

    `efficiency` is the textbook guess of kWh of heat moved per kWh of fuel
    energy (a boiler's efficiency, an AC's COP). It only sets the starting
    estimate (`default_start`) until the house's own meters have measured
    the channel.
    """

    source: str
    direction: str
    fuel: str
    efficiency: float
    label: str

    @property
    def key(self) -> str:
        return f"{self.source}_{self.direction}"

    @property
    def unit(self) -> str:
        return FUEL_UNITS[self.fuel]

    @property
    def option(self) -> str:
        """The general option holding this channel's starting estimate."""
        return f"warmth_start_{self.key}"

    @property
    def default_start(self) -> float:
        """Degree-hours of the whole house per unit of fuel, by the textbook."""
        kwh = GAS_KWH_PER_M3 if self.fuel == FUEL_GAS else 1.0
        return round(kwh * self.efficiency / DEFAULT_HEAT_LOSS_KW_PER_K, 1)


CHANNELS: tuple[Channel, ...] = (
    Channel(SOURCE_BOILER, DIRECTION_HEAT, FUEL_GAS, 0.9, "Radiator heating"),
    Channel(SOURCE_AC, DIRECTION_HEAT, FUEL_ELECTRICITY, 3.0, "AC heating"),
    Channel(SOURCE_AC, DIRECTION_COOL, FUEL_ELECTRICITY, 3.0, "AC cooling"),
    Channel(SOURCE_HEATER, DIRECTION_HEAT, FUEL_ELECTRICITY, 1.0, "Electric heater"),
)
BY_KEY: dict[str, Channel] = {c.key: c for c in CHANNELS}


def channel(source: str, direction: str = DIRECTION_HEAT) -> Channel | None:
    return BY_KEY.get(f"{source}_{direction}")


def starts(general: Mapping[str, Any]) -> dict[str, float]:
    """Each channel's starting estimate (whole-house degree-hours per unit
    of fuel), from the general options."""
    result: dict[str, float] = {}
    for c in CHANNELS:
        try:
            value = float(general.get(c.option) or 0)
        except (TypeError, ValueError):
            value = 0.0
        result[c.key] = value if value > 0 else c.default_start
    return result


def room_channels(room: Mapping[str, Any], groups: Mapping[str, Mapping[str, Any]]) -> list[Channel]:
    """The channels that can heat or cool a room, from its devices.

    `groups` maps each AC unit id the room has to its compressor group,
    which says whether the AC can heat and cool.
    """
    found: list[Channel] = []
    if room.get("radiator_entities") or room.get("manual_radiator"):
        found.append(BY_KEY[f"{SOURCE_BOILER}_{DIRECTION_HEAT}"])
    unit_groups = [groups[u] for u in room.get("ac_unit_ids", []) if u in groups]
    if not unit_groups and (room.get("ac_unit_ids") or room.get("ac_entities")):
        unit_groups = [{}]  # no group known: an AC heats and cools
    if any(g.get("can_heat", True) for g in unit_groups):
        found.append(BY_KEY[f"{SOURCE_AC}_{DIRECTION_HEAT}"])
    if any(g.get("can_cool", True) for g in unit_groups):
        found.append(BY_KEY[f"{SOURCE_AC}_{DIRECTION_COOL}"])
    if room.get("heater_entities"):
        found.append(BY_KEY[f"{SOURCE_HEATER}_{DIRECTION_HEAT}"])
    return found


def unit_groups(config: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    """Every AC unit id to its compressor group."""
    groups = {g["id"]: g for g in config.get("compressor_groups", [])}
    return {
        u["id"]: groups[u["group_id"]]
        for u in config.get("ac_units", [])
        if u.get("group_id") in groups
    }


def meter_entity_id(domain: str, room_id: str, c: Channel) -> str:
    """The entity id of a room's meter for one channel (meters.py)."""
    what = "gas" if c.fuel == FUEL_GAS else "energy"
    return f"sensor.{domain}_{room_id}_{c.key}_{what}"
