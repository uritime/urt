# Ticket 029 evidence

- Base SHA: `a14fc49f207c322142a186dcb7b93e0c46e2e54c`
- Worktree: `.worktrees/ticket-029--urt-versioned-schema-and-golden-serialization-fixtures`
- Changed implementation files:
  - `tools/test_serialization.py`
- Regression target: `PYTHONPATH=src .venv/bin/python -m pytest -q tools/test_serialization.py` -> 5 passed.
- Full suite: `PYTHONPATH=src .venv/bin/python -m pytest -q` -> 200 passed, 30 skipped, 161 subtests passed (base suite 195 passed, 30 skipped; +5 golden serialization tests).
- Governance: `./project/governance-check.sh --base main` -> `GOV-PASS: passed (0 errors, 0 warnings)`.
- `wellman check --json`: same 3 pre-existing `urt` inventory errors/warnings; not caused by this test-only ticket.
- Coverage: versioned schema files, golden fixtures for all five descriptor kinds, canonical JCS bytes/URI/digest, invalid fixtures fail-closed, TemporalIntent and Resolution schema golden fixtures.
