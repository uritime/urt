# Ticket 025: URT governance POA process descriptor and error catalog

- **ID**: ticket-025
- **Owner**: opencode (session uritime-audit-20261219)
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-20

## Goal and scope

Resolve the existing `GOV-POA-MISSING` and `GOV-LOGS-MISSING` wellman findings
for `uritime/urt` by declaring a canonical deterministic POA process descriptor,
assigning `errors/**` ownership to governance in the local manifest and adding
the consumer error catalog `errors/README.md`.

## Acceptance criteria

- [ ] AC-01: `.governance/poa.json` is valid `poa.process/v1` with acyclic deterministic steps.
- [ ] AC-02: `errors/README.md` exists and is owned by governance in `.governance/manifest.json`.
- [ ] AC-03: `wellman check` no longer reports `GOV-POA-MISSING` or `GOV-LOGS-MISSING`; governance gate passes.
- [ ] AC-04: Evidence records commands, results and base SHA.

## Session authorization

The user continuation request of 2026-12-19 extends the authorized URITime
audit/refactoring session as `SESSION_EXECUTION_AUTHORIZATION`. No push or
package publication is authorized.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
