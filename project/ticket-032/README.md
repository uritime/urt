# Ticket 032: URT time semantics and serialization mapping docs

- **ID**: ticket-032
- **Owner**: opencode (session uritime-audit-20261219)
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-20

## Goal and scope

Document URT temporal field semantics (`occurred_at`, `recorded_at`,
`scheduled_at`/`planned_for`, `resolved_at`, `reference_now`, `knowledge_cutoff`)
and the versioned serialization contract (JSON Schema/JCS and optional
Protobuf mapping) for URT-005 and URT-010.

## Acceptance criteria

- [ ] AC-01: `docs/TIME_SEMANTICS.md` maps every temporal role to concrete URT fields and deterministic rules.
- [ ] AC-02: `docs/SERIALIZATION.md` documents versioned schemas, canonical JCS/URI outputs and optional Protobuf field mapping.
- [ ] AC-03: Governance gate and full URT suite pass; evidence records commands, results and base SHA.

## Session authorization

The user continuation request of 2026-12-19 extends the authorized URITime
audit/refactoring session as `SESSION_EXECUTION_AUTHORIZATION`. No push or
package publication is authorized.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
