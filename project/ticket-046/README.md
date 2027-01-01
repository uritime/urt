# Ticket 046: Verify public artifacts with the existing Registry runtime (PLF-44629)

- **ID**: ticket-046
- **Owner**: agent:codex
- **Status**: IN_PROGRESS
- **Workflow state**: PUBLICATION
- **Created**: 2027-01-01

## Goal and scope

Verify public artifacts with the existing Registry runtime.

Consume the official compiler output and existing discovery API. Keep the fixture catalog and the two historical locks intact. Use a distinct development version for unshipped changes.

## Acceptance criteria

- [x] AC-01 — The repository suite collects the nested package tests and passes with the existing URT conformance and governance checks.
- [x] AC-02 — Verify exact bytes against a compiled, pinned catalog. Reject stale, ambiguous, tampered, foreign or over-authorized data. Compare Python and JavaScript discovery results without a network.

## Limits

Registration, branch policy, execution, runtime trust setup and changes to other repositories are excluded. Explicit digests are independent inputs.

## Authorization

The owner requested read-only integration and reuse for the public package on 1 January 2027. This is slice 1 of 4 for PLF-44629, tracked in [issue #40](https://github.com/uritime/urt/issues/40). Each pull request requires independent validation. Production stays on HOLD.

## Verification

The package suite passed 177 tests, included in the repository run. The default configuration passed 411 tests and skipped 30 optional integration cases. With the local Autodo Store at 74f25e9bcc063c5cf5530c9203b76e53fc6b560e, all 441 tests and 428 subtests passed. The ten replay scenarios and five example queries kept production on HOLD and did not dispatch any action. All 70 diagnostic cases matched their first missing evidence, including 58 synthetic inputs, 11 historical examples and one owner observation. No acceptance or deployment is inferred. A clean offline wheel installation passed 177 package tests. The historical profile matrix returned 6 ready metadata projections and 16 unknown results. All 22 retained production HOLD. Python 3.11, 3.12 and 3.13 and Node discovery agreed on the candidate identity of the accepted 0.6.0 artifact and two profile states. Eleven negative integration cases failed closed. No registration was made.
