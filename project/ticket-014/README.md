# Ticket 014: URT-008: Add controlled binding version superseding, cutoff preview, and fenced cancellation

- **ID**: ticket-014
- **Owner**: agent:antigravity
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Workstream**: application
- **Origin**: semcod/planfile#396 (URT-008, P2) with SESSION_EXECUTION_AUTHORIZATION
- **Created**: 2026-11-19

## Goal and scope

Implement controlled binding version superseding and fenced cancellation across `DeliveryLedger`, `Materializer`, and target `Store` identity without overwriting historical binding specifications, occurrence IDs, receipts, or cursors (`src/uritime_urt/supersede.py`):

1. Strictly read-only supersede preview (`preview_binding_supersede()`) enumerating every known delivery, live target readback status, cutoff boundary, and explicit per-goal classification (`preserve`, `preserve_not_submitted`, `suppress_unsubmitted`, `cancel_scheduled`, `already_cancelled`, `reconcile_required`) with zero target mutations.
2. Durable step-journaled execution (`BindingSupersedeJournal`, `execute_binding_supersede()`) retiring the old `Materializer` fence and invalidating the old binding BEFORE issuing idempotent per-goal cancellations bound to exact `UUID/generation` + `goal_id`, while preserving historical ledger rows and cursors and initializing new immutable binding/materializer versions cleanly.
3. Explicit separation of `scheduled` cancellation (`external_effect_retracted: false`) from `running`/`completed`/`unconfirmed` outcomes (`reconcile_required`, `external_effect_uncertain: true`), deterministic tick-vs-supersede fencing (`stale_supersede_fence`), crash recovery across all execution boundaries, and forward-only rollback planning (`plan_supersede_rollback()`).

## Acceptance criteria

- [x] AC-01: Read-only preview computes exact known goals, readbacks, cutoff boundary, and actions without mutating target or launching workers.
- [x] AC-02: New binding uses distinct immutable ID + lineage without overwriting old `goal_spec`, `reference`, `occurrence_id`, receipts, or old `Materializer` cursor.
- [x] AC-03: Executing and replaying supersede sends zero `create_goal` calls, binds every cancel reply to exact `UUID/generation` + `goal_id`, and rejects mismatched targets.
- [x] AC-04: Running/unconfirmed/completed goals map to `reconcile_required`; scheduled cancellations never claim retraction of already-emitted external effects.
- [x] AC-05: Concurrent tick vs supersede & stale fence checks prevent post-cutoff old batches and reject stale fences deterministically.
- [x] AC-06: Fault-injected restarts across every boundary recover the persisted transition without reactivating old goals or dropping pending/unconfirmed rows.
- [x] AC-07: Rollback requires a fresh binding ID + fresh readback plan without rewinding old cursors or automatically reversing external effects.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
