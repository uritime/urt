# Ticket 055: Check recorded Integration Kit reports

- **ID**: ticket-055
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2027-01-01

## Goal and scope

Integration Kit 0.1.0 checks its reports only from its own directory. This ticket moves that
semantic check into the Graph package, so that a retained report can be read elsewhere without
running it again. It is the first part of the CoTutorial adoption (PLF-44629, AG-GAP-08).

## Acceptance criteria

- [x] AC-01: A pinned report is accepted after a move and rejected after any change or contradictory claim. FAIL, NOT_RUN and PARTIAL stay as recorded.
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
| Estimated effort | 68 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
