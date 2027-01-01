# Ticket 041: Diagnose URT evidence across eight delivery stages (PLF-44629)

- **ID**: ticket-041
- **Owner**: agent:codex
- **Status**: IN_PROGRESS
- **Workflow state**: PUBLICATION
- **Created**: 2027-01-01

## Goal and scope

Identify the first missing or contradictory observation in the eight-stage delivery record for the URT Artifact Graph package.

Add a read-only Python module, a provenance index, a corpus and its tests. The 0.5.0 distribution metadata stays fixed until the dependent advisory and packaging PR.

## Acceptance criteria

- [x] AC-01 — The repository suite collects the nested package tests and passes with the existing URT conformance and governance checks.
- [x] AC-02 — All 136 package tests pass and all 70 deterministic diagnoses match the corpus. Preserve independent event and observation times and the distinction between merge and deployment.

## Limits

Synthetic cases, public metadata and owner reports cannot attest to a runtime. Verify only these four manifest files. Never dispatch, retry, approve or promote a case.

## Authorization

The owner supplied the 0.6.0 upgrade for the existing GitHub package on 1 January 2027. This is slice 1 of 2 for PLF-44629, tracked in [issue #40](https://github.com/uritime/urt/issues/40). Each pull request requires independent validation. Production stays on HOLD.

## Verification

The package suite passed 136 tests, included in the repository run. The default configuration passed 367 tests and skipped 30 optional integration cases. With the local Autodo Store at 74f25e9bcc063c5cf5530c9203b76e53fc6b560e, all 397 tests and 405 subtests passed. The ten replay scenarios and five example queries kept production on HOLD and did not dispatch any action. All 70 diagnostic cases matched their first missing evidence, including 58 synthetic inputs, 11 historical examples and one owner observation. No acceptance or deployment is inferred.
