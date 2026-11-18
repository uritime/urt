# ADR-001: Portable URT v1 Conformance Suite and Independent Second-Language Runner

- **Status**: Accepted (`ticket-004` / `URT-001` / `semcod/planfile#389`)
- **Date**: 2026-11-18
- **Scope**: Temporal representation conformance for URT v1 (`urt.conformance-suite/v1`, `urt.tzif-bundle/v1`)

## Context

`uritime-urt` implements URT v1 descriptor normalization, RFC 8785 JCS canonicalization, content-addressed `urt:v1:` URIs, bounded recurrence over pinned `tzdata` TZif bytes, and occurrence identity derivation in Python (`src/uritime_urt/{canonical,timeutil,model,references,recurrence,occurrences}.py`) tested against unit tests and `tests/vectors/recurrence.json`.

A single-language Python test suite does not independently verify that a second runtime produces identical UTF-8 JCS bytes, SHA-256 digests, unpadded base64url payloads, occurrence IDs, DST gap/fold resolutions, and error codes under hostile OS locale/timezone settings without relying on Python stdlib quirks.

## Decision

### 1. Portable, Language-Agnostic Manifest Formats

1. **Pinned TZif bundle (`urt.tzif-bundle/v1` -> `tests/vectors/tzif-2026f.json`)**
   - Stores explicit `iana` release (`"2026f"`), `tzdata` package tag (`"2026.6"`), and for each supported zone (`UTC`, `Europe/Warsaw`, `Australia/Lord_Howe`, `Pacific/Apia`) the exact raw TZif binary payload (`tzif_base64`) and its lowercase SHA-256 digest (`sha256`).
   - Runners MUST verify `sha256` before trusting zone bytes and MUST fail closed with `timezone_unavailable` if a requested zone is absent or corrupted, rather than consulting host `TZ`, `TZDIR`, `TZPATH`, `/usr/share/zoneinfo`, or language global timezone caches.

2. **Portable conformance manifest (`urt.conformance-suite/v1` -> `tests/vectors/conformance-v1.json`)**
   - Declares explicit normative profile bounds in machine-readable metadata:
     - Timestamp precision: **1 microsecond**, proleptic Gregorian years `0001..9999` after UTC conversion; POSIX UTC arithmetic (no leap seconds `:60`, no TAI offset, `-00:00` rejected).
     - Integer bounds: IEEE-754 safe integer range `[-9007199254740991, 9007199254740991]` for JCS; lexical integer requirement for integer fields (`count: 1.0` and `count: true` rejected).
     - Unicode handling: raw UTF-8 Scalar Values without NFC/NFD normalization (NFC/NFD variants remain distinct strings and hashes per RFC 8785); UTF-16 code-unit sort order for object property keys; lone surrogates rejected.
     - Duration bounds: elapsed `PT[nH][nM][nS]` only (`<= 315_576_000` seconds; negative allowed only in `relative.offset`).
     - Base64url: RFC 4648 URL-safe alphabet without `=` padding; non-zero unused pad bits rejected.
     - Manifest binding: `tzif_bundle_sha256` pins the exact `tzif-2026f.json` SHA-256.
   - Organizes test vectors into four closed categories with immutable ASCII IDs (`id`):
     - `jcs`: JSON read -> UTF-8 JCS bytes -> SHA-256 (plus negative duplicate-key, NaN/Infinity, unsafe-integer, lone-surrogate cases).
     - `descriptor`: All 5 URT v1 kinds (`instant`, `interval`, `relative`, `rate`, `schedule`) with normalized JSON, exact JCS UTF-8 hex/text, SHA-256, `reference_uri`, `inline_uri`, optional expansion query (`[after, before)`, `limit`, `max_scan`, `anchors`) -> expected `occurrences`, and optional `contains` probes. Includes all 18 historical cases from `tests/vectors/recurrence.json` unchanged (`sched-rec-01`..`sched-rec-18`).
     - `uri`: `parse_uri` round-trips (including case-insensitive `URT:` scheme, inline non-normalized inputs, explicit local `registry` map for `urt:v1:sha256:...`) and malformed/unsupported URI rejections.
     - `error`: Descriptor/duration/interval/schedule/tzdb/budget boundary rejections expecting exact error codes.

### 2. Independent Second-Language Runner Choice: Zero-Dependency Node.js ES Module (`tools/urt_conformance_runner.mjs`)

- **Chosen implementation**: Single-file Node.js ES module (`>= 20`, tested on Node.js `v20.19.5`) using only Node core built-ins (`node:fs`, `node:crypto`, `node:process`) — zero npm packages and zero changes to `package.json` (respecting `integration` workstream ownership).
- **Rationale**:
  1. V8 implements ECMA-262 §7.1.12.1 (`Number::toString`) and UTF-16 code-unit string comparison directly (which RFC 8785 §3.2.2.3 & §3.2.3 specify normatively), avoiding Python `float` vs `js-number` drift and requiring an independent recursive-descent JSON reader (so duplicate keys and lexical `1.0` vs `1` are detected before `Number` coercion) and a standalone RFC 8536 TZif v1/v2/v3 binary + POSIX TZ rule interpreter (never calling `Intl.DateTimeFormat` or local `Date` TZ methods).
  2. Avoids external network crate/module downloads (Cargo/Go proxy) so full CI and offline sandboxes remain deterministic and air-gap compatible.

### 3. Isolation and Versioning Rules

- Neither `src/uritime_urt/conformance.py` nor `tools/urt_conformance_runner.mjs` may import Autodo (`uritime_urt.autodo`, `uritime_urt.materializer`, `uritime_urt.registry`), open SQLite databases, perform network requests, or invoke LLM APIs. Conformance PASS strictly certifies representation and bounded resolution parity under `urt/v1`; it never certifies goal execution, Autodo durability, GPU VRAM, or external side effects.
- Existing URT v1 vectors retain their immutable IDs and expected digests. Any future semantic change that alters a normalized form, byte sequence, hash, URI, or occurrence ID MUST introduce a new ADR and a new profile version (`urt/v2`) rather than editing existing `urt/v1` expectations in place.
