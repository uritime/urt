# Ticket 049: Validate an explicitly pinned GitHub PR policy bundle (PLF-44629)

- **ID**: ticket-049
- **Owner**: agent:codex
- **Status**: IN_PROGRESS
- **Workflow state**: PUBLICATION
- **Created**: 2027-01-01

## Goal and scope

Validate an explicitly pinned GitHub PR policy bundle.

Bind owner declarations, checks, policy, scope and age. Preserve the 18-digit Graph time boundary and reject a lossy input to six-digit URT. This S ticket owns a single interface. The dependency is ticket-048 in https://github.com/uritime/urt/pull/51.

## Acceptance criteria

- [x] AC-01 — The repository suite collects the nested package tests and passes with the existing URT conformance and governance checks.
- [x] AC-02 — Bind owner declarations, checks, policy, scope and age. Preserve the 18-digit Graph time boundary and reject a lossy input to six-digit URT.

## Limits

No implicit lookup, live registration, execution rights, policy changes or mutation of historical profiles. Separate Graph identity from URT references.

## Authorization

The owner requested read-only integration and reuse for the public package on 1 January 2027. This is slice 4 of 7 for PLF-44629, tracked in [issue #40](https://github.com/uritime/urt/issues/40). Each pull request requires independent validation. Production stays on HOLD.

## Dependent work

The next three tickets for PLF-44629 will add PR comparison, then trace diagnosis, then optional advisory. Each requires acceptance of its predecessor. The original reservation remains unchanged until this ticket is settled.

## Verification

The package suite passed 212 tests, included in the repository run. The default configuration passed 446 tests and skipped 30 optional integration cases. With the local Autodo Store at 74f25e9bcc063c5cf5530c9203b76e53fc6b560e, all 476 tests and 524 subtests passed. The ten replay scenarios and five example queries kept production on HOLD and did not dispatch any action. All 70 diagnostic cases matched their first missing evidence, including 58 synthetic inputs, 11 historical examples and one owner observation. No acceptance or deployment is inferred. A clean offline wheel installation passed 212 package tests. The historical profile matrix returned 6 ready metadata projections and 16 unknown results. All 22 retained production HOLD. The owner policy loader rejected 18 malformed or inconsistent input variants. The installed uritime-urt 0.3.0 and Graph agreed on the precision boundary for 19 timestamps under Python 3.11, 3.12 and 3.13. All seven representable values round-tripped. The remaining twelve retained their original timestamps without a URT projection. The read-only evidence recipe [urn:uritime:urt:artifact-graph:cotutorial:pr-evidence:v1](../../packages/urt-artifact-graph/pr-evidence.cotutorial.md) uses proc://cotutorial/tutorial/verify/v1. Its SHA-256 is fb717343bfccd72a0be40829a8a266dbb8ff19d9c4c4aef7b1b427ef0ba94290.
