# Cross-package timestamp precision boundary (`uritime_urt` vs `urt-artifact-graph`)

This contract records the exact precision boundary between the two packages in this repository:

| Fractional digits (UTC `Z`) | `urt_artifact_graph.replay.instant()` | `urt_artifact_graph.profile_bundle.urt_instant()` | `uritime_urt.timeutil.parse_instant()` |
| --- | --- | --- | --- |
| `0..6` (whole seconds to microseconds) | Accepted as exact `Fraction` seconds since Unix epoch | `status: "EXACT"`, `urt_input: <original>` | Accepted as UTC `datetime` (microsecond exact) |
| `7..18` (sub-microsecond to attoseconds) | Accepted as exact `Fraction` seconds (no float rounding) | `status: "UNSUPPORTED_PRECISION"`, `urt_input: None` | Rejected with `URTError("invalid_instant")` (never truncated) |
| `19+` | Rejected with `ValueError` | Rejected with `ValueError` | Rejected with `URTError("invalid_instant")` |

## Non-negotiable invariants

1. **No silent truncation or rounding.** A timestamp with `7..18` fractional digits (including trailing zeros such as `.0000000Z`) must not be shortened to fit `uritime_urt`. It stays inside `urt-artifact-graph` with `urt_input=None` and `status="UNSUPPORTED_PRECISION"`.
2. **Exact value equivalence on `0..6` digits.** For every valid UTC `Z` string with `0..6` fractional digits, `replay.instant(value)` equals `(parse_instant(value) - epoch)` expressed as an exact rational number of seconds.
3. **Separate identifiers.** A Graph replay digest (`urt_artifact_graph.replay.digest`) and a URT descriptor reference (`uritime_urt.canonical` / `Registry.put`) remain distinct identifiers; checking precision does not create a URT descriptor or rewrite Graph identity.
4. **Verification.** Enforced cross-package by `packages/urt-artifact-graph/tests/test_precision_boundary.py`.
