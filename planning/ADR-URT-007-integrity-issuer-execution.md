# ADR: URT-007 Separation of Content Integrity, Verified Issuer, and Execution Authority

- **Status**: Accepted (`ticket-013`, `URT-007`)
- **Context**: Sharing URT v1 descriptors (`urt:v1:sha256:...`) across hosts requires an optional network fetcher and cryptographic provenance without weakening the offline-by-default parser or conflating a valid hash/signature with authorization to schedule or execute goals.

## Decision

Separate URT handling into three independent, non-transitive boundaries:

1. **Content Integrity (`urt:v1:sha256:<hex>`)**
   - Computed over RFC 8785 JCS canonical bytes of a validated, normalized URT descriptor (`reference_uri(doc)`).
   - `parse_uri`, `to_uri`, `normalize`, and `expand` never touch network sockets.
   - `ContentResolver` verifies `reference_uri(doc) == expected_reference` **before** persisting any entry to local cache or `Registry`. A digest proves integrity only — never issuer identity or execution permission.

2. **Verified Issuer Attestation (`urt.signed-envelope/v1` + `urt.trust-policy/v1`)**
   - Signatures bind an explicit domain tag (`domain = "URT-SIGNATURE-V1"`), `context`, `profile = "urt-v1"`, `reference`, `issuer`, `key_id`, and `issued_at` serialized deterministically with RFC 8785 JCS and signed/verified via RFC 8032 Ed25519.
   - Verification requires a versioned local trust policy (`urt.trust-policy/v1`), preventing cross-context signature replay and enforcing key status (`active` vs `revoked`) and validity bounds (`not_before` / `not_after`) without background key fetching.

3. **Execution Authority (Out of Band)**
   - Both `ContentResolver.resolve()` and `verify_signed_envelope()` are strictly read/verify operations producing `"execution_authorized": false`.
   - Accepting a verified signed descriptor into `Registry` or local cache never invokes `Store.create_goal`, `DeliveryLedger.materialize`, `Materializer`, or any execution worker. Separate runtime capability and Autodo admission policy remain mandatory before any effect runs.

## Consequences

- Existing URT v1 schemas, URIs, and offline parser guarantees remain untouched.
- Key revocation or trust policy rollback prevents future verification without mutating previously content-addressed descriptors or canceling already-accepted runtime goals.
