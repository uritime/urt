# Ticket 027: URT synthetic sport E2E temporal scenario

- **ID**: ticket-027
- **Owner**: opencode (session uritime-audit-20261219)
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-20

## Goal and scope

Add a synthetic sport match/training E2E scenario over existing URT APIs:
DST-aware recurring training, match deadline resolution with reschedule
revision immutability, and late-result visibility under a knowledge cutoff.

## Acceptance criteria

- [ ] AC-01: Training recurrence expands deterministically across the Europe/Warsaw DST transition.
- [ ] AC-02: Match deadline changes after reschedule revision without mutating prior intent/resolution.
- [ ] AC-03: Late result is hidden before knowledge cutoff and visible after it.
- [ ] AC-04: New scenario test and the full existing URT suite pass; evidence records commands, results and base SHA.

## Session authorization

The user continuation request of 2026-12-19 extends the authorized URITime
audit/refactoring session as `SESSION_EXECUTION_AUTHORIZATION`. No push or
package publication is authorized.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
