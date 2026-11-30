This folder contains the entire project code. It contains ClimaWIse itself plus the devtools needed to test and work on it.

When writing code, alwqays make sure to use modern Pyton conventions. WHen adding a new feature or codepath, always make sure to think of the futue: what if this needs expansion? Components should be written in a general, dynamic way.

History: each install has a trusted-from date (`data_trusted_from` in the general options, default the day after setup; see `history.TrustPolicy`). Read history and statistics only through `history.py`. Put any backfill, gap filler or estimate for data before the trusted-from date in the `backfill` package and nowhere else, as a `BackfillSource` with a quality. Backfill is permanent: it lets new users start right away, and its weight fades out by itself over the learning period (`learning_days`) as trusted data builds up. Never hard-code dates for one house.
