# Ticket 013: URT-007: Add optional content resolver and signed envelope trust layer without parser network calls

- **ID**: ticket-013
- **Owner**: agent:antigravity
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Workstream**: application
- **Origin**: semcod/planfile#395 (URT-007, P2) with SESSION_EXECUTION_AUTHORIZATION
- **Created**: 2026-11-19

## Goal and scope

Add an explicit, opt-in HTTP/HTTPS content resolver (`ContentResolver`) and a pure-stdlib RFC 8032 Ed25519 signed-envelope & trust-policy layer (`sign_urt_descriptor`, `verify_signed_envelope`, `validate_trust_policy`) in `src/uritime_urt/resolver.py` without touching the network-free parser, canonicalizer, or normalizer (`references.py`, `canonical.py`, `model.py`):

1. Preserve 100% zero-socket / zero-network semantics for all existing `parse_uri`, `to_uri`, `normalize`, `expand`, and `Registry` operations.
2. Require explicit origin allowlists, bounded payload bytes, socket timeouts, bounded same-origin redirect enforcement, media-type validation, and canonical JCS digest verification BEFORE storing any resolved document into local cache or `Registry`.
3. Provide domain-separated `urt.signed-envelope/v1` verification under versioned `urt.trust-policy/v1` supporting key rotation and revocation while rejecting payload, reference, issuer, or context tampering (`reference_mismatch`, `signature_context_mismatch`, `unknown_signing_key`, `revoked_signing_key`, `expired_signing_key`, `signature_invalid`).
4. Explicitly separate content integrity, verified issuer attestation, and execution authority (`planning/ADR-URT-007-integrity-issuer-execution.md`, `execution_authorized: false`).

## Acceptance criteria

- [x] AC-01: Existing `parse_uri`, `normalize`, `to_uri`, and `expand` execute zero sockets or network calls, verified under a socket-forbidding test guard.
- [x] AC-02: `ContentResolver` accepts only explicitly allowlisted origins and bounded same-origin redirects, enforces size/media-type/timeout bounds, and refuses hash mismatches before writing to `Registry` or cache.
- [x] AC-03: Signed envelope binds canonical reference, profile, issuer, and context; tampering payload, reference, issuer, or context is rejected cleanly.
- [x] AC-04: Unknown, revoked, or expired keys fail deterministically under versioned trust policy and local cache without remote fetches.
- [x] AC-05: Local HTTP server tests exercise oversized responses, timeouts, cross-origin redirects, tampered signatures, and cache conflicts without hitting external endpoints.
- [x] AC-06: Resolved and verified envelopes always report `execution_authorized: false` and never invoke `Store.create_goal`, `Materializer`, or workers.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
