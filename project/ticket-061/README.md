# Ticket 061: Separate URT tools from same-named test modules under pytest

- **ID**: ticket-061
- **Owner**: agent:codex
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2027-01-01

## Goal and scope

SESSION_EXECUTION_AUTHORIZATION under the owner's request to complete
overdue project work and dependencies. PLF-44695 (#65) is a prerequisite
of PLF-44687 (#64). The two planned modules named test_run_record.py
collide during pytest collection. Keep the existing collection settings
and give tools a distinct package namespace. No runtime or wheel change.

## Acceptance criteria

- [x] AC-01: Ensure pytest can collect both a tool and a core suite module with the same basename without an import mismatch.
- [x] AC-02: Preserve collection and passing behavior for the existing tools tests under the normal configuration. Do not remove any tests or change import policy.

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
