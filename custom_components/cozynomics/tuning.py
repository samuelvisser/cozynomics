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


# Preferences, not thresholds: each one says what something is worth to the
# person, and CozyNomics keeps deciding from the prices and measurements of
# the moment (cost.py).
SETTINGS: tuple[TuningSetting, ...] = (
    TuningSetting(
        key="radiator_value",
        label="Radiator warmth is worth more",
        description=(
            "How much more a unit of radiator warmth is worth to you than the "
            "same warmth from the AC: it lingers, it's quiet, it doesn't blow. "
            "CozyNomics weighs gas at its price minus this, so the radiator "
            "helps the AC more, and takes over sooner, the more you value it. "
            "0 % is pure cost."
        ),
        default=25.0,
        minimum=0.0,
        maximum=100.0,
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
        setting = BY_KEY.get(key)
        if setting is None:
            continue
        try:
            value = float(raw)
        except (TypeError, ValueError):
            continue
        result[key] = min(setting.maximum, max(setting.minimum, value))
    return result


def definitions() -> list[dict[str, Any]]:
    return [asdict(s) for s in SETTINGS]


class Tuning:
    """The current values, kept across restarts."""

    def __init__(self, hass: HomeAssistant) -> None:
        self._store: Store[dict[str, Any]] = Store(hass, _STORAGE_VERSION, _STORAGE_KEY)
        self.values = defaults()

    async def async_load(self) -> None:
        stored = await self._store.async_load() or {}
        self.values = validate(stored)

    async def async_save(self, values: dict[str, Any]) -> dict[str, float]:
        self.values = validate(values, self.values)
        await self._store.async_save(self.values)
        return self.values

    async def async_reset(self) -> dict[str, float]:
        self.values = defaults()
        await self._store.async_save(self.values)
        return self.values

    def __getitem__(self, key: str) -> float:
        return self.values.get(key, BY_KEY[key].default)
