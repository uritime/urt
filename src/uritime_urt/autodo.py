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
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping

from .canonical import canonical_bytes, digest, reference_uri
from .errors import URTError
from .model import normalize
from .occurrences import expand
from .timeutil import ensure_utc, format_duration, format_instant, parse_duration, parse_instant

_BINDING_KEYS = {"schema", "id", "reference", "goal_template", "window", "misfire"}
_TEMPLATE_KEYS = {"objective", "input", "success", "max_runs", "max_steps", "max_failures",
                  "max_syntheses", "allowed_operations", "depends_on", "capability",
                  "acceptance_tests", "require_independent_tests"}
_GOAL_ID = re.compile(r"[A-Za-z0-9_.-]{1,96}\Z")
_CAPABILITY_ID = re.compile(r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+\Z")
_REFERENCE = re.compile(r"urt:v1:sha256:[0-9a-f]{64}\Z")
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
    result = deepcopy(binding)
    result["misfire"]["grace"] = format_duration(grace)
    if "window" in result:
        result["window"] = format_duration(parse_duration(result["window"]))
    for field in ("depends_on", "allowed_operations"):
        if field in result["goal_template"]:
            result["goal_template"][field] = sorted(set(result["goal_template"][field]))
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
        items.append({"occurrence_id": occurrence.occurrence_id, "goal_id": goal_id,
                      "goal_spec": spec if decision == "submit" else None,
                      "spec_digest": fingerprint if decision == "submit" else None,
                      "decision": decision, "reason": reason,
                      "due": format_instant(due), "end": format_instant(end)})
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
        with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True) as db:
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
        except Exception:
            self._check_identity()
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
        db = None
        try:
            mode = "rw" if write else "ro"
            db = sqlite3.connect(self.path.as_uri() + "?mode=" + mode, uri=True,
                                 timeout=10, isolation_level=None)
            db.row_factory = sqlite3.Row
            if write:
                db.execute("PRAGMA synchronous=FULL")
            else:
                db.execute("BEGIN")
                self._guard(db)
            yield db
        except sqlite3.Error as exc:
            raise URTError("ledger_io", str(exc)) from exc
        finally:
            if db is not None:
                db.close()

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

    def materialize(self, binding: dict, document: dict, *, after: datetime, before: datetime,
                    now: datetime, sink, anchors: Mapping[str, str] | None = None,
                    limit: int = 100, max_scan: int = 100000) -> dict:
        binding, document = _binding(binding, document)
        now = ensure_utc(now)
        context = _anchor_context(document, anchors)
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
            with self._transaction() as db:
                self._assert_target(db, item["binding_id"], target_id)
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
        return {"binding_id": binding["id"], "binding_digest": digest(binding), "target_id": target_id,
                "anchor_context_digest": digest(context), "planned": len(plan),
                "submitted": submitted, "replayed": replayed, "recovered": recovered,
                "decisions": decisions, "deliveries": rows}
