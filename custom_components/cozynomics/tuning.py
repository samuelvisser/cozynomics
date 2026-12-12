"""How CozyNomics weighs cost against comfort: the economic settings.

Hardware (rooms, the boiler, outdoor units) is set up in Home Assistant's own
settings. How CozyNomics trades money for comfort is tuned on the CozyNomics
page in the sidebar instead, where each change is previewed on the coming
day's projected cost before it is saved (`projection.simulate`).

Every setting is one `TuningSetting`: the page draws its slider from the
definition, so adding a setting is adding one entry to `SETTINGS` and using
its value where CozyNomics decides. Values are stored by CozyNomics itself.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import DOMAIN

_STORAGE_KEY = f"{DOMAIN}.tuning"
_STORAGE_VERSION = 1


@dataclass(frozen=True, slots=True)
class TuningSetting:
    """One economic setting, as the page shows it."""

    key: str
    label: str
    description: str
    default: float
    minimum: float
    maximum: float
    step: float
    unit: str
    # Whether a room can have its own value; empty follows the house.
    per_room: bool = False


# Preferences, not thresholds: each one says what something is worth to the
# person, and CozyNomics keeps deciding from the prices and measurements of
# the moment (cost.py).
SETTINGS: tuple[TuningSetting, ...] = (
    TuningSetting(
        key="radiator_value",
        label="Radiator warmth is worth",
        description=(
            "How much more you'd pay to make the radiator a main source of "
            "warmth: it lingers, it's quiet, it doesn't blow. While the AC is the "
            "cheaper heat, the radiator joins in as long as gas heat costs no "
            "more than this (plus the mixing range below) over AC heat, opening "
            "wider the closer the prices are: 40 % with a 15 % range lets it join "
            "while gas heat costs up to 155 % of AC heat. 0 % leaves it to the "
            "mixing range."
        ),
        default=0.0,
        minimum=0.0,
        maximum=200.0,
        step=5.0,
        unit="%",
        per_room=True,
    ),
    TuningSetting(
        key="radiator_mix_band",
        label="Mix in the radiator while prices are within",
        description=(
            "When gas heat costs only a little more than AC heat, the radiator "
            "helps the AC a bit: fully open at equal prices, closing as the gap "
            "grows to this. It costs at most this much more on the warmth the "
            "radiator gives. 0 % never mixes: the cheaper source heats alone."
        ),
        default=10.0,
        minimum=0.0,
        maximum=50.0,
        step=5.0,
        unit="%",
        per_room=True,
    ),
    TuningSetting(
        key="min_opening_margin",
        label="Round up to the smallest opening from",
        description=(
            "A radiator opened less than its smallest useful opening (set per "
            "room in Home Assistant, 20 % by default) adds little warmth. When "
            "the radiator would open up to this much less than that, it opens "
            "to the smallest opening anyway; further below, it stays shut."
        ),
        default=10.0,
        minimum=0.0,
        maximum=50.0,
        step=5.0,
        unit="%",
    ),
)

BY_KEY = {s.key: s for s in SETTINGS}


def defaults() -> dict[str, float]:
    return {s.key: s.default for s in SETTINGS}


def validate(values: dict[str, Any], base: dict[str, float] | None = None) -> dict[str, float]:
    """`base` (the defaults) with `values` laid over it: known keys only,
    numbers only, each held within its setting's range."""
    result = dict(base or defaults())
    for key, raw in values.items():
        if (clean := _clean(key, raw)) is not None:
            result[key] = clean
    return result


def _clean(key: str, raw: Any) -> float | None:
    setting = BY_KEY.get(key)
    if setting is None:
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    return min(setting.maximum, max(setting.minimum, value))


def validate_rooms(
    rooms: dict[str, Any], base: dict[str, dict[str, float]] | None = None
) -> dict[str, dict[str, float]]:
    """Per-room values over `base`: only per-room settings; None (or an
    unreadable value) removes the room's own value, so it follows the house."""
    result = {room: dict(values) for room, values in (base or {}).items()}
    for room_id, values in rooms.items():
        if not isinstance(values, dict):
            continue
        own = result.setdefault(str(room_id), {})
        for key, raw in values.items():
            if not (setting := BY_KEY.get(key)) or not setting.per_room:
                continue
            clean = None if raw is None else _clean(key, raw)
            if clean is None:
                own.pop(key, None)
            else:
                own[key] = clean
    return {room: values for room, values in result.items() if values}


def definitions() -> list[dict[str, Any]]:
    return [asdict(s) for s in SETTINGS]


class Tuning:
    """The current values, house-wide and per room, kept across restarts."""

    def __init__(self, hass: HomeAssistant) -> None:
        self._store: Store[dict[str, Any]] = Store(hass, _STORAGE_VERSION, _STORAGE_KEY)
        self.values = defaults()
        self.rooms: dict[str, dict[str, float]] = {}

    def as_dict(self) -> dict[str, Any]:
        return {"house": dict(self.values), "rooms": {r: dict(v) for r, v in self.rooms.items()}}

    async def async_load(self) -> None:
        stored = await self._store.async_load() or {}
        self.values = validate(stored.get("house") or {})
        self.rooms = validate_rooms(stored.get("rooms") or {})

    async def async_save(
        self, values: dict[str, Any] | None = None, rooms: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        self.values = validate(values or {}, self.values)
        self.rooms = validate_rooms(rooms or {}, self.rooms)
        await self._store.async_save(self.as_dict())
        return self.as_dict()

    async def async_reset(self) -> dict[str, Any]:
        self.values, self.rooms = defaults(), {}
        await self._store.async_save(self.as_dict())
        return self.as_dict()

    def value(self, key: str, room_id: str | None = None) -> float:
        """A room's own value, else the house's."""
        if room_id is not None and key in self.rooms.get(room_id, {}):
            return self.rooms[room_id][key]
        return self.values.get(key, BY_KEY[key].default)

    def __getitem__(self, key: str) -> float:
        return self.value(key)


def resolve(tuning: dict[str, Any], key: str, room_id: str | None = None) -> float:
    """`Tuning.value` for a plain {house, rooms} dict (a preview)."""
    own = (tuning.get("rooms") or {}).get(room_id or "", {})
    if key in own:
        return own[key]
    return (tuning.get("house") or {}).get(key, BY_KEY[key].default)
