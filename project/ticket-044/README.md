# Ticket 044: Release URT 0.3.0

- **ID**: ticket-044
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2027-01-01

## Goal and scope

Release the merged sources as 0.3.0. The 0.2.0 wheel predates half of the modules, so its
number cannot be reused. The new wheel is built from the sources merged in ticket-043.

Nothing is published to PyPI.

## Acceptance criteria

- [x] AC-01: The offline wheel 0.3.0 contains exactly the files of src/uritime_urt and installs without a network.
- [x] AC-02: State written by the 0.2.0 wheel opens in 0.3.0 with unchanged references.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.

<!-- ticket-radar:start -->
## Ticket Radar

Initial planned-scope estimate; advisory only, not execution or merge approval.

| Measure | Initial assessment |
| --- | --- |
| Impact score | 60/100 |
| Complexity | L |
| Estimated effort | 64 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
