# Ticket 028: URT time semantics and injected resolver context tests

- **ID**: ticket-028
- **Owner**: opencode (session uritime-audit-20261219)
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-20

## Goal and scope

Add deterministic tests documenting and verifying URT-003/URT-005 time
semantics: occurred_at vs recorded_at (knowledge cutoff), scheduled_at
(accepted-plan boundary) vs resolved_at (resolution metadata), and injected
reference_now/timezone determinism.

## Acceptance criteria

- [ ] AC-01: occurred_at controls event time/order while recorded_at controls knowledge cutoff visibility.
- [ ] AC-02: accepted-plan planned_for controls scheduled deadline; resolved_at changes resolution metadata only.
- [ ] AC-03: Injected timezone/reference_now determine identical results and later resolved_at does not drift descriptor.
- [ ] AC-04: Tests and full existing URT suite pass; evidence records commands, results and base SHA.

## Session authorization

The user continuation request of 2026-12-19 extends the authorized URITime
audit/refactoring session as `SESSION_EXECUTION_AUTHORIZATION`. No push or
package publication is authorized.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
