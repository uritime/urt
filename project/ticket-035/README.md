# Ticket 035: URT Python compatibility CI matrix

- **ID**: ticket-035
- **Owner**: opencode (session uritime-audit-20261219)
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-20

## Goal and scope

Add INT-009/INT-004 Python compatibility CI matrix for URT (3.11/3.12/3.13)
with pinned GitHub Actions and no publish or secret access.

## Acceptance criteria

- [ ] AC-01: Workflow runs full URT pytest suite on Python 3.11, 3.12 and 3.13 for push/PR to main.
- [ ] AC-02: Actions are pinned to commit SHAs copied from existing adopted workflows; permissions are read-only.
- [ ] AC-03: Governance gate and full URT suite pass; evidence records commands, results and base SHA.

## Session authorization

The user continuation request of 2026-12-19 extends the authorized URITime
audit/refactoring session as `SESSION_EXECUTION_AUTHORIZATION`. No push or
package publication is authorized.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
