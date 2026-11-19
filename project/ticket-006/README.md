# Ticket 006: Run portable URT conformance on Python 3.12 and Node in CI

- **ID**: ticket-006
- **Owner**: agent:codex
- **Status**: IN_PROGRESS
- **Workflow state**: PUBLICATION
- **Authorization**: SESSION_EXECUTION_AUTHORIZATION for continuous URT conformance verification
- **Created**: 2026-11-18

## Goal and scope

Run portable URT conformance tests on Python 3.12 and Node 22 for pull requests and main. The suite checks runner parity and imports using the committed vectors.

## Acceptance criteria

- AC-01: The workflow runs the committed dual-runner suite against the candidate package.
- AC-02: The hosted check passes on the PR and reruns after merge on main.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.

<!-- ticket-radar:start -->
## Ticket Radar

Initial planned-scope estimate; advisory only, not execution or merge approval.

| Measure | Initial assessment |
| --- | --- |
| Impact score | 48/100 |
| Complexity | M |
| Estimated effort | 44 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
