"""Finding candidate entities so the user rarely has to type an entity ID.

Two jobs:
  * `async_energy_defaults` reads the Energy dashboard config to pre-fill the
    gas and electricity usage entities.
  * `build_suggestions` scores the entities that plausibly belong to a room and
    sorts them into the roles the coordinator cares about.

Both are best-effort. Nothing here is authoritative — the user always gets the
final say in the UI.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from homeassistant.const import ATTR_DEVICE_CLASS, ATTR_FRIENDLY_NAME, ATTR_UNIT_OF_MEASUREMENT
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from .const import VIRTUAL_THERMOSTAT_ID_PREFIX

_LOGGER = logging.getLogger(__name__)

_VIRTUAL_THERMOSTAT_PREFIX = f"climate.{VIRTUAL_THERMOSTAT_ID_PREFIX}"

# Roles a suggested entity can fill.
ROLE_THERMOSTAT = "thermostat"
ROLE_CURRENT_TEMP = "current_temp"
ROLE_WINDOW = "window"
ROLE_RADIATOR = "radiator"
ROLE_AC = "ac"
ROLE_POWER = "power"
ROLE_GAS = "gas"
ROLE_ENERGY = "energy"
ROLE_OUTSIDE_TEMP = "outside_temp"

# The boiler is house-wide rather than per-room, so these are only ever
# looked up via `boiler_suggestions` below, not `build_suggestions`.
ROLE_BOILER_CLIMATE = "boiler_climate"
ROLE_BOILER_FLAME = "boiler_flame"
ROLE_BOILER_WATER_TEMP = "boiler_water_temp"
ROLE_BOILER_RETURN_TEMP = "boiler_return_temp"
ROLE_BOILER_MODULATION = "boiler_modulation"
ROLE_BOILER_DHW = "boiler_dhw"
_BOILER_ROLES = {
    ROLE_BOILER_CLIMATE,
    ROLE_BOILER_FLAME,
    ROLE_BOILER_WATER_TEMP,
    ROLE_BOILER_RETURN_TEMP,
    ROLE_BOILER_MODULATION,
    ROLE_BOILER_DHW,
}

_TEMP_UNITS = {"°C", "°F", "C", "F", "K"}
_POWER_UNITS = {"W", "kW"}
_ENERGY_UNITS = {"Wh", "kWh", "MWh"}
_GAS_UNITS = {"m³", "m3", "ft³", "CCF", "MJ"}

_RADIATOR_HINTS = ("radiator", "trv", "valve", "thermostatic", "knob", "heater", "rad ")
_AC_HINTS = ("ac", "aircon", "air con", "airco", "split", "heat pump", "heatpump", "hvac", "climate")
_SETPOINT_HINTS = ("setpoint", "set point", "target", "thermostat", "desired", "wanted")
_OUTSIDE_HINTS = ("outside", "outdoor", "buiten", "external", "ambient", "weather")

# Boiler hints cover both a generic "central heating" appliance and the
# specific gear this integration ships targeting first (OpenTherm Gateway,
# Plugwise Emma/Anna) — new protocols just add their own hint words here.
_BOILER_HINTS = (
    "boiler", "cv-ketel", "cv ketel", "ketel", "central heating", "otgw",
    "opentherm", "gateway", "emma", "anna", "plugwise",
)
_FLAME_HINTS = ("flame", "burner", "firing")
_WATER_TEMP_HINTS = ("water temperature", "flow temp", "flow temperature", "supply temp", "boiler temp", "aanvoer")
_RETURN_TEMP_HINTS = ("return temp", "return temperature", "retour")
_MODULATION_HINTS = ("modulation", "modulatie")
_DHW_HINTS = ("hot water", "dhw", "domestic hot water", "tap water", "warm water")


def _slug_parts(text: str) -> set[str]:
    return {p for p in re.split(r"[^a-z0-9]+", text.lower()) if p}


def _name_of(hass: HomeAssistant, entity_id: str, entry: er.RegistryEntry | None) -> str:
    state = hass.states.get(entity_id)
    if state and state.attributes.get(ATTR_FRIENDLY_NAME):
        return str(state.attributes[ATTR_FRIENDLY_NAME])
    if entry:
        return entry.name or entry.original_name or entity_id
    return entity_id


def _attr(hass: HomeAssistant, entity_id: str, key: str) -> Any:
    state = hass.states.get(entity_id)
    return state.attributes.get(key) if state else None


def _entities_for_areas(hass: HomeAssistant, area_ids: list[str]) -> list[str]:
    """Every entity in the given areas, including via its device."""
    if not area_ids:
        return []
    ent_reg = er.async_get(hass)
    dev_reg = dr.async_get(hass)
    wanted = set(area_ids)
    found: list[str] = []
    for entry in ent_reg.entities.values():
        if entry.disabled_by is not None:
            continue
        area_id = entry.area_id
        if area_id is None and entry.device_id:
            device = dev_reg.async_get(entry.device_id)
            area_id = device.area_id if device else None
        if area_id in wanted:
            found.append(entry.entity_id)
    return found


def _entities_by_name(hass: HomeAssistant, room_name: str) -> list[str]:
    """Fallback when no areas are assigned: match the room name in id or name."""
    tokens = _slug_parts(room_name)
    if not tokens:
        return []
    ent_reg = er.async_get(hass)
    found: list[str] = []
    for state in hass.states.async_all():
        entity_id = state.entity_id
        entry = ent_reg.async_get(entity_id)
        if entry is not None and entry.disabled_by is not None:
            continue
        haystack = _slug_parts(entity_id) | _slug_parts(
            str(state.attributes.get(ATTR_FRIENDLY_NAME, ""))
        )
        if tokens & haystack:
            found.append(entity_id)
    return found


def _classify(hass: HomeAssistant, entity_id: str) -> list[tuple[str, int, str]]:
    """Return (role, score, reason) for every role this entity could fill."""
    domain = entity_id.split(".", 1)[0]
    device_class = _attr(hass, entity_id, ATTR_DEVICE_CLASS)
    unit = _attr(hass, entity_id, ATTR_UNIT_OF_MEASUREMENT)
    name_l = f"{entity_id} {_attr(hass, entity_id, ATTR_FRIENDLY_NAME) or ''}".lower()
    hits: list[tuple[str, int, str]] = []

    def hint(hints: tuple[str, ...]) -> bool:
        return any(h in name_l for h in hints)

    # --- Where the user sets the temperature they want -------------------
    if domain in ("number", "input_number"):
        if device_class == "temperature" or unit in _TEMP_UNITS:
            score = 80 if hint(_SETPOINT_HINTS) else 55
            hits.append((ROLE_THERMOSTAT, score, "Temperature input"))
    if domain == "climate":
        hits.append((ROLE_THERMOSTAT, 60, "Climate entity with a target temperature"))

    # --- What the room actually measures ---------------------------------
    if domain == "sensor" and (device_class == "temperature" or unit in _TEMP_UNITS):
        outside = hint(_OUTSIDE_HINTS)
        hits.append(
            (ROLE_CURRENT_TEMP, 45 if outside else 90, "Temperature sensor")
        )
        if outside:
            hits.append((ROLE_OUTSIDE_TEMP, 90, "Reads outdoor temperature"))
    if domain == "climate":
        hits.append((ROLE_CURRENT_TEMP, 40, "Climate entity reports current temperature"))

    # --- Windows ----------------------------------------------------------
    if domain == "binary_sensor":
        if device_class in ("window", "door", "opening", "garage_door"):
            score = 95 if device_class == "window" else 60
            hits.append((ROLE_WINDOW, score, f"Opening sensor ({device_class})"))
        elif "window" in name_l or "raam" in name_l:
            hits.append((ROLE_WINDOW, 70, "Name mentions a window"))
    if domain == "cover" and device_class in ("window", "door"):
        hits.append((ROLE_WINDOW, 50, "Cover reports open/closed"))

    # --- Radiators / TRVs -------------------------------------------------
    if domain in ("climate", "valve", "number", "switch"):
        if hint(_RADIATOR_HINTS):
            hits.append((ROLE_RADIATOR, 85, "Name suggests a radiator or valve"))
        elif domain == "climate":
            hvac_modes = _attr(hass, entity_id, "hvac_modes") or []
            if "heat" in hvac_modes and "cool" not in hvac_modes:
                hits.append((ROLE_RADIATOR, 65, "Heat-only climate entity"))

    # --- AC ---------------------------------------------------------------
    if domain == "climate":
        hvac_modes = _attr(hass, entity_id, "hvac_modes") or []
        if "cool" in hvac_modes:
            hits.append((ROLE_AC, 90, "Climate entity that can cool"))
        elif hint(_AC_HINTS):
            hits.append((ROLE_AC, 70, "Name suggests an AC unit"))

    # --- Metering ---------------------------------------------------------
    if domain == "sensor":
        if device_class == "power" or unit in _POWER_UNITS:
            hits.append((ROLE_POWER, 90, "Power sensor"))
        if device_class == "energy" or unit in _ENERGY_UNITS:
            hits.append((ROLE_ENERGY, 85, "Energy meter"))
        if device_class == "gas" or unit in _GAS_UNITS:
            hits.append((ROLE_GAS, 90, "Gas meter"))

    # --- Boiler -------------------------------------------------------
    # House-wide, so these only ever get looked at via boiler_suggestions.
    if domain == "climate":
        if hint(_BOILER_HINTS):
            hits.append((ROLE_BOILER_CLIMATE, 90, "Name suggests a boiler or CH controller"))
        elif "heat" in hvac_modes and "cool" not in hvac_modes:
            hits.append((ROLE_BOILER_CLIMATE, 40, "Heat-only climate entity"))
    if domain == "switch" and hint(_BOILER_HINTS):
        hits.append((ROLE_BOILER_CLIMATE, 60, "Switch named like a boiler"))

    if domain == "binary_sensor" and (
        hint(_FLAME_HINTS) or (device_class == "heat" and hint(_BOILER_HINTS))
    ):
        hits.append((ROLE_BOILER_FLAME, 85, "Reports whether the burner is firing"))

    if domain == "sensor" and (device_class == "temperature" or unit in _TEMP_UNITS):
        if hint(_RETURN_TEMP_HINTS):
            hits.append((ROLE_BOILER_RETURN_TEMP, 85, "Name suggests return water temperature"))
        elif hint(_WATER_TEMP_HINTS) or (hint(_BOILER_HINTS) and "temp" in name_l):
            hits.append((ROLE_BOILER_WATER_TEMP, 80, "Name suggests boiler flow temperature"))

    if domain == "sensor" and unit == "%" and hint(_MODULATION_HINTS):
        hits.append((ROLE_BOILER_MODULATION, 85, "Reports burner modulation"))

    if domain == "water_heater":
        score = 90 if hint(_DHW_HINTS) or hint(_BOILER_HINTS) else 60
        hits.append((ROLE_BOILER_DHW, score, "Water heater entity"))

    return hits


def build_suggestions(
    hass: HomeAssistant, room_name: str, area_ids: list[str]
) -> dict[str, list[dict]]:
    """Group candidate entities for a room by the role they could fill."""
    if area_ids:
        candidates = _entities_for_areas(hass, area_ids)
        basis = "areas"
    else:
        candidates = _entities_by_name(hass, room_name)
        basis = "name"

    ent_reg = er.async_get(hass)
    buckets: dict[str, list[dict]] = {}

    for entity_id in sorted(set(candidates)):
        # CozyNomics' own generated thermostats aren't a suggestion for
        # anything — they're the thing being generated, not a candidate for it.
        if entity_id.startswith(_VIRTUAL_THERMOSTAT_PREFIX):
            continue
        entry = ent_reg.async_get(entity_id)
        for role, score, reason in _classify(hass, entity_id):
            buckets.setdefault(role, []).append(
                {
                    "entity_id": entity_id,
                    "name": _name_of(hass, entity_id, entry),
                    "score": score,
                    "reason": reason,
                }
            )

    for items in buckets.values():
        items.sort(key=lambda i: (-i["score"], i["name"].lower()))

    buckets["_basis"] = basis  # type: ignore[assignment]
    buckets["_count"] = len(set(candidates))  # type: ignore[assignment]
    return buckets


def boiler_suggestions(hass: HomeAssistant) -> dict[str, list[dict]]:
    """Candidate entities for the boiler, scanned house-wide.

    Unlike a room, the boiler isn't tied to any particular area or name, so
    (unlike `build_suggestions`) this always looks at every entity rather
    than restricting by area/name first.
    """
    ent_reg = er.async_get(hass)
    buckets: dict[str, list[dict]] = {}

    for state in hass.states.async_all():
        entity_id = state.entity_id
        if entity_id.startswith(_VIRTUAL_THERMOSTAT_PREFIX):
            continue
        entry = ent_reg.async_get(entity_id)
        if entry is not None and entry.disabled_by is not None:
            continue
        for role, score, reason in _classify(hass, entity_id):
            if role not in _BOILER_ROLES:
                continue
            buckets.setdefault(role, []).append(
                {
                    "entity_id": entity_id,
                    "name": _name_of(hass, entity_id, entry),
                    "score": score,
                    "reason": reason,
                }
            )

    for items in buckets.values():
        items.sort(key=lambda i: (-i["score"], i["name"].lower()))

    return buckets


async def async_energy_defaults(hass: HomeAssistant) -> dict[str, Any]:
    """Read the Energy dashboard config for gas and electricity statistics.

    Returns entity ids where the configured statistic happens to be an entity
    (the common case). External statistics are reported but can't be used as a
    state source, so the UI will ask the user to pick something else.

    The grid source has been stored two different ways across Home Assistant
    versions: older cores nest import/export under `flow_from`/`flow_to` lists
    (to support multiple tariffs), while current cores keep a single set of
    fields directly on the source (matching the "Configure grid connection"
    dialog, which also lets the user set a plain static price instead of a
    price entity). Both shapes are handled so detection doesn't silently break
    when the schema changes again.
    """
    result: dict[str, Any] = {
        "available": False,
        "gas": [],
        "electricity": [],
        "gas_cost": [],
        "electricity_cost": [],
        "gas_price_entity": [],
        "electricity_price_entity": [],
        "gas_static_price": None,
        "electricity_static_price": None,
    }
    try:
        from homeassistant.components.energy.data import async_get_manager
    except ImportError:
        return result

    try:
        manager = await async_get_manager(hass)
    except Exception:  # noqa: BLE001 - energy may simply not be configured
        _LOGGER.debug("Energy manager unavailable", exc_info=True)
        return result

    data = getattr(manager, "data", None)
    if not data:
        return result

    result["available"] = True

    def add(bucket: str, stat_id: Any) -> None:
        if isinstance(stat_id, str) and "." in stat_id and ":" not in stat_id:
            if stat_id not in result[bucket]:
                result[bucket].append(stat_id)

    def add_static_price(bucket: str, value: Any) -> None:
        if result[bucket] is None and isinstance(value, (int, float)):
            result[bucket] = value

    def add_flow(usage_bucket: str, cost_bucket: str, price_bucket: str, static_bucket: str, flow: dict) -> None:
        add(usage_bucket, flow.get("stat_energy_from"))
        add(cost_bucket, flow.get("stat_cost"))
        add(price_bucket, flow.get("entity_energy_price"))
        add_static_price(static_bucket, flow.get("number_energy_price"))

    for source in data.get("energy_sources", []):
        stype = source.get("type")
        if stype == "gas":
            add_flow("gas", "gas_cost", "gas_price_entity", "gas_static_price", source)
        elif stype == "grid":
            flows_from = source.get("flow_from")
            if isinstance(flows_from, list) and flows_from:
                # Older, multi-tariff schema.
                for flow in flows_from:
                    add_flow(
                        "electricity",
                        "electricity_cost",
                        "electricity_price_entity",
                        "electricity_static_price",
                        flow,
                    )
            else:
                # Current schema: a single connection with the fields directly
                # on the source itself.
                add_flow(
                    "electricity",
                    "electricity_cost",
                    "electricity_price_entity",
                    "electricity_static_price",
                    source,
                )

    return result


def area_list(hass: HomeAssistant) -> list[dict]:
    """All HA areas, with their floor, for the room composer."""
    area_reg = ar.async_get(hass)
    out = []
    for area in area_reg.async_list_areas():
        out.append(
            {
                "area_id": area.id,
                "name": area.name,
                "floor_id": getattr(area, "floor_id", None),
            }
        )
    out.sort(key=lambda a: a["name"].lower())
    return out


def person_list(hass: HomeAssistant) -> list[dict]:
    """Every `person` entity, for the notification preferences picker.

    `has_user_id` flags people with no linked HA user — CozyNomics can never
    resolve those to a device to notify, only ever the persistent-notification
    fallback, which is worth surfacing in the UI rather than a silent no-op.
    """
    out = []
    for state in hass.states.async_all("person"):
        out.append(
            {
                "entity_id": state.entity_id,
                "name": state.attributes.get(ATTR_FRIENDLY_NAME) or state.entity_id,
                "has_user_id": bool(state.attributes.get("user_id")),
            }
        )
    out.sort(key=lambda p: p["name"].lower())
    return out


def entity_index(hass: HomeAssistant) -> list[dict]:
    """A lightweight index of every entity, for manual entity pickers."""
    ent_reg = er.async_get(hass)
    out = []
    for state in hass.states.async_all():
        entry = ent_reg.async_get(state.entity_id)
        if entry is not None and entry.disabled_by is not None:
            continue
        out.append(
            {
                "entity_id": state.entity_id,
                "name": _name_of(hass, state.entity_id, entry),
                "domain": state.entity_id.split(".", 1)[0],
                "device_class": state.attributes.get(ATTR_DEVICE_CLASS),
                "unit": state.attributes.get(ATTR_UNIT_OF_MEASUREMENT),
            }
        )
    out.sort(key=lambda e: e["entity_id"])
    return out
