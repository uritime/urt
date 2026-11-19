# Ticket 005: Keep URT conformance independent of socket on Python 3.12

- **ID**: ticket-005
- **Owner**: agent:codex
- **Status**: IN_PROGRESS
- **Workflow state**: PUBLICATION
- **Authorization**: SESSION_EXECUTION_AUTHORIZATION for the URT-001 compatibility correction
- **Created**: 2026-11-18

## Goal and scope

Report the installed rfc8785 version without loading socket through Python 3.12 distribution metadata.

## Acceptance criteria

- AC-01: The isolated Python runner passes the existing socket-import regression with the pinned distribution.
- AC-02: The entire suite passes against the real Autodo source before independent review.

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
