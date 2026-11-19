# Ticket 011: URT-005: Define and implement restricted closed ICS subset import and export

- **ID**: ticket-011
- **Owner**: agent:antigravity
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Workstream**: application
- **Origin**: semcod/planfile#393 (URT-005, P2) with SESSION_EXECUTION_AUTHORIZATION
- **Created**: 2026-11-19

## Goal and scope

Define and implement a restricted, closed ICS subset import and export layer for `uritime_urt` without claiming full RFC 5545 compatibility:

1. Publish an explicit ICS subset support matrix (`ics_support_matrix()`) enumerating supported vs rejected components, properties, parameters, `DTSTART`/`TZID`/`RRULE`/`EXDATE`/`RECURRENCE-ID` combinations, and exact `URTError` codes for every out-of-profile case.
2. Separate bounded lexical parsing/validation (`parse_ics()`) from URT descriptor construction (`import_ics()`), enforcing explicit byte/line/component/expansion bounds, rejecting malformed input and network-referencing properties (`VTIMEZONE`, `TZURL`, `ATTACH`, `ALTREP`), preserving original input metadata + loss/rejection diagnostics, and performing strictly data-only operations.
3. Explicitly specify `RECURRENCE-ID` relationship semantics (`STATUS:CANCELLED` -> `exdates`; rescheduled `RECURRENCE-ID` rejected cleanly by default with `unexpressible_recurrence_override` or optionally split into linked v1 descriptors with explicit `original_occurrence_id`, `original_occurrence_at`, `shifted_due_at`, and `relation` without silently rewriting IDs).
4. Implement restricted ICS export (`export_ics()`) for supported v1 descriptors and verify round-trip equivalence, DST gap/fold, `COUNT`, inclusive `UNTIL`, month-end, and `EXDATE` behavior against an independent clean-room reference evaluator in `tests/vectors/ics_subset.json` and `tests/test_urt_005_ics_subset.py`.

## Acceptance criteria

- [x] AC-01: `ics_support_matrix()` enumerates accepted and rejected fields/combinations and exact `URTError` codes for every out-of-profile case.
- [x] AC-02: Supported `DTSTART`/`TZID`/`RRULE`/`EXDATE` cases round-trip through `export_ics()` / `import_ics()` with equivalent pinned-zone occurrence sets across DST gap/fold, `COUNT`, inclusive `UNTIL`, and month-end rules.
- [x] AC-03: `RECURRENCE-ID` defines explicit relationship to the original occurrence and shifted due time, refusing unexpressible cases (`unexpressible_recurrence_override`, `unsupported_ics_range`, `orphan_recurrence_override`) without silent ID mutation.
- [x] AC-04: Bounded parser enforces explicit byte, line, component, and expansion limits, rejects malformed input, and refuses `VTIMEZONE` / `TZURL` / `ATTACH` / `ALTREP` network fetches.
- [x] AC-05: Clean-room independent reference vectors in `tests/vectors/ics_subset.json` confirm the supported subset and report mismatches without silently expanding the profile.
- [x] AC-06: Import and export are strictly data-only operations creating no ledger, goals, tasks, or workers, validated via full `unittest` suite and `governance-check.sh`.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
