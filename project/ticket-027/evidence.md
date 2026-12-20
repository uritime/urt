# Ticket 027 evidence

- Base SHA: `a14fc49f207c322142a186dcb7b93e0c46e2e54c`
- Worktree: `.worktrees/ticket-027--urt-synthetic-sport-e2e-temporal-scenario`
- Changed implementation files:
  - `tools/test_e2e_sport.py`
- Regression target: `PYTHONPATH=src .venv/bin/python -m pytest -q tools/test_e2e_sport.py` -> 3 passed.
- Full suite: `PYTHONPATH=src .venv/bin/python -m pytest -q` -> 198 passed, 30 skipped, 161 subtests passed (base suite 195 passed, 30 skipped; +3 E2E tests).
- Governance: `./project/governance-check.sh --base main` -> `GOV-PASS: passed (0 errors, 0 warnings)`.
- `wellman check --json`: same 3 pre-existing `urt` inventory errors/warnings; not caused by this test-only ticket.
- Coverage: Europe/Warsaw DST recurrence expansion, match deadline resolution and reschedule revision immutability, late-result knowledge cutoff visibility.
