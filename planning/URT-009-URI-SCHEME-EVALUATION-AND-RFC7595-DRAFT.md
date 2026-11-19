# URT-009: Evaluation of the `urt:` URI Scheme Name and RFC 7595 Draft Material

- **Status**: `local_repository_draft` (not submitted to IANA; not an IETF standard)
- **External submission receipt**: None (`submitted: false`, `iana_ticket_id: null`)
- **Ticket**: `ticket-015` (`URT-009`, `semcod/planfile#397`)
- **Evaluated on**: `2026-11-19`

## 1. URI Scheme & Namespace Collision Evaluation

Sources consulted on `2026-11-19`:
1. **IANA Uniform Resource Identifier (URI) Schemes Registry** (`https://www.iana.org/assignments/uri-schemes/uri-schemes.xhtml`): `"urt"` is **not registered** under permanent, provisional, or historical schemes.
2. **IANA URN Namespaces Registry (RFC 8141)** (`https://www.iana.org/assignments/urn-namespaces/urn-namespaces.xhtml`): `"urt"` is **not registered**, and URT explicitly avoids minting `urn:urt:`.
3. **Informal / Non-URI Usage**: Prior informal literature uses the phrase *"Uniform Resource Terms"* and short domain acronyms (`urt` in non-URI contexts), which do not collide in the IANA URI Schemes Registry.

**Name Decision**: Retain `"urt"` strictly as an **experimental, application-scoped closed URI profile (`urt:v1:...`)** for local repository use, with no claim of IANA registration or IETF endorsement. Any future public provisional registration under RFC 7595 requires an explicit human owner decision and separate external submission receipt.

## 2. Independent Dual-Runner Interoperability Verification

Verified on `tests/vectors/conformance-v1.json` with pinned TZif bundle `tests/vectors/tzif-2026f.json`:
- **Python Reference Runner**: `python -m uritime_urt.conformance`
- **Node.js Independent Runner**: `node tools/urt_conformance_runner.mjs`
- Exact counts, versions, and SHA-256 digests are captured live by `uritime_urt.registration.verify_dual_implementation_conformance()` and persisted in `evidence/urt-009-registration-readiness.json`.

## 3. RFC 7595 Section 7.4 Provisional Draft Template (Unpublished Local Draft)

- **Scheme name**: `urt`
- **Status**: `Provisional` *(proposed draft target only; current external state = NOT SUBMITTED)*
- **Applications / protocols using this scheme**: Uritime experimental temporal reference descriptors (`uritime-urt`) and bounded materializer adapters.
- **Contact / Change controller**: `uritime` repository maintainers (pending explicit owner designation prior to any external IANA filing).
- **Syntax (ABNF, RFC 5234)**:
  ```abnf
  urt-uri      = "urt:v1:" ( hash-ref / instant-form / interval-form / json-form )
  hash-ref     = "sha256:" 64HEXDIG-LOWER
  instant-form = "instant:" rfc3339-utc-timestamp
  interval-form = "interval:" rfc3339-utc-timestamp "/" rfc3339-utc-timestamp
  json-form    = "json:" 1*base64url-unpadded
  HEXDIG-LOWER = DIGIT / %x61-66
  base64url-unpadded = ALPHA / DIGIT / "-" / "_"
  ```
- **Character encoding & normalization**: Strict US-ASCII on wire (`?`, `#`, `%`, `[`, `]`, `\`, spaces, `=` padding, and `//` authority are forbidden in inline URIs). Structured payloads use RFC 8785 (JCS) UTF-8 JSON normalized before SHA-256 digesting or base64url encoding.
- **Security considerations**:
  1. SHA-256 content hashes (`urt:v1:sha256:...`) guarantee byte-level content identification **only**; they never establish issuer authenticity, trust policy compliance, or authorization to schedule/execute tasks.
  2. `parse_uri` is strictly offline and side-effect-free: zero socket calls, zero implicit HTTP fetches, and zero goal/worker execution. Optional HTTP fetching and RFC 8032 Ed25519 issuer verification live separately in `uritime_urt.resolver` (`URT-007`) and always output `execution_authorized: false`.

## 4. Forward Compatibility Plan for Scheme Rename / v2 Migration

If a future public scheme rename (e.g., `uritime:` or `urt:v2:`) is ever authorized:
1. Existing persisted `urt:v1:sha256:...` references and `urt:v1:occurrence:...` IDs remain **immutable** inside `Registry`, `DeliveryLedger`, `Materializer`, and Autodo `Store` records (no in-place rewrite).
2. Readers support versioned dual-parse dispatch (`v1` legacy read + `v2`/aliased prefix), while active schedule changes migrate explicitly via `URT-008` forward superseding (`preview_binding_supersede` / distinct `new_binding_id`).
