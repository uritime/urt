# Ticket 056: Separate deliberate resolver timeouts from ordinary loopback checks (PLF-44672)

- **ID**: ticket-056
- **Owner**: agent:codex
- **Status**: IN_PROGRESS
- **Workflow state**: PUBLICATION
- **Created**: 2027-01-01

## Goal and scope

Preserve URT-007 error codes for ordinary responses delayed beyond 150 ms while keeping a real short timeout on the stalled loopback route.

Give normal fixture requests a bounded response window. Limit the short deadline to the deliberately stalled request. Preserve signature, cache, redirect and no-execution assertions.

## Acceptance criteria

- [x] AC-01 — Reproduce the two wrong error codes with a controlled loopback delay on the original test. Check the same delay and intentional timeout on the revised test.
- [x] AC-02 — Repeat the paired controls and the complete repository checks. Keep runtime files, Graph, distribution and workflows unchanged.

## Limits

No runtime behavior change, automatic retries or skipped checks. Preserve the loopback server cleanup.

## Authorization

The owner requested sequential fixes for recurring PR failures on 31 December 2026. [Issue #57](https://github.com/uritime/urt/issues/57) binds PLF-44672 to this test. Each pull request requires independent validation.

## Verification

The two original controlled responses delayed by 250 ms returned resolver_timeout in place of signature_invalid and resolver_cache_conflict. Both controls and the ordinary test passed on repeated runs. Only the deliberately stalled request timed out. The default repository suite passed 492 tests and skipped 30 optional cases. With the local Autodo Store all 522 tests and 641 subtests passed. The baseline and revised fixture retain the same 57 assertions and cleanup calls.
