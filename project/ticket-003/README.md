# Ticket 003: Share SQLite connection lifecycle

- **ID**: ticket-003
- **Owner**: agent:antigravity
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Authorization**: SESSION_EXECUTION_AUTHORIZATION (user requested refactorings from the duplication report)
- **Created**: 2026-11-18

## Goal and scope

Share the SQLite connection lifecycle of the content registry, delivery ledger,
and materializer. Each store retains its own schema guards, path handling, and
write transaction boundaries.

## Acceptance criteria

- [x] AC-01: All three stores reuse a single connection lifecycle. The scoped reDUP scan no longer reports the `_connection` duplicate.
- [x] AC-02: Read and write modes, durability, error codes, and schema guard behavior stay compatible. All 172 URT tests passed, including the local Autodo Store tests. The governance check passed.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.

<!-- ticket-radar:start -->
## Ticket Radar

Initial planned-scope estimate; advisory only, not execution or merge approval.

| Measure | Initial assessment |
| --- | --- |
| Impact score | 56/100 |
| Complexity | M |
| Estimated effort | 60 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
