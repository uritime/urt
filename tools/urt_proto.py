"""Optional deterministic stdlib-only Protobuf wire codec for URT v1 descriptors.

Implements the closed proto3 schema in ``urt_v1.proto`` without any protobuf
dependency. Unknown fields, wrong wire types, duplicate singular fields and
multiple or missing descriptor kinds fail closed with ``URTError``.
"""
from __future__ import annotations

from typing import Any, Mapping

from uritime_urt import URTError, normalize
from uritime_urt.timeutil import format_duration, parse_duration

SCHEMA = "urt.v1"
_KIND_FIELDS = {"instant": 2, "interval": 3, "relative": 4, "rate": 5, "schedule": 6}
_FIELD_KINDS = {value: key for key, value in _KIND_FIELDS.items()}
_MAX_VARINT_BYTES = 10


def _error(message: str) -> URTError:
    return URTError("invalid_proto", message)


def _encode_varint(value: int) -> bytes:
    if value < 0:
        raise _error("varint value must be non-negative")
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def _decode_varint(data: bytes, position: int) -> tuple[int, int]:
    result = 0
    shift = 0
    for index in range(_MAX_VARINT_BYTES):
        if position >= len(data):
            raise _error("truncated varint")
        byte = data[position]
        position += 1
        result |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return result, position
        shift += 7
    raise _error("varint exceeds 10 bytes")


def _zigzag_encode(value: int) -> int:
    return (value << 1) ^ (value >> 63)


def _zigzag_decode(value: int) -> int:
    return (value >> 1) ^ -(value & 1)


def _key(field: int, wire: int) -> bytes:
    return _encode_varint((field << 3) | wire)


def _bytes_field(field: int, value: bytes) -> bytes:
    return _key(field, 2) + _encode_varint(len(value)) + value


def _string_field(field: int, value: str) -> bytes:
    return _bytes_field(field, str(value).encode("utf-8"))


def _varint_field(field: int, value: int) -> bytes:
    return _key(field, 0) + _encode_varint(value)


def _parse_fields(data: bytes) -> list[tuple[int, int, Any]]:
    if not isinstance(data, (bytes, bytearray)):
        raise _error("wire payload must be bytes")
    raw = bytes(data)
    fields: list[tuple[int, int, Any]] = []
    position = 0
    while position < len(raw):
        key, position = _decode_varint(raw, position)
        field, wire = key >> 3, key & 0x07
        if field < 1:
            raise _error("field number must be >= 1")
        if wire == 0:
            value, position = _decode_varint(raw, position)
            fields.append((field, wire, value))
        elif wire == 2:
            length, position = _decode_varint(raw, position)
            end = position + length
            if end > len(raw):
                raise _error("truncated length-delimited field")
            fields.append((field, wire, raw[position:end]))
            position = end
        else:
            raise _error(f"unsupported wire type {wire} for field {field}")
    return fields


def _encode_instant(document: Mapping[str, Any]) -> bytes:
    return _string_field(1, document["at"])


def _encode_interval(document: Mapping[str, Any]) -> bytes:
    return _string_field(1, document["start"]) + _string_field(2, document["end"])


def _encode_relative(document: Mapping[str, Any]) -> bytes:
    seconds = parse_duration(document["offset"], allow_negative=True)
    return _string_field(1, document["anchor"]) + _varint_field(2, _zigzag_encode(seconds))


def _encode_rate(document: Mapping[str, Any]) -> bytes:
    parts = [
        _string_field(1, document["start"]),
        _varint_field(2, parse_duration(document["every"])),
    ]
    if "count" in document:
        parts.append(_varint_field(3, int(document["count"])))
    if "until" in document:
        parts.append(_string_field(4, document["until"]))
    for exdate in document.get("exdates", []):
        parts.append(_string_field(5, exdate))
    return b"".join(parts)


def _encode_schedule(document: Mapping[str, Any]) -> bytes:
    tzdb = document["tzdb"]
    parts = [
        _string_field(1, document["dtstart"]),
        _string_field(2, document["tzid"]),
        _string_field(3, tzdb["iana"]),
        _string_field(4, tzdb["sha256"]),
        _string_field(5, document["rrule"]),
    ]
    for exdate in document.get("exdates", []):
        parts.append(_string_field(6, exdate))
    return b"".join(parts)


def encode_descriptor(document: Mapping[str, Any]) -> bytes:
    """Encode a normalized URT v1 descriptor to deterministic Protobuf wire bytes."""
    normalized = normalize(document)
    kind = normalized["kind"]
    if kind == "instant":
        payload = _encode_instant(normalized)
    elif kind == "interval":
        payload = _encode_interval(normalized)
    elif kind == "relative":
        payload = _encode_relative(normalized)
    elif kind == "rate":
        payload = _encode_rate(normalized)
    elif kind == "schedule":
        payload = _encode_schedule(normalized)
    else:  # pragma: no cover - normalize already rejects
        raise _error(f"unsupported descriptor kind {kind!r}")
    return _string_field(1, SCHEMA) + _bytes_field(_KIND_FIELDS[kind], payload)


def _expect_string(field: int, wire: int, value: Any, label: str) -> str:
    if wire != 2:
        raise _error(f"{label} must be length-delimited")
    try:
        return value.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise _error(f"{label} is not valid UTF-8") from exc


def _decode_instant(fields: list[tuple[int, int, Any]]) -> dict[str, Any]:
    seen: set[int] = set()
    out: dict[str, Any] = {"urt": "1", "kind": "instant"}
    for field, wire, value in fields:
        if field != 1 or field in seen:
            raise _error("unknown or duplicate instant field")
        seen.add(field)
        out["at"] = _expect_string(field, wire, value, "instant.at")
    if "at" not in out:
        raise _error("instant.at is required")
    return out


def _decode_interval(fields: list[tuple[int, int, Any]]) -> dict[str, Any]:
    seen: set[int] = set()
    out: dict[str, Any] = {"urt": "1", "kind": "interval"}
    for field, wire, value in fields:
        if field not in (1, 2) or field in seen:
            raise _error("unknown or duplicate interval field")
        seen.add(field)
        out["start" if field == 1 else "end"] = _expect_string(field, wire, value, "interval bound")
    if "start" not in out or "end" not in out:
        raise _error("interval start and end are required")
    return out


def _decode_relative(fields: list[tuple[int, int, Any]]) -> dict[str, Any]:
    seen: set[int] = set()
    out: dict[str, Any] = {"urt": "1", "kind": "relative"}
    for field, wire, value in fields:
        if field not in (1, 2) or field in seen:
            raise _error("unknown or duplicate relative field")
        seen.add(field)
        if field == 1:
            out["anchor"] = _expect_string(field, wire, value, "relative.anchor")
        else:
            if wire != 0:
                raise _error("relative.offset_seconds must be varint")
            out["offset"] = format_duration(_zigzag_decode(value))
    if "anchor" not in out or "offset" not in out:
        raise _error("relative anchor and offset are required")
    return out


def _decode_rate(fields: list[tuple[int, int, Any]]) -> dict[str, Any]:
    seen_singular: set[int] = set()
    out: dict[str, Any] = {"urt": "1", "kind": "rate", "exdates": []}
    for field, wire, value in fields:
        if field not in (1, 2, 3, 4, 5):
            raise _error("unknown rate field")
        if field in (1, 2, 3, 4):
            if field in seen_singular:
                raise _error("duplicate rate singular field")
            seen_singular.add(field)
        if field in (1, 4):
            text = _expect_string(field, wire, value, "rate text field")
            out["start" if field == 1 else "until"] = text
        elif field in (2, 3):
            if wire != 0:
                raise _error("rate numeric field must be varint")
            out["every" if field == 2 else "count"] = format_duration(value) if field == 2 else value
        else:
            out["exdates"].append(_expect_string(field, wire, value, "rate.exdate"))
    if "start" not in out or "every" not in out:
        raise _error("rate start and every are required")
    if not out["exdates"]:
        out.pop("exdates")
    return out


def _decode_schedule(fields: list[tuple[int, int, Any]]) -> dict[str, Any]:
    seen_singular: set[int] = set()
    out: dict[str, Any] = {"urt": "1", "kind": "schedule", "exdates": []}
    values: dict[int, str] = {}
    for field, wire, value in fields:
        if field not in (1, 2, 3, 4, 5, 6):
            raise _error("unknown schedule field")
        if field in (1, 2, 3, 4, 5):
            if field in seen_singular:
                raise _error("duplicate schedule singular field")
            seen_singular.add(field)
            values[field] = _expect_string(field, wire, value, "schedule field")
        else:
            out["exdates"].append(_expect_string(field, wire, value, "schedule.exdate"))
    required = {1: "dtstart", 2: "tzid", 3: "tzdb_iana", 4: "tzdb_sha256", 5: "rrule"}
    if not all(field in values for field in required):
        raise _error("schedule requires dtstart, tzid, tzdb_iana, tzdb_sha256 and rrule")
    out["dtstart"] = values[1]
    out["tzid"] = values[2]
    out["tzdb"] = {"iana": values[3], "sha256": values[4]}
    out["rrule"] = values[5]
    if not out["exdates"]:
        out.pop("exdates")
    return out


def decode_descriptor(data: bytes) -> dict[str, Any]:
    """Decode Protobuf wire bytes to a normalized URT v1 descriptor."""
    fields = _parse_fields(data)
    schema = None
    kind_field = None
    kind_payload = None
    for field, wire, value in fields:
        if field == 1:
            if schema is not None:
                raise _error("duplicate schema field")
            schema = _expect_string(field, wire, value, "descriptor.schema")
        elif field in _FIELD_KINDS:
            if kind_field is not None:
                raise _error("descriptor must contain exactly one kind")
            if wire != 2:
                raise _error("descriptor kind must be length-delimited")
            kind_field, kind_payload = field, value
        else:
            raise _error(f"unknown descriptor field {field}")
    if schema != SCHEMA:
        raise _error(f"descriptor schema must be {SCHEMA!r}")
    if kind_field is None or kind_payload is None:
        raise _error("descriptor kind is required")
    kind = _FIELD_KINDS[kind_field]
    inner = _parse_fields(kind_payload)
    if kind == "instant":
        decoded = _decode_instant(inner)
    elif kind == "interval":
        decoded = _decode_interval(inner)
    elif kind == "relative":
        decoded = _decode_relative(inner)
    elif kind == "rate":
        decoded = _decode_rate(inner)
    else:
        decoded = _decode_schedule(inner)
    return normalize(decoded)


__all__ = ["SCHEMA", "decode_descriptor", "encode_descriptor"]
