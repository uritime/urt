# Ticket 045: Ship the URT 0.3.0 offline wheel

- **ID**: ticket-045
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2027-01-01

## Goal and scope

Add the offline wheel built from the 0.3.0 sources merged in ticket-043 and ticket-044, and
describe the release in README and CHANGELOG. The 0.2.0 wheel never matched the sources of
that version and leaves `wheelhouse/`; it stays in the Git history.

Nothing is published to PyPI.

## Acceptance criteria

- [x] AC-01: The offline wheel 0.3.0 contains exactly the files of src/uritime_urt and installs without a network.
- [x] AC-02: MANIFEST.sha256 matches every file it lists.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.

<!-- ticket-radar:start -->
## Ticket Radar

Initial planned-scope estimate; advisory only, not execution or merge approval.

| Measure | Initial assessment |
| --- | --- |
| Impact score | 52/100 |
| Complexity | M |
| Estimated effort | 56 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
