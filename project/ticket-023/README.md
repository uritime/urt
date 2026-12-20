# Ticket 023: URT deterministic parser and roundtrip property tests

- **ID**: ticket-023
- **Owner**: opencode (session uritime-audit-20261219)
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-20

## Goal and scope

Add deterministic seeded property/fuzz tests (URT-011) for URT parser,
roundtrip, invalid inputs and length limits using only public APIs.

## Acceptance criteria

- [ ] AC-01: Fixed-seed properties verify canonical normalization/idempotence, URI roundtrip and deterministic occurrence expansion.
- [ ] AC-02: Invalid inputs and oversized payloads fail with URTError; interval properties hold for random intervals.
- [ ] AC-03: Property tests and the full existing URT suite pass; evidence records commands, results and base SHA.

## Session authorization

The user continuation request of 2026-12-19 extends the authorized URITime
audit/refactoring session as `SESSION_EXECUTION_AUTHORIZATION`. No push or
package publication is authorized.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
