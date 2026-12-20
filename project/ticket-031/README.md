# Ticket 031: URT temporal relation boundaries and errors tests

- **ID**: ticket-031
- **Owner**: opencode (session uritime-audit-20261219)
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-20

## Goal and scope

Add deterministic boundary/error tests for URT temporal relations
`before`, `after`, `next`, `previous`, `while` and `until` (URT-006).

## Acceptance criteria

- [ ] AC-01: `after`/`next` wait and wait-deadline boundaries produce waiting vs rejected deterministically.
- [ ] AC-02: `before` plan deadline, margin, inclusive/exclusive boundary and unknown-future policy are verified.
- [ ] AC-03: `previous` cursor boundary and `while`/`until` bounded-duration validation fail closed.
- [ ] AC-04: Tests and full existing URT suite pass; evidence records commands, results and base SHA.

## Session authorization

The user continuation request of 2026-12-19 extends the authorized URITime
audit/refactoring session as `SESSION_EXECUTION_AUTHORIZATION`. No push or
package publication is authorized.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
