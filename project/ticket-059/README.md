# Ticket 059: Describe the real 0.3.0 artifact and local venv binding in deployment.json

- **ID**: ticket-059
- **Owner**: agent:antigravity
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2027-01-01

## Goal and scope

Align `deployment.json` with the actual `uritime-urt 0.3.0` core wheel
(`acdff4e15a9d8d920716ca1fad56787f3e18c6af`, verified byte-for-byte across all
35 wheel members) and add `.governance/deployment-bindings/urt-local-venv-nvidia.json`
describing the local `$WORKSPACE/uritime/urt/.venv-urt` target separately for
`uritime-urt 0.3.0`, `urt-artifact-graph 0.7.0.dev8` (`7dc36e65c53461aeaf9dc0cc54d8c21100db82c8`),
`tzdata 2026.6`, and `rfc8785 0.1.4`, plus the `venv-urt-dev4.tar.gz` archive
rollback reference. Clear Wellman `GOV-RUNTIME-DRIFT-002` and
`GOV-RUNTIME-DRIFT-003` without changing automation policy or runtime state.

Note: `automation.mode` (`auto-update-pull`), `automation.fleetTargets[0].runtime`
(`systemd`), and `apply.executor` (`systemd-user-reconciler`) are left unchanged
for separate owner decision.

## Acceptance criteria

- [x] AC-01: `deployment.json` matches `VERSION` (`0.3.0`), `source.revision` (`acdff4e15a9d8d920716ca1fad56787f3e18c6af`), the real `uritime-urt 0.3.0` wheel SHA-256, and `.governance/deployment-bindings/urt-local-venv-nvidia.json` exact SHA-256.
- [x] AC-02: Schema validation, `./project/governance-check.sh`, and `wellman check` pass with 0 errors and no `GOV-RUNTIME-DRIFT-001/002/003` warnings.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
