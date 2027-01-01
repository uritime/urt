# Ticket 050: Compare PR reports against the pinned owner profile (PLF-44629)

- **ID**: ticket-050
- **Owner**: agent:codex
- **Status**: IN_PROGRESS
- **Workflow state**: PUBLICATION
- **Created**: 2027-01-01

## Goal and scope

Compare PR reports against the pinned owner profile.

Use the exact profile state and a trusted byte pin for PR review replay. Require exact policy age, source binding and scope. This S ticket owns a single interface. The dependency is ticket-049 in https://github.com/uritime/urt/pull/52.

## Acceptance criteria

- [x] AC-01 — The repository suite collects the nested package tests and passes with the existing URT conformance and governance checks.
- [x] AC-02 — Use the exact profile state and a trusted byte pin for PR review replay. Require exact policy age, source binding and scope.

## Limits

No implicit lookup, live registration, execution rights, policy changes or mutation of historical profiles. Separate Graph identity from URT references.

## Authorization

The owner requested read-only integration and reuse for the public package on 1 January 2027. This is slice 5 of 7 for PLF-44629, tracked in [issue #40](https://github.com/uritime/urt/issues/40). Each pull request requires independent validation. Production stays on HOLD.

## Verification

The package suite passed 222 tests, included in the repository run. The default configuration passed 456 tests and skipped 30 optional integration cases. With the local Autodo Store at 74f25e9bcc063c5cf5530c9203b76e53fc6b560e, all 486 tests and 542 subtests passed. The ten replay scenarios and five example queries kept production on HOLD and did not dispatch any action. All 70 diagnostic cases matched their first missing evidence, including 58 synthetic inputs, 11 historical examples and one owner observation. No acceptance or deployment is inferred. A clean offline wheel installation passed 222 package tests. The historical profile matrix returned 6 ready metadata projections and 16 unknown results. All 22 retained production HOLD. The owner policy loader rejected 18 malformed or inconsistent input variants. The installed uritime-urt 0.3.0 and Graph agreed on the precision boundary for 19 timestamps under Python 3.11, 3.12 and 3.13. All seven representable values round-tripped. The remaining twelve retained their original timestamps without a URT projection. The first full run on the earlier #52 base timed out during the loopback cache conflict test. The unchanged resolver suite then passed on both the base and candidate. The complete rerun retained the 150 ms deadline and all assertions. After #53 the three new precision tests ran against the installed 0.3.0 core. The local owner-policy replay used three checks for historical PR #51. Reducing the exact import cutoff to whole seconds lost visibility, so the projection was withheld. The next whole-second read returned consistent metadata only. The read-only evidence recipe [urn:uritime:urt:artifact-graph:cotutorial:pr-evidence:v1](../../packages/urt-artifact-graph/pr-evidence.cotutorial.md) uses proc://cotutorial/tutorial/verify/v1. Its SHA-256 is fb717343bfccd72a0be40829a8a266dbb8ff19d9c4c4aef7b1b427ef0ba94290.
