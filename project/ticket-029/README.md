# Ticket 029: URT versioned schema and golden serialization fixtures

- **ID**: ticket-029
- **Owner**: opencode (session uritime-audit-20261219)
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-20

## Goal and scope

Add golden serialization fixtures and versioned JSON Schema regression tests
(URT-010) for all five descriptor kinds, TemporalIntent and Resolution.

## Acceptance criteria

- [ ] AC-01: Versioned schema files exist and validate golden fixtures for instant, interval, relative, rate, schedule.
- [ ] AC-02: Canonical JCS bytes and inline URT URIs match exact golden values; invalid fixtures fail schema/runtime validation.
- [ ] AC-03: TemporalIntent and Resolution golden fixtures validate against their versioned schemas.
- [ ] AC-04: Tests and full existing URT suite pass; evidence records commands, results and base SHA.

## Session authorization

The user continuation request of 2026-12-19 extends the authorized URITime
audit/refactoring session as `SESSION_EXECUTION_AUTHORIZATION`. No push or
package publication is authorized.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
