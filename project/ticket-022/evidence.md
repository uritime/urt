# Ticket 022 evidence

- Base SHA: `a14fc49f207c322142a186dcb7b93e0c46e2e54c`
- Worktree: `.worktrees/ticket-022--urt-hardening-deterministic-clock-and-interval-algebra`
- Changed implementation files:
  - `src/uritime_urt/__init__.py`
  - `src/uritime_urt/clock.py`
  - `src/uritime_urt/intervals.py`
  - `tests/test_clock.py`
  - `tests/test_interval_algebra.py`
- Regression target: `PYTHONPATH=src .venv/bin/python -m pytest -q tests/test_clock.py tests/test_interval_algebra.py` -> 9 passed.
- Full suite: `PYTHONPATH=src .venv/bin/python -m pytest -q` -> 204 passed, 30 skipped, 161 subtests passed (baseline: 195 passed, 30 skipped, 161 subtests passed).
- Governance: `./project/governance-check.sh --base main` -> `GOV-PASS: passed (0 errors, 0 warnings)`.
- `wellman check --json`: valid true, 0 errors, warnings only (pre-existing registered requirement/validator scanner/runtime drift plus GOV-POA-MISSING baseline inventory finding for this repo).
- Benchmark (median of 3 runs): normalize p50 0.0307 ms -> 0.0277 ms; resolve p50 0.1295 ms -> 0.1500 ms; expand p50 2.1949 ms -> 2.3400 ms; maxrss 29844 KiB -> 29808 KiB.
- Public API: existing exports unchanged; additive exports `Clock`, `FakeClock`, `SystemClock`, `Interval`, `interval_contains`, `interval_intersection`, `intervals_overlap`, `union_intervals`.
