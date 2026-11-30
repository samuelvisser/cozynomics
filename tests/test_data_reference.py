"""The data reference date and the legacy data sunset."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from custom_components.cozynomics import history
from custom_components.cozynomics.const import DATA_REFERENCE_DATE, LEGACY_DATA_SUNSET

LEGACY_PACKAGE = Path(__file__).parents[1] / "custom_components" / "cozynomics" / "legacy_data"


def _local(*args: int) -> datetime:
    return datetime(*args, tzinfo=dt_util.get_default_time_zone())


def test_dates() -> None:
    assert DATA_REFERENCE_DATE == date(2026, 11, 30)
    assert LEGACY_DATA_SUNSET == date(2027, 5, 30)


async def test_accurate_from_local_midnight(hass: HomeAssistant) -> None:
    start = history.accurate_data_start()
    assert start.date() == DATA_REFERENCE_DATE
    assert (start.hour, start.minute) == (0, 0)
    assert history.is_accurate(start)
    assert not history.is_accurate(start - timedelta(seconds=1))


async def test_window_reaches_back_before_the_sunset(hass: HomeAssistant) -> None:
    now = _local(2027, 1, 15, 12)
    start, end = history.history_window(timedelta(days=365), now)
    assert end == now
    assert start == now - timedelta(days=365)
    assert history.legacy_data_allowed(now.date())


async def test_window_starts_at_the_reference_date_from_the_sunset(hass: HomeAssistant) -> None:
    now = _local(2027, 6, 1, 12)
    start, _ = history.history_window(timedelta(days=365), now)
    assert start == history.accurate_data_start()
    assert not history.legacy_data_allowed(now.date())

    start, _ = history.history_window(timedelta(days=7), now)
    assert start == now - timedelta(days=7)


def test_legacy_workarounds_are_removed_after_the_sunset() -> None:
    """From the sunset on, every workaround for pre-reference data must go."""
    if date.today() >= LEGACY_DATA_SUNSET:
        assert not LEGACY_PACKAGE.exists(), (
            "LEGACY_DATA_SUNSET has passed: delete custom_components/cozynomics/legacy_data,"
            " every import of it, and the legacy branch in history.py"
        )
