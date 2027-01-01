# Ticket 040: Package URT Artifact Graph 0.5.0 with versioned profiles and local assistance (PLF-44629)

- **ID**: ticket-040
- **Owner**: agent:codex
- **Status**: IN_PROGRESS
- **Workflow state**: PUBLICATION
- **Created**: 2027-01-01

## Goal and scope

Complete the separate URT Artifact Graph 0.5.0 distribution with pinned project profiles, optional local assistance and three read-only commands.

Reuse the reviewed deterministic replay. Keep the optional local model behind explicit user input and package only the allowlisted public sources. Leave the existing URT package and its release configuration unchanged.

## Acceptance criteria

- [x] AC-01 — The repository suite collects the nested package tests and passes with the existing URT conformance and governance checks.
- [x] AC-02 — All 99 export tests pass. The 22 cases include six ready metadata views and sixteen holds. No response grants execution, acceptance or dispatch.
- [x] AC-03 — Build and inspect both archives in a clean directory, install the wheel without an index and smoke-test all three commands. The 25 export files retain their approved bytes.

## Limits

The optional adapter is exercised with synthetic input. No live model benchmark, production policy or protected approval follows from its output. Full standards conformance remains INCOMPLETE.

## Authorization

The owner requested local execution and GitHub publication on 1 January 2027. This is slice 2 of 2 for PLF-44629, tracked in [issue #40](https://github.com/uritime/urt/issues/40). Each pull request requires independent validation. Production stays on HOLD.

## Verification

The package suite passed 99 tests, included in the repository run. The default configuration passed 330 tests and skipped 30 optional integration cases. With the local Autodo Store at 74f25e9bcc063c5cf5530c9203b76e53fc6b560e, all 360 tests and 189 subtests passed. The ten replay scenarios and five example queries kept production on HOLD and did not dispatch any action. All 25 package files match the source export. The wheel and source distribution passed content and metadata checks. Fresh no-index installations ran all three entry points and 99 tests each on Python 3.11.13, 3.12.0 and 3.13.7. Six of 22 profile cases had ready metadata and sixteen reported UNKNOWN/HOLD. Execution and acceptance stayed disabled in every case.
