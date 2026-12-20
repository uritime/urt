# Ticket 022: URT hardening: deterministic clock and interval algebra

- **ID**: ticket-022
- **Owner**: opencode (session uritime-audit-20261219)
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-19

## Goal and scope

Implement URT-009 deterministic virtual clock and URT-007 interval algebra for
the URT ecosystem audit. Additive only; existing URT v1 public interfaces stay
compatible.

## Acceptance criteria

- [ ] AC-01: `uritime_urt.clock` exposes `Clock`, `SystemClock` and `FakeClock` with deterministic `now`, `advance` and `set` behavior and no sleep.
- [ ] AC-02: `uritime_urt.intervals` provides deterministic intersection, union, overlap and containment for half-open URT intervals including empty/edge cases.
- [ ] AC-03: New regression tests and the full existing URT suite pass.
- [ ] AC-04: Evidence records changed files, commands, results and base SHA.

## Session authorization

The user request of 2026-12-19 explicitly directs executing this audit and
refactoring autonomously as `SESSION_EXECUTION_AUTHORIZATION`. No push or
package publication is authorized.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
