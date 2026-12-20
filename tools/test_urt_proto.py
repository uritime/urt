"""URT optional Protobuf schema and deterministic wire codec tests."""
from __future__ import annotations

from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

from urt_proto import SCHEMA, decode_descriptor, encode_descriptor  # noqa: E402
from uritime_urt import URTError, make_schedule, normalize  # noqa: E402


def _descriptors():
    return [
        {"urt": "1", "kind": "instant", "at": "2026-11-18T12:00:00Z"},
        {
            "urt": "1",
            "kind": "interval",
            "start": "2026-11-18T12:00:00Z",
            "end": "2026-11-18T13:00:00Z",
        },
        {
            "urt": "1",
            "kind": "relative",
            "anchor": "urn:uuid:00d8bc11-82fd-4dc7-b0d7-c33fd101d25a",
            "offset": "-PT5M",
        },
        {
            "urt": "1",
            "kind": "rate",
            "start": "2026-11-18T12:00:00Z",
            "every": "PT60S",
            "count": 3,
            "exdates": ["2026-11-18T12:01:00Z"],
        },
        make_schedule(
            "2026-11-18T09:00:00",
            "Europe/Warsaw",
            "FREQ=DAILY;COUNT=2",
            exdates=["2026-11-19T08:00:00Z"],
        ),
    ]


def test_golden_wire_fixtures_match_and_decode_to_normalized_descriptor():
    instant = _descriptors()[0]
    interval = _descriptors()[1]
    assert encode_descriptor(instant).hex() == "0a067572742e763112160a14323032362d31312d31385431323a30303a30305a"
    assert encode_descriptor(interval).hex() == (
        "0a067572742e76311a2c0a14323032362d31312d31385431323a30303a30305a"
        "1214323032362d31312d31385431333a30303a30305a"
    )
    assert decode_descriptor(bytes.fromhex("0a067572742e763112160a14323032362d31312d31385431323a30303a30305a")) == instant
    assert decode_descriptor(encode_descriptor(interval)) == interval


def test_roundtrip_all_descriptor_kinds_is_deterministic():
    for document in _descriptors():
        normalized = normalize(document)
        first = encode_descriptor(document)
        second = encode_descriptor(normalized)
        assert first == second
        decoded = decode_descriptor(first)
        assert decoded == normalized
        assert encode_descriptor(decoded) == first
    rate_until = normalize({
        "urt": "1",
        "kind": "rate",
        "start": "2026-11-18T12:00:00Z",
        "every": "PT10S",
        "until": "2026-11-18T12:01:00Z",
    })
    assert decode_descriptor(encode_descriptor(rate_until)) == rate_until


def test_invalid_wire_and_schema_fail_closed():
    valid = encode_descriptor(_descriptors()[0])
    invalid_payloads = [
        b"",
        valid[:-1],
        b"\x0a\x06bad",
        b"\x08\x01",
        b"\x0a\x06urt.v1\x0a\x06urt.v1\x12\x02\x0a\x00",
        b"\x0a\x06urt.v1\x12\x16\x0a\x142026-99-18T12:00:00Z",
        b"\x0a\x06urt.v1\x12\x04\x0a\x02\xff\xfe",
        b"\x0a\x06urt.v1\x12\x00",
        b"\x0a\x06urt.v1\x12\x04\x08\x01\x12\x00"
        b"\x1a\x02\x0a\x00",
        b"\x0a\x06urt.v1\x12\x00\x1a\x00",
        b"\x0a\x06wrong!\x12\x16" + valid[8:],
    ]
    for payload in invalid_payloads:
        with pytest.raises(URTError):
            decode_descriptor(payload)
    # Two kinds in one descriptor must fail.
    two_kinds = valid + b"\x1a\x2c" + b"\x0a\x14" + b"2026-11-18T12:00:00Z" + b"\x12\x14" + b"2026-11-18T13:00:00Z"
    with pytest.raises(URTError):
        decode_descriptor(two_kinds)
    # Instant inner message with duplicate at field must fail.
    at_bytes = b"2026-11-18T12:00:00Z"
    inner = b"\x0a" + bytes([len(at_bytes)]) + at_bytes
    dup_instant = b"\x0a\x06urt.v1\x12" + bytes([len(inner) * 2]) + inner + inner
    with pytest.raises(URTError):
        decode_descriptor(dup_instant)


def test_proto_schema_file_matches_codec_contract():
    text = (ROOT / "tools" / "urt_v1.proto").read_text(encoding="utf-8")
    assert 'syntax = "proto3";' in text
    assert "package uritime.urt.v1;" in text
    assert SCHEMA == "urt.v1"
    for token in ("Instant instant = 2", "Interval interval = 3", "Relative relative = 4", "Rate rate = 5", "Schedule schedule = 6"):
        assert token in text
    for message in ("Descriptor", "Instant", "Interval", "Relative", "Rate", "Schedule"):
        assert f"message {message}" in text
