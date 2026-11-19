"""Bounded temporal planning and a durable, idempotent Autodo handoff.

URT materializes one-shot goals.  It never calls an LLM, claims a goal, executes
an operation, or treats a handoff receipt as business success.  The target must
deduplicate create_goal by immutable ID and exact specification, as Autodo does.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sqlite3
import uuid
from contextlib import closing, contextmanager
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping

from ._sqlite import sqlite_connection
from .canonical import canonical_bytes, digest, read_json, reference_uri
from .errors import URTError
from .model import normalize
from .occurrences import expand
from .timeutil import ensure_utc, format_duration, format_instant, parse_duration, parse_instant

_BINDING_KEYS = {"schema", "id", "reference", "goal_template", "window", "misfire", "plan_handoff"}
_TEMPLATE_KEYS = {"objective", "input", "success", "max_runs", "max_steps", "max_failures",
                  "max_syntheses", "allowed_operations", "depends_on", "capability",
                  "acceptance_tests", "require_independent_tests", "ownership", "schedule",
                  "data_binding", "outputs_expected"}
_GOAL_ID = re.compile(r"[A-Za-z0-9_.-]{1,96}\Z")
_SAFE_ID = re.compile(r"[A-Za-z0-9_.:/-]{1,128}\Z")
_CAPABILITY_ID = re.compile(r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+\Z")
_REFERENCE = re.compile(r"urt:v1:sha256:[0-9a-f]{64}\Z")
_HEX64 = re.compile(r"[0-9a-f]{64}\Z")
_SUPPORTED_DATA_URN = re.compile(
    r"(?:urn:(?:sha256:[0-9a-f]{64}|uritime:[a-z0-9][a-z0-9._:/-]*|uuid:[0-9a-f-]+)"
    r"|ni:///sha-256;(?:[0-9a-f]{64}|[A-Za-z0-9_-]{43,88}=*))\Z"
)
_SHA_URN = re.compile(r"(?:urn:sha256:|ni:///sha-256;)([0-9a-f]{64})\Z")
_VERSION_SUFFIX = re.compile(r":v[0-9]+\Z")
_VALID_SERVICES = frozenset({"uritime", "autodo", "autonom"})
_VALID_BINDING_POLICIES = frozenset({"at_plan_acceptance", "at_dispatch", "from_event_output"})
_FORBIDDEN_EXPECTED_FIELDS = frozenset({"data_urn", "content_sha256", "content_ref", "sha256", "size_bytes"})
_ALLOWED_EXPECTED_FIELDS = frozenset({"name", "media_type", "schema", "schema_ref", "logical_urn"})
_BINDING_CONTROL_PREFIX = "binding_control/v1:"
_MAX_SPEC_BYTES = 131072
_MAX_BATCH = 100000
_LEDGER_KIND = "urt.autodo-delivery-ledger"
_LEDGER_VERSION = "2"
_LEDGER_COLUMNS = {
    "meta": [("key", "TEXT", 0, 1, None), ("value", "TEXT", 1, 0, None)],
    "bindings": [("id", "TEXT", 0, 1, None), ("digest", "TEXT", 1, 0, None),
                 ("payload", "TEXT", 1, 0, None), ("descriptor", "TEXT", 1, 0, None),
                 ("context", "TEXT", 1, 0, None), ("context_digest", "TEXT", 1, 0, None),
                 ("target_id", "TEXT", 1, 0, None)],
    "deliveries": [("goal_id", "TEXT", 0, 1, None), ("binding_id", "TEXT", 1, 0, None),
                   ("occurrence_id", "TEXT", 1, 0, None), ("due", "TEXT", 1, 0, None),
                   ("end", "TEXT", 1, 0, None), ("goal_spec", "TEXT", 0, 0, None),
                   ("spec_digest", "TEXT", 0, 0, None), ("decision", "TEXT", 1, 0, None),
                   ("reason", "TEXT", 1, 0, None), ("status", "TEXT", 1, 0, None),
                   ("attempts", "INTEGER", 1, 0, "0"), ("receipt", "TEXT", 0, 0, None),
                   ("last_error", "TEXT", 0, 0, None)],
}


def _error(code: str, message: str) -> None:
    raise URTError(code, message)


def _bounded_json(value: Any, *, limit: int = 1048576) -> bytes:
    budget = [20000]

    def visit(node: Any, depth: int) -> None:
        budget[0] -= 1
        if depth > 64 or budget[0] < 0:
            _error("binding_limit", "JSON exceeds the adapter depth/node budget")
        if isinstance(node, dict):
            for key, item in node.items():
                if not isinstance(key, str) or len(key) > limit:
                    _error("invalid_binding", "Object keys must be bounded strings")
                visit(item, depth + 1)
        elif isinstance(node, list):
            for item in node:
                visit(item, depth + 1)
        elif isinstance(node, str) and len(node) > limit:
            _error("binding_limit", "String exceeds the adapter byte budget")

    visit(value, 0)
    data = canonical_bytes(value)
    if len(data) > limit:
        _error("binding_limit", f"Canonical JSON exceeds {limit} bytes")
    return data


def _legacy_spec_bytes(value: dict) -> bytes:
    """Autodo uses Python canonical JSON, not JCS; preserve its exact wire form."""
    try:
        data = json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True,
                          separators=(",", ":")).encode("utf-8")
    except (ValueError, TypeError, RecursionError, UnicodeError) as exc:
        raise URTError("invalid_goal_template", "Goal must be bounded finite JSON") from exc
    if len(data) > _MAX_SPEC_BYTES:
        _error("goal_spec_limit", "Goal specification exceeds Autodo's 131072-byte limit")
    return data


def _spec_digest(value: dict) -> str:
    return hashlib.sha256(_legacy_spec_bytes(value)).hexdigest()


def _positive_budget(value: Any, name: str, maximum: int = _MAX_BATCH) -> int:
    if type(value) is not int or not 1 <= value <= maximum:
        _error("invalid_budget", f"{name} must be an integer in 1..{maximum}")
    return value


def _condition(value: Any, depth: int = 0) -> None:
    if depth > 32 or not isinstance(value, dict):
        _error("invalid_goal_template", "success must be a bounded condition object")
    if set(value) == {"path", "equals"}:
        path = value["path"]
        if not isinstance(path, str) or len(path) > 512 or (path and not path.startswith("/")):
            _error("invalid_goal_template", "success.path must be a JSON Pointer of at most 512 characters")
    elif set(value) == {"all"} and isinstance(value["all"], list) and 1 <= len(value["all"]) <= 20:
        for item in value["all"]:
            _condition(item, depth + 1)
    else:
        _error("invalid_goal_template", "success is {path,equals} or {all:[1..20 conditions]}")


def _validate_outputs_expected_list(outputs_expected: Any) -> list[dict]:
    if not isinstance(outputs_expected, list) or len(outputs_expected) > 64:
        _error("invalid_goal_template", "outputs_expected must be an array of at most 64 items")
    seen_names: set[str] = set()
    normalized: list[dict] = []
    for idx, item in enumerate(outputs_expected):
        if not isinstance(item, dict):
            _error("invalid_goal_template", f"outputs_expected[{idx}] must be an object")
        forbidden = sorted(_FORBIDDEN_EXPECTED_FIELDS & set(item))
        if forbidden:
            _error("invalid_goal_template", f"outputs_expected[{idx}] cannot predeclare materialized fields {forbidden}")
        extra = sorted(set(item) - _ALLOWED_EXPECTED_FIELDS)
        if extra:
            _error("invalid_goal_template", f"outputs_expected[{idx}] contains unsupported fields {extra}")
        name = item.get("name")
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 256 or name.strip() in seen_names:
            _error("invalid_goal_template", f"outputs_expected[{idx}].name must be a unique nonempty string")
        clean_name = name.strip()
        seen_names.add(clean_name)
        media_type = item.get("media_type", "application/json")
        if not isinstance(media_type, str) or not 3 <= len(media_type.strip()) <= 128:
            _error("invalid_goal_template", "outputs_expected.media_type must be a bounded string")
        entry: dict[str, Any] = {"name": clean_name, "media_type": media_type.strip()}
        if item.get("schema") is not None:
            if not isinstance(item["schema"], dict):
                _error("invalid_goal_template", "outputs_expected.schema must be an object")
            entry["schema"] = deepcopy(item["schema"])
        if item.get("schema_ref") is not None:
            if not isinstance(item["schema_ref"], str) or not 1 <= len(item["schema_ref"].strip()) <= 512:
                _error("invalid_goal_template", "outputs_expected.schema_ref must be a bounded string")
            entry["schema_ref"] = item["schema_ref"].strip()
        if item.get("logical_urn") is not None:
            lurn = item["logical_urn"]
            if not isinstance(lurn, str) or not 1 <= len(lurn.strip()) <= 2048:
                _error("invalid_goal_template", "outputs_expected.logical_urn must be a bounded string")
            lurn = lurn.strip()
            if _SHA_URN.fullmatch(lurn) or _VERSION_SUFFIX.search(lurn) or not _SUPPORTED_DATA_URN.fullmatch(lurn):
                _error("invalid_goal_template", "outputs_expected.logical_urn must be an unversioned non-CAS URN")
            entry["logical_urn"] = lurn
        normalized.append(entry)
    return normalized


def _validate_data_binding_obj(db_obj: Any) -> dict:
    if not isinstance(db_obj, dict):
        _error("invalid_goal_template", "data_binding must be an object")
    policy = db_obj.get("policy")
    if not isinstance(policy, str) or policy not in _VALID_BINDING_POLICIES:
        _error("invalid_goal_template", "data_binding.policy must be at_plan_acceptance, at_dispatch, or from_event_output")
    raw_inputs = db_obj.get("inputs")
    if not isinstance(raw_inputs, list) or not 1 <= len(raw_inputs) <= 64:
        _error("invalid_goal_template", "data_binding.inputs must be a nonempty array of at most 64 items")
    for idx, item in enumerate(raw_inputs):
        if not isinstance(item, dict) or not isinstance(item.get("name"), str) or not item["name"].strip():
            _error("invalid_goal_template", f"data_binding.inputs[{idx}].name must be a nonempty string")
        if policy == "from_event_output":
            if not isinstance(item.get("source_action_id"), str) or not item["source_action_id"].strip():
                _error("invalid_goal_template", f"data_binding.inputs[{idx}] requires source_action_id")
        else:
            ref = item.get("urn") or item.get("logical_urn") or item.get("alias_urn")
            if not isinstance(ref, str) or not 1 <= len(ref.strip()) <= 2048:
                _error("invalid_goal_template", f"data_binding.inputs[{idx}] requires urn")
    return deepcopy(db_obj)


def _validate_ownership_obj(own_obj: Any) -> dict:
    allowed = {
        "schema", "mode", "run_id", "plan_owner", "execution_owner", "owner_generation",
        "proposal_source", "proposal_id", "accepted_plan_id", "accepted_plan_revision",
        "autonom_local_role", "assigned_executors",
    }
    required = {"schema", "mode", "run_id", "execution_owner", "owner_generation"}
    if (not isinstance(own_obj, dict) or not required <= set(own_obj) or set(own_obj) - allowed
            or own_obj.get("schema") != "ur.ownership/v1" or own_obj.get("mode") not in {"standalone", "integrated"}
            or not isinstance(own_obj.get("run_id"), str) or not _SAFE_ID.fullmatch(own_obj["run_id"])
            or not isinstance(own_obj.get("execution_owner"), str)
            or type(own_obj.get("owner_generation")) is not int or not 1 <= own_obj["owner_generation"] <= 2**53 - 1):
        _error("invalid_goal_template", "Invalid goal_template.ownership ur.ownership/v1 object")
    return deepcopy(own_obj)


def _validate_schedule_obj(sched_obj: Any) -> dict:
    allowed = {"owner_service", "schedule_id", "occurrence_id", "owner_epoch", "request_digest"}
    required = {"owner_service", "schedule_id", "occurrence_id", "owner_epoch"}
    if (not isinstance(sched_obj, dict) or not required <= set(sched_obj) or set(sched_obj) - allowed
            or not isinstance(sched_obj.get("owner_service"), str) or not sched_obj["owner_service"]
            or not isinstance(sched_obj.get("schedule_id"), str) or not _SAFE_ID.fullmatch(sched_obj["schedule_id"])
            or not isinstance(sched_obj.get("occurrence_id"), str) or not _SAFE_ID.fullmatch(sched_obj["occurrence_id"])
            or type(sched_obj.get("owner_epoch")) is not int or not 1 <= sched_obj["owner_epoch"] <= 2**53 - 1):
        _error("invalid_goal_template", "Invalid goal_template.schedule object")
    if "request_digest" in sched_obj and (not isinstance(sched_obj["request_digest"], str) or not _HEX64.fullmatch(sched_obj["request_digest"])):
        _error("invalid_goal_template", "goal_template.schedule.request_digest must be 64-char hex")
    return deepcopy(sched_obj)


def _validate_plan_handoff(ph: Any) -> dict:
    required = {"schema", "plan_id", "plan_revision", "resolution_digest", "plan_owner", "execution_owner", "owner_generation"}
    allowed = required | {"run_id", "proposal_id", "pinned_inputs", "recipient_capabilities"}
    if not isinstance(ph, dict) or not required <= set(ph) or set(ph) - allowed or ph.get("schema") != "urt.plan-handoff/v1":
        _error("invalid_binding", "plan_handoff must be a closed urt.plan-handoff/v1 object")
    if not isinstance(ph["plan_id"], str) or not _SAFE_ID.fullmatch(ph["plan_id"]):
        _error("invalid_binding", "plan_handoff.plan_id must match ^[A-Za-z0-9_.:/-]{1,128}$")
    if type(ph["plan_revision"]) is not int or not 1 <= ph["plan_revision"] <= 2**53 - 1:
        _error("invalid_binding", "plan_handoff.plan_revision must be a positive integer")
    if not isinstance(ph["resolution_digest"], str) or not _HEX64.fullmatch(ph["resolution_digest"]):
        _error("invalid_binding", "plan_handoff.resolution_digest must be a 64-character lowercase SHA-256 hex digest")
    if ph["plan_owner"] not in _VALID_SERVICES or ph["execution_owner"] not in _VALID_SERVICES:
        _error("invalid_binding", "plan_handoff owners must be valid URTime/Autodo/Autonom services")
    if type(ph["owner_generation"]) is not int or not 1 <= ph["owner_generation"] <= 2**53 - 1:
        _error("invalid_binding", "plan_handoff.owner_generation must be a positive integer")
    for opt_id in ("run_id", "proposal_id"):
        if opt_id in ph and ph[opt_id] is not None:
            if not isinstance(ph[opt_id], str) or not _SAFE_ID.fullmatch(ph[opt_id]):
                _error("invalid_binding", f"plan_handoff.{opt_id} is invalid")
    if "pinned_inputs" in ph and ph["pinned_inputs"] is not None:
        pins = ph["pinned_inputs"]
        if not isinstance(pins, list) or not 1 <= len(pins) <= 64:
            _error("invalid_binding", "plan_handoff.pinned_inputs must contain 1..64 DataRef objects")
        pin_req = {"name", "urn", "media_type", "size_bytes"}
        pin_allowed = pin_req | {"content_sha256", "logical_urn", "inject_into"}
        for idx, pin in enumerate(pins):
            if not isinstance(pin, dict) or not pin_req <= set(pin) or set(pin) - pin_allowed:
                _error("invalid_binding", f"plan_handoff.pinned_inputs[{idx}] must be a closed DataRef object")
            if not isinstance(pin["name"], str) or not 1 <= len(pin["name"].strip()) <= 256:
                _error("invalid_binding", f"plan_handoff.pinned_inputs[{idx}].name is invalid")
            if not isinstance(pin["urn"], str) or not _SUPPORTED_DATA_URN.fullmatch(pin["urn"]):
                _error("invalid_binding", f"plan_handoff.pinned_inputs[{idx}].urn scheme is unsupported")
            if not isinstance(pin["media_type"], str) or not 3 <= len(pin["media_type"].strip()) <= 128:
                _error("invalid_binding", f"plan_handoff.pinned_inputs[{idx}].media_type is invalid")
            if type(pin["size_bytes"]) is not int or pin["size_bytes"] < 0:
                _error("invalid_binding", f"plan_handoff.pinned_inputs[{idx}].size_bytes must be non-negative int")
            if pin.get("content_sha256") is not None and (
                not isinstance(pin["content_sha256"], str) or not _HEX64.fullmatch(pin["content_sha256"])
            ):
                _error("invalid_binding", f"plan_handoff.pinned_inputs[{idx}].content_sha256 must be 64-char hex")
            if pin.get("logical_urn") is not None and (
                not isinstance(pin["logical_urn"], str) or not _SUPPORTED_DATA_URN.fullmatch(pin["logical_urn"])
            ):
                _error("invalid_binding", f"plan_handoff.pinned_inputs[{idx}].logical_urn is invalid")
            if pin.get("inject_into") is not None and (
                not isinstance(pin["inject_into"], str) or not 1 <= len(pin["inject_into"].strip()) <= 128
            ):
                _error("invalid_binding", f"plan_handoff.pinned_inputs[{idx}].inject_into is invalid")
    if "recipient_capabilities" in ph and ph["recipient_capabilities"] is not None:
        rc = ph["recipient_capabilities"]
        rc_req = {"remote_fencing_supported", "remote_cancel_supported"}
        rc_allowed = rc_req | {"fencing_protocol"}
        if not isinstance(rc, dict) or not rc_req <= set(rc) or set(rc) - rc_allowed:
            _error("invalid_binding", "plan_handoff.recipient_capabilities must be a closed object")
        if type(rc["remote_fencing_supported"]) is not bool or type(rc["remote_cancel_supported"]) is not bool:
            _error("invalid_binding", "recipient_capabilities flags must be strict booleans")
        if "fencing_protocol" in rc and rc["fencing_protocol"] is not None:
            if not isinstance(rc["fencing_protocol"], str) or not 1 <= len(rc["fencing_protocol"].strip()) <= 128:
                _error("invalid_binding", "recipient_capabilities.fencing_protocol must be a bounded nonempty string")
    return deepcopy(ph)


def _validate_template(template: Any) -> None:
    if not isinstance(template, dict) or set(template) - _TEMPLATE_KEYS:
        _error("invalid_goal_template", "Unknown goal_template fields; id and time/recurrence fields are adapter-owned")
    objective = template.get("objective")
    if not isinstance(objective, str) or not 1 <= len(objective) <= 8000:
        _error("invalid_goal_template", "objective must contain 1..8000 characters")
    if not isinstance(template.get("input", {}), dict):
        _error("invalid_goal_template", "input must be an object")
    _condition(template.get("success"))
    for name, default, low, high in (("max_steps", 20, 1, 1000), ("max_failures", 3, 1, 20),
                                    ("max_syntheses", 2, 0, 20), ("max_runs", 1, 1, 1)):
        value = template.get(name, default)
        if type(value) is not int or not low <= value <= high:
            _error("invalid_goal_template", f"{name} must be an integer in {low}..{high}")
    for name in ("depends_on", "allowed_operations"):
        if name in template:
            values = template[name]
            if (not isinstance(values, list) or len(values) > 200 or
                    any(not isinstance(v, str) or not 1 <= len(v) <= 96 for v in values)):
                _error("invalid_goal_template", f"{name} must contain at most 200 nonempty bounded strings")
            if name == "depends_on" and any(not _GOAL_ID.fullmatch(v) for v in values):
                _error("invalid_goal_template", "depends_on contains an invalid Autodo goal ID")
    capability = template.get("capability")
    if "capability" in template:
        if (not isinstance(capability, dict) or
                set(capability) != {"id", "description", "input_schema", "output_schema"} or
                not isinstance(capability["id"], str) or len(capability["id"]) > 96 or
                not _CAPABILITY_ID.fullmatch(capability["id"]) or
                not isinstance(capability["description"], str) or not 5 <= len(capability["description"]) <= 2000 or
                not isinstance(capability["input_schema"], dict) or not isinstance(capability["output_schema"], dict)):
            _error("invalid_goal_template", "Invalid immutable capability contract")
    tests = template.get("acceptance_tests", [])
    if (not isinstance(tests, list) or len(tests) > 40 or
            any(not isinstance(t, dict) or set(t) != {"input", "expected"} or
                not isinstance(t["input"], dict) for t in tests)):
        _error("invalid_goal_template", "acceptance_tests must contain at most 40 {input,expected} objects")
    if tests and capability is None:
        _error("invalid_goal_template", "acceptance_tests require a fixed capability")
    independent = template.get("require_independent_tests", False)
    if type(independent) is not bool or (independent and not tests):
        _error("invalid_goal_template", "Independent tests require a boolean flag and nonempty tests")
    if "ownership" in template and template["ownership"] is not None:
        _validate_ownership_obj(template["ownership"])
    if "schedule" in template and template["schedule"] is not None:
        _validate_schedule_obj(template["schedule"])
    if "data_binding" in template and template["data_binding"] is not None:
        _validate_data_binding_obj(template["data_binding"])
    if "outputs_expected" in template and template["outputs_expected"] is not None:
        _validate_outputs_expected_list(template["outputs_expected"])


def _binding(binding: dict, document: dict) -> tuple[dict, dict]:
    _bounded_json(binding)
    if (not isinstance(binding, dict) or set(binding) - _BINDING_KEYS or
            not {"schema", "id", "reference", "goal_template", "misfire"} <= set(binding) or
            binding.get("schema") != "urt.autodo-binding/v1"):
        _error("invalid_binding", "Expected a closed urt.autodo-binding/v1 object")
    binding_id = binding["id"]
    if (not isinstance(binding_id, str) or not 1 <= len(binding_id) <= 200 or
            any(ord(c) < 32 for c in binding_id)):
        _error("invalid_binding", "Binding id must contain 1..200 non-control characters")
    ref = binding["reference"]
    if not isinstance(ref, str) or not _REFERENCE.fullmatch(ref):
        _error("invalid_binding", "reference must be a canonical URT content reference")
    normalized = normalize(document)
    if reference_uri(normalized) != ref:
        _error("reference_mismatch", "Binding reference does not match the normalized descriptor")
    _validate_template(binding["goal_template"])
    misfire = binding["misfire"]
    if (not isinstance(misfire, dict) or set(misfire) != {"policy", "grace", "max_catch_up"} or
            not isinstance(misfire["policy"], str) or misfire["policy"] not in {"skip", "catch_up", "coalesce"}):
        _error("invalid_misfire", "misfire requires policy, grace and max_catch_up")
    grace = parse_duration(misfire["grace"])
    _positive_budget(misfire["max_catch_up"], "max_catch_up")
    if normalized["kind"] == "interval":
        if "window" in binding:
            _error("invalid_window", "An interval supplies its own end; window must be absent")
    elif "window" not in binding or parse_duration(binding["window"]) <= 0:
        _error("invalid_window", "A positive elapsed whole-second window is required")
    if "plan_handoff" in binding and binding["plan_handoff"] is not None:
        _validate_plan_handoff(binding["plan_handoff"])
    result = deepcopy(binding)
    result["misfire"]["grace"] = format_duration(grace)
    if "window" in result:
        result["window"] = format_duration(parse_duration(result["window"]))
    for field in ("depends_on", "allowed_operations"):
        if field in result["goal_template"]:
            result["goal_template"][field] = sorted(set(result["goal_template"][field]))
    if result.get("goal_template", {}).get("outputs_expected") is not None:
        result["goal_template"]["outputs_expected"] = _validate_outputs_expected_list(
            result["goal_template"]["outputs_expected"]
        )
    # JCS-normalize numeric representations once.  This exact parsed snapshot is
    # frozen in the ledger; later replies use Autodo's legacy spec digest.
    return json.loads(_bounded_json(result)), normalized


def _anchor_context(document: dict, anchors: Mapping[str, str] | None) -> dict:
    if document["kind"] != "relative":
        return {}
    name = document["anchor"]
    if not isinstance(anchors, Mapping) or name not in anchors:
        _error("unresolved_anchor", "The relative descriptor requires its explicit immutable anchor")
    return {"anchor": name, "at": format_instant(parse_instant(anchors[name]))}


def normalize_binding(binding: dict, document: dict) -> dict:
    """Validate and JCS-normalize a binding, without expansion, I/O or a clock."""
    return _binding(binding, document)[0]


def _target_instant(value: datetime) -> datetime:
    value = ensure_utc(value)
    try:
        epoch = value.timestamp()
        if not math.isfinite(epoch) or datetime.fromtimestamp(epoch, timezone.utc) != value:
            _error("target_precision", "Autodo float seconds cannot round-trip this instant at microsecond precision")
    except (ValueError, OverflowError, OSError) as exc:
        if isinstance(exc, URTError):
            raise
        raise URTError("target_precision", "Instant is outside Autodo's supported timestamp range") from exc
    return value


def _apply_plan_handoff(spec: dict, ph: dict, occurrence_id: str, due: datetime) -> str:
    occ_safe = occurrence_id if _SAFE_ID.fullmatch(occurrence_id) else "occ-" + digest({"occurrence_id": occurrence_id})[:24]
    idempotency_key = "urt-handoff-" + digest(
        {
            "schema": "urt.handoff-key/v1",
            "plan_id": ph["plan_id"],
            "plan_revision": ph["plan_revision"],
            "resolution_digest": ph["resolution_digest"],
            "occurrence_id": occurrence_id,
        }
    )
    run_id = ph.get("run_id") or f"plan:{ph['plan_id']}"
    if "ownership" not in spec:
        ownership: dict[str, Any] = {
            "schema": "ur.ownership/v1",
            "mode": "integrated" if ph["plan_owner"] == "uritime" and ph["execution_owner"] == "autodo" else "standalone",
            "run_id": run_id,
            "plan_owner": ph["plan_owner"],
            "execution_owner": ph["execution_owner"],
            "owner_generation": ph["owner_generation"],
            "accepted_plan_id": ph["plan_id"],
            "accepted_plan_revision": ph["plan_revision"],
            "autonom_local_role": "projection_view"
            if ph["plan_owner"] == "uritime" and ph["execution_owner"] == "autodo"
            else "standalone_local",
        }
        if ph.get("proposal_id") is not None:
            ownership["proposal_id"] = ph["proposal_id"]
        spec["ownership"] = ownership
    if "schedule" not in spec:
        spec["schedule"] = {
            "owner_service": ph["plan_owner"],
            "schedule_id": ph["plan_id"],
            "occurrence_id": occ_safe,
            "owner_epoch": ph["owner_generation"],
            "request_digest": ph["resolution_digest"],
        }
    if ph.get("pinned_inputs") and "data_binding" not in spec:
        decl_inputs: list[dict[str, Any]] = []
        pinned_list: list[dict[str, Any]] = []
        due_ts = float(due.timestamp())
        for pin in ph["pinned_inputs"]:
            sha_match = _SHA_URN.fullmatch(pin["urn"])
            sha_hex = pin.get("content_sha256") or (sha_match.group(1) if sha_match else None)
            if not sha_hex:
                _error("invalid_binding", f"plan_handoff.pinned_inputs[{pin['name']!r}] requires content_sha256 or SHA URN")
            decl_entry: dict[str, Any] = {
                "name": pin["name"],
                "urn": pin["urn"],
                "media_type": pin["media_type"],
            }
            if pin.get("logical_urn") is not None:
                decl_entry["logical_urn"] = pin["logical_urn"]
            if pin.get("inject_into") is not None:
                decl_entry["inject_into"] = pin["inject_into"]
            decl_inputs.append(decl_entry)
            pinned_entry: dict[str, Any] = {
                "schema": "ur.pinned-data-input/v1",
                "name": pin["name"],
                "urn": pin["urn"],
                "data_urn": pin["urn"],
                "logical_urn": pin.get("logical_urn") or pin["urn"],
                "content_ref": f"ni:///sha-256;{sha_hex}",
                "content_sha256": sha_hex,
                "media_type": pin["media_type"],
                "size_bytes": int(pin["size_bytes"]),
                "schema_digest": None,
                "expected_schema": None,
                "inject_into": pin.get("inject_into"),
                "selection_evidence": {
                    "policy": "at_plan_acceptance",
                    "requested_urn": pin["urn"],
                    "resolved_data_urn": pin["urn"],
                    "resolved_at": due_ts,
                    "plan_id": ph["plan_id"],
                    "plan_revision": ph["plan_revision"],
                },
            }
            pinned_list.append(pinned_entry)
        spec["data_binding"] = {
            "schema": "ur.data-binding/v1",
            "policy": "at_plan_acceptance",
            "inputs": decl_inputs,
            "pinned_inputs": pinned_list,
            "inputs_digest": _spec_digest(pinned_list),
        }
    spec_input = dict(spec.get("input") or {})
    spec_input.setdefault("handoff_idempotency_key", idempotency_key)
    spec_input.setdefault("resolution_digest", ph["resolution_digest"])
    spec["input"] = spec_input
    return idempotency_key


def plan_goals(binding: dict, document: dict, *, after: datetime, before: datetime,
               now: datetime, anchors: Mapping[str, str] | None = None,
               limit: int = 100, max_scan: int = 100000) -> list[dict]:
    """Compile a bounded [after,before) horizon, without writes or inference."""
    _positive_budget(limit, "limit", 10000); _positive_budget(max_scan, "max_scan", 1000000)
    binding, document = _binding(binding, document)
    after, before, now = ensure_utc(after), ensure_utc(before), ensure_utc(now)
    if after >= before:
        _error("invalid_horizon", "after must be strictly before before")
    _anchor_context(document, anchors)
    occurrences = expand(document, after=after, before=before, limit=limit,
                         max_scan=max_scan, anchors=anchors)
    grace = parse_duration(binding["misfire"]["grace"])
    window = parse_duration(binding["window"]) if "window" in binding else None
    policy = binding["misfire"]["policy"]
    handoff = binding.get("plan_handoff")
    items = []
    late = []
    for occurrence in occurrences:
        due = _target_instant(occurrence.due)
        try:
            end = occurrence.end if document["kind"] == "interval" else due + timedelta(seconds=window)
        except (OverflowError, TypeError) as exc:
            raise URTError("invalid_window", "Window end overflows the target timestamp range") from exc
        end = _target_instant(end)
        if end <= due or end.timestamp() <= due.timestamp():
            _error("target_precision", "Window must remain strictly positive in the target representation")
        goal_id = "urt-" + digest({"schema": "urt.autodo-goal-id/v1", "binding_id": binding["id"],
                                   "reference": binding["reference"], "occurrence_id": occurrence.occurrence_id})
        spec = {**deepcopy(binding["goal_template"]), "id": goal_id,
                "not_before": format_instant(due), "deadline": format_instant(end), "max_runs": 1}
        spec.setdefault("input", {})
        handoff_key = _apply_plan_handoff(spec, handoff, occurrence.occurrence_id, due) if handoff is not None else None
        if goal_id in spec.get("depends_on", []):
            _error("dependency_cycle", "Compiled goal depends on itself")
        spec = json.loads(_bounded_json(spec, limit=_MAX_SPEC_BYTES))
        fingerprint = _spec_digest(spec)
        decision, reason = "submit", "future" if now < due else "within_grace"
        is_late = (now - due).total_seconds() > grace
        if now >= end:
            decision, reason = "expired", "admission_window_closed"
        elif is_late and policy == "skip":
            decision, reason = "skipped", "late_beyond_grace"
        elif is_late:
            reason = "catch_up" if policy == "catch_up" else "latest_late_occurrence"
            late.append(len(items))
        entry = {"occurrence_id": occurrence.occurrence_id, "goal_id": goal_id,
                 "goal_spec": spec if decision == "submit" else None,
                 "spec_digest": fingerprint if decision == "submit" else None,
                 "decision": decision, "reason": reason,
                 "due": format_instant(due), "end": format_instant(end)}
        if handoff_key is not None:
            entry["idempotency_key"] = handoff_key
        items.append(entry)
    if policy == "catch_up" and len(late) > binding["misfire"]["max_catch_up"]:
        _error("catch_up_limit", "Still-valid late occurrences exceed max_catch_up; no partial plan returned")
    if policy == "coalesce" and late:
        keep = max(late, key=lambda i: (parse_instant(items[i]["due"]), items[i]["occurrence_id"]))
        for index in late:
            if index != keep:
                items[index].update(decision="coalesced", reason="superseded_by_latest_late_occurrence",
                                    goal_spec=None, spec_digest=None)
    # The compiler can reject cycles among this complete emitted batch.  It does
    # not claim transactional graph admission against unrelated target writers.
    by_id = {item["goal_id"]: item for item in items}
    visiting, done = set(), set()

    def visit(goal_id: str) -> None:
        if goal_id in visiting:
            _error("dependency_cycle", "Compiled batch contains a dependency cycle")
        if goal_id in done:
            return
        visiting.add(goal_id)
        for dep in (by_id[goal_id]["goal_spec"] or {}).get("depends_on", []):
            if dep in by_id:
                visit(dep)
        visiting.remove(goal_id); done.add(goal_id)

    for goal_id in by_id:
        visit(goal_id)
    return items


def _sink_target(sink) -> str:
    target_id = getattr(sink, "target_id", None)
    if (not isinstance(target_id, str) or not 1 <= len(target_id) <= 8192 or
            target_id != target_id.strip() or any(ord(c) < 32 or ord(c) == 127 for c in target_id)):
        _error("invalid_sink_target", "Sink must expose an explicit stable, nonempty target_id (max 8192 characters)")
    _bounded_json(target_id, limit=8192)
    return target_id


def _store_identity(value: Any) -> dict:
    if (not isinstance(value, dict) or set(value) != {"schema", "database_uuid", "generation"} or
            value.get("schema") != "autodo.store-identity/v1" or
            not isinstance(value.get("database_uuid"), str) or
            type(value.get("generation")) is not int or not 1 <= value["generation"] <= 2**53 - 1):
        _error("invalid_store_identity", "Expected a closed autodo.store-identity/v1 UUID/generation object")
    try:
        canonical_uuid = str(uuid.UUID(value["database_uuid"]))
    except (ValueError, AttributeError) as exc:
        raise URTError("invalid_store_identity", "database_uuid is not a canonical UUID") from exc
    if canonical_uuid != value["database_uuid"]:
        _error("invalid_store_identity", "database_uuid must use the canonical lowercase hyphenated form")
    return {"schema": "autodo.store-identity/v1", "database_uuid": canonical_uuid,
            "generation": value["generation"]}


def preflight_autodo_store(path: str | Path, *, legacy_path_identity: bool = False) -> Path:
    """Inspect a consistent read-only snapshot without importing the Autodo SDK.

    New paths may be initialized by the new Store. Existing schema v1 requires
    explicit Store migration, unless the caller deliberately selects the weak
    legacy mode for an old SDK. Schema v2 must carry a valid durable identity.
    This preflight is not a lock across later construction; Store itself must
    recheck its schema and identity inside each operation.
    """
    if type(legacy_path_identity) is not bool:
        _error("invalid_legacy_mode", "legacy_path_identity must be an explicit boolean")
    path = Path(path).expanduser().resolve()
    if not path.exists():
        return path
    if not path.is_file():
        _error("autodo_schema", "Autodo path must name a SQLite file")
    expected = {
        "meta": ["key", "value"],
        "events": ["seq", "event_id", "timestamp", "stream_id", "type", "payload"],
        "goals": ["id", "status", "next_wake", "lease_until", "payload"],
        "actions": ["id", "goal_id", "status", "payload"],
        "operations": ["id", "version", "active", "revoked", "payload"],
    }
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            db.execute("BEGIN")
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
            if not tables:
                _error("autodo_schema", "Existing empty files are not initialized by this preflight; select a new path")
            if not set(expected) <= tables:
                _error("autodo_schema", "Existing file is not a complete reviewed Autodo database")
            if [r[1] for r in db.execute("PRAGMA table_info(meta)")] != expected["meta"]:
                _error("autodo_schema", "Unsupported Autodo metadata layout")
            meta = dict(db.execute("SELECT key,value FROM meta"))
            version = meta.get("schema_version")
            if version not in {"1", "2"}:
                _error("autodo_schema", "Unsupported Autodo schema version; refusing before Store initialization")
            if version == "2":
                expected["goals"] = [*expected["goals"], "deadline_at"]
            for table, columns in expected.items():
                actual = [r[1] for r in db.execute(f"PRAGMA table_info({table})")]
                if actual != columns:
                    _error("autodo_schema", f"Unsupported Autodo table layout: {table}")
            if version == "1":
                if not legacy_path_identity:
                    _error("autodo_migration_required", "Autodo schema v1 requires explicit migration to durable identity; legacy mode is opt-in")
            else:
                generation = meta.get("generation", "")
                if not isinstance(generation, str) or not re.fullmatch(r"[1-9][0-9]*", generation):
                    _error("autodo_schema", "Missing or noncanonical Autodo generation")
                try:
                    _store_identity({"schema": "autodo.store-identity/v1",
                                     "database_uuid": meta.get("database_uuid"), "generation": int(generation)})
                except (URTError, ValueError) as exc:
                    raise URTError("autodo_schema", "Invalid durable Autodo database identity") from exc
    except sqlite3.Error as exc:
        raise URTError("autodo_schema", "Cannot read a supported Autodo SQLite schema") from exc
    return path


class StoreSink:
    """Pin a durable Store UUID and generation, not its filesystem location.

    The Store identity API must read fresh metadata and fence its own database
    operations. Checking before and after calls detects drift without claiming
    a cross-database transaction. An old SDK without identity() is accepted only
    with explicit legacy_path_identity=True; that mode retains the old weakness.
    """
    def __init__(self, store, *, legacy_path_identity: bool = False):
        if (not callable(getattr(store, "create_goal", None)) or not callable(getattr(store, "get_goal", None)) or
                not isinstance(getattr(store, "path", None), (str, Path))):
            _error("invalid_sink", "StoreSink requires Store.create_goal, Store.get_goal and a local Store.path")
        self.store = store
        self._path = Path(store.path).expanduser().resolve()
        if type(legacy_path_identity) is not bool:
            _error("invalid_legacy_mode", "legacy_path_identity must be an explicit boolean")
        self._identity = None
        if callable(getattr(store, "identity", None)):
            try:
                observed = store.identity()
            except Exception as exc:
                raise URTError("target_identity_unavailable", "Cannot read the Store's durable identity; no legacy fallback performed") from exc
            self._identity = _store_identity(observed)
            self._target_id = ("autodo-store/v1:" + self._identity["database_uuid"] + ":" +
                               str(self._identity["generation"]))
        elif legacy_path_identity:
            self._target_id = "autodo-sqlite-path/v1:" + self._path.as_uri()
        else:
            _error("store_identity_required", "Store.identity() is required; migrate the Store or explicitly opt in to legacy_path_identity")

    @property
    def target_id(self) -> str:
        self._check_identity()
        return self._target_id

    @property
    def legacy_path_target_id(self) -> str:
        """Only for an explicit checked migration from the currently selected path."""
        return "autodo-sqlite-path/v1:" + Path(self.store.path).expanduser().resolve().as_uri()

    def _check_identity(self) -> None:
        if self._identity is None:
            if Path(self.store.path).expanduser().resolve() != self._path:
                _error("target_conflict", "Legacy Store.path changed after StoreSink was bound")
            return
        try:
            current = _store_identity(self.store.identity())
        except Exception as exc:
            raise URTError("target_conflict", "Cannot confirm the pinned Store UUID and generation") from exc
        if current != self._identity:
            _error("target_conflict", "Store UUID or generation changed; explicit review is required")

    def create_goal(self, spec: dict, *, now: datetime) -> dict:
        self._check_identity()
        try:
            receipt = self.store.create_goal(deepcopy(spec), now=ensure_utc(now).timestamp())
        except Exception as exc:
            self._check_identity()
            if type(exc).__name__ == "Conflict" and ("ownership" in spec or "schedule" in spec):
                msg = str(exc)
                code = "generation_fenced" if "generation" in msg.lower() else "handoff_conflict"
                raise URTError(code, msg) from exc
            raise
        self._check_identity()
        return receipt

    def get_goal(self, goal_id: str) -> dict:
        self._check_identity()
        try:
            receipt = self.store.get_goal(goal_id)
        except Exception:
            self._check_identity()
            raise
        self._check_identity()
        return receipt


class DeliveryLedger:
    """Separate SQLite outbox; immutable inputs, resumable per-goal commits.

    A successful target receipt means materialized, never executed.  On a failed
    call the entire batch is already staged and its valid committed prefix stays.
    Call materialize again with the same finite horizon and sink.target_id to
    resume it.  Schema v2 pins the target before the first call; unbound legacy
    v1 ledgers are refused instead of guessing where they previously delivered.
    """
    def __init__(self, path: str | Path):
        self.path = Path(path).expanduser().resolve()
        if self.path.exists() and not self.path.is_file():
            _error("invalid_ledger", "Ledger path must name a SQLite file")
        if self.path.exists():
            self._inspect()
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            # A competing creator owns initialization.  Never apply our DDL to
            # the file it produced, even if it appeared after the exists check.
            self._inspect()
            return
        else:
            os.close(fd)
        with self._connection(write=True) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                if db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone():
                    # A foreign initializer can win even after file reservation;
                    # validate under the same write lock, before any DDL.
                    self._guard(db)
                    db.rollback()
                    return
                db.execute("CREATE TABLE meta(key TEXT PRIMARY KEY,value TEXT NOT NULL)")
                db.execute("""CREATE TABLE bindings(
                    id TEXT PRIMARY KEY,digest TEXT NOT NULL,payload TEXT NOT NULL,
                    descriptor TEXT NOT NULL,context TEXT NOT NULL,context_digest TEXT NOT NULL,
                    target_id TEXT NOT NULL)""")
                db.execute("""CREATE TABLE deliveries(
                    goal_id TEXT PRIMARY KEY,binding_id TEXT NOT NULL,occurrence_id TEXT NOT NULL,
                    due TEXT NOT NULL,end TEXT NOT NULL,goal_spec TEXT,spec_digest TEXT,
                    decision TEXT NOT NULL,reason TEXT NOT NULL,status TEXT NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0,receipt TEXT,last_error TEXT,
                    UNIQUE(binding_id,occurrence_id))""")
                db.execute("INSERT INTO meta VALUES('kind',?)", (_LEDGER_KIND,))
                db.execute("INSERT INTO meta VALUES('schema_version',?)", (_LEDGER_VERSION,))
                self._guard(db)
                db.commit()
            except BaseException:
                db.rollback()
                raise

    def _inspect(self) -> None:
        with self._connection():
            pass

    @staticmethod
    def _guard(db: sqlite3.Connection) -> None:
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
        if "meta" not in tables:
            _error("ledger_schema", "Existing file is not a recognized initialized delivery ledger")
        if not {"key", "value"} <= {row[1] for row in db.execute("PRAGMA table_info(meta)")}:
            _error("ledger_schema", "Existing metadata columns are missing")
        try:
            meta = dict(db.execute("SELECT key,value FROM meta"))
        except sqlite3.Error as exc:
            raise URTError("ledger_schema", "Existing metadata has an unsupported layout") from exc
        if meta.get("kind") != _LEDGER_KIND or meta.get("schema_version") != _LEDGER_VERSION:
            _error("ledger_schema", "Unsupported ledger kind/version; no automatic migration performed")
        for table, expected in _LEDGER_COLUMNS.items():
            if table not in tables:
                _error("ledger_schema", f"Existing ledger is missing table {table}")
            actual = [(row[1], row[2].upper(), row[3], row[5], row[4])
                      for row in db.execute(f"PRAGMA table_info({table})")]
            if actual != expected:
                _error("ledger_schema", f"Unsupported ledger table layout: {table}")

    @contextmanager
    def _connection(self, *, write: bool = False):
        mode = "rw" if write else "ro"
        with sqlite_connection(self.path, mode=mode, error_code="ledger_io") as db:
            if not write:
                self._guard(db)
            yield db

    @contextmanager
    def _transaction(self):
        with self._connection(write=True) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                self._guard(db)
                yield db
                db.commit()
            except BaseException:
                db.rollback()
                raise

    @staticmethod
    def _decode(row) -> dict:
        item = dict(row)
        for name in ("goal_spec", "receipt", "last_error"):
            item[name] = json.loads(item[name]) if item[name] is not None else None
        return item

    def deliveries(self, binding_id: str | None = None) -> list[dict]:
        with self._connection() as db:
            rows = db.execute("SELECT d.*,b.target_id FROM deliveries d JOIN bindings b ON b.id=d.binding_id" +
                              (" WHERE d.binding_id=?" if binding_id is not None else "") +
                              " ORDER BY d.due,d.goal_id", (binding_id,) if binding_id is not None else ())
            return [self._decode(row) for row in rows]

    @staticmethod
    def _validate_snapshot_ids(goal_ids: list[str]) -> None:
        if (not isinstance(goal_ids, list) or len(goal_ids) > 10000 or
                any(not isinstance(value, str) or not _GOAL_ID.fullmatch(value) for value in goal_ids) or
                len(set(goal_ids)) != len(goal_ids)):
            _error("invalid_goal_ids", "Expected at most 10000 unique valid goal IDs")

    @classmethod
    def _snapshot_rows(cls, db: sqlite3.Connection, goal_ids: list[str]) -> list[dict]:
        found = {}
        for offset in range(0, len(goal_ids), 500):
            chunk = goal_ids[offset:offset + 500]
            rows = db.execute("SELECT d.*,b.target_id FROM deliveries d JOIN bindings b ON b.id=d.binding_id "
                              "WHERE d.goal_id IN (" + ",".join("?" for _ in chunk) + ")", chunk)
            for row in rows:
                try:
                    found[row["goal_id"]] = cls._decode(row)
                except (ValueError, TypeError) as exc:
                    raise URTError("ledger_integrity", "Stored delivery JSON is invalid") from exc
        return [found[value] for value in goal_ids if value in found]

    def delivery_snapshot(self, goal_ids: list[str]) -> list[dict]:
        """Bounded readonly lookup; missing IDs are omitted, input order retained.

        This lookup alone does not prove that a caller's binding, descriptor or
        anchors match historical deliveries. Recovery must use the verified
        variant below before relying on receipts to advance another cursor.
        """
        self._validate_snapshot_ids(goal_ids)
        with self._connection() as db:
            return self._snapshot_rows(db, goal_ids)

    def verified_delivery_snapshot(self, binding: dict, document: dict, *, target_id: str,
                                   goal_ids: list[str], anchors: Mapping[str, str] | None = None) -> list[dict] | None:
        """Prove immutable binding/context/target and read bounded rows atomically.

        No clock or misfire expansion is used. None means the binding has never
        been staged and the caller must perform ordinary materialization. Every
        mismatch is an error, including for an empty goal list. A returned list
        still needs per-receipt and terminal-state verification by its caller.
        """
        binding, document = _binding(binding, document)
        context = _anchor_context(document, anchors)
        self._validate_snapshot_ids(goal_ids)
        if (not isinstance(target_id, str) or not 1 <= len(target_id) <= 8192 or
                target_id != target_id.strip() or any(ord(c) < 32 or ord(c) == 127 for c in target_id)):
            _error("invalid_sink_target", "Expected an explicit bounded target identity")
        _bounded_json(target_id, limit=8192)
        with self._connection() as db:
            saved = db.execute("SELECT * FROM bindings WHERE id=?", (binding["id"],)).fetchone()
            if saved is None:
                return None
            if saved["target_id"] != target_id:
                _error("target_conflict", "Recovery target does not match the immutable binding")
            if (saved["digest"] != digest(binding) or saved["payload"] != canonical_bytes(binding).decode() or
                    saved["descriptor"] != canonical_bytes(document).decode()):
                _error("binding_conflict", "Recovery binding or descriptor differs from the staged immutable input")
            if saved["context_digest"] != digest(context) or saved["context"] != canonical_bytes(context).decode():
                _error("anchor_conflict", "Recovery anchor context differs from the staged immutable input")
            rows = self._snapshot_rows(db, goal_ids)
            if any(row["binding_id"] != binding["id"] for row in rows):
                _error("binding_conflict", "Requested delivery belongs to a different binding")
            return rows

    def _get(self, goal_id: str) -> dict:
        with self._connection() as db:
            row = db.execute("SELECT d.*,b.target_id FROM deliveries d JOIN bindings b ON b.id=d.binding_id WHERE d.goal_id=?",
                             (goal_id,)).fetchone()
            if row is None:
                _error("ledger_integrity", "Staged occurrence disappeared")
            return self._decode(row)

    @staticmethod
    def _assert_target(db: sqlite3.Connection, binding_id: str, expected: str) -> None:
        row = db.execute("SELECT target_id FROM bindings WHERE id=?", (binding_id,)).fetchone()
        if row is None:
            _error("ledger_integrity", "Delivery binding disappeared")
        if row[0] != expected:
            _error("target_conflict", "Binding target changed while a delivery was in flight")

    def upgrade_target(self, binding_id: str, *, expected_old_target: str, sink: StoreSink) -> dict:
        """Explicitly replace one legacy path pin with a verified UUID pin.

        No goal is created and no delivery status is changed. Every
        acknowledged or attempted goal must already exist with the exact frozen
        specification. Pending attempts=0 and terminal no-submit decisions need
        no remote record: this ledger has never handed them off. Their history
        cannot attest to a previous database identity; selecting this target is
        the operator's explicit decision, recorded in the migration evidence.
        Acknowledged receipts are replaced by fresh verified readback evidence,
        retaining the previous target and receipt digest as explicit provenance.

        The ledger lock prevents a new attempt while readback is checked. Store
        identity is checked throughout and immediately before commit; the Store
        must also fence its own operations. There is no cross-database commit.
        """
        if (not isinstance(binding_id, str) or not 1 <= len(binding_id) <= 200 or
                any(ord(c) < 32 for c in binding_id)):
            _error("invalid_binding", "Expected a bounded existing binding ID")
        if not isinstance(sink, StoreSink) or sink._identity is None:
            _error("target_upgrade_requires_identity", "Target upgrade requires a StoreSink with durable UUID/generation identity")
        new_target = _sink_target(sink)
        if (not isinstance(expected_old_target, str) or
                expected_old_target != sink.legacy_path_target_id):
            _error("target_conflict", "Expected legacy target must exactly match the selected Store's resolved path")
        audit_key = "target_upgrade/v1:" + digest(binding_id)
        with self._transaction() as db:
            binding = db.execute("SELECT * FROM bindings WHERE id=?", (binding_id,)).fetchone()
            if binding is None:
                _error("binding_missing", "No existing binding to upgrade")
            audit = db.execute("SELECT value FROM meta WHERE key=?", (audit_key,)).fetchone()
            if binding["target_id"] == new_target and audit is not None:
                try:
                    previous = json.loads(audit[0])
                except (ValueError, TypeError) as exc:
                    raise URTError("ledger_integrity", "Stored target upgrade evidence is invalid") from exc
                if (not isinstance(previous, dict) or previous.get("schema") != "urt.target-upgrade/v1" or
                        previous.get("binding_id") != binding_id or
                        previous.get("old_target_id") != expected_old_target or
                        previous.get("new_target_id") != new_target):
                    _error("target_conflict", "Existing target upgrade evidence belongs to a different request")
                if _sink_target(sink) != new_target:
                    _error("target_conflict", "Store identity changed during target upgrade replay")
                return {**previous, "already_upgraded": True}
            if binding["target_id"] != expected_old_target or audit is not None:
                _error("target_conflict", "Binding is not pinned to this exact unmigrated legacy path")

            verification = hashlib.sha256()
            verified = pending = not_submitted = 0
            receipt_updates = []
            rows = db.execute("SELECT * FROM deliveries WHERE binding_id=? ORDER BY goal_id", (binding_id,))
            for raw in rows:
                try:
                    item = self._decode(raw)
                except (ValueError, TypeError) as exc:
                    raise URTError("ledger_integrity", "Stored delivery JSON is invalid") from exc
                attempts, status = item["attempts"], item["status"]
                if (type(attempts) is not int or attempts < 0 or
                        status not in {"pending", "unconfirmed", "acknowledged", "not_submitted"} or
                        (status == "unconfirmed" and not attempts)):
                    _error("ledger_integrity", "Stored delivery has an inconsistent status or attempt count")
                needs_readback = status == "acknowledged" or attempts > 0
                if not needs_readback:
                    if status == "not_submitted":
                        not_submitted += 1
                    else:
                        pending += 1
                    continue
                frozen = item["goal_spec"]
                if (not isinstance(frozen, dict) or frozen.get("id") != item["goal_id"] or
                        _spec_digest(frozen) != item["spec_digest"]):
                    _error("ledger_integrity", "Frozen attempted goal specification is missing or inconsistent")
                try:
                    receipt = sink.get_goal(item["goal_id"])
                except URTError:
                    raise
                except KeyError as exc:
                    raise URTError("target_upgrade_missing_goal", "An attempted or acknowledged goal is absent from the selected Store") from exc
                except Exception as exc:
                    raise URTError("target_upgrade_unconfirmed", "Cannot verify all previously handed-off goals; target remains unchanged") from exc
                if (not isinstance(receipt, dict) or receipt.get("id") != item["goal_id"] or
                        not isinstance(receipt.get("spec"), dict) or
                        _legacy_spec_bytes(receipt["spec"]) != _legacy_spec_bytes(frozen)):
                    _error("target_upgrade_receipt_mismatch", "Readback does not match the exact frozen goal specification")
                verification.update(canonical_bytes({"goal_id": item["goal_id"], "spec_digest": item["spec_digest"]}) + b"\n")
                verified += 1
                if status == "acknowledged":
                    previous_receipt = item["receipt"]
                    if (not isinstance(previous_receipt, dict) or
                            previous_receipt.get("id") != item["goal_id"] or
                            previous_receipt.get("spec_digest") != item["spec_digest"] or
                            previous_receipt.get("target_id") != expected_old_target):
                        _error("ledger_integrity", "Previous acknowledged receipt does not match the legacy binding")
                    upgraded_receipt = {
                        "id": item["goal_id"], "spec_digest": item["spec_digest"],
                        "spec_digest_profile": "autodo-python-json/v1", "target_id": new_target,
                        "status": receipt.get("status"), "revision": receipt.get("revision"),
                        "reason": receipt.get("reason"),
                        "target_upgrade_schema": "urt.target-upgrade-receipt/v1",
                        "previous_receipt_target_id": expected_old_target,
                        "previous_receipt_digest": digest(previous_receipt),
                    }
                    receipt_updates.append((_bounded_json(upgraded_receipt, limit=16384).decode(), item["goal_id"]))
            evidence = {"schema": "urt.target-upgrade/v1", "binding_id": binding_id,
                        "old_target_id": expected_old_target, "new_target_id": new_target,
                        "verified_existing_goals": verified, "unattempted_pending_goals": pending,
                        "unsubmitted_decisions": not_submitted,
                        "upgraded_receipts": len(receipt_updates),
                        "verification_profile": "sha256-jcs-lines-goal-id-spec-digest/v1",
                        "verification_digest": verification.hexdigest()}
            if _sink_target(sink) != new_target:
                _error("target_conflict", "Store identity changed during target upgrade")
            db.execute("UPDATE bindings SET target_id=? WHERE id=? AND target_id=?",
                       (new_target, binding_id, expected_old_target))
            db.executemany("UPDATE deliveries SET receipt=? WHERE goal_id=?", receipt_updates)
            db.execute("INSERT INTO meta(key,value) VALUES(?,?)", (audit_key, canonical_bytes(evidence).decode()))
            if _sink_target(sink) != new_target:
                _error("target_conflict", "Store identity changed before target upgrade commit")
        return {**evidence, "already_upgraded": False}

    def _stage(self, binding: dict, document: dict, context: dict, target_id: str, plan: list[dict]) -> None:
        binding_digest = digest(binding)
        with self._transaction() as db:
            old = db.execute("SELECT * FROM bindings WHERE id=?", (binding["id"],)).fetchone()
            if old:
                if old["target_id"] != target_id:
                    _error("target_conflict", "Binding was staged for a different sink target; no readback or create was sent")
                if old["digest"] != binding_digest or old["payload"] != canonical_bytes(binding).decode():
                    _error("binding_conflict", "Binding id already has a different immutable payload")
                if old["context_digest"] != digest(context) or old["context"] != canonical_bytes(context).decode():
                    _error("anchor_conflict", "The used relative anchor changed under an immutable binding")
            else:
                db.execute("INSERT INTO bindings VALUES(?,?,?,?,?,?,?)",
                           (binding["id"], binding_digest, canonical_bytes(binding).decode(),
                            canonical_bytes(document).decode(), canonical_bytes(context).decode(), digest(context), target_id))
            for item in plan:
                row = db.execute("SELECT * FROM deliveries WHERE goal_id=?", (item["goal_id"],)).fetchone()
                if row:
                    if (row["binding_id"] != binding["id"] or row["occurrence_id"] != item["occurrence_id"] or
                            row["due"] != item["due"] or row["end"] != item["end"] or
                            (row["spec_digest"] and item["spec_digest"] and row["spec_digest"] != item["spec_digest"])):
                        _error("delivery_conflict", "Occurrence no longer matches its frozen delivery")
                    continue
                db.execute("INSERT INTO deliveries(goal_id,binding_id,occurrence_id,due,end,goal_spec,spec_digest,"
                           "decision,reason,status) VALUES(?,?,?,?,?,?,?,?,?,?)",
                           (item["goal_id"], binding["id"], item["occurrence_id"], item["due"], item["end"],
                            _legacy_spec_bytes(item["goal_spec"]).decode() if item["goal_spec"] is not None else None,
                            item["spec_digest"], item["decision"], item["reason"],
                            "pending" if item["decision"] == "submit" else "not_submitted"))

    def _ack(self, item: dict, receipt: Any) -> None:
        if (not isinstance(receipt, dict) or receipt.get("id") != item["goal_id"] or
                not isinstance(receipt.get("spec"), dict) or _spec_digest(receipt["spec"]) != item["spec_digest"]):
            _error("receipt_mismatch", "Target receipt does not match the exact frozen goal specification")
        # Preserve bounded creation/readback evidence without projecting target
        # execution status into a claim that URT executed the operation.
        evidence = {"id": receipt["id"], "spec_digest": item["spec_digest"],
                    "spec_digest_profile": "autodo-python-json/v1",
                    "target_id": item["target_id"],
                    "status": receipt.get("status"), "revision": receipt.get("revision"),
                    "reason": receipt.get("reason")}
        _bounded_json(evidence, limit=16384)
        with self._transaction() as db:
            self._assert_target(db, item["binding_id"], item["target_id"])
            db.execute("UPDATE deliveries SET status='acknowledged',receipt=?,last_error=NULL WHERE goal_id=?",
                       (canonical_bytes(evidence).decode(), item["goal_id"]))

    @staticmethod
    def _control_key(binding_id: str) -> str:
        return _BINDING_CONTROL_PREFIX + digest(binding_id)

    @classmethod
    def _assert_active(cls, db: sqlite3.Connection, binding_id: str) -> None:
        row = db.execute("SELECT value FROM meta WHERE key=?", (cls._control_key(binding_id),)).fetchone()
        if row is not None:
            control = json.loads(row[0])
            if control.get("mode") in {"cancelled", "superseded"}:
                _error(
                    "binding_invalidated",
                    f"Binding {binding_id!r} was {control['mode']}: {control.get('reason')}",
                )

    def binding_target(self, binding_id: str) -> str | None:
        if not isinstance(binding_id, str) or not 1 <= len(binding_id) <= 200:
            _error("invalid_binding", "Expected a bounded binding_id")
        with self._connection() as db:
            row = db.execute("SELECT target_id FROM bindings WHERE id=?", (binding_id,)).fetchone()
            return str(row[0]) if row is not None else None

    def binding_control(self, binding_id: str) -> dict | None:
        if not isinstance(binding_id, str) or not 1 <= len(binding_id) <= 200:
            _error("invalid_binding", "Expected a bounded binding_id")
        with self._connection() as db:
            row = db.execute("SELECT value FROM meta WHERE key=?", (self._control_key(binding_id),)).fetchone()
            return json.loads(row[0]) if row is not None else None

    def invalidate_binding(
        self,
        binding_id: str,
        *,
        reason: str,
        now: datetime,
        mode: str = "cancelled",
        superseded_by_binding_id: str | None = None,
        new_plan_revision: int | None = None,
        owner_generation: int | None = None,
        claim_url_rejection: bool = False,
        remote_fence_verifier=None,
    ) -> dict:
        """Invalidate a staged/active binding, stopping new dispatches while keeping attempted history explicit."""
        if not isinstance(binding_id, str) or not 1 <= len(binding_id) <= 200 or any(ord(c) < 32 for c in binding_id):
            _error("invalid_binding", "Expected a bounded binding_id")
        if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 512 or any(ord(c) < 32 for c in reason):
            _error("invalid_binding", "Expected a bounded nonempty cancellation reason")
        if mode not in {"cancelled", "superseded"}:
            _error("invalid_binding", "Invalidation mode must be cancelled or superseded")
        if type(claim_url_rejection) is not bool:
            _error("invalid_binding", "claim_url_rejection must be boolean")
        if new_plan_revision is not None and (type(new_plan_revision) is not int or new_plan_revision < 1):
            _error("invalid_binding", "new_plan_revision must be a positive integer")
        if owner_generation is not None and (type(owner_generation) is not int or owner_generation < 1):
            _error("invalid_binding", "owner_generation must be a positive integer")
        if superseded_by_binding_id is not None and (
            not isinstance(superseded_by_binding_id, str)
            or not 1 <= len(superseded_by_binding_id) <= 200
            or any(ord(c) < 32 for c in superseded_by_binding_id)
        ):
            _error("invalid_binding", "superseded_by_binding_id must be a bounded string")

        now_iso = format_instant(ensure_utc(now))
        with self._connection() as db:
            existing_ctrl_row = db.execute("SELECT value FROM meta WHERE key=?", (self._control_key(binding_id),)).fetchone()
            existing_ctrl = json.loads(existing_ctrl_row[0]) if existing_ctrl_row is not None else None
            b_row = db.execute("SELECT payload, target_id FROM bindings WHERE id=?", (binding_id,)).fetchone()
            delivery_rows = [
                self._decode(r)
                for r in db.execute(
                    "SELECT d.*, b.target_id FROM deliveries d JOIN bindings b ON b.id=d.binding_id "
                    "WHERE d.binding_id=? AND (d.attempts > 0 OR d.status IN ('unconfirmed', 'acknowledged')) "
                    "ORDER BY d.due, d.goal_id",
                    (binding_id,),
                ).fetchall()
            ]

        remote_fencing_supported = False
        remote_cancel_supported = False
        fencing_protocol = None
        if b_row is not None:
            payload = json.loads(b_row["payload"])
            caps = (payload.get("plan_handoff") or {}).get("recipient_capabilities") or {}
            remote_fencing_supported = bool(caps.get("remote_fencing_supported", False))
            remote_cancel_supported = bool(caps.get("remote_cancel_supported", False))
            fencing_protocol = caps.get("fencing_protocol")

        if claim_url_rejection and (not remote_fencing_supported or not callable(remote_fence_verifier)):
            _error(
                "unsupported_remote_fencing",
                "URL rejection cannot be claimed without remote_fencing_supported=True and remote_fence_verifier",
            )

        in_flight: list[dict[str, Any]] = []
        for row in delivery_rows:
            url_rejection_declared = False
            disposition = "explicit_readback_reconcile_required"
            fence_proof = None
            if remote_fencing_supported and callable(remote_fence_verifier):
                proof = remote_fence_verifier(deepcopy(row))
                if isinstance(proof, dict) and proof.get("fenced") is True:
                    url_rejection_declared = True
                    disposition = "remote_fenced"
                    fence_proof = read_json(_bounded_json(proof, limit=16384))
                elif claim_url_rejection:
                    _error("unsupported_remote_fencing", f"Recipient failed to prove fencing for {row['goal_id']}")
            elif claim_url_rejection:
                _error(
                    "unsupported_remote_fencing",
                    "Recipient does not support verified URL fencing; readback/reconcile is required",
                )
            in_flight.append(
                {
                    "goal_id": row["goal_id"],
                    "occurrence_id": row["occurrence_id"],
                    "status": row["status"],
                    "attempts": row["attempts"],
                    "url_rejection_declared": url_rejection_declared,
                    "disposition": disposition,
                    "remote_fence_proof": fence_proof,
                }
            )

        if existing_ctrl is not None and (
            existing_ctrl.get("mode") == mode
            and existing_ctrl.get("reason") == reason.strip()
            and existing_ctrl.get("superseded_by_binding_id") == superseded_by_binding_id
            and existing_ctrl.get("new_plan_revision") == new_plan_revision
            and existing_ctrl.get("owner_generation") == owner_generation
            and not claim_url_rejection
        ):
            return existing_ctrl

        record: dict[str, Any] = {
            "schema": "urt.binding-control/v1",
            "binding_id": binding_id,
            "mode": mode,
            "reason": reason.strip(),
            "invalidated_at": now_iso,
            "superseded_by_binding_id": superseded_by_binding_id,
            "new_plan_revision": new_plan_revision,
            "owner_generation": owner_generation,
            "recipient_capabilities": {
                "remote_fencing_supported": remote_fencing_supported,
                "remote_cancel_supported": remote_cancel_supported,
                "fencing_protocol": fencing_protocol,
            },
            "url_rejection_claimed": bool(claim_url_rejection),
            "in_flight_deliveries": in_flight,
        }
        with self._transaction() as db:
            cancelled_count = db.execute(
                "UPDATE deliveries SET status='not_submitted', decision='cancelled', reason=? "
                "WHERE binding_id=? AND status='pending' AND attempts=0",
                (reason.strip(), binding_id),
            ).rowcount
            record["cancelled_pending_count"] = int(cancelled_count)
            encoded = canonical_bytes(record).decode()
            _bounded_json(record, limit=131072)
            db.execute(
                "INSERT OR REPLACE INTO meta(key,value) VALUES(?,?)",
                (self._control_key(binding_id), encoded),
            )
        return record

    def recover_delivery(self, goal_id: str, *, sink) -> dict:
        """Read back one unconfirmed delivery from sink without resetting or fabricating history."""
        if not isinstance(goal_id, str) or not _GOAL_ID.fullmatch(goal_id):
            _error("invalid_goal_ids", "Expected a valid goal_id")
        item = self._get(goal_id)
        if _sink_target(sink) != item["target_id"]:
            _error("target_conflict", "Recovery sink target_id does not match delivery binding")
        if item["status"] == "acknowledged":
            return {"goal_id": goal_id, "status": "acknowledged", "recovered": False}
        if not callable(getattr(sink, "get_goal", None)):
            _error("invalid_sink", "Sink must implement get_goal(goal_id) for delivery recovery")
        try:
            receipt = sink.get_goal(goal_id)
        except URTError:
            raise
        except KeyError:
            receipt = None
        except Exception as exc:
            raise URTError("delivery_unconfirmed", "Target readback failed during explicit recovery") from exc
        if receipt is not None:
            self._ack(item, receipt)
            return {"goal_id": goal_id, "status": "acknowledged", "recovered": True}
        return {"goal_id": goal_id, "status": item["status"], "recovered": False}

    def materialize(self, binding: dict, document: dict, *, after: datetime, before: datetime,
                    now: datetime, sink, anchors: Mapping[str, str] | None = None,
                    limit: int = 100, max_scan: int = 100000, fence_check=None) -> dict:
        binding, document = _binding(binding, document)
        now = ensure_utc(now)
        context = _anchor_context(document, anchors)
        control = self.binding_control(binding["id"])
        if control is not None and control.get("mode") in {"cancelled", "superseded"}:
            _error(
                "binding_invalidated",
                f"Binding {binding['id']!r} was {control['mode']}: {control.get('reason')}",
            )
        if callable(fence_check):
            fence_check({"stage": "staging", "binding_id": binding["id"]})
        plan = plan_goals(binding, document, after=after, before=before, now=now,
                          anchors=anchors, limit=limit, max_scan=max_scan)
        if not callable(getattr(sink, "create_goal", None)):
            _error("invalid_sink", "Sink must implement create_goal(spec, *, now)")
        target_id = _sink_target(sink)
        self._stage(binding, document, context, target_id, plan)
        submitted = replayed = recovered = 0
        for planned in plan:
            item = self._get(planned["goal_id"])
            if item["status"] == "acknowledged":
                replayed += 1
                continue
            if item["status"] == "not_submitted":
                continue
            if item["goal_spec"] is None or _spec_digest(item["goal_spec"]) != item["spec_digest"]:
                _error("ledger_integrity", "Frozen goal specification is missing or changed")
            # An unknown previous create can be recovered with readback even
            # after its admission window has closed.  Never create an expired goal.
            if item["attempts"] and callable(getattr(sink, "get_goal", None)):
                if _sink_target(sink) != target_id:
                    _error("target_conflict", "Sink target_id changed during materialization")
                try:
                    receipt = sink.get_goal(item["goal_id"])
                except URTError:
                    raise
                except KeyError:
                    receipt = None
                except Exception as exc:
                    raise URTError("delivery_unconfirmed", "Target readback failed; frozen delivery remains unresolved") from exc
                if receipt is not None:
                    self._ack(item, receipt); recovered += 1
                    continue
            if planned["decision"] != "submit":
                if item["attempts"]:
                    _error("delivery_unconfirmed", "Window/policy prevents retry; earlier target acceptance is unconfirmed")
                with self._transaction() as db:
                    self._assert_target(db, item["binding_id"], target_id)
                    db.execute("UPDATE deliveries SET status='not_submitted',decision=?,reason=? WHERE goal_id=? AND attempts=0",
                               (planned["decision"], planned["reason"], item["goal_id"]))
                continue
            if callable(fence_check):
                fence_check({
                    "stage": "dispatch",
                    "binding_id": item["binding_id"],
                    "goal_id": item["goal_id"],
                    "occurrence_id": item["occurrence_id"],
                })
            with self._transaction() as db:
                self._assert_target(db, item["binding_id"], target_id)
                self._assert_active(db, item["binding_id"])
                current = db.execute("SELECT status FROM deliveries WHERE goal_id=?", (item["goal_id"],)).fetchone()
                if current[0] == "acknowledged":
                    replayed += 1
                    continue
                if current[0] == "not_submitted":
                    # Another materializer may have made a terminal no-submit
                    # decision while this caller was preparing its handoff.
                    continue
                db.execute("UPDATE deliveries SET status='unconfirmed',attempts=attempts+1 WHERE goal_id=?", (item["goal_id"],))
            try:
                if _sink_target(sink) != target_id:
                    _error("target_conflict", "Sink target_id changed during materialization")
                ctrl_before = self.binding_control(item["binding_id"])
                if ctrl_before is not None and ctrl_before.get("mode") in {"cancelled", "superseded"}:
                    _error(
                        "binding_invalidated",
                        f"Binding {item['binding_id']!r} was {ctrl_before['mode']}: {ctrl_before.get('reason')}",
                    )
                if callable(fence_check):
                    fence_check({
                        "stage": "pre_create",
                        "binding_id": item["binding_id"],
                        "goal_id": item["goal_id"],
                        "occurrence_id": item["occurrence_id"],
                    })
                receipt = sink.create_goal(deepcopy(item["goal_spec"]), now=now)
                self._ack(item, receipt)
                submitted += 1
            except Exception as exc:
                with self._transaction() as db:
                    self._assert_target(db, item["binding_id"], target_id)
                    db.execute("UPDATE deliveries SET last_error=? WHERE goal_id=? AND status!='acknowledged'",
                               (canonical_bytes({"type": type(exc).__name__, "message": str(exc)[:512]}).decode(), item["goal_id"]))
                if isinstance(exc, URTError):
                    raise
                raise URTError("delivery_unconfirmed", "Target create failed or reply was lost; retry the same frozen plan") from exc
        rows = [self._get(item["goal_id"]) for item in plan]
        decisions = {name: sum(row["decision"] == name for row in rows)
                     for name in ("submit", "expired", "skipped", "coalesced")}
        cancelled_rows = sum(row["decision"] == "cancelled" for row in rows)
        if cancelled_rows:
            decisions["cancelled"] = cancelled_rows
        return {"binding_id": binding["id"], "binding_digest": digest(binding), "target_id": target_id,
                "anchor_context_digest": digest(context), "planned": len(plan),
                "submitted": submitted, "replayed": replayed, "recovered": recovered,
                "decisions": decisions, "deliveries": rows}
