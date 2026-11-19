# Ticket 017: Fail-closed malformed recorded_at and occurred_at timestamps in selectors

- **ID**: ticket-017
- **Owner**: agent:antigravity
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-11-19

## Goal and scope

Resolve the validator advisory finding on `uritime/urt` PR #16 in `src/uritime_urt/selectors.py`:
when `knowledge_cutoff` is configured (or when scanning raw `occurred_at` event timestamps),
non-empty malformed timestamps must fail closed by excluding the malformed event candidate
rather than raising `URTError` and aborting selection across the remaining valid stream events.

## Acceptance criteria

- [x] AC-01: `_parse_event_instant` returns `None` for non-string, blank, or invalid ISO-8601 strings raising `URTError`, so `_match_single_source_event` excludes malformed `recorded_at` and `occurred_at` candidates cleanly across `select_next_event`, `select_previous_event`, and `select_across_sources`.
- [x] AC-02: Regression tests verify malformed `recorded_at` and `occurred_at` events fail closed while subsequent valid events in the same stream continue to match.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
