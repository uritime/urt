"""URT-010 versioned JSON Schema and golden serialization fixture tests."""
from __future__ import annotations

import json
from pathlib import Path

import jsonschema
import pytest

import uritime_urt
from uritime_urt import (
    URTError,
    make_schedule,
    normalize,
    parse_uri,
    resolve_temporal_intent,
    to_uri,
)
from uritime_urt.canonical import canonical_bytes, digest
from uritime_urt.intents import intent_digest

SCHEMA_DIR = Path(uritime_urt.__file__).resolve().parent / "schemas"


def _schema(name: str) -> dict:
    return json.loads((SCHEMA_DIR / name).read_text(encoding="utf-8"))


def test_schema_files_are_versioned_and_present():
    expected = {
        "descriptor-v1.schema.json": "2020-12",
        "resolution-v1.schema.json": "2020-12",
        "temporal-intent-v1.schema.json": "2020-12",
        "temporal-monitor-v1.schema.json": "2020-12",
    }
    for name, draft in expected.items():
        doc = _schema(name)
        assert doc["$schema"].endswith(draft + "/schema")
        assert isinstance(doc.get("title"), str) and doc["title"]


def test_all_five_descriptor_kinds_match_golden_fixtures():
    descriptor_schema = _schema("descriptor-v1.schema.json")
    fixtures = [
        (
            {"urt": "1", "kind": "instant", "at": "2026-11-18T14:00:00+02:00"},
            {"urt": "1", "kind": "instant", "at": "2026-11-18T12:00:00Z"},
            "urt:v1:instant:2026-11-18T12:00:00Z",
        ),
        (
            {"urt": "1", "kind": "interval", "start": "2026-11-18T13:00:00+01:00", "end": "2026-11-18T14:00:00+01:00"},
            {"urt": "1", "kind": "interval", "start": "2026-11-18T12:00:00Z", "end": "2026-11-18T13:00:00Z"},
            "urt:v1:interval:2026-11-18T12:00:00Z/2026-11-18T13:00:00Z",
        ),
        (
            {"urt": "1", "kind": "relative", "anchor": "urn:uuid:00d8bc11-82fd-4dc7-b0d7-c33fd101d25a", "offset": "-PT5M"},
            {"urt": "1", "kind": "relative", "anchor": "urn:uuid:00d8bc11-82fd-4dc7-b0d7-c33fd101d25a", "offset": "-PT300S"},
            None,
        ),
        (
            {"urt": "1", "kind": "rate", "start": "2026-11-18T12:00:00Z", "every": "PT1M", "count": 3},
            {"urt": "1", "kind": "rate", "start": "2026-11-18T12:00:00Z", "every": "PT60S", "count": 3},
            None,
        ),
    ]
    for raw, expected, expected_uri in fixtures:
        jsonschema.validate(raw, descriptor_schema)
        normalized = normalize(raw)
        assert normalized == expected
        assert normalize(normalized) == normalized
        if expected_uri is not None:
            assert to_uri(normalized, inline=True) == expected_uri
            assert parse_uri(expected_uri) == normalized
        else:
            assert parse_uri(to_uri(normalized, inline=True)) == normalized

    schedule = make_schedule("2026-11-18T09:00:00", "Europe/Warsaw", "FREQ=DAILY;COUNT=2")
    jsonschema.validate(schedule, descriptor_schema)
    assert schedule == normalize(schedule)
    assert schedule["dtstart"] == "2026-11-18T09:00:00"
    assert schedule["rrule"] == "FREQ=DAILY;INTERVAL=1;COUNT=2"


def test_golden_canonical_jcs_and_reference_identity():
    normalized = normalize({"urt": "1", "kind": "instant", "at": "2026-11-18T12:00:00Z"})
    assert canonical_bytes(normalized) == b'{"at":"2026-11-18T12:00:00Z","kind":"instant","urt":"1"}'
    assert digest(normalized) == digest({"kind": "instant", "urt": "1", "at": "2026-11-18T12:00:00Z"})
    reference = to_uri(normalized)
    assert reference == "urt:v1:sha256:" + digest(normalized)


def test_invalid_fixtures_fail_schema_or_runtime_validation():
    descriptor_schema = _schema("descriptor-v1.schema.json")
    invalid = [
        {"urt": "1", "kind": "instant", "at": "2026-11-18T12:00:00Z", "execute": "shell"},
        {"urt": "1", "kind": "instant"},
        {"urt": "1", "kind": "interval", "start": "2026-11-18T12:00:00Z", "end": "2026-11-18T12:00:00Z"},
        {"urt": "1", "kind": "relative", "anchor": "now", "offset": "PT1M"},
        {"urt": "1", "kind": "rate", "start": "2026-11-18T12:00:00Z", "every": "PT0S"},
    ]
    for document in invalid:
        schema_failed = False
        try:
            jsonschema.validate(document, descriptor_schema)
        except jsonschema.ValidationError:
            schema_failed = True
        runtime_failed = False
        try:
            normalize(document)
        except URTError:
            runtime_failed = True
        assert schema_failed or runtime_failed


def test_temporal_intent_and_resolution_golden_fixtures():
    intent_schema = _schema("temporal-intent-v1.schema.json")
    resolution_schema = _schema("resolution-v1.schema.json")
    intent = {
        "schema": "urt.temporal-intent/v1",
        "intent_id": "urn:uuid:golden-intent",
        "revision": 1,
        "source": {"kind": "user_text", "locale": "en", "text": "10 minutes after 2026-11-18T12:00:00Z"},
        "ast": {"op": "after", "anchor": {"at": "2026-11-18T12:00:00Z"}, "offset": "PT10M"},
        "context": {
            "reference_now": "2026-11-18T12:00:00Z",
            "timezone": "Europe/Warsaw",
            "policy_ref": "urn:uuid:golden-policy",
        },
        "ambiguities": [],
        "provenance": {"kind": "golden_fixture"},
    }
    jsonschema.validate(intent, intent_schema)
    assert intent_digest(intent).startswith("sha256:")
    resolution = resolve_temporal_intent(intent, resolved_at="2026-11-18T12:00:00Z")
    jsonschema.validate(resolution, resolution_schema)
    assert resolution["status"] == "resolved"
    assert resolution["descriptor"] == {
        "urt": "1",
        "kind": "instant",
        "at": "2026-11-18T12:10:00Z",
    }
    assert resolution["resolved_urt"] == "urt:v1:instant:2026-11-18T12:10:00Z"
    assert resolution["dispatch_allowed"] is True
