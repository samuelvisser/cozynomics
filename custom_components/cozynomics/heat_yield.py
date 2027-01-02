"""What each heat source really delivers per unit of fuel, room by room.

CozyNomics doesn't take a boiler's efficiency or an AC's COP from a label.
It measures how much warmth each heat channel (channels.py) bought each
room, from the room's own meters (meters.py) and temperatures:

    room degree-hours that day ≈ Σ a × fuel of each of its channels
                                + Σ k × degree-hours of each neighbour
                                + c                (sun, people, appliances)

A *degree-hour* is one hour of a room being one degree warmer than the
outside (for cooling: cooler). The heat a room needs follows it, whichever
source supplies the heat, so `a` says how much warmth one m³ of gas or one
kWh of electricity actually bought this room: the boiler's real efficiency,
the AC's real COP at the weather it ran in, the radiator's size, pipes that
lose heat in the walls. Rooms warm each other: `k` is how much of a
neighbouring room's warmth comes through the wall (or the open stairwell),
learned per pair. A sensor that reads a constant bit low or high ends up in
`c`, not in `a` or `k`.

Whole days are compared, not hours: water in the radiators keeps heating
long after the boiler stops, and a room stores heat in its walls.

Every value starts from a textbook estimate (channels.py, settable in the
options), worth some days of measurement that fade out over the learning
period (`backfill.estimates`): new installs weigh their sources from day
one, and the fit can always answer, closest to the estimate where the data
can't tell (sources always used together). The house's figures are the
rooms', weighted by volume (`HeatYield`).
"""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .backfill import WARMTH_ESTIMATE
from .channels import BY_KEY, meter_entity_id, room_channels, starts, unit_groups
from .const import (
    CONNECTION_BESIDE,
    DIRECTION_COOL,
    DIRECTION_HEAT,
    DOMAIN,
    NEIGHBOUR_OPTIONS,
    SOURCE_AC,
    SOURCE_BOILER,
)
from .history import TrustPolicy, async_series
from .samples import HourlyReader, Sample, SeriesRequest, Statistic

_LOGGER = logging.getLogger(__name__)

# How far back the fit looks.
LOOKBACK = timedelta(days=120)
# A day needs this many hours of every series to count.
MIN_HOURS = 20
# Heating days: colder than this outside (mean, °C), and the room this much
# warmer than outside (mean, °C).
MAX_OUTSIDE = 15.0
MIN_DIFFERENCE = 3.0
# Cooling days: at least this warm outside (mean, °C).
MIN_COOL_OUTSIDE = 18.0
# How many days of a channel's use make its measurement trusted on its own
# (the starting estimate is gone by then).
ENOUGH_DAYS = 30.0
# Even fully learned, an estimate keeps this many days' worth, so the fit
# always has an answer.
FLOOR_DAYS = 0.05
# A typical day's degree-hours: sizes one day's worth of an estimate.
TYPICAL_DEGREE_HOURS = 300.0
# How a neighbour is connected, by the room setting that names it, and how
# much of the room's warmth it is assumed to give before measuring. Rooms
# beside each other (a wall, a door, an open stairwell) share
# `NEIGHBOUR_SHARE` between them; a floor or ceiling is assumed to pass
# very little. Measuring decides in the end either way.
NEIGHBOUR_SHARE = 0.3
FLOOR_CEILING_SHARE = 0.02
# A room keeps at least this much of its warmth to itself.
MIN_OWN = 0.05
# Reasons, for the overview page.
REASON_NO_DAYS = "no heating days measured yet"

# How many recent days the overview page shows.
RECENT_DAYS = 14
# Neighbour name for "the rest of the house", when a room names none.
REST = "_rest"
DIRECTIONS = (DIRECTION_HEAT, DIRECTION_COOL)


# -- What to measure ------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ChannelInput:
    """One of a room's meters, and its backfill."""

    key: str
    request: SeriesRequest


@dataclass(frozen=True, slots=True)
class Neighbour:
    """A neighbouring room (or the rest of the house): its temperature
    sensors and how much each counts (its volume)."""

    name: str
    members: tuple[tuple[str, float], ...]
    connection: str = CONNECTION_BESIDE


@dataclass(frozen=True, slots=True)
class RoomInputs:
    room_id: str
    temperature: str | None
    volume: float
    channels: tuple[ChannelInput, ...]
    neighbours: tuple[Neighbour, ...]

    def keys(self, direction: str) -> list[str]:
        return [c.key for c in self.channels if BY_KEY[c.key].direction == direction]


@dataclass(frozen=True, slots=True)
class HeatInputs:
    """Everything the fit reads, from the CozyNomics configuration."""

    outdoor: SeriesRequest | None
    rooms: tuple[RoomInputs, ...]
    # Each channel's starting estimate, in whole-house degree-hours per unit.
    starts: Mapping[str, float]
    # The volume the starting estimates are for: the rooms, plus radiators
    # elsewhere.
    house_volume: float
    # Temperature entities a device shifts on purpose, each with the entity
    # holding that shift, taken off their history (thermostat_hold.py).
    shifted: Mapping[str, str] = field(default_factory=dict)

    def prior(self, room: RoomInputs, direction: str) -> RoomFit:
        """What the room's fit assumes before measuring."""
        coupling = prior_coupling(room.neighbours)
        own = 1.0 - sum(coupling.values())
        scale = self.house_volume / max(room.volume, 1e-6) * own
        return RoomFit(
            direction=direction,
            per_unit={key: self.starts[key] * scale for key in room.keys(direction)},
            coupling=coupling,
            free=0.0,
        )


def prior_coupling(neighbours: tuple[Neighbour, ...]) -> dict[str, float]:
    """The share of each neighbour's warmth assumed to reach a room before
    measuring, by how it is connected."""
    beside = [n for n in neighbours if n.connection == CONNECTION_BESIDE]
    coupling: dict[str, float] = {}
    for n in neighbours:
        if n.connection == CONNECTION_BESIDE:
            coupling[n.name] = NEIGHBOUR_SHARE / len(beside)
        else:
            coupling[n.name] = FLOOR_CEILING_SHARE
    return coupling


def _channel_request(domain: str, room: Mapping[str, Any], key: str, general: Mapping[str, Any]) -> SeriesRequest:
    c = BY_KEY[key]
    entity_id = meter_entity_id(domain, room["id"], c)
    if c.source == SOURCE_AC and (older := room.get("ac_energy_history_entity")):
        return SeriesRequest(entity_id, Statistic.CHANGE, substitutes=(older,))
    if c.source == SOURCE_BOILER:
        history = room.get("radiator_history")
        if history == "off":
            return SeriesRequest(entity_id, Statistic.CHANGE, assumed=0.0)
        gas = general.get("gas_heating_entity") or general.get("gas_usage_entity")
        if history == "on" and gas:
            share = float(room.get("_gas_share") or 0.0)
            return SeriesRequest(entity_id, Statistic.CHANGE, substitutes=(gas,), substitute_scale=share)
    return SeriesRequest(entity_id, Statistic.CHANGE)


def heat_inputs(
    config: Mapping[str, Any], domain: str = DOMAIN, *, measuring: bool = True
) -> HeatInputs | None:
    """What to measure, for every room (one without a temperature sensor
    stays on its estimates): None without an outside temperature or any
    room temperature. Not `measuring` (the starting estimates only), no
    sensor is needed."""
    general = config.get("general", {})
    outdoor = general.get("outside_temp_entity") or general.get("weather_entity")
    if measuring and not outdoor:
        return None
    substitutes = tuple(e for e in (general.get("weather_entity"),) if e and e != outdoor)
    rooms = list(config.get("rooms", []))
    if not rooms or (measuring and not any(r.get("current_temp_entity") for r in rooms)):
        return None
    volumes = {r["id"]: float(r.get("volume") or 1.0) for r in rooms}
    radiator_rooms = [r for r in rooms if r.get("radiator_history") == "on"]
    radiator_volume = sum(volumes[r["id"]] for r in radiator_rooms)
    other = float(config.get("boiler", {}).get("other_radiator_volume") or 0.0)
    groups = unit_groups(config)
    built: list[RoomInputs] = []
    for room in rooms:
        own = dict(room)
        if radiator_volume:
            own["_gas_share"] = volumes[room["id"]] / (radiator_volume + other)
        channels = tuple(
            ChannelInput(c.key, _channel_request(domain, own, c.key, general))
            for c in room_channels(room, groups)
        )
        others = {r["id"]: r for r in rooms if r["id"] != room["id"]}
        named: dict[str, str] = {}
        for option, connection in NEIGHBOUR_OPTIONS.items():
            for n in room.get(option) or []:
                if n in others:
                    named.setdefault(n, connection)
        if named:
            neighbours = tuple(
                Neighbour(n, ((others[n].get("current_temp_entity"), volumes[n]),), connection)
                for n, connection in named.items()
            )
        elif others:
            neighbours = (
                Neighbour(REST, tuple((r.get("current_temp_entity"), volumes[i]) for i, r in others.items())),
            )
        else:
            neighbours = ()
        built.append(
            RoomInputs(room["id"], room.get("current_temp_entity"), volumes[room["id"]], channels, neighbours)
        )
    return HeatInputs(
        outdoor=SeriesRequest(outdoor, substitutes=substitutes) if outdoor else None,
        rooms=tuple(built),
        starts=starts(general),
        house_volume=sum(volumes.values()) + other,
    )


# -- From hours to days -----------------------------------------------------------


@dataclass(slots=True)
class RoomDay:
    """One day of one room. `warmth` and each neighbour's are degree-hours
    above outside (negative: below); `fuel` per channel key."""

    hours: int = 0
    warmth: float = 0.0
    outside: float = 0.0
    inside: float = 0.0
    neighbours: dict[str, float] = field(default_factory=lambda: defaultdict(float))
    fuel: dict[str, float] = field(default_factory=lambda: defaultdict(float))
    weight: float = 1.0
    trusted: bool = True


def _by_hour(samples: Sequence[Sample]) -> dict[datetime, Sample]:
    return {s.start: s for s in samples}


def _local_day(hour: datetime) -> date:
    return dt_util.as_local(hour).date()


def room_days(
    room: RoomInputs,
    temperatures: Mapping[str, Sequence[Sample]],
    outdoor: Sequence[Sample],
    meters: Mapping[str, Sequence[Sample]],
    neighbour_temperatures: Mapping[str, Sequence[Sample]] | None = None,
) -> dict[date, RoomDay]:
    """One row per local day for one room. A day counts only with
    `MIN_HOURS` hours where the room, the outside, a sensor of every
    neighbour and every meter with any history all have a value; it scales
    up to 24 hours. A meter with no history at all is left out (its channel
    stays on its estimate). `neighbour_temperatures`, when given, are the
    neighbours' series (which may hold estimated hours the room's own
    series must not)."""
    outside = _by_hour(outdoor)
    inside = _by_hour(temperatures.get(room.temperature or "", ()))
    around = temperatures if neighbour_temperatures is None else neighbour_temperatures
    neighbours = {
        n.name: [(_by_hour(around.get(e, ())), w) for e, w in n.members] for n in room.neighbours
    }
    fuels = {key: _by_hour(samples) for key, samples in meters.items() if samples}
    days: dict[date, RoomDay] = {}
    for hour, out in sorted(outside.items()):
        own = inside.get(hour)
        if own is None or any(hour not in by_hour for by_hour in fuels.values()):
            continue
        around: dict[str, tuple[float, list[Sample]]] = {}
        for name, members in neighbours.items():
            readings = [(by_hour[hour], w) for by_hour, w in members if hour in by_hour]
            if not readings:
                break
            volume = sum(w for _, w in readings)
            around[name] = (sum(s.value * w for s, w in readings) / volume, [s for s, _ in readings])
        else:
            day = days.setdefault(_local_day(hour), RoomDay())
            day.hours += 1
            day.warmth += own.value - out.value
            day.outside += out.value
            day.inside += own.value
            used = [out, own]
            for name, (value, samples) in around.items():
                day.neighbours[name] += value - out.value
                used.extend(samples)
            for key, by_hour in fuels.items():
                sample = by_hour[hour]
                day.fuel[key] += max(0.0, sample.value)
                used.append(sample)
            day.weight = min(day.weight, *(s.weight for s in used))
            day.trusted = day.trusted and all(s.trusted for s in used)
    complete: dict[date, RoomDay] = {}
    for when, day in days.items():
        if day.hours < MIN_HOURS:
            continue
        scale = 24 / day.hours
        day.warmth *= scale
        day.outside /= day.hours
        day.inside /= day.hours
        for name in day.neighbours:
            day.neighbours[name] *= scale
        for key in day.fuel:
            day.fuel[key] *= scale
        complete[when] = day
    return complete


def direction_days(days: Mapping[date, RoomDay], direction: str) -> dict[date, RoomDay]:
    """The days a direction's fit uses: cold enough that the room was
    heated and no AC can have cooled, or warm enough to cool."""
    if direction == DIRECTION_HEAT:
        return {
            when: d
            for when, d in days.items()
            if d.outside < MAX_OUTSIDE and d.warmth / 24 >= MIN_DIFFERENCE and d.weight > 0
        }
    return {when: d for when, d in days.items() if d.outside >= MIN_COOL_OUTSIDE and d.weight > 0}


# -- The fit ----------------------------------------------------------------------


def _solve(matrix: list[list[float]], vector: list[float]) -> list[float] | None:
    """Gaussian elimination with partial pivoting; None if singular."""
    size = len(vector)
    rows = [row[:] + [value] for row, value in zip(matrix, vector, strict=True)]
    for col in range(size):
        pivot = max(range(col, size), key=lambda r: abs(rows[r][col]))
        if abs(rows[pivot][col]) < 1e-12:
            return None
        rows[col], rows[pivot] = rows[pivot], rows[col]
        for r in range(size):
            if r != col:
                factor = rows[r][col] / rows[col][col]
                for c in range(col, size + 1):
                    rows[r][c] -= factor * rows[col][c]
    return [rows[i][size] / rows[i][i] for i in range(size)]


@dataclass(slots=True)
class RoomFit:
    """One room's measured warmth in one direction.

    `per_unit[key]`: the room's degree-hours per unit of the channel's fuel
    (m³ or kWh), the neighbours held where they were. `coupling[name]`: the
    share of a neighbour's warmth that reaches this room. `measured[key]`:
    how much of `per_unit` comes from measurements rather than the
    starting estimate, 0 to 1.
    """

    direction: str
    per_unit: dict[str, float] = field(default_factory=dict)
    coupling: dict[str, float] = field(default_factory=dict)
    free: float = 0.0
    measured: dict[str, float] = field(default_factory=dict)
    days: float = 0.0
    trusted_days: int = 0
    days_used: dict[str, float] = field(default_factory=dict)

    @property
    def own(self) -> float:
        """The share of its warmth the room keeps to itself: what heating it
        costs when the house warms along (see `price`)."""
        return max(MIN_OWN, 1.0 - sum(self.coupling.values()))

    def price(self, key: str, fuel_price: float | None) -> float | None:
        """Euros per degree-hour of this room from one channel, with the rest
        of the house warming along as it does."""
        per_unit = self.per_unit.get(key)
        if fuel_price is None or not per_unit or per_unit <= 0:
            return None
        return fuel_price * self.own / per_unit


def fit_room(
    days: Mapping[date, RoomDay],
    prior: RoomFit,
    estimate_days: Callable[[float], float],
) -> RoomFit:
    """Weighted least squares of a room's degree-hours on its channels'
    fuel and its neighbours' degree-hours, pulled towards `prior` with the
    weight of `estimate_days(trusted days of use)` days."""
    sign = 1.0 if prior.direction == DIRECTION_HEAT else -1.0
    keys = list(prior.per_unit)
    names = list(prior.coupling)
    result = RoomFit(direction=prior.direction)
    result.days = sum(d.weight for d in days.values())
    result.trusted_days = sum(1 for d in days.values() if d.trusted)
    result.days_used = {
        key: sum(d.weight for d in days.values() if d.fuel.get(key, 0) > 0) for key in keys
    }
    trusted_used = {
        key: sum(1 for d in days.values() if d.trusted and d.fuel.get(key, 0) > 0) for key in keys
    }

    # Parameters, their prior and its weight (pseudo-days times a typical
    # day's input squared, so one day's worth equals one real day).
    params: list[tuple[str, str, float, float]] = []
    for key in keys:
        a0 = prior.per_unit[key]
        typical = TYPICAL_DEGREE_HOURS / a0 if a0 > 0 else 1.0
        params.append(("fuel", key, a0, max(FLOOR_DAYS, estimate_days(trusted_used[key])) * typical**2))
    general_days = max(FLOOR_DAYS, estimate_days(float(result.trusted_days)))
    for name in names:
        params.append(("neighbour", name, prior.coupling[name], general_days * TYPICAL_DEGREE_HOURS**2))
    params.append(("free", "", prior.free, general_days))

    def row(day: RoomDay) -> list[float]:
        values = []
        for kind, name, _, _ in params:
            if kind == "fuel":
                values.append(day.fuel.get(name, 0.0))
            elif kind == "neighbour":
                values.append(sign * day.neighbours.get(name, 0.0))
            else:
                values.append(1.0)
        return values

    size = len(params)
    matrix = [[0.0] * size for _ in range(size)]
    vector = [0.0] * size
    info = [0.0] * size
    for day in days.values():
        x, y = row(day), sign * day.warmth
        for i in range(size):
            vector[i] += day.weight * x[i] * y
            info[i] += day.weight * x[i] * x[i]
            for j in range(size):
                matrix[i][j] += day.weight * x[i] * x[j]
    for i, (_, _, value, strength) in enumerate(params):
        matrix[i][i] += strength
        vector[i] += strength * value
    solution = _solve(matrix, vector) or [p[2] for p in params]

    for (kind, name, value, strength), fitted, seen in zip(params, solution, info, strict=True):
        share = seen / (seen + strength) if seen + strength > 0 else 0.0
        if kind == "fuel":
            if fitted > 0:
                result.per_unit[name] = fitted
                result.measured[name] = share
            else:  # nonsense: keep the estimate
                result.per_unit[name] = value
                result.measured[name] = 0.0
        elif kind == "neighbour":
            result.coupling[name] = min(max(fitted, 0.0), 1.0 - MIN_OWN)
        else:
            result.free = fitted
    return result


# -- The house ------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class DaySummary:
    """One day of the house: what it used and how cold it was, for the
    overview page (degree-hours, mean temperatures, fuel per source)."""

    day: date
    outside: float
    inside: float
    degree_hours: float
    fuel: dict[str, float]


@dataclass(slots=True)
class HeatYield:
    """The measured warmth of every room, and the house's from them.

    `rooms[room_id][direction]` is the room's `RoomFit`. The house figures
    are for heating, by source: `per_unit[source]` is the whole house's
    degree-hours per unit of fuel, `free` its free degree-hours a day.
    """

    per_unit: dict[str, float] = field(default_factory=dict)
    free: float | None = None
    days: float = 0.0
    days_used: dict[str, float] = field(default_factory=dict)
    trusted_days: int = 0
    updated: datetime | None = None
    reason: str | None = None
    # The last `RECENT_DAYS` complete days, warm ones too, oldest first.
    recent: list[DaySummary] = field(default_factory=list)
    rooms: dict[str, dict[str, RoomFit]] = field(default_factory=dict)
    volumes: dict[str, float] = field(default_factory=dict)
    house_volume: float = 0.0
    # How much of each house figure (by source) is measured, 0 to 1.
    measured: dict[str, float] = field(default_factory=dict)
    # The house's fuel per source, hour by hour, over the recent days: what
    # solar (solar.py) is matched against.
    hourly: dict[str, dict[datetime, float]] = field(default_factory=dict)

    def get(self, source: str) -> float | None:
        return self.per_unit.get(source)

    def room(self, room_id: str, direction: str = DIRECTION_HEAT) -> RoomFit | None:
        return self.rooms.get(room_id, {}).get(direction)

    def house_price(self, key: str, fuel_price: float | None) -> float | None:
        """Euros per degree-hour of the whole house from one channel: the
        volume-weighted average of the rooms it reaches, scaled to the
        house."""
        total = spent = 0.0
        for room_id, fits in self.rooms.items():
            fit = fits.get(BY_KEY[key].direction)
            price = fit.price(key, fuel_price) if fit else None
            if price is None:
                continue
            spent += price
            total += self.volumes.get(room_id, 1.0)
        if not total or not self.house_volume:
            return None
        return spent / total * self.house_volume

    def house_measured(self, key: str) -> float:
        total = share = 0.0
        for room_id, fits in self.rooms.items():
            fit = fits.get(BY_KEY[key].direction)
            if fit is None or key not in fit.measured:
                continue
            volume = self.volumes.get(room_id, 1.0)
            total += volume
            share += volume * fit.measured[key]
        return share / total if total else 0.0


def aggregate(result: HeatYield) -> None:
    """Fill in the house figures from the rooms."""
    for key in (f"{SOURCE_BOILER}_{DIRECTION_HEAT}", f"{SOURCE_AC}_{DIRECTION_HEAT}"):
        source = BY_KEY[key].source
        price = result.house_price(key, 1.0)
        if price:
            result.per_unit[source] = 1.0 / price
            result.measured[source] = result.house_measured(key)
    free = total = 0.0
    for room_id, fits in result.rooms.items():
        if (fit := fits.get(DIRECTION_HEAT)) is None:
            continue
        volume = result.volumes.get(room_id, 1.0)
        free += volume * fit.free / fit.own
        total += volume
    result.free = free / total if total else 0.0


def prior_yield(inputs: HeatInputs | None) -> HeatYield | None:
    """The house before anything is measured: every room on its estimates."""
    if inputs is None:
        return None
    result = HeatYield(reason=REASON_NO_DAYS, house_volume=inputs.house_volume)
    for room in inputs.rooms:
        result.volumes[room.room_id] = room.volume
        result.rooms[room.room_id] = {
            direction: inputs.prior(room, direction) for direction in DIRECTIONS
        }
    aggregate(result)
    return result


def house_days(
    inputs: HeatInputs, days_by_room: Mapping[str, Mapping[date, RoomDay]]
) -> list[DaySummary]:
    """The house's recent days, from its rooms', for the overview page."""
    merged: dict[date, list[tuple[float, RoomDay]]] = defaultdict(list)
    volumes = {r.room_id: r.volume for r in inputs.rooms}
    for room_id, days in days_by_room.items():
        for when, day in days.items():
            merged[when].append((volumes.get(room_id, 1.0), day))
    summaries: list[DaySummary] = []
    for when in sorted(merged)[-RECENT_DAYS:]:
        rows = merged[when]
        volume = sum(v for v, _ in rows)
        inside = sum(v * d.inside for v, d in rows) / volume
        outside = sum(v * d.outside for v, d in rows) / volume
        fuel: dict[str, float] = defaultdict(float)
        for _, d in rows:
            for key, amount in d.fuel.items():
                fuel[BY_KEY[key].source] += amount
        summaries.append(DaySummary(when, outside, inside, (inside - outside) * 24, dict(fuel)))
    return summaries


async def async_measure(
    hass: HomeAssistant,
    policy: TrustPolicy,
    inputs: HeatInputs,
    *,
    now: datetime | None = None,
    reader: HourlyReader | None = None,
) -> HeatYield:
    """Read the history (through `history.async_series`) and fit every room."""
    now = now or dt_util.now()

    async def series(request: SeriesRequest) -> list[Sample]:
        return await async_series(hass, policy, request, LOOKBACK, now=now, reader=reader)

    outdoor = await series(inputs.outdoor) if inputs.outdoor else []
    own = {r.temperature for r in inputs.rooms if r.temperature}
    around = {e for r in inputs.rooms for n in r.neighbours for e, _ in n.members if e}
    shifted = inputs.shifted
    temperatures = {e: await series(SeriesRequest(e, minus=shifted.get(e))) for e in sorted(own)}
    # As a neighbour, a room sensor newer than the others is estimated from
    # the outside before it existed (backfill), so the rooms next to it keep
    # their older days. A room's own warmth is never estimated.
    outside = inputs.outdoor.entity_id if inputs.outdoor else None
    neighbour_temperatures = {
        e: await series(SeriesRequest(e, relative_to=outside, minus=shifted.get(e)))
        for e in sorted(around)
    }

    def estimate(trusted: float) -> float:
        return policy.estimate_days(WARMTH_ESTIMATE, now, trusted_days=trusted, enough_days=ENOUGH_DAYS)

    result = HeatYield(updated=dt_util.utcnow(), house_volume=inputs.house_volume)
    days_by_room: dict[str, dict[date, RoomDay]] = {}
    recent_from = dt_util.start_of_local_day(now) - timedelta(days=RECENT_DAYS)
    for room in inputs.rooms:
        meters = {c.key: await series(c.request) for c in room.channels}
        for key, samples in meters.items():
            hourly = result.hourly.setdefault(BY_KEY[key].source, {})
            for sample in samples:
                if sample.start >= recent_from:
                    hourly[sample.start] = hourly.get(sample.start, 0.0) + max(0.0, sample.value)
        days = room_days(room, temperatures, outdoor, meters, neighbour_temperatures)
        days_by_room[room.room_id] = days
        result.volumes[room.room_id] = room.volume
        result.rooms[room.room_id] = {
            direction: fit_room(direction_days(days, direction), inputs.prior(room, direction), estimate)
            for direction in DIRECTIONS
        }
    heating = [fits[DIRECTION_HEAT] for fits in result.rooms.values()]
    result.days = max((f.days for f in heating), default=0.0)
    result.trusted_days = max((f.trusted_days for f in heating), default=0)
    for fit in heating:
        for key, used in fit.days_used.items():
            source = BY_KEY[key].source
            result.days_used[source] = max(result.days_used.get(source, 0.0), used)
    if not result.days:
        result.reason = REASON_NO_DAYS
    result.recent = house_days(inputs, days_by_room)
    aggregate(result)
    return result
