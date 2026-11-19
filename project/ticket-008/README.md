# Ticket 008: Implement pinned multi-source selectors, before/after constraint graphs, and TemporalIntent conformance (CQRS-015, CQRS-016, CQRS-032)

- **ID**: ticket-008
- **Owner**: agent:antigravity
- **Status**: IN_PROGRESS
- **Workflow state**: PUBLICATION
- **Authorization**: SESSION_EXECUTION_AUTHORIZATION (user continuation request 2026-11-19)
- **Created**: 2026-11-19

## Goal and scope

Deliver `CQRS-015`, `CQRS-016`, and `CQRS-032` URT extensions in pure `uritime_urt`:
- `knowledge_cutoff` filtering on selectors and explicit multi-source selector validation/resolution (`validate_multi_source_selector`, `select_across_sources`) rejecting bare `stream_sequence` comparisons across independent streams;
- `selector_anchor_key` and `pinned_anchors` short-circuiting so restarts never shift pinned `next`/`previous` anchors;
- Safe `range`, non-retroactive `before` (`on_unknown_deadline`, optional `allow_accepted_forecast`), observed-fact-only `after`, `validate_temporal_constraint_graph` cycle detection, and immutable `revise_plan_anchor_resolution`;
- Full conformance regression coverage in `tests/test_temporal_intent_conformance.py`.

## Acceptance criteria

- [x] AC-01: Pinned `next`/`previous` anchors survive restarts and later events; foreign scopes and post-cutoff late events are rejected; multi-source tie-breaking never compares bare local sequences across streams.
- [x] AC-02: Unknown future `before` never resolves retroactively, `after` on non-observed plan domains waits for an observed fact, cycles raise `temporal_dependency_cycle`, and planned anchor shifts create new immutable revisions.
- [x] AC-03: Full URT `tests/` suite, `./project/governance-check.sh --base origin/main`, and `wellman check --json` pass.
