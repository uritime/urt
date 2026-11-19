# Ticket 015: URT-009: Evaluate urt URI scheme name, dual-runner interoperability, and RFC 7595 draft

- **ID**: ticket-015
- **Owner**: agent:antigravity
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Workstream**: application
- **Origin**: semcod/planfile#397 (URT-009, P2) with SESSION_EXECUTION_AUTHORIZATION
- **Created**: 2026-11-19

## Goal and scope

Evaluate the `urt:` URI scheme prefix against authoritative public registries, measure dual-runner (`Python` + `Node.js`) conformance parity against `tests/vectors/conformance-v1.json`, and produce a machine-checked RFC 7595 registration draft & v1 compatibility plan in `src/uritime_urt/registration.py` and `planning/URT-009-URI-SCHEME-EVALUATION-AND-RFC7595-DRAFT.md` without altering existing `urt:v1:...` / `urt:v1:occurrence:...` identifiers or making any external IANA/IETF submission claims.

## Acceptance criteria

- [x] AC-01: Name evaluation records verified sources and observation date (`2026-11-19`), documents collision status in IANA URI Schemes & URN registries, and states experimental profile scope.
- [x] AC-02: Two independent implementations (`uritime_urt.conformance` in Python and `tools/urt_conformance_runner.mjs` in Node.js) achieve verified 100% parity against `tests/vectors/conformance-v1.json` + `tzif-2026f.json`.
- [x] AC-03: RFC 7595 Section 7.4 draft covers ABNF syntax, US-ASCII/UTF-8 encoding, JCS canonicalization, security considerations, interoperability, and owner contact fields.
- [x] AC-04: Draft explicitly states SHA-256 proves content integrity only (never issuer identity or execution authority) and `parse_uri` performs zero network dereference or task execution.
- [x] AC-05: Compatibility plan defines versioned dual-parse coexistence without rewriting historical `urt:v1:...` or `urt:v1:occurrence:...` identifiers in place.
- [x] AC-06: Preparation marks lifecycle stage `local_repository_draft` and never claims IANA registration or IETF standard approval.
- [x] AC-07: External submission state explicitly records `submitted: false` and `iana_ticket_id: null` with zero fabricated external identifiers.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
