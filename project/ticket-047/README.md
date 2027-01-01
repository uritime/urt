# Ticket 047: Compare the recorded process URIs with pinned schemas and resolvers (PLF-44629)

- **ID**: ticket-047
- **Owner**: agent:codex
- **Status**: IN_PROGRESS
- **Workflow state**: PUBLICATION
- **Created**: 2027-01-01

## Goal and scope

Compare the recorded process URIs with pinned schemas and resolvers.

Compare each legacy address and both proposed forms against actual field-specific schemas and read-only resolvers. Keep registration distinct from syntax.

## Acceptance criteria

- [x] AC-01 — The repository suite collects the nested package tests and passes with the existing URT conformance and governance checks.
- [x] AC-02 — Replay positive and negative resolver checks against pinned sources and preserve original addresses on disagreement.

## Limits

A candidate URI passing a single schema does not authorize replacing a published identifier.

## Authorization

The owner requested read-only integration and reuse for the public package on 1 January 2027. This is slice 2 of 4 for PLF-44629, tracked in [issue #40](https://github.com/uritime/urt/issues/40). Each pull request requires independent validation. Production stays on HOLD.

## Verification

The package suite passed 188 tests, included in the repository run. The default configuration passed 422 tests and skipped 30 optional integration cases. With the local Autodo Store at 74f25e9bcc063c5cf5530c9203b76e53fc6b560e, all 452 tests and 472 subtests passed. The ten replay scenarios and five example queries kept production on HOLD and did not dispatch any action. All 70 diagnostic cases matched their first missing evidence, including 58 synthetic inputs, 11 historical examples and one owner observation. No acceptance or deployment is inferred. A clean offline wheel installation passed 188 package tests. The historical profile matrix returned 6 ready metadata projections and 16 unknown results. All 22 retained production HOLD. The pinned comparison checks operation forms and resolver outputs without routing to any live operation.
