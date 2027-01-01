# Ticket 039: Add the URT artifact graph replay and planner (PLF-44629)

- **ID**: ticket-039
- **Owner**: agent:codex
- **Status**: IN_PROGRESS
- **Workflow state**: PUBLICATION
- **Created**: 2027-01-01

## Goal and scope

Add the read-only artifact impact planner and historical replay from URT Artifact Graph 0.5.0 in a separate package directory.

Keep the replay, planner and pinned public examples together. The repository test adapter exposes the nested source directory only during pytest. The installed uritime-urt distribution stays unchanged.

## Acceptance criteria

- [x] AC-01 — The repository suite collects the nested package tests and passes with the existing URT conformance and governance checks.
- [x] AC-02 — The planner tests pass. Ten scenarios and five example queries replay locally with production on HOLD and dispatch disabled.

## Limits

Historical examples contain declared review metadata. They cannot establish current branch policy or authorize execution. Packaging and project profiles follow after this slice is accepted.

## Authorization

The owner requested local execution and GitHub publication on 1 January 2027. This is slice 1 of 2 for PLF-44629, tracked in [issue #40](https://github.com/uritime/urt/issues/40). Each pull request requires independent validation. Production stays on HOLD.

## Verification

The package suite passed 13 tests, included in the repository run. The default configuration passed 244 tests and skipped 30 optional integration cases. With the local Autodo Store at 74f25e9bcc063c5cf5530c9203b76e53fc6b560e, all 274 tests and 170 subtests passed. The ten replay scenarios and five example queries kept production on HOLD and did not dispatch any action.
