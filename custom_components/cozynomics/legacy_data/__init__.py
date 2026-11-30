"""Workarounds for data from before the data reference date (2026-12-01).

Before that date Home Assistant didn't record everything CozyNomics needs:
history has gaps (an outage from 17 to 19 November 2026, recorder history
kept for only 10 days) and some sensors didn't exist yet (they were added
partway through 30 November 2026). Every backfill, gap filler or estimate for
that period goes in this package, and nowhere else, so it can be removed in
one go.

Until the sunset, older data still helps, but it is trusted less than data
from the reference date on, and less and less as accurate data builds up (see
`weighting`).

On `LEGACY_DATA_SUNSET` (2027-06-01) CozyNomics switches to data from the
reference date only. Then delete this package and every import of it;
`tests/test_data_reference.py` fails until that is done.
"""
