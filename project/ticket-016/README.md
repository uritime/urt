# Ticket 016: Harden selector anchor key direction isolation and fail-closed knowledge cutoff

- **ID**: ticket-016
- **Owner**: agent:antigravity
- **Status**: IN_PROGRESS
- **Workflow state**: PUBLICATION
- **Created**: 2026-11-19

## Goal and scope

Harden two Validator advisory findings in `uritime_urt` selector resolution:

1. Include `node["op"]` in `selector_anchor_key` fallback JCS digests when `selector_id` is omitted so `next` and `previous` nodes with identical selector objects cannot cross-alias in `pinned_anchors`.
2. Enforce fail-closed `knowledge_cutoff` filtering in `_match_single_source_event` so events lacking a valid `recorded_at` string are excluded instead of bypassing the knowledge cutoff.

## Acceptance criteria

- [x] AC-01: `wellman run -- .venv/bin/python -m unittest discover -s tests -p 'test_*.py'` passes with new regression assertions covering direction isolation and missing `recorded_at` rejection.
- [x] AC-02: `./project/governance-check.sh --base origin/main` reports `GOV-PASS` and `wellman check --json` reports `0` errors and `0` warnings.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
