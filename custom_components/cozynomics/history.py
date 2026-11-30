"""The one place that decides which history CozyNomics may use.

Anything that reads recorder history or long-term statistics (cost model,
learning boiler efficiency and AC COP, solar calibration) asks this module
for its window. Data from `DATA_REFERENCE_DATE` on is accurate. Until
`LEGACY_DATA_SUNSET`, older data may be used too, but only through the
workarounds in `legacy_data`; from the sunset on, windows start at the
reference date and `legacy_data` is gone.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

from homeassistant.util import dt as dt_util

from .const import DATA_REFERENCE_DATE, LEGACY_DATA_SUNSET


def accurate_data_start() -> datetime:
    """Local midnight at the start of the data reference date."""
    return dt_util.start_of_local_day(DATA_REFERENCE_DATE)


def is_accurate(moment: datetime) -> bool:
    """Whether data from this moment can be trusted without workarounds."""
    return moment >= accurate_data_start()


def legacy_data_allowed(today: date | None = None) -> bool:
    """Whether data from before the reference date may still be used."""
    return (today or dt_util.now().date()) < LEGACY_DATA_SUNSET


def history_window(span: timedelta, now: datetime | None = None) -> tuple[datetime, datetime]:
    """The (start, end) of the last `span` of history CozyNomics may read.

    Before the sunset the window reaches back the whole span, and the caller
    must pass anything before `accurate_data_start()` through `legacy_data`.
    From the sunset on, it never starts before the reference date.
    """
    end = now or dt_util.now()
    start = end - span
    if not legacy_data_allowed(end.date()):
        start = max(start, accurate_data_start())
    return start, end
