# Ticket 024: URT NL to URT deterministic benchmark harness

- **ID**: ticket-024
- **Owner**: opencode (session uritime-audit-20261219)
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-20

## Goal and scope

Implement URT-012 deterministic NL-to-URT benchmark harness over 200 synthetic
cases with AST correctness, latency percentiles and error accounting. Generators
are injectable so the harness runs without an LLM and supports model comparison.

## Acceptance criteria

- [ ] AC-01: `build_nl_to_urt_cases(200)` yields 200 unique deterministic cases with valid expected ASTs.
- [ ] AC-02: `run_nl_to_urt_benchmark` reports AST correctness, p50/p95/p99 latency and per-type errors for injected generators.
- [ ] AC-03: New tests and the full existing URT suite pass; evidence records commands, results and base SHA.

## Session authorization

The user continuation request of 2026-12-19 extends the authorized URITime
audit/refactoring session as `SESSION_EXECUTION_AUTHORIZATION`. No push or
package publication is authorized.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
