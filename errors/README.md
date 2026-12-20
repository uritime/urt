# URT error catalog

Consumer-facing catalog of deterministic `URTError` codes emitted by
`uritime-urt`. Every failure is data-only, fail-closed and never triggers
network resolution or business execution.

## Input and canonicalization

| Code | Meaning |
| --- | --- |
| `invalid_json` | Input is not valid UTF-8 JSON or contains non-finite/unsafe values. |
| `duplicate_json_key` | JSON object contains duplicate keys. |
| `input_limit` | JSON input exceeds the 1 MiB bound. |
| `invalid_canonical_json` | Value cannot be RFC 8785 canonicalized. |
| `invalid_descriptor` | Descriptor is not a closed URT v1 object with a supported kind. |
| `invalid_descriptor_fields` | Descriptor has missing or unknown fields. |
| `descriptor_limit` | Canonical descriptor exceeds 64 KiB. |

## Time, descriptors and resolution

| Code | Meaning |
| --- | --- |
| `invalid_instant` | Timestamp is malformed, out of range or violates the URT v1 profile. |
| `unknown_offset` | Timestamp uses forbidden `-00:00`. |
| `offset_zone_mismatch` | Numeric offset conflicts with the pinned IANA zone. |
| `invalid_local_time` | Local civil timestamp is malformed. |
| `invalid_duration` / `duration_limit` | Duration is malformed, negative where forbidden or too large. |
| `invalid_interval` | Interval is empty, reversed or requires non-URT unbounded form. |
| `invalid_rate` / `invalid_count` | Rate cadence or occurrence count is outside bounds. |
| `invalid_schedule` / `invalid_rrule` | Schedule or restricted RFC 5545 rule is outside profile. |
| `timezone_unavailable` / `tzdb_mismatch` | Pinned IANA zone unavailable or TZif metadata mismatch. |
| `occurrence_limit` / `scan_limit` | Expansion exceeded caller budget; no partial result is returned. |
| `unresolved_anchor` | Relative descriptor requires an explicit observed anchor instant. |
| `temporal_dependency_cycle` | Temporal constraint graph contains a cycle. |

## Resolution and references

| Code | Meaning |
| --- | --- |
| `invalid_temporal_intent` / `invalid_intent_ast` | TemporalIntent or AST is outside the bounded schema. |
| `intent_ast_depth` | AST exceeds maximum depth. |
| `invalid_temporal_monitor` | TemporalMonitor violates the bounded contract. |
| `unresolved_reference` | URT reference is not present in the local registry. |
| `reference_mismatch` | Stored or resolved content digest does not match reference. |
| `anchor_conflict` | Anchored identifier was previously pinned to another instant. |
| `registry_version` | Registry database schema version is unsupported. |

Runbooks: resolve the input or pinned context; never bypass a failure by
substituting wall-clock time, implicit network fetches or a newer timezone data
version without explicit migration.
