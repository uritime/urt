# Ticket 002: Add typed TemporalIntent, event selectors, deterministic resolution and monitor contracts

- **ID**: ticket-002
- **Owner**: agent:antigravity
- **Status**: IN_PROGRESS
- **Workflow state**: PUBLICATION
- **Authorization**: SESSION_EXECUTION_AUTHORIZATION (user continuation request 2026-11-18)
- **Created**: 2026-11-18

## Goal and scope

Add `CQRS-012` and `CQRS-014` pure contracts above unchanged URT v1 core (`urt.temporal-intent/v1`, `urt.resolution/v1`, `urt.temporal-monitor/v1`, bounded AST validation, deterministic `next`/`previous`/`before`/`after` event selectors, frozen `reference_now`, explicit timezone + DST handling, and completion vs start deadline separation).

## Acceptance criteria

- [x] AC-01: URT v1 core files and reference hashes remain unchanged.
- [x] AC-02: Plan example fixtures (`temporal-intent.json`, `temporal-resolution.json`, `temporal-monitor.json`, `unresolved-before.json`) validate against the new schemas and resolver.
- [x] AC-03: Late events, unpinned aliases, unbounded future `before`, restart invariance, and `Europe/Warsaw` DST transitions behave deterministically without network/LLM/DB I/O.
- [x] AC-04: Full `tests/` suite, `./project/governance-check.sh --base origin/main`, and `wellman check --json` pass.
