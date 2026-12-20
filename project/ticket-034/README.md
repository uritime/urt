# Ticket 034: URT compatibility migrations and rollback guide

- **ID**: ticket-034
- **Owner**: opencode (session uritime-audit-20261219)
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-20

## Goal and scope

Document INT-004 compatibility matrix, legacy imports, clean install, migration
sequence and rollback procedure for URT ecosystem consumers.

## Acceptance criteria

- [ ] AC-01: `docs/MIGRATION.md` documents supported Python/package version matrix and legacy import guarantees.
- [ ] AC-02: Migration and rollback steps cover registry/state/tzdb/log schema and consumer pinning.
- [ ] AC-03: Governance gate and full URT suite pass; evidence records commands, results and base SHA.

## Session authorization

The user continuation request of 2026-12-19 extends the authorized URITime
audit/refactoring session as `SESSION_EXECUTION_AUTHORIZATION`. No push or
package publication is authorized.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
