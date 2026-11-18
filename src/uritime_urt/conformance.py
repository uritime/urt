"""Isolated reference conformance runner for portable URT v1 test manifests.

Reads an explicit portable manifest (urt.conformance-suite/v1) and an explicit
pinned TZif bundle (urt.tzif-bundle/v1). Never imports Autodo, opens SQLite,
reads host OS zoneinfo/TZPATH, performs network I/O, or invokes LLM runtimes.
"""
from __future__ import annotations

import argparse
import base64
from contextlib import contextmanager
import hashlib
from importlib import metadata as importlib_metadata
import io
import json
from pathlib import Path
import platform
import re
import sys
import types
from typing import Any, Iterator
from zoneinfo import ZoneInfo

if __package__ in (None, ""):
    _pkg_name = "uritime_urt"
    if _pkg_name not in sys.modules:
        _pkg = types.ModuleType(_pkg_name)
        _pkg.__path__ = [str(Path(__file__).resolve().parent)]
        sys.modules[_pkg_name] = _pkg
    __package__ = _pkg_name

from . import recurrence as _recurrence
from .canonical import canonical_bytes, digest, read_json, reference_uri
from .errors import URTError
from .model import normalize
from .occurrences import contains, expand
from .references import parse_uri, to_uri
from .timeutil import parse_instant

CONFORMANCE_REPORT_SCHEMA = "urt.conformance-report/v1"
TZIF_BUNDLE_SCHEMA = "urt.tzif-bundle/v1"
CONFORMANCE_SUITE_SCHEMA = "urt.conformance-suite/v1"
_IANA_RE = re.compile(r"^[0-9]{4}[a-z]+$")


class _BundleRegistry:
    """In-memory read-only reference map for content-addressed uri conformance cases."""

    def __init__(self, entries: dict[str, dict[str, Any]] | None) -> None:
        self._entries = entries or {}

    def get(self, uri: str) -> dict[str, Any]:
        if uri not in self._entries:
            raise URTError("unresolved_reference", f"Unknown reference {uri}")
        return self._entries[uri]


def _load_tzif_bundle(bundle_path: Path, *, expected_sha256: str | None = None) -> tuple[dict[str, tuple[ZoneInfo, str, str]], str, str, str]:
    raw_bytes = bundle_path.read_bytes()
    actual_sha = hashlib.sha256(raw_bytes).hexdigest()
    if expected_sha256 is not None and actual_sha != expected_sha256:
        raise URTError("tzif_bundle_mismatch", f"TZif bundle digest {actual_sha} != expected {expected_sha256}")
    bundle = json.loads(raw_bytes.decode("utf-8"))
    if not isinstance(bundle, dict) or bundle.get("schema") != TZIF_BUNDLE_SCHEMA:
        raise URTError("invalid_tzif_bundle", "Expected urt.tzif-bundle/v1 JSON object")
    iana = bundle.get("iana")
    if not isinstance(iana, str) or not _IANA_RE.fullmatch(iana):
        raise URTError("invalid_tzif_bundle", "Invalid IANA release identifier in bundle")
    tzdata_ver = str(bundle.get("tzdata", ""))
    raw_zones = bundle.get("zones")
    if not isinstance(raw_zones, dict) or not raw_zones:
        raise URTError("invalid_tzif_bundle", "Bundle zones mapping must be non-empty")

    loaded: dict[str, tuple[ZoneInfo, str, str]] = {}
    for tzid, entry in raw_zones.items():
        if not isinstance(entry, dict) or not isinstance(entry.get("tzif_base64"), str) or not isinstance(entry.get("sha256"), str):
            raise URTError("invalid_tzif_bundle", f"Malformed zone entry for {tzid!r}")
        zone_bytes = base64.b64decode(entry["tzif_base64"], validate=True)
        computed = hashlib.sha256(zone_bytes).hexdigest()
        if computed != entry["sha256"]:
            raise URTError("tzif_zone_mismatch", f"Zone {tzid!r} SHA-256 mismatch in bundle")
        zone_obj = ZoneInfo.from_file(io.BytesIO(zone_bytes), key=tzid)
        loaded[tzid] = (zone_obj, iana, computed)
    return loaded, actual_sha, iana, tzdata_ver


@contextmanager
def _scoped_tzif_bundle(zones: dict[str, tuple[ZoneInfo, str, str]]) -> Iterator[None]:
    original = _recurrence._zone_data

    def _bundle_lookup(tzid: str) -> tuple[ZoneInfo, str, str]:
        if tzid not in zones:
            raise URTError("timezone_unavailable", f"IANA zone {tzid!r} is absent from pinned TZif bundle")
        return zones[tzid]

    _recurrence._zone_data = _bundle_lookup  # type: ignore[assignment]
    try:
        yield
    finally:
        _recurrence._zone_data = original


def _eval_jcs_case(case: dict[str, Any]) -> dict[str, Any]:
    raw_json = case["raw_json"]
    try:
        parsed = read_json(raw_json)
        encoded = canonical_bytes(parsed)
        actual_utf8 = encoded.decode("utf-8")
        actual_hex = encoded.hex()
        actual_sha = hashlib.sha256(encoded).hexdigest()
    except URTError as exc:
        if case["expect"] == "error" and exc.code == case["expected_error"]:
            return {"id": case["id"], "category": "jcs", "passed": True, "error_code": exc.code}
        return {
            "id": case["id"],
            "category": "jcs",
            "passed": False,
            "reason": f"unexpected error {exc.code}: {exc}",
        }
    if case["expect"] != "ok":
        return {"id": case["id"], "category": "jcs", "passed": False, "reason": f"expected error {case['expected_error']} but succeeded"}
    exp = case["expected"]
    ok = (
        actual_utf8 == exp["jcs_utf8"]
        and actual_hex == exp["jcs_hex"]
        and actual_sha == exp["sha256"]
    )
    return {
        "id": case["id"],
        "category": "jcs",
        "passed": ok,
        "sha256": actual_sha,
        **({} if ok else {"reason": "JCS output or SHA-256 mismatch"}),
    }


def _eval_descriptor_case(case: dict[str, Any]) -> dict[str, Any]:
    doc = case["document"]
    try:
        norm = normalize(doc)
        encoded = canonical_bytes(norm)
        actual_utf8 = encoded.decode("utf-8")
        actual_hex = encoded.hex()
        actual_sha = hashlib.sha256(encoded).hexdigest()
        actual_ref = reference_uri(norm)
        actual_inline = to_uri(doc, inline=True)
        exp = case["expected"]

        if (
            norm != exp["normalized"]
            or actual_utf8 != exp["jcs_utf8"]
            or actual_hex != exp["jcs_hex"]
            or actual_sha != exp["sha256"]
            or actual_ref != exp["reference_uri"]
            or actual_inline != exp["inline_uri"]
        ):
            return {
                "id": case["id"],
                "category": "descriptor",
                "passed": False,
                "reason": "descriptor normalization, JCS, or URI mismatch",
            }

        if "expand" in case:
            spec = case["expand"]
            occ = [
                o.as_dict()
                for o in expand(
                    doc,
                    after=parse_instant(spec["after"]),
                    before=parse_instant(spec["before"]),
                    limit=spec.get("limit", 100),
                    max_scan=spec.get("max_scan", 100_000),
                    anchors=spec.get("anchors"),
                )
            ]
            if occ != spec["expected_occurrences"]:
                return {
                    "id": case["id"],
                    "category": "descriptor",
                    "passed": False,
                    "reason": "expanded occurrences mismatch",
                }

        for probe in case.get("contains", []):
            res = contains(doc, parse_instant(probe["at"]), anchors=probe.get("anchors"))
            if res is not probe["expected"]:
                return {
                    "id": case["id"],
                    "category": "descriptor",
                    "passed": False,
                    "reason": f"contains({probe['at']}) returned {res!r}, expected {probe['expected']!r}",
                }

        return {"id": case["id"], "category": "descriptor", "passed": True, "sha256": actual_sha}
    except URTError as exc:
        return {
            "id": case["id"],
            "category": "descriptor",
            "passed": False,
            "reason": f"{exc.code}: {exc}",
        }


def _eval_uri_case(case: dict[str, Any]) -> dict[str, Any]:
    registry = _BundleRegistry(case["registry"]) if "registry" in case else None
    try:
        doc = parse_uri(case["uri"], registry=registry)
        actual_sha = digest(doc)
        actual_ref = reference_uri(doc)
        actual_inline = to_uri(doc, inline=True)
    except URTError as exc:
        if case["expect"] == "error" and exc.code == case["expected_error"]:
            return {"id": case["id"], "category": "uri", "passed": True, "error_code": exc.code}
        return {"id": case["id"], "category": "uri", "passed": False, "reason": f"unexpected error {exc.code}: {exc}"}
    if case["expect"] != "ok":
        return {"id": case["id"], "category": "uri", "passed": False, "reason": f"expected error {case['expected_error']} but succeeded"}
    exp = case["expected"]
    ok = (
        doc == exp["normalized"]
        and actual_sha == exp["sha256"]
        and actual_ref == exp["reference_uri"]
        and actual_inline == exp["inline_uri"]
    )
    return {
        "id": case["id"],
        "category": "uri",
        "passed": ok,
        "sha256": actual_sha,
        **({} if ok else {"reason": "URI decode or canonical re-encode mismatch"}),
    }


def _eval_error_case(case: dict[str, Any]) -> dict[str, Any]:
    try:
        doc = read_json(case["raw_json"]) if "raw_json" in case else case["document"]
        if "expand" in case:
            spec = case["expand"]
            expand(
                doc,
                after=parse_instant(spec["after"]),
                before=parse_instant(spec["before"]),
                limit=spec.get("limit", 100),
                max_scan=spec.get("max_scan", 100_000),
                anchors=spec.get("anchors"),
            )
        else:
            normalize(doc)
    except URTError as exc:
        if exc.code == case["expected_error"]:
            return {"id": case["id"], "category": "error", "passed": True, "error_code": exc.code}
        return {
            "id": case["id"],
            "category": "error",
            "passed": False,
            "reason": f"expected error {case['expected_error']!r}, got {exc.code!r}: {exc}",
        }
    return {
        "id": case["id"],
        "category": "error",
        "passed": False,
        "reason": f"expected error {case['expected_error']!r} but succeeded",
    }


def run_conformance(manifest_path: Path, tzif_bundle_path: Path) -> dict[str, Any]:
    manifest_bytes = manifest_path.read_bytes()
    manifest_sha = hashlib.sha256(manifest_bytes).hexdigest()
    manifest = json.loads(manifest_bytes.decode("utf-8"))
    if not isinstance(manifest, dict) or manifest.get("schema") != CONFORMANCE_SUITE_SCHEMA:
        raise URTError("invalid_conformance_manifest", "Expected urt.conformance-suite/v1 manifest")

    expected_bundle_sha = manifest.get("specification", {}).get("tzif_bundle_sha256")
    zones, bundle_sha, iana, tzdata_ver = _load_tzif_bundle(
        tzif_bundle_path,
        expected_sha256=expected_bundle_sha if isinstance(expected_bundle_sha, str) else None,
    )

    categories = manifest.get("categories", {})
    results: list[dict[str, Any]] = []
    with _scoped_tzif_bundle(zones):
        for case in categories.get("jcs", []):
            results.append(_eval_jcs_case(case))
        for case in categories.get("descriptor", []):
            results.append(_eval_descriptor_case(case))
        for case in categories.get("uri", []):
            results.append(_eval_uri_case(case))
        for case in categories.get("error", []):
            results.append(_eval_error_case(case))

    failures = [item for item in results if not item["passed"]]
    passed_count = len(results) - len(failures)
    return {
        "schema": CONFORMANCE_REPORT_SCHEMA,
        "runner": {
            "name": "uritime-urt-python-reference",
            "language": "python",
            "version": platform.python_version(),
        },
        "profile": manifest.get("profile", "urt/v1"),
        "manifest_version": manifest.get("version"),
        "manifest_sha256": manifest_sha,
        "tzif_bundle_sha256": bundle_sha,
        "iana": iana,
        "toolchain": {
            "python": platform.python_version(),
            "rfc8785": importlib_metadata.version("rfc8785"),
            "tzdata_bundle": tzdata_ver,
        },
        "total_cases": len(results),
        "passed_cases": passed_count,
        "failed_cases": len(failures),
        "passed": len(failures) == 0,
        "results": results,
        "failures": failures,
        "non_claims": {
            "goal_execution": "not_applicable",
            "autodo_store": "not_used",
            "live_model_inference": "not_run",
            "external_network_effects": "none",
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--tzif-bundle", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)

    try:
        report = run_conformance(args.manifest, args.tzif_bundle)
    except URTError as exc:
        print(json.dumps({"schema": "urt.conformance-error/v1", "error": exc.code, "message": str(exc)}, sort_keys=True), file=sys.stderr)
        return 1

    encoded = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(encoded, encoding="utf-8")
    sys.stdout.write(encoded)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
