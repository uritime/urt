# Ticket 057: Bundle the first five Integration Kit recipes

- **ID**: ticket-057
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2027-01-01

## Goal and scope

Package recipes 01 to 05 of Integration Kit 0.1.0, so that they are available from an installed
wheel without the Kit directory. This is the second part of the CoTutorial adoption
(PLF-44629, AG-GAP-08) and depends on ticket-055.

## Acceptance criteria

- [x] AC-01: Installed recipes match the original digests. Changed, missing or extra files are rejected.
- [x] AC-02: Existing Graph and URT tests and governance checks still pass.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.

<!-- ticket-radar:start -->
## Ticket Radar

Initial planned-scope estimate; advisory only, not execution or merge approval.

| Measure | Initial assessment |
| --- | --- |
| Impact score | 68/100 |
| Complexity | L |
| Estimated effort | 77 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
