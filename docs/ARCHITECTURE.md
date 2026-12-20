# URITime ecosystem architecture and ownership ADR

Status: accepted (audit baseline 2026-12-19/20)
Scope: `uritime/urt`, `uritime/urtlog`, `uritime/uribus`

## Context

The ecosystem contains three Python packages with overlapping vocabulary
(URT temporal descriptors, URTLog event records, UriBus runtime). Without an
explicit ownership map, temporal resolution, event storage and process
execution could be duplicated or become circular. The audit measured the
static import graph over package sources:

| Package | Modules (baseline) | Intra-package cycles | Identical duplicate function bodies |
| --- | ---: | ---: | ---: |
| `uritime_urt` | 28 | 0 | 0 |
| `urtlog` | 85 | 0 | 0 |
| `uribus` | 14 | 0 | 0 |

Duplicate names across modules were limited to CLI `main` entrypoints and an
unrelated `render_text` helper in two tools; no cross-module copy of domain
logic was found.

## Decision — component ownership

| Component | Owner repository | Owned modules / APIs | Must not do |
| --- | --- | --- | --- |
| Temporal parser and profile | `uritime/urt` | `model.py`, `canonical.py`, `timeutil.py`, `recurrence.py`, `references.py`, `relations.py`, selectors/intent validation and resolution (`intents.py`, `selectors.py`, `resolution.py`, `resolver.py`), interval algebra (`intervals.py`) | Must not read wall clock implicitly, call network during parse/normalize, or execute tasks. |
| Deterministic clock | `uritime/urt` | `clock.py` (`Clock`, `SystemClock`, `FakeClock`) | Must provide injected time without `sleep`; callers own scheduling and runtime waiting. |
| URT persistence and materialization policy | `uritime/urt` | `registry.py`, `autodo.py`, `materializer.py`, `recovery.py`, `supersede.py`, `plan_handoff.py`, `tzdb_migration.py` | Must not own event log storage or remote process execution. |
| Event DSL and schema | `uritime/urtlog` | `dsl.py`, `dsl_registry.py`, record serialization/wire normalization, schema upcasting | Must not import or modify URT temporal descriptor semantics. |
| Store and journal | `uritime/urtlog` | `store.py`, `event_journal.py`, `sqlite_lifecycle.py`, `chain.py`, `settlements.py`, `retention.py`, `backup.py` | Must not duplicate UriBus routing/authorization or URT clock/calendar math. |
| Runtime (URI Bus) | `uritime/urtlog` | `uribus.py`, `uribus_idempotency.py`, `mesh_comm.py`, `security_acl.py`, `vault.py`, `server.py`, executor `executor.py` | Must not reimplement URT temporal normalization; reuses record schema types. |
| SDK facade and read-only record UX | `uritime/uribus` | package re-exports from `urtlog`; `records.py`, `query.py`, `query_api.py`, `record_builder.py`, `tui.py`, `cli.py`, `time.py`, `uri.py`, and additive helper modules | Must not fork `UriBus`, store, executor or security implementations; `uribus.__all__` stays compatible with the URTLog runtime exports. |

## Dependency direction invariants

1. `uribus -> urtlog`. `uribus` may import URTLog public APIs and re-export
   them; URTLog must never import `uribus`.
2. `urtlog` and `urt` are independent at runtime. Tests or cross-repository
   integration may compose them, but package imports must not create a cycle.
3. Within each package the import graph must remain acyclic. New modules are
   added as leaves or through existing facades, never by back-importing CLI,
   server, test or tooling modules.
4. Pure temporal logic (`selectors.py`, `intents.py`, `resolution.py`) must not
   import storage, network, process or execution modules.
5. Runtime execution belongs to `urtlog.executor` / `UriBus.call`; parsers,
   resolvers and materializers produce data or plan records only.
6. Facades (`uribus` package, `urtlog.adapters`, compatibility modules) are
   additive: existing public imports and `__all__` contracts must remain valid;
   new helpers are exported only after an integration pass.

## Consequences and change process

- Adding a feature checks existing owner modules first; if behavior already
  exists, add regression/contract tests instead of duplicating code.
- New cross-cutting helpers live in the owning repository and remain additive
  (for example `urtlog.projections`, `urtlog.causality`, `uribus.protocols`,
  `uribus.delivery`) until an integration ticket chooses package exports.
- Any proposed dependency direction change requires an ADR amendment and a
  cycle check over the AST import graph.
- Persistence moves (store schema, record schema, migration/backup format) stay
  within URTLog ownership and use explicit versioned migrations/upcasters.
