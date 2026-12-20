# Ticket 030 evidence

- Base SHA: `a14fc49f207c322142a186dcb7b93e0c46e2e54c`
- Worktree: `.worktrees/ticket-030--urt-optional-protobuf-schema-and-stdlib-codec`
- Changed implementation files:
  - `tools/urt_v1.proto`
  - `tools/urt_proto.py`
  - `tools/test_urt_proto.py`
- Regression target: `PYTHONPATH=src .venv/bin/python -m pytest -q tools/test_urt_proto.py` -> 4 passed.
- Full suite: `PYTHONPATH=src .venv/bin/python -m pytest -q` -> 199 passed, 30 skipped, 161 subtests passed (base suite 195 passed, 30 skipped; +4 protobuf tests).
- Governance: `./project/governance-check.sh --base main` -> `GOV-PASS: passed (0 errors, 0 warnings)`.
- `wellman check --json`: same 3 pre-existing `urt` inventory errors/warnings; not caused by this ticket.
- Coverage: proto3 schema for Descriptor/Instant/Interval/Relative/Rate/Schedule, golden wire hex fixtures, all-kind deterministic roundtrip, schema/codec field agreement and fail-closed validation of truncated/unknown/duplicate/ambiguous/invalid payloads.
