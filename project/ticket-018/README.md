# Ticket 018: Close sqlite3 connections in autodo preflight and tests (PLF-016)

- **ID**: ticket-018
- **Owner**: agent:antigravity
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-11-19
- **Authorization**: SESSION_EXECUTION_AUTHORIZATION (user requested implementing PLF-016 in uritime/urt and delivering via protected Validator)

## Goal and scope

Close `sqlite3.Connection` handles deterministically via `contextlib.closing` in `src/uritime_urt/autodo.py` (`preflight_autodo_store`) and across the URT test suite so full `unittest` runs emit zero `ResourceWarning: unclosed database` warnings.

## Acceptance criteria

- [x] AC-01: `src/uritime_urt/autodo.py` closes its read-only `sqlite3.Connection` in `preflight_autodo_store` via `contextlib.closing` while preserving exact `URTError` diagnostics.
- [x] AC-02: All `sqlite3.connect` usages in `tests/` close connections deterministically so the full URT test suite passes with zero `sqlite3` `ResourceWarning`s under `-W error::ResourceWarning` (or `warnings` capture).
- [x] AC-03: `./project/governance-check.sh --base origin/main` passes (`GOV-PASS`) and `wellman check --json` reports zero errors.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
