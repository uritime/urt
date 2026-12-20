# Ticket 033: URT ecosystem ownership and dependency ADR

- **ID**: ticket-033
- **Owner**: opencode (session uritime-audit-20261219)
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-20

## Goal and scope

Record the architecture decision record (INT-002) for parser, store, runtime
and executor ownership, acyclic dependency direction and facade boundaries
across `uritime/urt`, `uritime/urtlog` and `uritime/uribus`.

## Acceptance criteria

- [ ] AC-01: `docs/ARCHITECTURE.md` records module ownership and dependency direction.
- [ ] AC-02: ADR documents no-cycle/no-duplicate invariants and facade compatibility rules.
- [ ] AC-03: Governance gate and full URT suite pass; evidence records commands, results and base SHA.

## Session authorization

The user continuation request of 2026-12-19 extends the authorized URITime
audit/refactoring session as `SESSION_EXECUTION_AUTHORIZATION`. No push or
package publication is authorized.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
