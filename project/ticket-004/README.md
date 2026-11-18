# Ticket 004: Build portable URT v1 conformance suite and independent runner (URT-001)

- **ID**: ticket-004
- **Owner**: agent:antigravity
- **Status**: IN_PROGRESS
- **Workflow state**: PUBLICATION
- **Authorization**: SESSION_EXECUTION_AUTHORIZATION (user continuation request 2026-11-18, `semcod/planfile#389` / `URT-001`)
- **Created**: 2026-11-18

## Goal and scope

Execute `URT-001` (`semcod/planfile#389`): extract a versioned, portable URT v1 conformance suite (`tests/vectors/conformance-v1.json`) and pinned TZif bundle (`tests/vectors/tzif-2026f.json`) backed by `planning/adr/ADR-001-urt-v1-portable-conformance-suite.md`, implement the isolated Python reference runner (`src/uritime_urt/conformance.py`) and independent zero-dependency Node.js runner (`tools/urt_conformance_runner.mjs`), qualify exact byte-for-byte parity across hostile `TZ`/`TZDIR`/`TZPATH`/`LC_ALL` environments in `tests/test_conformance_v1.py`, and record reproducible dual-runner qualification output in `evidence/urt-001-conformance-v1.json`.

No changes to `docs/**`, URT v1 core semantics or historical hashes, `pyproject.toml`, Autodo Store, or external network/LLM paths.

## Acceptance criteria

- [x] AC-01: Versioned manifest (`tests/vectors/conformance-v1.json`, `urt.conformance-suite/v1`) covers all 5 descriptor kinds (`instant`, `interval`, `relative`, `rate`, `schedule`), JCS canonicalization, URI encode/parse, and negative/boundary error cases with immutable case IDs and explicit precision/range/Unicode/TZif metadata.
- [x] AC-02: Both the isolated Python reference runner (`src/uritime_urt/conformance.py`) and independent Node.js ES module runner (`tools/urt_conformance_runner.mjs`, chosen per ADR-001) pass 100% of conformance vectors byte-for-byte for JCS UTF-8/SHA-256/URI/occurrence IDs/errors and emit structured `urt.conformance-report/v1` reports with real toolchain versions and manifest/bundle digests.
- [x] AC-03: Boundary vectors cover DST gaps and folds, `COUNT` before `EXDATE`, inclusive `UNTIL`, half-open `[start, end)` intervals, signed `BYMONTHDAY`, microsecond trimming, out-of-profile integers/numbers/surrogates, duplicate JSON keys, and unknown fields.
- [x] AC-04: Changing OS `TZ`, `TZDIR`, `TZPATH`, or `LC_ALL` leaves both runners' outputs identical byte-for-byte when given the same `tests/vectors/tzif-2026f.json`, while missing or hash-mismatched zone data fails closed (`timezone_unavailable`) without falling back to host tzdb.
- [x] AC-05: Both conformance runners stay strictly isolated from Autodo (`uritime_urt.autodo`, `uritime_urt.materializer`, `uritime_urt.registry`, `sqlite3`, HTTP/network, and LLM modules are never imported), and conformance reports explicitly separate representation conformance from goal execution and hardware/LLM qualification.
- [x] AC-06: All 18 existing `tests/vectors/recurrence.json` cases keep their exact URT v1 outputs unchanged, all `uritime/urt` `tests/test_*.py` suites, `./project/governance-check.sh --base origin/main`, and `wellman check` pass.

## Verification

- Dual runners (`python src/uritime_urt/conformance.py` and `node tools/urt_conformance_runner.mjs`) with hostile env (`TZ=Pacific/Kiritimati`, `TZDIR=/nonexistent`, `TZPATH=/nonexistent`, `LC_ALL=C`): 73/73 cases PASS in both, matching `results_parity_digest` (`58ebc9d251be270936435fd262c3b90885991566ae40b1d791fce7b985104f79`).
- Standalone `wellman run --root . -- python -m unittest discover -s tests -p 'test_*.py' -v`: 174 tests run, 150 passed, 24 skipped (optional `AUTODO_SOURCE` unset), 0 failures, 0 errors.
- Cross-repo `wellman run --root .` with sibling `autodo` (`AUTODO_SOURCE=../autodo`, merge base `f2b5e70`): 174/174 passed, 0 failures, 0 errors, 0 skipped; qualification JSON written to `evidence/urt-001-conformance-v1.json`.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
