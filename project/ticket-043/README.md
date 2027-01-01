# Ticket 043: Prepare the URT 0.3.0 sources for a release

- **ID**: ticket-043
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2027-01-01

## Goal and scope

The offline wheel and the sources both say 0.2.0, but the wheel holds 15 Python modules
and the sources 30. Six shared files differ. A version number must identify one content.

This ticket removes the second copy of the version from the code and makes packaging
refuse a wheel that does not match the sources. The release ticket that follows raises
the version to 0.3.0, builds the wheel from the merged sources and updates the documentation.

## Acceptance criteria

- [x] AC-01: The sources read their version from VERSION, and resolutions name the version that produced them.
- [x] AC-02: Packaging stops when the offline wheel of the version is missing or differs from the sources.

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
| Estimated effort | 69 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
