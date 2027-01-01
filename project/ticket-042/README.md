# Ticket 042: Add native advisory support to URT Artifact Graph 0.6.0 (PLF-44629)

- **ID**: ticket-042
- **Owner**: agent:codex
- **Status**: IN_PROGRESS
- **Workflow state**: PUBLICATION
- **Created**: 2027-01-01

## Goal and scope

Package URT Artifact Graph 0.6.0 with the native SubLLM advisory interface and versioned question profiles.

Reuse the accepted diagnostic resolver. The optional native advisor can abstain but cannot rewrite its evidence or invoke another model. Preserve the existing repository package, workflows and discovery.

## Acceptance criteria

- [x] AC-01 — The repository suite collects the nested package tests and passes with the existing URT conformance and governance checks.
- [x] AC-02 — All 161 package tests and 70 expected diagnoses pass. The offline run reports 70 model cases not run and no accuracy. Execution and acceptance stay disabled.
- [x] AC-03 — Verify the 33 manifest files, build both distributions offline, install the wheel without an index and smoke-test all five commands.

## Limits

Confidence calibration and real model quality remain unknown. Evidence is advisory. Production stays on HOLD and Wellmanifest conformance stays INCOMPLETE.

## Authorization

The owner supplied the 0.6.0 upgrade for the existing GitHub package on 1 January 2027. This is slice 2 of 2 for PLF-44629, tracked in [issue #40](https://github.com/uritime/urt/issues/40). Each pull request requires independent validation. Production stays on HOLD.

## Verification

The package suite passed 161 tests, included in the repository run. The default configuration passed 392 tests and skipped 30 optional integration cases. With the local Autodo Store at 74f25e9bcc063c5cf5530c9203b76e53fc6b560e, all 422 tests and 405 subtests passed. The ten replay scenarios and five example queries kept production on HOLD and did not dispatch any action. All 70 diagnostic cases matched their first missing evidence, including 58 synthetic inputs, 11 historical examples and one owner observation. No acceptance or deployment is inferred. All 33 package files match the source export. The wheel and source distribution passed content and metadata checks. Fresh no-index installations ran all five entry points and 161 tests each on Python 3.11.13, 3.12.0 and 3.13.7. Six of 22 profile cases had ready metadata and sixteen reported UNKNOWN/HOLD. Execution and acceptance stayed disabled in every case.
