# Ticket 028 evidence

- Base SHA: `a14fc49f207c322142a186dcb7b93e0c46e2e54c`
- Worktree: `.worktrees/ticket-028--urt-time-semantics-and-injected-resolver-context-tests`
- Changed implementation files:
  - `tools/test_time_semantics.py`
- Regression target: `PYTHONPATH=src .venv/bin/python -m pytest -q tools/test_time_semantics.py` -> 3 passed.
- Full suite: `PYTHONPATH=src .venv/bin/python -m pytest -q` -> 198 passed, 30 skipped, 161 subtests passed (base suite 195 passed, 30 skipped; +3 new tests).
- Governance: `./project/governance-check.sh --base main` -> `GOV-PASS: passed (0 errors, 0 warnings)`.
- `wellman check --json`: same 3 pre-existing `urt` inventory errors/warnings; not caused by this test-only ticket.
- Coverage: occurred_at vs recorded_at knowledge cutoff, accepted-plan scheduled boundary vs resolved_at metadata, injected reference_now/timezone determinism and restart invariance.
