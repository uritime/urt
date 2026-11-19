"""Fenced plan-to-materializer handoff, cancellation, revision replacement, and readback recovery (CQRS-019)."""
from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime
import json
import os
from pathlib import Path
import sqlite3
from typing import Any, Mapping

from ._sqlite import sqlite_connection
from .autodo import DeliveryLedger, _sink_target, normalize_binding
from .canonical import canonical_bytes, digest, read_json, reference_uri
from .errors import URTError
from .materializer import Materializer, normalize_config
from .model import normalize
from .timeutil import ensure_utc, format_instant, parse_instant

_CONTROLLER_KIND = "urt.plan-handoff-controller"
_CONTROLLER_VERSION = "1"
_COLUMNS = {
    "meta": [("key", "TEXT", 0, 1), ("value", "TEXT", 1, 0)],
    "plans": [
        ("plan_id", "TEXT", 0, 1),
        ("active_revision", "INTEGER", 1, 0),
        ("owner_generation", "INTEGER", 1, 0),
        ("status", "TEXT", 1, 0),
        ("active_binding_id", "TEXT", 1, 0),
        ("materializer_path", "TEXT", 1, 0),
        ("config_digest", "TEXT", 1, 0),
        ("updated_at", "TEXT", 1, 0),
        ("cancel_reason", "TEXT", 0, 0),
    ],
}


def _fail(code: str, message: str):
    raise URTError(code, message)


def build_plan_handoff_binding(
    *,
    binding_id: str,
    document: dict[str, Any],
    plan_id: str,
    plan_revision: int,
    owner_generation: int,
    goal_template: dict[str, Any],
    plan_owner: str = "uritime",
    execution_owner: str = "autodo",
    run_id: str | None = None,
    proposal_id: str | None = None,
    pinned_inputs: list[dict[str, Any]] | None = None,
    recipient_capabilities: dict[str, Any] | None = None,
    window: str | None = "PT300S",
    misfire: dict[str, Any] | None = None,
    anchors: Mapping[str, str] | None = None,
    resolution_digest: str | None = None,
) -> dict[str, Any]:
    """Construct and validate a plan-pinned urt.autodo-binding/v1 payload."""
    normalized_doc = normalize(document)
    if resolution_digest is None:
        resolution_digest = digest(
            {
                "schema": "urt.plan-resolution/v1",
                "descriptor_ref": reference_uri(normalized_doc),
                "anchors": dict(sorted((anchors or {}).items())),
            }
        )
    handoff: dict[str, Any] = {
        "schema": "urt.plan-handoff/v1",
        "plan_id": plan_id,
        "plan_revision": plan_revision,
        "resolution_digest": resolution_digest,
        "plan_owner": plan_owner,
        "execution_owner": execution_owner,
        "owner_generation": owner_generation,
    }
    if run_id is not None:
        handoff["run_id"] = run_id
    if proposal_id is not None:
        handoff["proposal_id"] = proposal_id
    if pinned_inputs is not None:
        handoff["pinned_inputs"] = deepcopy(pinned_inputs)
    if recipient_capabilities is not None:
        handoff["recipient_capabilities"] = deepcopy(recipient_capabilities)
    raw: dict[str, Any] = {
        "schema": "urt.autodo-binding/v1",
        "id": binding_id,
        "reference": reference_uri(normalized_doc),
        "goal_template": deepcopy(goal_template),
        "misfire": deepcopy(misfire) if misfire is not None else {"policy": "skip", "grace": "PT30S", "max_catch_up": 5},
        "plan_handoff": handoff,
    }
    if normalized_doc["kind"] != "interval":
        raw["window"] = window or "PT300S"
    elif window is not None:
        raw["window"] = window
    return normalize_binding(raw, normalized_doc)


def build_plan_materializer_config(
    *,
    materializer_id: str,
    descriptor: dict[str, Any],
    binding: dict[str, Any],
    target_id: str,
    start: str,
    anchors: Mapping[str, str] | None = None,
    batch_seconds: int = 60,
    lookahead_seconds: int = 0,
    limit: int = 100,
    max_scan: int = 100000,
    max_batches: int = 10,
    lease_seconds: int = 30,
) -> dict[str, Any]:
    """Construct and validate a closed urt.materializer/v1 configuration."""
    raw = {
        "schema": "urt.materializer/v1",
        "id": materializer_id,
        "descriptor": deepcopy(descriptor),
        "binding": deepcopy(binding),
        "target_id": target_id,
        "start": start,
        "anchors": dict(anchors or {}),
        "batch_seconds": batch_seconds,
        "lookahead_seconds": lookahead_seconds,
        "limit": limit,
        "max_scan": max_scan,
        "max_batches": max_batches,
        "lease_seconds": lease_seconds,
    }
    return normalize_config(raw)


class PlanHandoffController:
    """Persistent coordinator enforcing plan revision, owner_generation, and cancellation fences."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path).expanduser().resolve()
        if self.path.is_symlink():
            _fail("handoff_controller_path", "Symlink controller paths are refused")
        if self.path.exists():
            if not self.path.is_file():
                _fail("handoff_controller_path", "Controller path must name a SQLite file")
            with self._connection():
                pass
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            with self._connection():
                pass
            return
        else:
            os.close(fd)
        with self._connection(write=True, guard=False) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                if db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone():
                    self._guard(db)
                    db.commit()
                    return
                db.execute("CREATE TABLE meta(key TEXT PRIMARY KEY,value TEXT NOT NULL)")
                db.execute(
                    """CREATE TABLE plans(
                        plan_id TEXT PRIMARY KEY,
                        active_revision INTEGER NOT NULL,
                        owner_generation INTEGER NOT NULL,
                        status TEXT NOT NULL,
                        active_binding_id TEXT NOT NULL,
                        materializer_path TEXT NOT NULL,
                        config_digest TEXT NOT NULL,
                        updated_at TEXT NOT NULL,
                        cancel_reason TEXT
                    )"""
                )
                db.executemany(
                    "INSERT INTO meta VALUES(?,?)",
                    (("kind", _CONTROLLER_KIND), ("schema_version", _CONTROLLER_VERSION)),
                )
                self._guard(db)
                db.commit()
            except BaseException:
                db.rollback()
                raise

    @staticmethod
    def _guard(db: sqlite3.Connection) -> None:
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
        if "meta" not in tables:
            _fail("handoff_controller_schema", "Missing meta table")
        meta = dict(db.execute("SELECT key,value FROM meta"))
        if meta.get("kind") != _CONTROLLER_KIND or meta.get("schema_version") != _CONTROLLER_VERSION:
            _fail("handoff_controller_schema", "Unsupported controller schema/version")
        for table, expected in _COLUMNS.items():
            if table not in tables:
                _fail("handoff_controller_schema", f"Missing table {table}")
            actual = [(r[1], r[2].upper(), r[3], r[5]) for r in db.execute(f"PRAGMA table_info({table})")]
            if actual != expected:
                _fail("handoff_controller_schema", f"Unsupported table layout {table}")

    @contextmanager
    def _connection(self, *, write: bool = False, guard: bool = True):
        if self.path.is_symlink():
            _fail("handoff_controller_path", "Controller path became a symlink")
        mode = "rw" if write else "ro"
        with sqlite_connection(self.path, mode=mode, error_code="handoff_controller_io") as db:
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

    def get_plan_state(self, plan_id: str) -> dict[str, Any] | None:
        with self._connection() as db:
            row = db.execute("SELECT * FROM plans WHERE plan_id=?", (plan_id,)).fetchone()
            return dict(row) if row is not None else None

    def register_revision(
        self,
        *,
        plan_id: str,
        revision: int,
        owner_generation: int,
        binding_id: str,
        materializer: Materializer,
        now: datetime,
    ) -> dict[str, Any]:
        if type(revision) is not int or revision < 1 or type(owner_generation) is not int or owner_generation < 1:
            _fail("invalid_plan_handoff", "revision and owner_generation must be positive integers")
        status_doc = materializer.status()
        mat_path = str(materializer.path.resolve())
        cfg_digest = status_doc["config_digest"]
        now_iso = format_instant(ensure_utc(now))
        with self._transaction() as db:
            existing = db.execute("SELECT * FROM plans WHERE plan_id=?", (plan_id,)).fetchone()
            if existing is not None:
                if existing["status"] == "cancelled":
                    _fail("plan_cancelled", f"Plan {plan_id!r} was cancelled: {existing['cancel_reason']}")
                if owner_generation < existing["owner_generation"]:
                    _fail("generation_fenced", f"Stale owner_generation {owner_generation} < active {existing['owner_generation']}")
                if revision < existing["active_revision"]:
                    _fail("plan_superseded", f"Stale revision {revision} < active {existing['active_revision']}")
                if (
                    existing["active_revision"] == revision
                    and existing["owner_generation"] == owner_generation
                    and existing["active_binding_id"] == binding_id
                    and existing["config_digest"] == cfg_digest
                ):
                    return dict(existing)
                db.execute(
                    "UPDATE plans SET active_revision=?,owner_generation=?,status='active',"
                    "active_binding_id=?,materializer_path=?,config_digest=?,updated_at=?,cancel_reason=NULL "
                    "WHERE plan_id=?",
                    (revision, owner_generation, binding_id, mat_path, cfg_digest, now_iso, plan_id),
                )
            else:
                db.execute(
                    "INSERT INTO plans VALUES(?,?,?,?,?,?,?, ?,NULL)",
                    (plan_id, revision, owner_generation, "active", binding_id, mat_path, cfg_digest, now_iso),
                )
            row = db.execute("SELECT * FROM plans WHERE plan_id=?", (plan_id,)).fetchone()
            return dict(row)

    def assert_fenced_active(
        self,
        *,
        plan_id: str,
        revision: int,
        owner_generation: int,
        stage: str = "dispatch",
    ) -> None:
        state = self.get_plan_state(plan_id)
        if state is None:
            _fail("plan_unregistered", f"Plan {plan_id!r} is not registered with this controller ({stage})")
        if state["status"] == "cancelled":
            _fail("plan_cancelled", f"Plan {plan_id!r} was cancelled prior to {stage}: {state['cancel_reason']}")
        if owner_generation < int(state["owner_generation"]):
            _fail(
                "generation_fenced",
                f"Stale owner_generation {owner_generation} < {state['owner_generation']} at {stage}",
            )
        if revision != int(state["active_revision"]):
            _fail(
                "plan_superseded",
                f"Stale revision {revision} != active {state['active_revision']} at {stage}",
            )

    def fence_check_for(self, *, plan_id: str, revision: int, owner_generation: int, extra_check=None):
        def _check(ctx: dict[str, Any]) -> None:
            self.assert_fenced_active(
                plan_id=plan_id,
                revision=revision,
                owner_generation=owner_generation,
                stage=str(ctx.get("stage", "dispatch")),
            )
            if callable(extra_check):
                extra_check(ctx)

        return _check

    def tick_plan(
        self,
        *,
        plan_id: str,
        revision: int,
        owner_generation: int,
        materializer: Materializer,
        ledger: DeliveryLedger,
        sink,
        now: datetime,
        owner: str,
        max_batches: int | None = None,
        extra_fence_check=None,
    ) -> dict[str, Any]:
        """Run one fenced materializer tick for a registered active plan revision."""
        self.assert_fenced_active(
            plan_id=plan_id,
            revision=revision,
            owner_generation=owner_generation,
            stage="pre_tick",
        )
        fence_fn = self.fence_check_for(
            plan_id=plan_id,
            revision=revision,
            owner_generation=owner_generation,
            extra_check=extra_fence_check,
        )
        return materializer.tick(
            now=now,
            owner=owner,
            ledger=ledger,
            sink=sink,
            max_batches=max_batches,
            fence_check=fence_fn,
        )

    def cancel_plan(
        self,
        *,
        plan_id: str,
        ledger: DeliveryLedger,
        reason: str,
        now: datetime,
        owner: str,
        materializer: Materializer | None = None,
        claim_url_rejection: bool = False,
        remote_fence_verifier=None,
    ) -> dict[str, Any]:
        """Cancel active plan handoffs, retiring materializer & stopping pending dispatches without hiding history."""
        state = self.get_plan_state(plan_id)
        if state is None:
            _fail("plan_unregistered", f"Plan {plan_id!r} is not registered")
        next_gen = int(state["owner_generation"]) + 1
        ctrl = ledger.invalidate_binding(
            state["active_binding_id"],
            reason=reason,
            now=now,
            mode="cancelled",
            owner_generation=next_gen,
            claim_url_rejection=claim_url_rejection,
            remote_fence_verifier=remote_fence_verifier,
        )
        ret = None
        if materializer is not None:
            ret = materializer.retire(reason=reason, now=now, owner=owner)
        now_iso = format_instant(ensure_utc(now))
        with self._transaction() as db:
            db.execute(
                "UPDATE plans SET status='cancelled',owner_generation=?,updated_at=?,cancel_reason=? WHERE plan_id=?",
                (next_gen, now_iso, reason, plan_id),
            )
        return {
            "schema": "urt.plan-cancellation/v1",
            "plan_id": plan_id,
            "owner_generation": next_gen,
            "binding_control": ctrl,
            "materializer_retirement": ret,
        }

    def replace_plan_revision(
        self,
        *,
        plan_id: str,
        old_materializer: Materializer,
        new_revision: int,
        new_owner_generation: int,
        new_binding: dict[str, Any],
        new_descriptor: dict[str, Any],
        new_materializer_path: str | Path,
        target_id: str,
        ledger: DeliveryLedger,
        reason: str,
        now: datetime,
        owner: str,
        anchors: Mapping[str, str] | None = None,
        cutover_at: datetime | None = None,
        batch_seconds: int = 60,
        lookahead_seconds: int = 0,
        limit: int = 100,
        max_scan: int = 100000,
        max_batches: int = 10,
        lease_seconds: int = 30,
    ) -> tuple[Materializer, dict[str, Any]]:
        """Retire an old plan revision immutably and create a fenced Materializer for the new revision."""
        state = self.get_plan_state(plan_id)
        if state is None:
            _fail("plan_unregistered", f"Plan {plan_id!r} is not registered")
        if state["status"] == "cancelled":
            _fail("plan_cancelled", f"Cannot replace already cancelled plan {plan_id!r}")
        if new_revision <= int(state["active_revision"]):
            _fail("plan_superseded", f"Replacement revision {new_revision} must exceed {state['active_revision']}")
        if new_owner_generation <= int(state["owner_generation"]):
            _fail(
                "generation_fenced",
                f"Replacement owner_generation {new_owner_generation} must exceed {state['owner_generation']}",
            )
        old_status = old_materializer.status()
        old_cursor_dt = parse_instant(old_status["cursor"])
        start_dt = max(old_cursor_dt, ensure_utc(cutover_at)) if cutover_at is not None else old_cursor_dt

        new_mat_id = f"{plan_id}-rev-{new_revision}"
        new_config = build_plan_materializer_config(
            materializer_id=new_mat_id,
            descriptor=new_descriptor,
            binding=new_binding,
            target_id=target_id,
            start=format_instant(start_dt),
            anchors=anchors,
            batch_seconds=batch_seconds,
            lookahead_seconds=lookahead_seconds,
            limit=limit,
            max_scan=max_scan,
            max_batches=max_batches,
            lease_seconds=lease_seconds,
        )
        new_materializer = Materializer(new_materializer_path, new_config)

        ret = old_materializer.retire(
            reason=reason,
            now=now,
            owner=owner,
            superseded_by_id=new_mat_id,
            next_plan_revision=new_revision,
        )
        ctrl = ledger.invalidate_binding(
            state["active_binding_id"],
            reason=reason,
            now=now,
            mode="superseded",
            superseded_by_binding_id=new_binding["id"],
            new_plan_revision=new_revision,
            owner_generation=new_owner_generation,
        )
        self.register_revision(
            plan_id=plan_id,
            revision=new_revision,
            owner_generation=new_owner_generation,
            binding_id=new_binding["id"],
            materializer=new_materializer,
            now=now,
        )
        return new_materializer, {
            "schema": "urt.plan-replacement/v1",
            "plan_id": plan_id,
            "old_revision": int(state["active_revision"]),
            "new_revision": new_revision,
            "new_owner_generation": new_owner_generation,
            "old_materializer_cursor": old_status["cursor"],
            "new_materializer_start": format_instant(start_dt),
            "old_materializer_retirement": ret,
            "old_binding_control": ctrl,
        }

    def reconcile_in_flight_deliveries(
        self,
        *,
        binding_id: str,
        ledger: DeliveryLedger,
        sink,
    ) -> dict[str, Any]:
        """Explicitly read back unconfirmed attempted deliveries against sink without resetting ledger history."""
        sink_target = _sink_target(sink)
        expected_target = ledger.binding_target(binding_id)
        if expected_target is not None and sink_target != expected_target:
            _fail("target_conflict", "Recovery sink target_id does not match staged binding target")
        deliveries = ledger.deliveries(binding_id)
        results: list[dict[str, Any]] = []
        recovered = 0
        still_unconfirmed = 0
        acknowledged = 0
        not_submitted = 0
        for row in deliveries:
            status = row["status"]
            if status == "acknowledged":
                acknowledged += 1
                results.append({"goal_id": row["goal_id"], "status": "acknowledged", "recovered": False})
            elif status == "not_submitted":
                not_submitted += 1
            elif row["attempts"] > 0:
                res = ledger.recover_delivery(row["goal_id"], sink=sink)
                if res.get("recovered"):
                    recovered += 1
                    acknowledged += 1
                else:
                    still_unconfirmed += 1
                results.append(res)
        return {
            "schema": "urt.delivery-reconciliation/v1",
            "binding_id": binding_id,
            "acknowledged": acknowledged,
            "recovered": recovered,
            "still_unconfirmed": still_unconfirmed,
            "not_submitted": not_submitted,
            "deliveries": results,
        }


__all__ = [
    "PlanHandoffController",
    "build_plan_handoff_binding",
    "build_plan_materializer_config",
]
