# Ticket 025 evidence

- Base SHA: `a14fc49f207c322142a186dcb7b93e0c46e2e54c`
- Worktree: `.worktrees/ticket-025--urt-governance-poa-process-descriptor`
- Changed implementation files:
  - `.governance/poa.json`
  - `.governance/manifest.json`
  - `errors/README.md`
- Verification: `./project/governance-check.sh --base main` -> `GOV-PASS: passed (0 errors, 0 warnings)`.
- `wellman check --root . --json`: `GOV-POA-MISSING` and `GOV-LOGS-MISSING` resolved; only pre-existing `GOV-DOCS-INDEX-MISSING` remains in this worktree (resolved by ticket-026).
- Full suite: `PYTHONPATH=src .venv/bin/python -m pytest -q` -> 195 passed, 30 skipped, 161 subtests passed (no code changes).
- Descriptor/catalog: canonical `poa.process/v1` acyclic `normalize_descriptor` -> `resolve_descriptor`; governance owns `errors/**`; consumer `URTError` catalog added.
