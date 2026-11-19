# Ticket 010: Hand off plans to materializer with fencing and cancellation (CQRS-019)

- **ID**: ticket-010
- **Owner**: agent:antigravity
- **Status**: IN_PROGRESS
- **Workflow state**: PUBLICATION
- **Authorization**: SESSION_EXECUTION_AUTHORIZATION (`semcod/planfile#422` / `CQRS-019`, user continuation request 2026-11-19)
- **Created**: 2026-11-19

## Goal and scope

Execute `CQRS-019` (`semcod/planfile#422`): pin plan/revision/resolution/ownership/data_binding/outputs_expected and deterministic handoff idempotency keys across `StoreSink`/`DeliveryLedger` and `Materializer`; enforce `target_conflict`, `generation_fenced`, lease fencing, and plan invalidation across `staging`, `dispatch`, and `ack`; refuse unverified remote URL-rejection claims when `remote_fencing_supported=False`; keep unconfirmed/unknown actions explicit for readback/reconcile; and replace plan revisions via immutable retirement without mutating old `Materializer` configuration or cursors.

## Acceptance criteria

- [x] AC-01: Repeated handoff of the same `(plan_id, revision, occurrence_id)` creates one logical Goal in Autodo `Store` with pinned ownership, schedule, inputs, and idempotency key.
- [x] AC-02: Store UUID/generation or ledger target changes produce a controlled `target_conflict` or `generation_fenced` error and zero writes to another database.
- [x] AC-03: Cancellation blocks new dispatches across staging, dispatch, and ack; URL rejection is declared only when `remote_fencing_supported` and remote fencing proof are verified.
- [x] AC-04: Without remote fence/cancel support, in-flight/unknown effects remain explicit (`explicit_readback_reconcile_required`) and complete via readback/reconcile rather than history deletion or fake rollback.
- [x] AC-05: Restart or revision replacement never mutates the retired `Materializer` configuration or cursor to hide a revision, while fencing stale in-flight lease workers.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
