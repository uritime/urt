# Ticket 037 evidence

- Base SHA: `a14fc49f207c322142a186dcb7b93e0c46e2e54c`
- Worktree: `.worktrees/ticket-037--documentation-index-navigation-in-urt-readme`
- Changed implementation files:
  - `README.md`
- Regression/verification: `./project/governance-check.sh --base main` -> `GOV-PASS: passed (0 errors, 0 warnings)`.
- Full suite: `PYTHONPATH=src .venv/bin/python -m pytest -q` -> 195 passed, 30 skipped, 161 subtests passed (README-only change).
- Coverage: README now links `docs/README.md` index and existing normative/operational documents.
