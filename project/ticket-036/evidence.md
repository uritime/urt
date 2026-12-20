# Ticket 036 evidence

- Base SHA: `a14fc49f207c322142a186dcb7b93e0c46e2e54c`
- Worktree: `.worktrees/ticket-036--ecosystem-verification-and-benchmark-evidence-summary`
- Changed implementation files:
  - `docs/VERIFICATION.md`
- Regression/verification: `./project/governance-check.sh --base main` -> `GOV-PASS: passed (0 errors, 0 warnings)`.
- Full suite: `PYTHONPATH=src .venv/bin/python -m pytest -q` -> 195 passed, 30 skipped, 161 subtests passed (docs-only change; updated verification doc also references ticket-038 regression 3 passed / full suite 198 passed).
- Cross-repo E2E smoke: `{"urt_resolution":"resolved","clock":"ok","causality":"ok","correction":"ok","bitemporal":"ok","async_bus":"succeeded"}`.
- Cross-repo failure smoke: JSONL quarantine `{imported=2, quarantined=1, checkpoint=true}`, backup tamper rejection `{chain_verified=true, tampered_rejected=true}`, DLQ/retry `{dlq_redrive_exhausted=true, retry_budget_enforced=true}`.
- Coverage: baseline SHAs, test counts, benchmark before/after and new-module measurements, cross-repo E2E summary, ticket map and known governance residuals.
