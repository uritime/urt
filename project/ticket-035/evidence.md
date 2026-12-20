# Ticket 035 evidence

- Base SHA: `a14fc49f207c322142a186dcb7b93e0c46e2e54c`
- Worktree: `.worktrees/ticket-035--urt-python-compatibility-ci-matrix`
- Changed implementation files:
  - `.github/workflows/urt-compatibility.yml`
- Regression/verification: YAML parses via PyYAML; `./project/governance-check.sh --base origin/main` -> `GOV-PASS: passed (0 errors, 0 warnings)`.
- Full suite: `PYTHONPATH=src .venv/bin/python -m pytest -q` -> 220 passed, 30 skipped, 161 subtests passed (workflow-only change).
- CI fix: checkout checks out the exact PR head SHA (`github.event.pull_request.head.sha || github.sha`), uses `fetch-depth: 0`, and pytest step gets `WELLMANIFEST_BASE_SHA` from PR base or push before-SHA plus `PYTHONPATH=src` so repo-root conformance artifacts resolve; install step includes `jsonschema` required by schema tests.
- `wellman check --json`: same 3 pre-existing `urt` inventory errors/warnings; not caused by this ticket.
- Coverage: Python 3.11/3.12/3.13 matrix, pinned checkout/setup-python SHAs copied from existing workflows, read-only permissions, push/PR to main, no publish or secret usage.
