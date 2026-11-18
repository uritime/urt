# Ticket 001: Adopt wellmanifest/new-project 0.20.160 governance and qualify URT 0.2.0

- **ID**: ticket-001
- **Owner**: agent:antigravity
- **Status**: IN_PROGRESS
- **Workflow state**: PUBLICATION
- **Created**: 2026-11-18
- **Approval Evidence**: SESSION_EXECUTION_AUTHORIZATION (user-approved URT repository bootstrap and URT+Autodo 0.2.0 integration in conversation f64b0a0e-15d8-481d-baa5-4229fc97e8d3)

## Goal and scope

SESSION_EXECUTION_AUTHORIZATION: Adopt pinned `wellmanifest/new-project` `0.20.160` (`2b2b470ab9c720cc5e613199ee19a60b0715b8c0`) native governance on `uritime/urt`, bind `required-checks.json` (`uritime/urt`), wire `pyproject.toml` packaging scope (`[tool.wellmanifest]` and `[tool.pytest.ini_options]`) through `bootstrap_packaging_scope.py`, configure workstream ownership (`application`, `governance`, `integration`), and record offline end-to-end qualification (`165` URT unit/integration tests + `examples/materializer_demo.py`) against the merged `uritime/autodo` `0.2.0` Store.

## Acceptance criteria

- [x] AC-01 (`wellmanifest/new-project` `0.20.160`): Pinned governance files, `manifest.lock.json`, `agent_host_check.py`, `check_required_checks.py`, `./project/governance-check.sh --base main` (`GOV-PASS`), and `wellman check --json` (`error_count: 0`) pass cleanly.
- [x] AC-02 (`URT + Autodo 0.2.0` qualification): Unbroken 165-test URT suite (`unittest discover` with `AUTODO_SOURCE` pointing to `uritime/autodo` `81090f5`) passes (`Ran 165 tests in 12.782s — OK`, 0 skipped), `examples/materializer_demo.py --autodo-source` passes under `wellman run` (`3` goals, `1` action, `0` model calls on recovery, generation mismatch refused), and both wall-clock timing tests (`test_expired_claim...`, `test_elapsed_lease_expiry...`) pass individually under `wellman run` (`qualification-0.2.0.json` recorded).

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.

<!-- ticket-radar:start -->
## Ticket Radar

Initial planned-scope estimate; advisory only, not execution or merge approval.

| Measure | Initial assessment |
| --- | --- |
| Impact score | 72/100 |
| Complexity | L |
| Estimated effort | 220 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
