# Ticket 023 evidence

- Base SHA: `a14fc49f207c322142a186dcb7b93e0c46e2e54c`
- Worktree: `.worktrees/ticket-023--urt-deterministic-parser-and-roundtrip-property-tests`
- Changed implementation files:
  - `tools/test_urt_properties.py`
- Regression target: `PYTHONPATH=src .venv/bin/python -m pytest -q tools/test_urt_properties.py` -> 4 passed.
- Full suite: `PYTHONPATH=src .venv/bin/python -m pytest -q` -> 199 passed, 30 skipped, 161 subtests passed (base suite 195 passed, 30 skipped; +4 property tests).
- Governance: `./project/governance-check.sh --base main` -> `GOV-PASS: passed (0 errors, 0 warnings)`.
- `wellman check --json`: 3 pre-existing errors (`GOV-DOCS-INDEX-MISSING`, `GOV-LOGS-MISSING`, `GOV-POA-MISSING`), 3 pre-existing warnings; not caused by this test-only ticket.
- Coverage: fixed-seed instant/interval normalization roundtrip and digest stability, rate/relative properties, invalid input fuzz without unexpected exceptions, oversized input limit rejection.
