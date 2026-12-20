# Ticket 026: URT documentation index

- **ID**: ticket-026
- **Owner**: opencode (session uritime-audit-20261219)
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-20

## Goal and scope

Add a documentation index `docs/README.md` resolving `GOV-DOCS-INDEX-MISSING`
and linking all existing URT documents.

## Acceptance criteria

- [ ] AC-01: `docs/README.md` indexes every existing document in `docs/` with working relative links.
- [ ] AC-02: `wellman check` no longer reports `GOV-DOCS-INDEX-MISSING`; governance gate passes.
- [ ] AC-03: Evidence records commands, results and base SHA.

## Session authorization

The user continuation request of 2026-12-19 extends the authorized URITime
audit/refactoring session as `SESSION_EXECUTION_AUTHORIZATION`. No push or
package publication is authorized.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
