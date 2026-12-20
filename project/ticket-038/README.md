# Ticket 038: Shared LOG PLAN URI URN URT golden contract fixtures

- **ID**: ticket-038
- **Owner**: opencode (session uritime-audit-20261219)
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-20

## Goal and scope

Add shared versioned golden fixtures (INT-003) for LOG/PLAN DSL records,
URL/URI/URN/URT identifiers, status sets and typed errors.

## Acceptance criteria

- [x] AC-01: Golden fixture contains versioned schema, identifiers, LOG/PLAN DSL records, statuses and errors.
- [x] AC-02: Regression test validates URT descriptor/URI roundtrip, identifier syntax, DSL prefix/status consistency and error code uniqueness.
- [x] AC-03: Tests and full existing URT suite pass; evidence records commands, results and base SHA.

## Session authorization

The user continuation request of 2026-12-19 extends the authorized URITime
audit/refactoring session as `SESSION_EXECUTION_AUTHORIZATION`. No push or
package publication is authorized.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
