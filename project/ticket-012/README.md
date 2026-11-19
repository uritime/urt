# Ticket 012: URT-006: Add explicit migrations and reproducible recovery for URT registry, ledger, and state

- **ID**: ticket-012
- **Owner**: agent:antigravity
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Workstream**: application
- **Origin**: semcod/planfile#394 (URT-006, P2) with SESSION_EXECUTION_AUTHORIZATION
- **Created**: 2026-11-19

## Goal and scope

Implement explicit, resumable, and verifiable schema migrations and multi-store recovery across URT `Registry`, `DeliveryLedger`, `Materializer`, and target `Store` identity without assuming a single cross-database transaction:

1. Strictly read-only preflight (`preflight_urt_stores()`) inspecting store versions, schemas, SHA-256 digests, active cursor/pending/unconfirmed ranges, and Autodo `Store` `UUID/generation` target alignment without creating files, running DDL, or changing file bytes or journal mode.
2. Verified pre-mutation backups (`backup_urt_stores()`) preserving exact byte hashes, cursor/pending batch range, delivery statuses (`acknowledged`, `pending`, `not_submitted`, `unconfirmed`), binding/context digests, and refusing to overwrite an existing sole backup or active writer lease.
3. Explicit step-journaled migration (`migrate_urt_stores()`) supporting deterministic resume across interrupted steps and refusing foreign/unknown/corrupt stores without DDL, plus idempotent re-execution with zero logical ID allocations or `create_goal` calls.
4. Verified restore and target rebinding (`restore_urt_stores()`, `rollback_urt_stores()`) enforcing URT-003 `UUID/generation` + readback proof before enabling handoff, blocking incomplete proof (`restore_handoff_blocked`), and reporting exact restored file hashes + unchanged idempotent sink effect counters.

## Acceptance criteria

- [x] AC-01: Read-only preflight reports all store versions and target alignment without mutating bytes, journal mode, or creating missing files.
- [x] AC-02: Known schema migration preserves verified backup before first DDL and resumes or rolls back deterministically after faults at each step.
- [x] AC-03: Foreign DB, unknown schema version, and incomplete/tampered manifests are rejected without DDL, without adopting files, and without deleting sole backups.
- [x] AC-04: Restore preserves cursor, pending range, all acknowledged/not_submitted/unconfirmed rows, binding/context digests, and UUID/generation target relationships, blocking handoff on incomplete proof.
- [x] AC-05: Retrying a completed migration allocates zero new logical IDs and invokes zero `create_goal` or target operations.
- [x] AC-06: Rollback report records actual restored file paths and SHA-256 hashes and confirms unchanged effect counts without assuming a cross-DB transaction.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
