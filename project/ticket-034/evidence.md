# Ticket 034 evidence

- Base SHA: `a14fc49f207c322142a186dcb7b93e0c46e2e54c`
- Worktree: `.worktrees/ticket-034--urt-compatibility-migrations-and-rollback-guide`
- Changed implementation files:
  - `docs/MIGRATION.md`
- Regression/verification: `./project/governance-check.sh --base main` -> `GOV-PASS: passed (0 errors, 0 warnings)`.
- Full suite: `PYTHONPATH=src .venv/bin/python -m pytest -q` -> 195 passed, 30 skipped, 161 subtests passed (docs-only change).
- `wellman check --json`: same 3 pre-existing `urt` inventory errors/warnings; not caused by this docs ticket.
- Coverage: Python/package compatibility matrix, legacy import/facade guarantees, clean install, migration sequence for URT v1/registry/URTLog schema/store, rollback procedure and consumer risks.
