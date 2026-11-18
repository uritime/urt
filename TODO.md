# URT 0.2.0 Governance & Roadmap Tracking (`urt-autodo-020-20261118`)

## Governed Bootstrap & Integration Qualification
- [x] Materialize `planning/urt-proposals.json` (`URT-001..009`) locally in `.planfile/` (`PLF-001..009`)
- [x] Publish `URT-001..009` idempotently to `semcod/planfile` (`#389`–`#397`)
- [x] Adopt `wellmanifest/new-project` `0.20.160` governance (`ticket-001`)
- [x] Qualify URT `0.2.0` + merged Autodo `0.2.0` Store (`165` tests + `examples/materializer_demo.py`)

## URT Roadmap Proposals (`planning/urt-proposals.json`)
- [ ] `URT-001` (`#389`, P1): Portable URT v1 conformance test suite and independent runner
- [ ] `URT-002` (`#390`, P1): Qualify persistent horizon Materializer (`0.2.0` baseline implemented)
- [ ] `URT-003` (`#391`, P1, `uritime/autodo`): Qualify Store UUID/generation & adapter target migration (`0.2.0` baseline implemented)
- [ ] `URT-004` (`#392`, P1): Pinned tzdb version diff and controlled cutover
- [ ] `URT-005` (`#393`, P2): Bounded ICS import/export subset
- [ ] `URT-006` (`#394`, P2): Explicit migrations and recovery for registry, ledger and state
- [ ] `URT-007` (`#395`, P2): Separate content resolver and signature layer without mutating URT parser
- [ ] `URT-008` (`#396`, P2): Controlled supersede and cancel of binding versions
- [ ] `URT-009` (`#397`, P2): Evaluate URT scheme name and draft URI registration material
