# Ticket 024 evidence

- Base SHA: `a14fc49f207c322142a186dcb7b93e0c46e2e54c`
- Worktree: `.worktrees/ticket-024--urt-nl-to-urt-deterministic-benchmark-harness`
- Changed implementation files:
  - `tools/benchmark_nl_to_urt.py`
  - `tools/test_benchmark_nl_to_urt.py`
- Regression target: `PYTHONPATH=src .venv/bin/python -m pytest -q tools/test_benchmark_nl_to_urt.py` -> 2 passed.
- Full suite: `PYTHONPATH=src .venv/bin/python -m pytest -q` -> 197 passed, 30 skipped, 161 subtests passed (base suite 195 passed, 30 skipped; +2 new tests).
- Governance: `./project/governance-check.sh --base main` -> `GOV-PASS: passed (0 errors, 0 warnings)`.
- `wellman check --json`: 3 pre-existing `urt` governance inventory errors, 3 pre-existing warnings.
- Coverage: deterministic 200-case corpus (instant/calendar_window/after/range), injected perfect/wrong/failing generators, AST accuracy, p50/p95/p99 latency and error counts; no LLM or network dependency.
