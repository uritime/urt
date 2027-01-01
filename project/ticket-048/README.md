# Ticket 048: Project exact PR evidence through URTLog and URI Bus without dispatch (PLF-44629)

- **ID**: ticket-048
- **Owner**: agent:codex
- **Status**: IN_PROGRESS
- **Workflow state**: PUBLICATION
- **Created**: 2027-01-01

## Goal and scope

Project exact PR evidence through URTLog and URI Bus without dispatch.

Map only supplied evidence into existing URTLog and URI Bus read APIs. Retain the exact instant, observation time, revision and evidence provenance without reconstructing missing data.

## Acceptance criteria

- [x] AC-01 — The repository suite collects the nested package tests and passes with the existing URT conformance and governance checks.
- [x] AC-02 — Compare round-trip identity and time for materialized read-only records. Preserve unknowns, rejected precision loss and missing approval on the historical cohort.

## Limits

No network, subscriptions, real service writes, fabricated tested tree, review or deployment. Aggregates cannot act as PR receipts.

## Authorization

The owner requested read-only integration and reuse for the public package on 1 January 2027. This is slice 3 of 4 for PLF-44629, tracked in [issue #40](https://github.com/uritime/urt/issues/40). Each pull request requires independent validation. Production stays on HOLD.

## Verification

The package suite passed 202 tests, included in the repository run. The default configuration passed 436 tests and skipped 30 optional integration cases. With the local Autodo Store at 74f25e9bcc063c5cf5530c9203b76e53fc6b560e, all 466 tests and 499 subtests passed. The ten replay scenarios and five example queries kept production on HOLD and did not dispatch any action. All 70 diagnostic cases matched their first missing evidence, including 58 synthetic inputs, 11 historical examples and one owner observation. No acceptance or deployment is inferred. A clean offline wheel installation passed 202 package tests. The historical profile matrix returned 6 ready metadata projections and 16 unknown results. All 22 retained production HOLD. Only the existing read-only event projection APIs were used. No delivery, acceptance or URI Bus transport is implied. Python 3.11 through 3.13 and the installed wheel agreed on 70 traces, with 57 projections and 13 unknown results. All 19 fault probes behaved as expected. The historical Planfile PR #814 contains two observations with four missing bindings. The separate 103-PR sample is aggregate only. The native verifier (proc://cotutorial/tutorial/verify/v1) passed eight read-only probes against that historical example with [urn:uritime:urt:artifact-graph:cotutorial:pr-evidence:v1](../../packages/urt-artifact-graph/pr-evidence.cotutorial.md) at SHA-256 fb717343bfccd72a0be40829a8a266dbb8ff19d9c4c4aef7b1b427ef0ba94290.
