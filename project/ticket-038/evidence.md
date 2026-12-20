# Ticket 038 evidence

- Base SHA: `a14fc49f207c322142a186dcb7b93e0c46e2e54c`
- Worktree: `.worktrees/ticket-038--shared-log-plan-uri-urn-urt-golden-contract-fixtures`
- Changed implementation files:
  - `models/golden-contract-v1.json`
  - `models/test_golden_contract.py`
- Fixture covers versioned schema (`uritime.golden-contract/v1`, `schema_version=1`), `URL`/`URI`/`URN`/`URT` identifiers, validated URT descriptor, `LOG`/`PLAN` DSL records, per-kind status sets and typed errors (`URTError`, `RecordError`).
- Regression test: `PYTHONPATH=src .venv/bin/python -m pytest -q models/test_golden_contract.py` -> 3 passed.
- Cross-repo validation: shared fixture records are parsed by sibling `urtlog.dsl.parse_dsl_line` and rebuilt to identical DSL by sibling `uribus.record_builder.build_record` (skips if sibling checkouts are unavailable).
- Full suite: `PYTHONPATH=src .venv/bin/python -m pytest -q` -> 198 passed, 30 skipped, 161 subtests passed.
- Governance: `./project/governance-check.sh --base a14fc49f207c322142a186dcb7b93e0c46e2e54c` -> `GOV-PASS: passed (0 errors, 0 warnings)`.
- `wellman check --root .` retains pre-existing ticket-025/026 repository inventory errors: `GOV-DOCS-INDEX-MISSING`, `GOV-LOGS-MISSING`, `GOV-POA-MISSING`, plus standard environment warnings.
- No commit/push/publish was performed; changes remain in the governed worktree.
