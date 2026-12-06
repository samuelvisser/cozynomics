"""Trusted data, backfill and how much each counts."""

from __future__ import annotations

from datetime import datetime, timedelta
from itertools import pairwise

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.cozynomics import history
from custom_components.cozynomics.backfill import MAX_BACKFILL_WEIGHT
from custom_components.cozynomics.config_model import build_config
from custom_components.cozynomics.const import DEFAULT_LEARNING_DAYS, OPT_GENERAL
from custom_components.cozynomics.samples import SeriesRequest, Statistic

HOUR = timedelta(hours=1)


def _local(*args: int) -> datetime:
    return datetime(*args, tzinfo=dt_util.get_default_time_zone())


def _policy(days: int = 182) -> history.TrustPolicy:
    return history.TrustPolicy.from_general(
        {"data_trusted_from": "2026-12-01", "learning_days": days}
    )


class FakeReader:
    """Hourly values per (source kind, entity)."""

    def __init__(self, statistics=None, states=None) -> None:
        self._data = {"statistics": statistics or {}, "states": states or {}}

    async def _read(self, kind, entity_id, start, end):
        return {h: v for h, v in self._data[kind].get(entity_id, {}).items() if start <= h < end}

    async def statistics(self, entity_id, start, end, statistic):
        return await self._read("statistics", entity_id, start, end)

    async def states(self, entity_id, start, end, statistic):
        return await self._read("states", entity_id, start, end)


def _hours(first: datetime, count: int, value: float) -> dict[datetime, float]:
    return {first + i * HOUR: value for i in range(count)}


# -- The policy ---------------------------------------------------------------


async def test_trusted_from_local_midnight(hass: HomeAssistant) -> None:
    policy = _policy()
    assert policy.trusted_from == _local(2026, 12, 1)
    assert policy.is_trusted(policy.trusted_from)
    assert not policy.is_trusted(policy.trusted_from - timedelta(seconds=1))


async def test_default_trusted_from_is_the_day_after_setup(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(domain="cozynomics", options={OPT_GENERAL: {}})
    general = build_config(entry)["general"]
    created = dt_util.as_local(entry.created_at).date()
    assert general["data_trusted_from"] == (created + timedelta(days=1)).isoformat()
    assert general["learning_days"] == DEFAULT_LEARNING_DAYS


async def test_a_chosen_date_is_kept(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(
        domain="cozynomics", options={OPT_GENERAL: {"data_trusted_from": "2026-12-01"}}
    )
    assert build_config(entry)["general"]["data_trusted_from"] == "2026-12-01"


async def test_trusted_data_always_weighs_one(hass: HomeAssistant) -> None:
    policy = _policy()
    moment = _local(2026, 12, 1)
    assert policy.sample_weight(moment, _local(2026, 12, 1, 12)) == 1.0
    assert policy.sample_weight(moment, _local(2027, 3, 1), trusted_samples=0, enough_samples=10) == 1.0


async def test_backfill_fades_out_over_the_learning_period(hass: HomeAssistant) -> None:
    policy = _policy()
    old = _local(2026, 11, 20, 12)
    weights = [
        policy.sample_weight(old, _local(*day))
        for day in ((2026, 12, 1), (2027, 1, 15), (2027, 3, 1), (2027, 5, 1), (2027, 6, 1))
    ]
    assert weights[0] == MAX_BACKFILL_WEIGHT
    assert all(a > b for a, b in pairwise(weights))
    assert weights[-1] == 0.0
    assert policy.progress(_local(2027, 6, 1)) == 1.0


async def test_backfill_fades_faster_as_a_bucket_fills(hass: HomeAssistant) -> None:
    policy = _policy()
    old, now = _local(2026, 11, 20, 12), _local(2027, 1, 1)
    sparse = policy.sample_weight(old, now, trusted_samples=2, enough_samples=100)
    filling = policy.sample_weight(old, now, trusted_samples=50, enough_samples=100)
    full = policy.sample_weight(old, now, trusted_samples=150, enough_samples=100)
    assert policy.sample_weight(old, now) > sparse > filling > full == 0.0


async def test_lower_quality_sources_count_for_less(hass: HomeAssistant) -> None:
    policy = _policy()
    old, now = _local(2026, 11, 20), _local(2026, 12, 2)
    assert policy.sample_weight(old, now, quality=0.6) < policy.sample_weight(old, now)


async def test_no_learning_period_means_trusted_data_only(hass: HomeAssistant) -> None:
    policy = _policy(days=0)
    assert policy.sample_weight(_local(2026, 11, 20), _local(2026, 12, 1)) == 0.0


# -- Reading a series ---------------------------------------------------------


async def test_series_mixes_trusted_data_and_backfill(hass: HomeAssistant) -> None:
    policy = _policy()
    now = _local(2026, 12, 1, 6)
    reader = FakeReader(statistics={"sensor.t": _hours(_local(2026, 11, 30, 0), 30, 20.0)})
    samples = await history.async_series(
        hass, policy, SeriesRequest("sensor.t"), timedelta(hours=12), now=now, reader=reader
    )
    assert len(samples) == 12
    assert [s.trusted for s in samples] == [False] * 6 + [True] * 6
    assert all(s.weight == pytest.approx(MAX_BACKFILL_WEIGHT, rel=0.01) for s in samples[:6])
    assert all(s.weight == 1.0 for s in samples[6:])


async def test_backfill_takes_the_best_source_per_hour(hass: HomeAssistant) -> None:
    """Statistics win, recorded states fill their gaps, a substitute fills the rest."""
    policy = _policy()
    now = _local(2026, 12, 1)
    first = _local(2026, 11, 30, 18)
    reader = FakeReader(
        statistics={
            "sensor.outdoor": {first: 5.0},
            "weather.home": _hours(first, 6, 9.0),
        },
        states={"sensor.outdoor": {first: 6.0, first + HOUR: 6.5}},
    )
    request = SeriesRequest("sensor.outdoor", Statistic.MEAN, substitutes=("weather.home",))
    samples = await history.async_series(
        hass, policy, request, timedelta(hours=6), now=now, reader=reader
    )
    assert [(s.value, s.source) for s in samples] == [
        (5.0, "statistics"),
        (6.5, "states"),
        *[(9.0, "substitute")] * 4,
    ]
    assert samples[0].weight > samples[1].weight > samples[2].weight > 0


async def test_series_without_backfill_after_the_learning_period(hass: HomeAssistant) -> None:
    policy = _policy(days=1)
    now = _local(2026, 12, 3)
    reader = FakeReader(statistics={"sensor.t": _hours(_local(2026, 11, 30), 72, 1.0)})
    samples = await history.async_series(
        hass, policy, SeriesRequest("sensor.t"), timedelta(days=3), now=now, reader=reader
    )
    assert samples and all(s.trusted for s in samples)


# -- Resampling recorded states -----------------------------------------------


def test_hourly_means_are_time_weighted_and_skip_gaps() -> None:
    start = _local(2026, 12, 1)
    points = [
        (start - timedelta(minutes=10), 10.0),
        (start + timedelta(minutes=30), 20.0),
        (start + timedelta(minutes=60), None),
        (start + timedelta(minutes=150), 30.0),
    ]
    means = history.hourly_means(points, start, start + 3 * HOUR)
    assert means[start] == 15.0
    assert start + HOUR not in means
    assert means[start + 2 * HOUR] == 30.0


def test_hourly_changes_handle_meter_resets() -> None:
    start = _local(2026, 12, 1)
    points = [
        (start, 100.0),
        (start + timedelta(minutes=30), 101.0),
        (start + timedelta(minutes=70), 102.5),
        (start + timedelta(minutes=130), 0.5),
    ]
    changes = history.hourly_changes(points, start, start + 3 * HOUR)
    assert changes == {start: 1.0, start + HOUR: 1.5, start + 2 * HOUR: 0.5}


def test_reference_dates_are_gone() -> None:
    """No hard-coded dates: every install has its own trusted-from moment."""
    from custom_components.cozynomics import const

    assert not hasattr(const, "DATA_REFERENCE_DATE")
    assert not hasattr(const, "LEGACY_DATA_SUNSET")


async def test_learning_progress_sensor(hass: HomeAssistant, config_entry: MockConfigEntry) -> None:
    config_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        config_entry,
        options={**config_entry.options, OPT_GENERAL: {"data_trusted_from": "2000-01-01"}},
    )
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    state = hass.states.get("sensor.cozynomics_learning_progress")
    assert state is not None
    assert float(state.state) == 100.0
    assert state.attributes["trusted_from"] == "2000-01-01"
    assert state.attributes["backfill_weight"] == 0.0


def test_recorded_rows_without_a_domain_are_read() -> None:
    """The recorder hands back LazyState rows, which have no `domain`."""
    from types import SimpleNamespace

    from custom_components.cozynomics.history import _numeric

    row = SimpleNamespace(entity_id="weather.home", state="sunny", attributes={"temperature": 4.5})
    assert _numeric(row) == 4.5
    assert _numeric(SimpleNamespace(entity_id="sensor.t", state="19.5", attributes={})) == 19.5


def test_a_sensor_without_recorded_states_has_no_hours() -> None:
    end = dt_util.utcnow()
    assert history.hourly_means([], end - timedelta(hours=3), end) == {}


async def test_a_newer_room_sensor_is_estimated_from_the_outside(hass: HomeAssistant) -> None:
    """Before a room sensor existed, it reads the outside plus the room's
    usual difference: a cold bathroom stays cold, a living room stays warm."""
    from custom_components.cozynomics.backfill.sources import UsualDifference

    start = _local(2026, 11, 28)
    outside = _hours(start, 24 * 6, 4.0)
    bathroom = _hours(_local(2026, 12, 2), 24 * 2, 6.0)  # valve fitted on 2 Dec
    reader = FakeReader(statistics={"sensor.outside": outside, "sensor.bathroom": bathroom})
    policy = _policy()
    request = SeriesRequest("sensor.bathroom", relative_to="sensor.outside")
    samples = await history.async_series(
        hass, policy, request, timedelta(days=5), now=_local(2026, 12, 3), reader=reader
    )
    older = [s for s in samples if s.start < policy.trusted_from]
    assert older and {s.value for s in older} == {6.0}
    assert {s.source for s in older} == {UsualDifference.name}
    assert max(s.weight for s in older) < 0.5 * UsualDifference.quality + 1e-9
    # Without an entity to move with, nothing is made up.
    plain = await history.async_series(
        hass, policy, SeriesRequest("sensor.bathroom"), timedelta(days=5),
        now=_local(2026, 12, 3), reader=reader,
    )
    assert all(s.start >= policy.trusted_from for s in plain)


class ArchiveReader(FakeReader):
    """A reader with an archive of past forecasts."""

    def __init__(self, archive, **kwargs) -> None:
        super().__init__(**kwargs)
        self._archive = archive

    async def past_forecast(self, source, variable, start, end):
        return {h: v for h, v in self._archive.items() if start <= h < end}


async def test_past_forecasts_fill_a_new_forecast_sensor(hass: HomeAssistant) -> None:
    """A forecast sensor added after the trusted-from moment: the archive of
    the same forecasts fills before it and the gap since, nearly in full."""
    now = _local(2026, 12, 6)
    added = _local(2026, 12, 5)
    reader = ArchiveReader(
        _hours(_local(2026, 11, 28), 8 * 24, 80.0),
        statistics={"sensor.expected": _hours(added, 24, 60.0)},
    )
    request = SeriesRequest("sensor.expected", past_forecast=("ecmwf_ifs025", "cloud_cover"))
    samples = await history.async_series(hass, _policy(), request, timedelta(days=7), now=now, reader=reader)
    by_hour = {s.start: s for s in samples}
    assert by_hour[added].value == 60.0 and by_hour[added].weight == 1.0
    gap = by_hour[_local(2026, 12, 3)]
    assert gap.value == 80.0 and gap.source == "past forecasts" and gap.weight == pytest.approx(0.9)
    before = by_hour[_local(2026, 11, 30)]
    assert before.value == 80.0 and before.weight < 0.5


async def test_other_series_are_not_gap_filled(hass: HomeAssistant) -> None:
    now = _local(2026, 12, 6)
    reader = ArchiveReader(_hours(_local(2026, 11, 28), 8 * 24, 80.0))
    samples = await history.async_series(
        hass, _policy(), SeriesRequest("sensor.other"), timedelta(days=7), now=now, reader=reader
    )
    assert samples == []
