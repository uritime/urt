"""URI scheme name evaluation, dual-runner interoperability checks, and RFC 7595 draft builder (`URT-009`).

Produces repository-local review artifacts only. Performing evaluation, running
conformance checks, or building an RFC 7595 draft never claims IANA registration,
IETF standardization, or execution permission, and creates no external submissions.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

from .errors import URTError

_EVALUATION_SCHEMA = "urt.scheme-name-evaluation/v1"
_INTEROP_SCHEMA = "urt.interoperability-report/v1"
_COMPAT_SCHEMA = "urt.scheme-compatibility-plan/v1"
_DRAFT_SCHEMA = "urt.rfc7595-draft/v1"


def _repo_root(repo_root: str | Path | None = None) -> Path:
    if repo_root is not None:
        return Path(repo_root).expanduser().resolve()
    return Path(__file__).resolve().parents[2]


def _rel_label(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.name


def evaluate_uri_scheme_name() -> dict[str, Any]:
    """Return recorded URI scheme & namespace evaluation without making standards claims."""
    return {
        "schema": _EVALUATION_SCHEMA,
        "evaluated_on": "2026-11-19",
        "candidate_scheme": "urt",
        "experimental_prefix": "urt:v1:",
        "iana_uri_scheme_registered": False,
        "iana_urn_namespace_registered": False,
        "ietf_standard": False,
        "consulted_sources": [
            {
                "name": "IANA Uniform Resource Identifier (URI) Schemes Registry",
                "url": "https://www.iana.org/assignments/uri-schemes/uri-schemes.xhtml",
                "observed_on": "2026-11-19",
                "finding": "'urt' is absent from permanent, provisional, and historical IANA URI scheme entries.",
            },
            {
                "name": "IANA Uniform Resource Names (URN) Namespaces Registry",
                "url": "https://www.iana.org/assignments/urn-namespaces/urn-namespaces.xhtml",
                "observed_on": "2026-11-19",
                "finding": "'urt' is absent from registered URN NIDs; URT explicitly forbids minting urn:urt:.",
            },
            {
                "name": "RFC 7595 — Guidelines and Registration Procedures for URI Schemes",
                "url": "https://www.rfc-editor.org/rfc/rfc7595.html",
                "observed_on": "2026-11-19",
                "finding": "Local code/usage never constitutes provisional or permanent registration.",
            },
        ],
        "collision_notes": [
            "No registered IANA URI scheme uses 'urt' or 'urn:urt' as of 2026-11-19.",
            "Informal non-URI acronyms and the historical phrase 'Uniform Resource Terms' exist in general prose and remain disambiguated by the closed 'urt:v1:' grammar.",
        ],
        "decision": "retain_experimental_application_profile",
        "requires_explicit_owner_decision_for_public_filing": True,
    }


def verify_dual_implementation_conformance(
    *,
    repo_root: str | Path | None = None,
    manifest_path: str | Path | None = None,
    tzif_bundle_path: str | Path | None = None,
    node_runner_path: str | Path | None = None,
) -> dict[str, Any]:
    """Verify live case-by-case parity between independent Python and Node.js URT v1 runners."""
    from .conformance import run_conformance

    root = _repo_root(repo_root)
    manifest = Path(manifest_path).resolve() if manifest_path is not None else (root / "tests" / "vectors" / "conformance-v1.json")
    bundle = Path(tzif_bundle_path).resolve() if tzif_bundle_path is not None else (root / "tests" / "vectors" / "tzif-2026f.json")
    node_runner = Path(node_runner_path).resolve() if node_runner_path is not None else (root / "tools" / "urt_conformance_runner.mjs")
    py_runner = root / "src" / "uritime_urt" / "conformance.py"

    for p in (manifest, bundle, node_runner):
        if not p.is_file():
            raise URTError("conformance_input_missing", f"Required conformance artifact missing: {p.name}")

    py_report = run_conformance(manifest, bundle)

    node_bin = shutil.which("node")
    if node_bin is None:
        raise URTError("node_runner_unavailable", "Node.js binary is required for dual-implementation conformance verification")

    ver_proc = subprocess.run([node_bin, "--version"], capture_output=True, text=True, timeout=10, check=False)
    node_version = ver_proc.stdout.strip() or "unknown"

    run_proc = subprocess.run(
        [node_bin, str(node_runner), "--manifest", str(manifest), "--tzif-bundle", str(bundle)],
        capture_output=True,
        text=True,
        timeout=30,
        env=dict(os.environ),
        check=False,
    )
    if run_proc.returncode not in (0, 1) or not run_proc.stdout.strip():
        raise URTError("node_runner_failed", f"Node conformance runner failed cleanly check: exit={run_proc.returncode} err={run_proc.stderr.strip()}")
    node_report = json.loads(run_proc.stdout)

    py_by_id = {r["id"]: r for r in py_report["results"]}
    node_by_id = {r["id"]: r for r in node_report["results"]}
    if set(py_by_id) != set(node_by_id):
        raise URTError("interoperability_mismatch", "Python and Node conformance runners reported different case ID sets")

    case_mismatches: list[dict[str, Any]] = []
    for cid in sorted(py_by_id):
        pr = py_by_id[cid]
        nr = node_by_id[cid]
        if bool(pr.get("passed")) != bool(nr.get("passed")) or pr.get("category") != nr.get("category"):
            case_mismatches.append({"id": cid, "python": pr, "node": nr})

    parity_ok = (
        py_report["passed"] is True
        and node_report["passed"] is True
        and py_report["passed_cases"] == node_report["passed_cases"] == py_report["total_cases"]
        and not case_mismatches
    )

    return {
        "schema": _INTEROP_SCHEMA,
        "parity_verified": parity_ok,
        "profile": py_report["profile"],
        "manifest_version": py_report["manifest_version"],
        "manifest_path": _rel_label(manifest, root),
        "manifest_sha256": py_report["manifest_sha256"],
        "tzif_bundle_path": _rel_label(bundle, root),
        "tzif_bundle_sha256": py_report["tzif_bundle_sha256"],
        "iana": py_report["iana"],
        "case_mismatches": case_mismatches,
        "implementations": [
            {
                "name": py_report["runner"]["name"],
                "language": "python",
                "version": py_report["toolchain"]["python"],
                "runner_path": _rel_label(py_runner, root),
                "runner_sha256": hashlib.sha256(py_runner.read_bytes()).hexdigest() if py_runner.is_file() else None,
                "total_cases": py_report["total_cases"],
                "passed_cases": py_report["passed_cases"],
                "failed_cases": py_report["failed_cases"],
                "toolchain": py_report["toolchain"],
            },
            {
                "name": node_report["runner"]["name"],
                "language": "javascript",
                "version": node_version,
                "runner_path": _rel_label(node_runner, root),
                "runner_sha256": hashlib.sha256(node_runner.read_bytes()).hexdigest(),
                "total_cases": node_report["total_cases"],
                "passed_cases": node_report["passed_cases"],
                "failed_cases": node_report["failed_cases"],
                "toolchain": node_report.get("toolchain", {"node": node_version}),
            },
        ],
    }


def build_scheme_compatibility_plan() -> dict[str, Any]:
    """Specify immutable preservation of persisted `urt:v1:` references and occurrence IDs across transitions."""
    return {
        "schema": _COMPAT_SCHEMA,
        "immutable_v1_preservation": True,
        "in_place_id_rewrite_allowed": False,
        "preserved_identifiers": [
            "urt:v1:sha256:<digest> content references stored in Registry and DeliveryLedger",
            "urt:v1:occurrence:<digest> occurrence IDs persisted in DeliveryLedger and Autodo goals",
        ],
        "transition_rules": [
            {
                "phase": "dual_parse_bridge",
                "behavior": "Accept read-only canonical normalization of historical urt:v1:* references alongside any future aliased prefix or v2 scheme.",
            },
            {
                "phase": "forward_binding_supersede",
                "behavior": "Transition active schedules using URT-008 distinct new binding IDs and immutable lineage rather than rewriting existing goal_spec or occurrence_id rows.",
            },
            {
                "phase": "explicit_audit_provenance",
                "behavior": "Retain original target/reference digests in binding/target upgrade receipts.",
            },
        ],
    }


def build_rfc7595_registration_draft(*, interop_report: dict[str, Any] | None = None) -> dict[str, Any]:
    """Assemble an unpublished RFC 7595 Section 7.4 draft package with explicit non-authority guarantees."""
    evaluation = evaluate_uri_scheme_name()
    compat = build_scheme_compatibility_plan()
    abnf = "\n".join([
        'urt-uri            = "urt:v1:" ( hash-ref / instant-form / interval-form / json-form )',
        'hash-ref           = "sha256:" 64HEXDIG-LOWER',
        'instant-form       = "instant:" rfc3339-utc-timestamp',
        'interval-form      = "interval:" rfc3339-utc-timestamp "/" rfc3339-utc-timestamp',
        'json-form          = "json:" 1*base64url-unpadded',
        "HEXDIG-LOWER       = DIGIT / %x61-66",
        'base64url-unpadded = ALPHA / DIGIT / "-" / "_"',
    ])
    return {
        "schema": _DRAFT_SCHEMA,
        "lifecycle_stage": "local_repository_draft",
        "iana_registered": False,
        "ietf_standard": False,
        "external_submission": {
            "submitted": False,
            "iana_ticket_id": None,
            "submission_url": None,
            "review_required_before_submission": True,
        },
        "template_rfc7595": {
            "scheme_name": "urt",
            "intended_status": "Provisional (unpublished local draft only; not submitted)",
            "applications_and_protocols": "Experimental Uritime temporal descriptors and deterministic materializer adapters",
            "contact": "uritime repository maintainers (explicit owner contact assigned prior to any public IANA filing)",
            "change_controller": "uritime repository maintainers (pending formal external submission approval)",
            "syntax_abnf": abnf,
            "character_encoding": {
                "uri_wire": "Strict US-ASCII <= 90000 chars; no percent-encoding, query '?', fragment '#', authority '//', or base64 '=' padding.",
                "embedded_payload": "UTF-8 JSON canonicalized per RFC 8785 (JCS) before base64url encoding or SHA-256 digesting.",
            },
            "canonicalization_policy": "Descriptors normalize via RFC 8785 JCS and reject duplicate keys, NaN/Infinity, -00:00 offsets, and non-canonical pad bits.",
            "security_considerations": {
                "sha256_scope": "Content identification and byte integrity only; SHA-256 never proves issuer identity or authorizes task/goal execution.",
                "parser_network_effects": "parse_uri and normalize perform zero network dereference, zero automatic fetching, and zero goal execution.",
                "trust_and_execution_boundary": "Optional HTTP resolution and RFC 8032 issuer verification belong solely in uritime_urt.resolver and emit execution_authorized=False.",
            },
            "interoperability_evidence": interop_report,
        },
        "scheme_evaluation": evaluation,
        "compatibility_plan": compat,
    }


def render_rfc7595_markdown(draft: dict[str, Any]) -> str:
    """Render structured RFC 7595 draft dictionary to auditable Markdown text."""
    tmpl = draft["template_rfc7595"]
    ext = draft["external_submission"]
    lines = [
        "# RFC 7595 Provisional URI Scheme Draft: `urt`",
        "",
        f"- **Lifecycle stage**: `{draft['lifecycle_stage']}`",
        f"- **IANA registered**: `{draft['iana_registered']}`",
        f"- **IETF standard**: `{draft['ietf_standard']}`",
        f"- **External submission**: `submitted={ext['submitted']}`, `iana_ticket_id={ext['iana_ticket_id']}`",
        "",
        "## Scheme Syntax (ABNF)",
        "```abnf",
        tmpl["syntax_abnf"],
        "```",
        "",
        "## Security & Non-Authority Guarantees",
        f"- **SHA-256 scope**: {tmpl['security_considerations']['sha256_scope']}",
        f"- **Parser boundary**: {tmpl['security_considerations']['parser_network_effects']}",
        f"- **Trust separation**: {tmpl['security_considerations']['trust_and_execution_boundary']}",
    ]
    return "\n".join(lines) + "\n"


__all__ = [
    "build_rfc7595_registration_draft",
    "build_scheme_compatibility_plan",
    "evaluate_uri_scheme_name",
    "render_rfc7595_markdown",
    "verify_dual_implementation_conformance",
]
