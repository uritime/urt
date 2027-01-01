# Ticket 060: Record and check the source and inputs for URT test runs

- **ID**: ticket-060
- **Owner**: agent:codex
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2027-01-01

## Goal and scope

SESSION_EXECUTION_AUTHORIZATION under the owner's request to complete
pending project dependencies. PLF-44687 (#64) covers a local command for the
existing URT and Graph suites, a read-only record check and negative controls.
Keep the Integration Kit report intact. The observation grants no acceptance,
deployment or runtime rights.

## Acceptance criteria

- [x] AC-01: The record holds the full commit, clean or modified source state, interpreter and dependency versions, input digests, start and end time, exit code, and passed, failed and skipped counts.
- [x] AC-02: A failed or interrupted run, missing counts or a modified source can never be recorded as a clean pass.
- [x] AC-03: A read-only check rejects a record with a changed field, another commit or changed inputs. No private paths, host names or environment values are written.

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
| Estimated effort | 51 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
