# Ticket 032 evidence

- Base SHA: `a14fc49f207c322142a186dcb7b93e0c46e2e54c`
- Worktree: `.worktrees/ticket-032--urt-time-semantics-and-serialization-mapping-docs`
- Changed implementation files:
  - `docs/TIME_SEMANTICS.md`
  - `docs/SERIALIZATION.md`
- Regression/verification: `./project/governance-check.sh --base main` -> `GOV-PASS: passed (0 errors, 0 warnings)`.
- Full suite: `PYTHONPATH=src .venv/bin/python -m pytest -q` -> 195 passed, 30 skipped, 161 subtests passed (docs-only change).
- `wellman check --json`: same 3 pre-existing `urt` inventory errors/warnings; not caused by this docs ticket.
- Coverage: role mapping for occurred_at/recorded_at/scheduled_at/resolved_at/reference_now/timezone/knowledge_cutoff; versioned JSON Schema/JCS/canonical URI rules and optional Protobuf field mapping.
