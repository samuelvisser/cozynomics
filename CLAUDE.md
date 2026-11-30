This folder contains the entire project code. It contains ClimaWIse itself plus the devtools needed to test and work on it.

When writing code, alwqays make sure to use modern Pyton conventions. WHen adding a new feature or codepath, always make sure to think of the futue: what if this needs expansion? Components should be written in a general, dynamic way.

Data reference date: CozyNomics treats data from 2026-12-01 (`DATA_REFERENCE_DATE` in const.py) as accurate. Read history and statistics only through `history.py`. Put any backfill, gap filler or estimate for older data in the `legacy_data` package and nowhere else, and weight older data with `history.sample_weight`. From 2027-06-01 (`LEGACY_DATA_SUNSET`) use only data from the reference date: delete `legacy_data` and its imports.
