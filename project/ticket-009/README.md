# Ticket 009: Qualify durable URT horizon materializer and 3-store manifest (URT-002)

- **ID**: ticket-009
- **Owner**: agent:antigravity
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Authorization**: SESSION_EXECUTION_AUTHORIZATION (user continuation request 2026-11-19, `semcod/planfile#390` / `URT-002`)
- **Created**: 2026-11-19

## Goal and scope

Execute `URT-002` (`semcod/planfile#390`): implement read-only 3-store (`Materializer` cursor state, `DeliveryLedger`, and optional Autodo SQLite `Store`) manifest inspection and a reproducible multiprocess fault-injection & supervision benchmark harness in `src/uritime_urt/materializer_qualification.py`, expose `urt materializer inspect-manifest` and `urt materializer qualify` in `src/uritime_urt/cli.py`, add tests in `tests/test_materializer_qualification.py`, and commit the real Autodo-backed qualification report in `evidence/urt-002-materializer-qualification.json`.

No changes to core `Materializer`/`DeliveryLedger` schemas, URT v1 hashes, `docs/**`, `pyproject.toml`, or live GPU/model/network execution.

## Acceptance criteria

- [x] AC-01: Multiprocess OS-exit fault injection across all 4 commit boundaries (`state_claim_commit`, `target_create_before_ledger_ack`, `ledger_ack_before_cursor_complete`, `after_cursor_complete`) resumes cleanly against real SQLite + Autodo `Store` with zero duplicate logical goals.
- [x] AC-02: Overlapping ticks, stale-fence rejection without cursor SQLite write lock held during `create_goal`, forward/backward clock jumps, empty/partial horizons, late ACK replay past catch-up, same-ID binding/anchor/policy mutation refusal, unconfirmed window-close blocking proof, and `URT-003` target-upgrade manifest consistency pass in automated tests.
- [x] AC-03: `urt materializer inspect-manifest` (read-only across all 3 stores) and `urt materializer qualify` CLI subcommands work cleanly and produce `evidence/urt-002-materializer-qualification.json` with explicit `non_claims`.
- [x] AC-04: Full URT + Autodo unittest suite, Node conformance runner, `./project/governance-check.sh --base origin/main`, `wellman check --json`, and independent Validator merge pass.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
