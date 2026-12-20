# Ticket 033 evidence

- Base SHA: `a14fc49f207c322142a186dcb7b93e0c46e2e54c`
- Worktree: `.worktrees/ticket-033--urt-ecosystem-ownership-and-dependency-adr`
- Changed implementation files:
  - `docs/ARCHITECTURE.md`
- Regression/verification: `./project/governance-check.sh --base main` -> `GOV-PASS: passed (0 errors, 0 warnings)`.
- Full suite: `PYTHONPATH=src .venv/bin/python -m pytest -q` -> 195 passed, 30 skipped, 161 subtests passed (docs-only change).
- `wellman check --json`: same 3 pre-existing `urt` inventory errors/warnings; not caused by this docs ticket.
- Coverage: component ownership ADR (parser, store, runtime, executor), dependency direction (uribus -> urtlog; urtlog/urt independent), zero-cycle/zero-duplicate invariants, facade compatibility and change process.
