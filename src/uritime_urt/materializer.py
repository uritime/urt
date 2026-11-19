"""Durable, bounded progression through finite materialization horizons.

The cursor tracks completed handoffs, never execution of the goals themselves.
An immutable batch is committed before DeliveryLedger is called.  Lease fencing
protects the cursor; target-side idempotency protects overlapping handoff retries.
"""
from __future__ import annotations

import json
import os
import time
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from ._sqlite import sqlite_connection
from .autodo import DeliveryLedger, normalize_binding, plan_goals
from .canonical import canonical_bytes, digest, read_json
from .errors import URTError
from .model import normalize
from .timeutil import ensure_utc, format_instant, parse_instant

_KIND = "urt.materializer-state"
_VERSION = "1"
_RETIREMENT_KEY_PREFIX = "retirement/v1:"
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_DEFAULTS = {"anchors": {}, "batch_seconds": 60, "lookahead_seconds": 0,
             "limit": 100, "max_scan": 100000, "max_batches": 10, "lease_seconds": 30}
_REQUIRED = {"schema", "id", "descriptor", "binding", "target_id", "start"}
_COLUMNS = {
    "meta": [("key", "TEXT", 0, 1), ("value", "TEXT", 1, 0)],
    "jobs": [("id", "TEXT", 0, 1), ("config", "TEXT", 1, 0), ("config_digest", "TEXT", 1, 0),
             ("cursor_us", "INTEGER", 1, 0), ("sequence", "INTEGER", 1, 0),
             ("fence", "INTEGER", 1, 0), ("lease_owner", "TEXT", 0, 0),
             ("lease_until_us", "INTEGER", 0, 0), ("active_batch_id", "TEXT", 0, 0),
             ("ledger_path", "TEXT", 0, 0), ("last_error", "TEXT", 0, 0)],
    "batches": [("id", "TEXT", 0, 1), ("job_id", "TEXT", 1, 0), ("sequence", "INTEGER", 1, 0),
                ("after_us", "INTEGER", 1, 0), ("before_us", "INTEGER", 1, 0),
                ("planned_ids", "TEXT", 1, 0), ("status", "TEXT", 1, 0),
                ("first_now_us", "INTEGER", 1, 0), ("owner", "TEXT", 1, 0),
                ("fence", "INTEGER", 1, 0), ("completed_at_us", "INTEGER", 0, 0),
                ("result", "TEXT", 0, 0), ("last_error", "TEXT", 0, 0)],
}


def _fail(code: str, message: str):
    raise URTError(code, message)


def _bounded(value: Any, *, limit: int = 1048576) -> bytes:
    remaining = 20000

    def visit(node, depth):
        nonlocal remaining
        remaining -= 1
        if remaining < 0 or depth > 64:
            _fail("materializer_limit", "Configuration exceeds its depth/node budget")
        if isinstance(node, dict):
            for key, item in node.items():
                if not isinstance(key, str) or len(key) > limit:
                    _fail("invalid_materializer_config", "JSON keys must be bounded strings")
                visit(item, depth + 1)
        elif isinstance(node, list):
            for item in node:
                visit(item, depth + 1)
        elif isinstance(node, str) and len(node) > limit:
            _fail("materializer_limit", "String exceeds the input budget")

    visit(value, 0)
    encoded = canonical_bytes(value)
    if len(encoded) > limit:
        _fail("materializer_limit", "Canonical configuration exceeds its byte budget")
    return encoded


def _integer(value, name, minimum, maximum):
    if type(value) is not int or not minimum <= value <= maximum:
        _fail("invalid_materializer_config", f"{name} must be an integer in {minimum}..{maximum}")
    return value


def _text(value, name, maximum=200):
    if (not isinstance(value, str) or not 1 <= len(value) <= maximum or value != value.strip()
            or any(ord(char) < 32 or ord(char) == 127 for char in value)):
        _fail("invalid_materializer_config", f"{name} must be nonempty bounded text without control characters")
    _bounded(value, limit=maximum + 2)
    return value


def _us(value: datetime) -> int:
    delta = ensure_utc(value) - _EPOCH
    return (delta.days * 86400 + delta.seconds) * 1000000 + delta.microseconds


def _instant(value: int) -> datetime:
    try:
        return _EPOCH + timedelta(microseconds=value)
    except OverflowError as exc:
        raise URTError("materializer_time", "Time is outside the supported datetime range") from exc


def normalize_config(value: dict) -> dict:
    """Pure validation/normalization before creating any materializer state.

    Calendar normalization can read the pinned TZif resource, but this function
    never opens databases, creates directories, imports Autodo, or calls a sink.
    """
    _bounded(value)
    if (not isinstance(value, dict) or not _REQUIRED <= set(value)
            or set(value) - (_REQUIRED | set(_DEFAULTS))
            or value.get("schema") != "urt.materializer/v1"):
        _fail("invalid_materializer_config", "Expected a closed urt.materializer/v1 configuration")
    result = {**deepcopy(_DEFAULTS), **deepcopy(value)}
    result["id"] = _text(result["id"], "id")
    result["target_id"] = _text(result["target_id"], "target_id", 8190)
    result["descriptor"] = normalize(result["descriptor"])
    result["binding"] = normalize_binding(result["binding"], result["descriptor"])
    result["start"] = format_instant(parse_instant(result["start"]))
    for name, low, high in (("batch_seconds", 1, 315576000), ("lookahead_seconds", 0, 315576000),
                            ("limit", 1, 10000), ("max_scan", 1, 1000000),
                            ("max_batches", 1, 100), ("lease_seconds", 1, 3600)):
        _integer(result[name], name, low, high)
    anchors = result["anchors"]
    if result["descriptor"]["kind"] == "relative":
        name = result["descriptor"]["anchor"]
        if not isinstance(anchors, dict) or set(anchors) != {name}:
            _fail("unresolved_anchor", "Freeze exactly the descriptor's observed anchor in the configuration")
        result["anchors"] = {name: format_instant(parse_instant(anchors[name]))}
    elif anchors != {}:
        _fail("invalid_materializer_config", "Non-relative descriptors require an empty anchors object")
    return read_json(_bounded(result))


def _target(sink) -> str:
    target = getattr(sink, "target_id", None)
    _text(target, "sink.target_id", 8190)
    if not callable(getattr(sink, "create_goal", None)):
        _fail("invalid_sink", "Sink must implement create_goal")
    return target


class _LeaseSink:
    """Check the claim before every external call, never holding a SQL lock."""

    def __init__(self, original, check, target):
        self.original, self.check, self.expected_target = original, check, target

    @property
    def target_id(self):
        actual = _target(self.original)
        if actual != self.expected_target:
            _fail("target_conflict", "Sink target changed during materialization")
        return actual

    def create_goal(self, spec, *, now):
        self.check()
        self.target_id
        result = self.original.create_goal(spec, now=now)
        self.target_id
        return result

    def __getattr__(self, name):
        if name == "get_goal":
            method = getattr(self.original, name, None)
            if callable(method):
                def readback(goal_id):
                    self.check()
                    self.target_id
                    result = method(goal_id)
                    self.target_id
                    return result
                return readback
        raise AttributeError(name)


class Materializer:
    """One immutable materializer configuration and cursor per SQLite file."""

    def __init__(self, path: str | Path, config: dict | None = None):
        normalized = normalize_config(config) if config is not None else None
        self.path = Path(path).expanduser().absolute()
        if self.path.is_symlink():
            _fail("materializer_path", "A nonsymlink state file is required")
        self._config = normalized
        self._config_digest = digest(normalized) if normalized is not None else None
        if not self.path.exists():
            if normalized is None:
                _fail("materializer_missing", "Initialize the state explicitly with a configuration")
            self.path.parent.mkdir(parents=True, exist_ok=True)
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            except FileExistsError:
                pass  # Inspect a competing creator; never initialize its data.
            else:
                os.close(fd)
                with self._connection(write=True, guard=False) as db:
                    db.execute("BEGIN IMMEDIATE")
                    if db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone():
                        self._guard(db)
                    else:
                        self._initialize(db, normalized)
                    db.commit()
        with self._connection() as db:
            rows = db.execute("SELECT * FROM jobs LIMIT 2").fetchall()
            if len(rows) != 1:
                _fail("materializer_corrupt", "State must contain exactly one immutable configuration")
            row = rows[0]
            stored = normalize_config(read_json(row["config"]))
            if canonical_bytes(stored).decode() != row["config"] or digest(stored) != row["config_digest"]:
                _fail("materializer_corrupt", "Stored configuration failed canonical integrity")
            if normalized is not None and canonical_bytes(stored) != canonical_bytes(normalized):
                _fail("materializer_conflict", "State already has a different immutable configuration")
            self._config, self._config_digest = stored, row["config_digest"]

    @property
    def config(self) -> dict:
        return deepcopy(self._config)

    @staticmethod
    def _initialize(db, config):
        # Individual statements keep all initialization inside one transaction.
        statements = (
            "CREATE TABLE meta(key TEXT PRIMARY KEY,value TEXT NOT NULL)",
            "CREATE TABLE jobs(id TEXT PRIMARY KEY,config TEXT NOT NULL,config_digest TEXT NOT NULL,"
            "cursor_us INTEGER NOT NULL,sequence INTEGER NOT NULL,fence INTEGER NOT NULL,"
            "lease_owner TEXT,lease_until_us INTEGER,active_batch_id TEXT,ledger_path TEXT,last_error TEXT)",
            "CREATE TABLE batches(id TEXT PRIMARY KEY,job_id TEXT NOT NULL,sequence INTEGER NOT NULL,"
            "after_us INTEGER NOT NULL,before_us INTEGER NOT NULL,planned_ids TEXT NOT NULL,"
            "status TEXT NOT NULL,first_now_us INTEGER NOT NULL,owner TEXT NOT NULL,fence INTEGER NOT NULL,"
            "completed_at_us INTEGER,result TEXT,last_error TEXT,UNIQUE(job_id,sequence))",
        )
        for statement in statements:
            db.execute(statement)
        db.executemany("INSERT INTO meta VALUES(?,?)", (("kind", _KIND), ("schema_version", _VERSION)))
        db.execute("INSERT INTO jobs VALUES(?,?,?,?,0,0,NULL,NULL,NULL,NULL,NULL)",
                   (config["id"], canonical_bytes(config).decode(), digest(config), _us(parse_instant(config["start"]))))

    @staticmethod
    def _guard(db):
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "meta" not in tables:
            _fail("materializer_schema", "Unrecognized state database; no initialization was performed")
        if not {"key", "value"} <= {row[1] for row in db.execute("PRAGMA table_info(meta)")}:
            _fail("materializer_schema", "State metadata layout is unsupported")
        meta = dict(db.execute("SELECT key,value FROM meta"))
        if meta.get("kind") != _KIND or meta.get("schema_version") != _VERSION:
            _fail("materializer_schema", "Unsupported state kind/version; no automatic migration")
        for table, expected in _COLUMNS.items():
            if table not in tables:
                _fail("materializer_schema", f"Missing state table {table}")
            actual = [(row[1], row[2].upper(), row[3], row[5])
                      for row in db.execute(f"PRAGMA table_info({table})")]
            if actual != expected:
                _fail("materializer_schema", f"Unsupported state table layout {table}")

    @contextmanager
    def _connection(self, *, write=False, guard=True):
        if self.path.is_symlink():
            _fail("materializer_path", "State path became a symlink")
        mode = "rw" if write else "ro"
        with sqlite_connection(self.path, mode=mode, error_code="materializer_io") as db:
            if guard:
                self._guard(db)
            yield db

    @contextmanager
    def _transaction(self):
        with self._connection(write=True, guard=False) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                self._guard(db)
                yield db
                db.commit()
            except BaseException:
                db.rollback()
                raise

    def _job(self, db):
        row = db.execute("SELECT * FROM jobs WHERE id=?", (self._config["id"],)).fetchone()
        if (row is None or row["config_digest"] != self._config_digest
                or row["config"] != canonical_bytes(self._config).decode()):
            _fail("materializer_conflict", "Stored configuration changed under this materializer")
        if row["cursor_us"] < _us(parse_instant(self._config["start"])) or row["sequence"] < 0 or row["fence"] < 0:
            _fail("materializer_corrupt", "Invalid persisted cursor/sequence/fence")
        return row

    def _snapshot(self):
        with self._connection() as db:
            job = dict(self._job(db))
            batch = None
            if job["active_batch_id"] is not None:
                row = db.execute("SELECT * FROM batches WHERE id=?", (job["active_batch_id"],)).fetchone()
                if (row is None or row["job_id"] != job["id"] or row["status"] != "pending"
                        or row["after_us"] != job["cursor_us"] or row["before_us"] <= row["after_us"]
                        or row["sequence"] != job["sequence"]):
                    _fail("materializer_corrupt", "Active batch does not match the committed cursor")
                batch = dict(row)
        return job, batch

    def _retirement_key(self) -> str:
        return _RETIREMENT_KEY_PREFIX + digest(self._config["id"])

    def _retirement_row(self, db: sqlite3.Connection) -> dict | None:
        row = db.execute("SELECT value FROM meta WHERE key=?", (self._retirement_key(),)).fetchone()
        return json.loads(row[0]) if row is not None else None

    def retirement(self) -> dict | None:
        """Return the immutable retirement record if this materializer has been retired, else None."""
        with self._connection() as db:
            return self._retirement_row(db)

    def retire(
        self,
        *,
        reason: str,
        now: datetime,
        owner: str,
        superseded_by_id: str | None = None,
        next_plan_revision: int | None = None,
    ) -> dict:
        """Retire this immutable materializer cleanly, fencing any active lease without altering config or cursor."""
        clean_reason = _text(reason, "reason", 512)
        clean_owner = _text(owner, "owner")
        clean_superseded = _text(superseded_by_id, "superseded_by_id") if superseded_by_id is not None else None
        if next_plan_revision is not None:
            _integer(next_plan_revision, "next_plan_revision", 1, 2**53 - 1)
        now_iso = format_instant(ensure_utc(now))
        with self._transaction() as db:
            job = self._job(db)
            existing = self._retirement_row(db)
            if existing is not None:
                if (
                    existing.get("reason") == clean_reason
                    and existing.get("owner") == clean_owner
                    and existing.get("superseded_by_id") == clean_superseded
                    and existing.get("next_plan_revision") == next_plan_revision
                ):
                    return existing
                _fail(
                    "materializer_retired",
                    f"Materializer {self._config['id']!r} was already retired: {existing.get('reason')}",
                )
            new_fence = int(job["fence"]) + 1
            record = {
                "schema": "urt.materializer-retirement/v1",
                "id": job["id"],
                "config_digest": job["config_digest"],
                "target_id": self._config["target_id"],
                "cursor": format_instant(_instant(job["cursor_us"])),
                "fence": new_fence,
                "reason": clean_reason,
                "retired_at": now_iso,
                "owner": clean_owner,
                "superseded_by_id": clean_superseded,
                "next_plan_revision": next_plan_revision,
            }
            db.execute(
                "UPDATE jobs SET fence=?, lease_owner=NULL, lease_until_us=NULL WHERE id=?",
                (new_fence, job["id"]),
            )
            db.execute(
                "INSERT INTO meta(key,value) VALUES(?,?)",
                (self._retirement_key(), canonical_bytes(record).decode()),
            )
            return record

    def status(self) -> dict:
        job, batch = self._snapshot()
        ret = self.retirement()
        active = None
        if batch:
            active = {"id": batch["id"], "sequence": batch["sequence"],
                      "after": format_instant(_instant(batch["after_us"])),
                      "before": format_instant(_instant(batch["before_us"])), "status": batch["status"],
                      "planned": len(read_json(batch["planned_ids"])),
                      "first_now": format_instant(_instant(batch["first_now_us"])),
                      "last_error": read_json(batch["last_error"]) if batch["last_error"] else None}
        lease = None if job["lease_owner"] is None else {
            "owner": job["lease_owner"], "until": format_instant(_instant(job["lease_until_us"])), "fence": job["fence"]}
        out = {"schema": "urt.materializer-status/v1", "id": job["id"], "config_digest": job["config_digest"],
               "target_id": self._config["target_id"], "cursor": format_instant(_instant(job["cursor_us"])),
               "completed_batches": job["sequence"], "active_batch": active, "lease": lease,
               "fence": job["fence"], "ledger_path": job["ledger_path"],
               "last_error": read_json(job["last_error"]) if job["last_error"] else None}
        if ret is not None:
            out["retirement"] = ret
        return out

    def _claim(self, expected, batch, *, before_us, planned_ids, owner, now_us, ledger_path):
        lease_until = now_us + self._config["lease_seconds"] * 1000000
        _instant(lease_until)
        with self._transaction() as db:
            ret = self._retirement_row(db)
            if ret is not None:
                _fail("materializer_retired", f"Materializer {self._config['id']!r} is retired: {ret.get('reason')}")
            job = self._job(db)
            if job["ledger_path"] is not None and job["ledger_path"] != ledger_path:
                _fail("materializer_ledger_conflict", "Materializer was already bound to a different delivery ledger path")
            if (job["fence"] != expected["fence"] or job["cursor_us"] != expected["cursor_us"]
                    or job["active_batch_id"] != expected["active_batch_id"]):
                return None
            if job["lease_owner"] is not None and job["lease_until_us"] > now_us:
                return None
            fence = job["fence"] + 1
            if batch is None:
                batch_id = "urt-batch-" + digest({"schema": "urt.materializer-batch/v1",
                            "config_digest": self._config_digest, "sequence": job["sequence"],
                            "after": format_instant(_instant(job["cursor_us"])),
                            "before": format_instant(_instant(before_us))})
                db.execute("INSERT INTO batches VALUES(?,?,?,?,?,?,'pending',?,?,?,NULL,NULL,NULL)",
                           (batch_id, job["id"], job["sequence"], job["cursor_us"], before_us,
                            _bounded(planned_ids).decode(), now_us, owner, fence))
            else:
                batch_id = batch["id"]
                if read_json(batch["planned_ids"]) != planned_ids:
                    _fail("materializer_integrity", "Retried batch no longer has the frozen occurrence identities")
                db.execute("UPDATE batches SET owner=?,fence=? WHERE id=?", (owner, fence, batch_id))
            db.execute("UPDATE jobs SET fence=?,lease_owner=?,lease_until_us=?,active_batch_id=?,ledger_path=? WHERE id=?",
                       (fence, owner, lease_until, batch_id, ledger_path, job["id"]))
            return {"id": batch_id, "owner": owner, "fence": fence,
                    "after_us": job["cursor_us"], "before_us": before_us}

    @staticmethod
    def _matches(job, claim, now_us):
        return (job["fence"] == claim["fence"] and job["lease_owner"] == claim["owner"]
                and job["active_batch_id"] == claim["id"] and job["cursor_us"] == claim["after_us"]
                and job["lease_until_us"] is not None and job["lease_until_us"] > now_us)

    def _check_lease(self, claim, now_us):
        with self._connection() as db:
            if not self._matches(self._job(db), claim, now_us):
                _fail("materializer_lease_lost", "Batch claim expired or was fenced; cursor cannot advance")

    def _complete(self, claim, summary, now_us):
        with self._transaction() as db:
            if not self._matches(self._job(db), claim, now_us):
                _fail("materializer_lease_lost", "Batch claim expired or was fenced before cursor commit")
            ret = self._retirement_row(db)
            if ret is not None:
                _fail("materializer_retired", f"Materializer {self._config['id']!r} was retired before cursor commit")
            changed = db.execute("UPDATE jobs SET cursor_us=?,sequence=sequence+1,active_batch_id=NULL,"
                                 "lease_owner=NULL,lease_until_us=NULL,last_error=NULL "
                                 "WHERE id=? AND fence=? AND lease_owner=? AND active_batch_id=? AND cursor_us=?",
                                 (claim["before_us"], self._config["id"], claim["fence"], claim["owner"],
                                  claim["id"], claim["after_us"])).rowcount
            if changed != 1:
                _fail("materializer_lease_lost", "Cursor compare-and-swap failed")
            db.execute("UPDATE batches SET status='completed',completed_at_us=?,result=?,last_error=NULL WHERE id=?",
                       (now_us, canonical_bytes(summary).decode(), claim["id"]))

    def _failed(self, claim, error, now_us):
        value = {"code": getattr(error, "code", type(error).__name__), "message": str(error)[:512],
                 "at": format_instant(_instant(now_us))}
        encoded = canonical_bytes(value).decode()
        with self._transaction() as db:
            job = self._job(db)
            if (job["fence"] == claim["fence"] and job["lease_owner"] == claim["owner"]
                    and job["active_batch_id"] == claim["id"]):
                db.execute("UPDATE jobs SET lease_owner=NULL,lease_until_us=NULL,last_error=? WHERE id=?",
                           (encoded, job["id"]))
                db.execute("UPDATE batches SET last_error=? WHERE id=?", (encoded, claim["id"]))

    def _verify_result(self, result, plan):
        if (not isinstance(result, dict) or result.get("target_id") != self._config["target_id"]
                or result.get("binding_id") != self._config["binding"]["id"]
                or result.get("planned") != len(plan) or not isinstance(result.get("deliveries"), list)):
            _fail("materializer_integrity", "Delivery ledger returned an incompatible batch receipt")
        expected = {item["goal_id"]: item for item in plan}
        rows = result["deliveries"]
        if (len(rows) != len(expected) or any(not isinstance(row, dict) for row in rows)
                or {row.get("goal_id") for row in rows} != set(expected)):
            _fail("delivery_unconfirmed", "Delivery ledger did not return every frozen occurrence")
        for row in rows:
            item = expected[row["goal_id"]]
            if row.get("binding_id") != self._config["binding"]["id"]:
                _fail("materializer_integrity", "Delivery receipt belongs to a different binding")
            if any(row.get(key) != item[key] for key in ("occurrence_id", "due", "end")):
                _fail("materializer_integrity", "Delivery receipt changed the occurrence or its window")
            if row.get("target_id") != self._config["target_id"]:
                _fail("target_conflict", "Delivery receipt belongs to a different target")
            if row.get("status") == "acknowledged":
                receipt = row.get("receipt")
                if (not isinstance(receipt, dict) or receipt.get("id") != row["goal_id"]
                        or receipt.get("target_id") != self._config["target_id"]
                        or not row.get("spec_digest") or receipt.get("spec_digest") != row["spec_digest"]):
                    _fail("materializer_integrity", "Acknowledged delivery has no matching frozen receipt")
                if item["spec_digest"] is not None and row["spec_digest"] != item["spec_digest"]:
                    _fail("materializer_integrity", "Acknowledged specification differs from this frozen plan")
            elif not (row.get("status") == "not_submitted"
                      and row.get("decision") in {"expired", "skipped", "coalesced"}):
                _fail("delivery_unconfirmed", "An unresolved delivery blocks cursor advancement")
        if (any(type(result.get(key)) is not int or not 0 <= result[key] <= len(plan)
                for key in ("planned", "submitted", "replayed", "recovered"))
                or not isinstance(result.get("decisions"), dict)):
            _fail("materializer_integrity", "Delivery ledger returned malformed completion counts")
        return {key: result[key] for key in ("planned", "submitted", "replayed", "recovered", "decisions")}

    def _terminal_snapshot(self, ledger, plan):
        """Recover a committed handoff without reapplying current catch-up caps.

        This path never calls the sink.  Partial/unconfirmed batches must still
        pass current-time policy in DeliveryLedger.materialize; they cannot use
        this proof to retry an expired admission window.
        """
        rows = ledger.verified_delivery_snapshot(
            self._config["binding"], self._config["descriptor"],
            target_id=self._config["target_id"], anchors=self._config["anchors"],
            goal_ids=sorted(item["goal_id"] for item in plan))
        if (rows is None or len(rows) != len(plan)
                or any(row["status"] not in {"acknowledged", "not_submitted"} for row in rows)):
            return None
        result = {"binding_id": self._config["binding"]["id"], "target_id": self._config["target_id"],
                  "planned": len(plan), "submitted": 0,
                  "replayed": sum(row["status"] == "acknowledged" for row in rows), "recovered": 0,
                  "decisions": {name: sum(row["decision"] == name for row in rows)
                                for name in ("submit", "expired", "skipped", "coalesced")},
                  "deliveries": rows}
        self._verify_result(result, plan)
        return result

    def tick(self, *, now: datetime, owner: str, ledger: DeliveryLedger, sink,
             max_batches: int | None = None, fence_check=None) -> dict:
        """Process at most max_batches finite horizons using the explicit now.

        Ordinary failures release this owner's lease but retain the exact batch.
        Abrupt process death leaves the lease to expire.  Neither case advances
        the cursor.  A late retry uses current now for existing ledger policies.
        """
        now = ensure_utc(now)
        now_us = _us(now)
        ceiling = now_us + self._config["lookahead_seconds"] * 1000000
        _instant(ceiling)
        owner = _text(owner, "owner")
        maximum = self._config["max_batches"] if max_batches is None else max_batches
        _integer(maximum, "max_batches", 1, self._config["max_batches"])
        ret = self.retirement()
        if ret is not None:
            _fail("materializer_retired", f"Materializer {self._config['id']!r} is retired: {ret.get('reason')}")
        if _target(sink) != self._config["target_id"]:
            _fail("target_conflict", "Sink does not match the immutable materializer target")
        if not isinstance(ledger, DeliveryLedger):
            _fail("invalid_delivery_ledger", "tick requires an actual DeliveryLedger")
        ledger_path = str(Path(ledger.path).expanduser().resolve())
        if Path(ledger_path) == self.path.resolve():
            _fail("materializer_path", "Cursor state and delivery ledger require separate files")
        started = time.monotonic()

        def lease_now():
            value = now_us + max(0, int((time.monotonic() - started) * 1000000))
            _instant(value)
            return value

        results = []
        stop = "max_batches"
        for _ in range(maximum):
            job, active = self._snapshot()
            if job["ledger_path"] is not None and job["ledger_path"] != ledger_path:
                _fail("materializer_ledger_conflict", "Materializer is pinned to a different ledger path")
            current = lease_now()
            if job["lease_owner"] is not None and job["lease_until_us"] > current:
                stop = "busy"
                break
            after_us = job["cursor_us"]
            if active:
                before_us = active["before_us"]
                if before_us > ceiling:
                    stop = "waiting_clock"
                    break
            else:
                if after_us >= ceiling:
                    stop = "caught_up"
                    break
                anchor = _us(parse_instant(self._config["start"]))
                step = self._config["batch_seconds"] * 1000000
                phase_boundary = anchor + ((after_us - anchor) // step + 1) * step
                before_us = min(phase_boundary, ceiling)
            after, before = _instant(after_us), _instant(before_us)
            identity_now = _instant(active["first_now_us"]) if active else now
            plan = plan_goals(self._config["binding"], self._config["descriptor"], after=after, before=before,
                              now=identity_now, anchors=self._config["anchors"], limit=self._config["limit"],
                              max_scan=self._config["max_scan"])
            ids = sorted(item["goal_id"] for item in plan)
            terminal = None
            if active:
                if read_json(active["planned_ids"]) != ids:
                    _fail("materializer_integrity", "Pending batch identities changed after restart")
                terminal = self._terminal_snapshot(ledger, plan)
                if terminal is None:
                    plan = plan_goals(self._config["binding"], self._config["descriptor"], after=after, before=before,
                                      now=now, anchors=self._config["anchors"], limit=self._config["limit"],
                                      max_scan=self._config["max_scan"])
            claim = self._claim(job, active, before_us=before_us, planned_ids=ids,
                                owner=owner, now_us=lease_now(), ledger_path=ledger_path)
            if claim is None:
                stop = "busy"
                break
            wrapped = _LeaseSink(sink, lambda: self._check_lease(claim, lease_now()), self._config["target_id"])
            try:
                self._check_lease(claim, lease_now())
                if callable(fence_check):
                    fence_check({
                        "stage": "materializer_tick",
                        "id": self._config["id"],
                        "after": format_instant(after),
                        "before": format_instant(before),
                    })
                outcome = terminal if terminal is not None else ledger.materialize(
                    self._config["binding"], self._config["descriptor"], after=after, before=before,
                    now=now, sink=wrapped, anchors=self._config["anchors"],
                    limit=self._config["limit"], max_scan=self._config["max_scan"], fence_check=fence_check)
                summary = self._verify_result(outcome, plan)
                wrapped.target_id
                self._complete(claim, summary, lease_now())
                results.append({"batch_id": claim["id"], "after": format_instant(after),
                                "before": format_instant(before), "terminal_replay": terminal is not None, **summary})
            except Exception as exc:
                self._failed(claim, exc, lease_now())
                raise
        status = self.status()
        if stop == "max_batches" and status["active_batch"] is None and _us(parse_instant(status["cursor"])) >= ceiling:
            stop = "caught_up"
        return {"schema": "urt.materializer-tick/v1", "id": self._config["id"], "now": format_instant(now),
                "ceiling": format_instant(_instant(ceiling)), "cursor": status["cursor"],
                "completed_batches": len(results), "stop_reason": stop, "results": results,
                "status": status}
