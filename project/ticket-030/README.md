# Ticket 030: URT optional protobuf schema and stdlib codec

- **ID**: ticket-030
- **Owner**: opencode (session uritime-audit-20261219)
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-20

## Goal and scope

Add an optional proto3 schema (`tools/urt_v1.proto`) and deterministic
stdlib-only wire codec (`tools/urt_proto.py`) for normalized URT v1
descriptors, with golden fixtures and fail-closed decode tests.

## Acceptance criteria

- [ ] AC-01: Proto schema covers all five descriptor kinds with stable field numbers.
- [ ] AC-02: Stdlib codec roundtrips all five descriptor kinds deterministically and matches golden wire bytes.
- [ ] AC-03: Truncated, unknown, duplicate or ambiguous wire input fails closed with `URTError`.
- [ ] AC-04: Tests and full existing URT suite pass; evidence records commands, results and base SHA.

## Session authorization

The user continuation request of 2026-12-19 extends the authorized URITime
audit/refactoring session as `SESSION_EXECUTION_AUTHORIZATION`. No push or
package publication is authorized.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
