# Ticket 007: Add controlled tzdb version diff and cutover planning (URT-004)

- **ID**: ticket-007
- **Owner**: agent:antigravity
- **Status**: IN_PROGRESS
- **Workflow state**: PUBLICATION
- **Authorization**: SESSION_EXECUTION_AUTHORIZATION (user continuation request 2026-11-19, `semcod/planfile#392` / `URT-004`)
- **Created**: 2026-11-19

## Goal and scope

Execute `URT-004` (`semcod/planfile#392`): add explicit versioned local TZif catalog loading (`urt.tzif-bundle/v1` and `urt.tzif-directory/v1`), simultaneous multi-version `tzif_source` evaluation in `src/uritime_urt/recurrence.py` without modifying global `TZPATH` or host fallback, read-only bounded horizon diff (`diff_schedule_tzdb`), read-only cutover and forward-revision rollback planner (`plan_tzdb_cutover`) checking `Materializer` active/pending batch and `DeliveryLedger` unconfirmed/pending boundaries, CLI subcommands (`urt tzdb diff` / `urt tzdb plan-cutover` and `urt schedule --tzif`), synthetic & real Warsaw/Lord Howe/Apia TZif vectors, full unit/CLI tests, and reproducible qualification evidence.

No changes to `docs/**`, `pyproject.toml`, `Materializer`/`DeliveryLedger` SQLite schemas, historical occurrence/goal IDs, or external network/LLM paths.

## Acceptance criteria

- [x] AC-01: Two or more explicitly referenced local TZif releases coexist in a single process without changing global `TZPATH` or falling back to host tzdb; every schedule normalization/expansion verifies its own `{iana, sha256}`.
- [x] AC-02: Read-only diff over a bounded `[after, before)` horizon is deterministic and complete (or fails closed on `limit`/`max_scan` budgets) and reports unchanged, shifted (old/new UTC due, delta, DST cause), added, and removed occurrences.
- [x] AC-03: Migrating schedule rules produces a new normalized descriptor and `urt:v1:sha256:` reference while leaving historical descriptor hashes, occurrence IDs, Autodo goals, and acknowledged receipts untouched.
- [x] AC-04: Missing old TZif data, tampered/mismatched TZif SHA-256 digests, mismatched profile/RRULE/DTSTART, duplicate binding/materializer IDs, and `cutover_at < cursor` are rejected before writing cutover output.
- [x] AC-05: Cutover planning inspects `Materializer` and `DeliveryLedger` read-only (`?mode=ro`), requires explicit resolution during active/pending batches (`cutover_pending_batch` vs bounded `defer_after_active`) and always blocks on `unconfirmed` deliveries (`cutover_unconfirmed_delivery`), and previews submit zero goals.
- [x] AC-06: Deterministic vector bundles cover an artificial controlled offset/gap/fold transition (`Synthetic/Offset`) plus controlled `Europe/Warsaw`, `Australia/Lord_Howe`, and `Pacific/Apia` transitions against `tests/vectors/tzif-2026f.json`, verified via unit/CLI/rollback tests and recorded with real byte digests in `evidence/urt-004-tzdb-migration-qualification.json`.

## Verification

- Hostile env (`TZ=Pacific/Kiritimati`, `TZDIR=/nonexistent`, `TZPATH=/nonexistent`, `LC_ALL=C`): `tests/test_tzdb_migration.py` (9/9 PASS with `AUTODO_SOURCE=../autodo`; 8 passed, 1 optional `AUTODO_SOURCE` skip standalone) and `tests/test_conformance_v1.py` (4/4 PASS).
- Standalone `wellman run --root . -- python -m unittest discover -s tests -p 'test_*.py' -v`: 183 tests run, 158 passed, 25 skipped (optional `AUTODO_SOURCE` unset), 0 failures, 0 errors.
- Cross-repo `AUTODO_SOURCE=../autodo wellman run --root . -- python -m unittest discover -s tests -p 'test_*.py' -v`: 183/183 passed, 0 skipped, 0 failures, 0 errors; qualification JSON written to `evidence/urt-004-tzdb-migration-qualification.json`.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
