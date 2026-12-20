"""Shared golden contract fixture regression tests (INT-003)."""
from __future__ import annotations

import json
import re
from pathlib import Path

import jsonschema

import uritime_urt
from uritime_urt import normalize, parse_uri, to_uri
from uritime_urt.canonical import canonical_bytes

FIXTURE = Path(__file__).resolve().parent / "golden-contract-v1.json"
SCHEMA_DIR = Path(uritime_urt.__file__).resolve().parent / "schemas"


def _fixture() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def test_fixture_identifiers_and_urt_descriptor_roundtrip():
    fixture = _fixture()
    assert fixture["schema"] == "uritime.golden-contract/v1"
    assert fixture["schema_version"] == 1
    identifiers = fixture["identifiers"]
    assert re.fullmatch(r"https://[^\s]+", identifiers["url"])
    assert re.fullmatch(r"proc://[a-z0-9]+/[a-z0-9/_-]+", identifiers["uri"])
    assert re.fullmatch(r"urn:uuid:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", identifiers["urn"])
    descriptor = identifiers["urt_descriptor"]
    assert descriptor["urt"] == "1"
    assert identifiers["urt"].startswith("urt:v1:instant:")
    schema = json.loads((SCHEMA_DIR / "descriptor-v1.schema.json").read_text(encoding="utf-8"))
    jsonschema.validate(descriptor, schema)
    normalized = normalize(descriptor)
    assert parse_uri(identifiers["urt"]) == normalized
    assert to_uri(normalized, inline=True) == identifiers["urt"]
    assert canonical_bytes(normalized).startswith(b'{"at":"2026-11-18T12:00:00Z"')


def test_fixture_log_plan_records_statuses_and_errors():
    fixture = _fixture()
    prefixes = fixture["dsl_prefixes"]
    assert prefixes == {"log": "LOG", "intent": "PLAN"}
    statuses = fixture["statuses"]
    for kind, values in statuses.items():
        assert values and len(values) == len(set(values))
        assert all(isinstance(value, str) and value for value in values)
    records = fixture["records"]
    assert {record["kind"] for record in records} == {"log", "intent"}
    for record in records:
        kind = record["kind"]
        assert record["prefix"] == prefixes[kind]
        assert record["status"] in statuses[kind]
        assert record["dsl"].startswith(prefixes[kind] + " URT(")
        assert f"STATUS({record['status']})" in record["dsl"]
        assert f"URI({fixture['identifiers']['uri']})" in record["dsl"]
    errors = fixture["errors"]
    assert errors
    codes = [item["code"] for item in errors]
    assert len(codes) == len(set(codes))
    assert all(re.fullmatch(r"[a-z][a-z0-9_]+", code) for code in codes)
    assert {item["type"] for item in errors} <= {"URTError", "RecordError"}
