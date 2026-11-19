"""Controlled binding version superseding, cutoff preview, and fenced cancellation (`URT-008`).

Preserves immutable binding specs, occurrence IDs, receipts, and historical
Materializer cursors; separates scheduled cancellation from running/uncertain
external outcomes; and fences stale ticks/replays via durable SQLite journals.
"""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Mapping

from ._sqlite import sqlite_connection
from .autodo import DeliveryLedger, StoreSink, normalize_binding
from .canonical import canonical_bytes, digest, read_json, reference_uri
from .errors import URTError
from .materializer import Materializer, normalize_config
from .model import normalize
from .timeutil import ensure_utc, format_instant, parse_instant

_JOURNAL_KIND = "urt.binding-supersede-journal"
_JOURNAL_VERSION = "1"
_PLAN_SCHEMA = "urt.binding-supersede-plan/v1"
_EXEC_SCHEMA = "urt.binding-supersede-execution/v1"

_SCHEDULED_STATES = frozenset({"pending", "queued", "scheduled", "waiting", "paused"})
_TERMINAL_OR_RUNNING_STATES = frozenset({"running", "claimed", "in_progress", "completed", "succeeded", "failed"})

_JOURNAL_COLUMNS = {
    "meta": [("key", "TEXT", 0, 1), ("value", "TEXT", 1, 0)],
    "transitions": [
        ("plan_id", "TEXT", 0, 1),
        ("plan_digest", "TEXT", 1, 0),
        ("old_binding_id", "TEXT", 1, 0),
        ("new_binding_id", "TEXT", 1, 0),
        ("cutoff_at", "TEXT", 1, 0),
        ("target_id", "TEXT", 1, 0),
        ("status", "TEXT", 1, 0),
        ("plan_json", "TEXT", 1, 0),
        ("lineage_json", "TEXT", 1, 0),
        ("result_json", "TEXT", 0, 0),
    ],
    "cancel_receipts": [
        ("idempotency_key", "TEXT", 0, 1),
        ("plan_id", "TEXT", 1, 0),
        ("goal_id", "TEXT", 1, 0),
        ("target_id", "TEXT", 1, 0),
        ("outcome", "TEXT", 1, 0),
        ("external_effect_uncertain", "INTEGER", 1, 0),
        ("receipt_json", "TEXT", 1, 0),
    ],
}


def _ensure_dt(value: datetime | str) -> datetime:
    if isinstance(value, str):
        return ensure_utc(parse_instant(value))
    return ensure_utc(value)


def _sink_identity_str(sink: Any) -> str:
    tid = getattr(sink, "target_id", None)
    if not isinstance(tid, str) or not tid:
        raise URTError("invalid_sink", "Sink must expose a valid target_id")
    if isinstance(sink, StoreSink) and sink._identity is None:
        raise URTError("target_upgrade_requires_identity", "Binding supersede requires durable Store UUID/generation identity")
    return tid


def _check_nonsymlink(raw: str | Path, *, allow_missing: bool = False) -> Path:
    p = Path(raw).expanduser()
    if p.is_symlink() or p.parent.is_symlink():
        raise URTError("supersede_path", f"Symlink path is forbidden: {p}")
    resolved = p.resolve(strict=False)
    if not allow_missing and not resolved.exists():
        raise URTError("supersede_missing", f"Required path does not exist: {resolved}")
    return resolved


class BindingSupersedeJournal:
    """Durable SQLite journal coordinating fenced transitions and idempotent cancel receipts."""

    def __init__(self, path: str | Path) -> None:
        self.path = _check_nonsymlink(path, allow_missing=True)
        if self.path.exists():
            if not self.path.is_file():
                raise URTError("supersede_path", "Journal path must name a SQLite file")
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
                    """CREATE TABLE transitions(
                        plan_id TEXT PRIMARY KEY,plan_digest TEXT NOT NULL,
                        old_binding_id TEXT NOT NULL,new_binding_id TEXT NOT NULL,
                        cutoff_at TEXT NOT NULL,target_id TEXT NOT NULL,
                        status TEXT NOT NULL,plan_json TEXT NOT NULL,
                        lineage_json TEXT NOT NULL,result_json TEXT)"""
                )
                db.execute(
                    """CREATE TABLE cancel_receipts(
                        idempotency_key TEXT PRIMARY KEY,plan_id TEXT NOT NULL,
                        goal_id TEXT NOT NULL,target_id TEXT NOT NULL,
                        outcome TEXT NOT NULL,external_effect_uncertain INTEGER NOT NULL,
                        receipt_json TEXT NOT NULL)"""
                )
                db.executemany("INSERT INTO meta VALUES(?,?)", (("kind", _JOURNAL_KIND), ("schema_version", _JOURNAL_VERSION)))
                self._guard(db)
                db.commit()
            except BaseException:
                db.rollback()
                raise

    @staticmethod
    def _guard(db: sqlite3.Connection) -> None:
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
        if "meta" not in tables:
            raise URTError("supersede_journal_schema", "Existing file is not a URT supersede journal")
        meta = dict(db.execute("SELECT key, value FROM meta"))
        if meta.get("kind") != _JOURNAL_KIND or meta.get("schema_version") != _JOURNAL_VERSION:
            raise URTError("supersede_journal_schema", "Unsupported supersede journal kind or version")
        for table, expected in _JOURNAL_COLUMNS.items():
            if table not in tables:
                raise URTError("supersede_journal_schema", f"Missing journal table {table}")
            actual = [(r[1], r[2].upper(), r[3], r[5]) for r in db.execute(f"PRAGMA table_info({table})")]
            if actual != expected:
                raise URTError("supersede_journal_schema", f"Unexpected layout on {table}")

    @contextmanager
    def _connection(self, *, write: bool = False, guard: bool = True):
        mode = "rw" if write else "ro"
        with sqlite_connection(self.path, mode=mode, error_code="supersede_io") as db:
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

    def get_transition(self, plan_id: str) -> dict[str, Any] | None:
        with self._connection() as db:
            row = db.execute("SELECT * FROM transitions WHERE plan_id=?", (plan_id,)).fetchone()
            return dict(row) if row is not None else None

    def get_receipt(self, idempotency_key: str) -> dict[str, Any] | None:
        with self._connection() as db:
            row = db.execute("SELECT * FROM cancel_receipts WHERE idempotency_key=?", (idempotency_key,)).fetchone()
            if row is None:
                return None
            return {
                "idempotency_key": row["idempotency_key"],
                "plan_id": row["plan_id"],
                "goal_id": row["goal_id"],
                "target_id": row["target_id"],
                "outcome": row["outcome"],
                "external_effect_uncertain": bool(row["external_effect_uncertain"]),
                "receipt": json.loads(row["receipt_json"]),
            }


def preview_binding_supersede(
    *,
    ledger_path: str | Path,
    old_binding_id: str,
    new_binding: dict[str, Any],
    new_descriptor: dict[str, Any],
    cutoff_at: datetime | str,
    sink: Any,
    old_state_path: str | Path | None = None,
    parent_lineage: list[str] | None = None,
) -> dict[str, Any]:
    """Read-only preview enumerating known goals, target readbacks, cutoff actions, and lineage."""
    if not isinstance(old_binding_id, str) or not 1 <= len(old_binding_id) <= 200:
        raise URTError("invalid_binding", "old_binding_id must be bounded string")
    cutoff_dt = _ensure_dt(cutoff_at)
    cutoff_iso = format_instant(cutoff_dt)
    new_doc = normalize(new_descriptor)
    norm_new = normalize_binding(new_binding, new_doc)
    if norm_new["id"] == old_binding_id:
        raise URTError(
            "binding_id_reuse_forbidden",
            "Superseding binding must use a distinct immutable binding ID instead of editing the old binding",
        )

    expected_target = _sink_identity_str(sink)
    lpath = _check_nonsymlink(ledger_path)
    ledger = DeliveryLedger(lpath)

    with ledger._connection() as db:
        b_row = db.execute("SELECT * FROM bindings WHERE id=?", (old_binding_id,)).fetchone()
        if b_row is None:
            raise URTError("binding_missing", f"Binding {old_binding_id!r} not found in delivery ledger")
        if b_row["target_id"] != expected_target:
            raise URTError(
                "target_conflict",
                f"Binding {old_binding_id!r} belongs to target {b_row['target_id']!r}, not {expected_target!r}",
            )
        old_binding_payload = read_json(b_row["payload"])
        old_binding_digest = b_row["digest"]
        old_doc = read_json(b_row["descriptor"])
        old_reference = reference_uri(old_doc)
        deliveries = [
            DeliveryLedger._decode(r)
            for r in db.execute(
                "SELECT * FROM deliveries WHERE binding_id=? ORDER BY due, goal_id",
                (old_binding_id,),
            ).fetchall()
        ]

    old_mat_status = None
    if old_state_path is not None:
        spath = _check_nonsymlink(old_state_path)
        mat = Materializer(spath)
        old_mat_status = mat.status()
        if old_mat_status["target_id"] != expected_target:
            raise URTError("target_conflict", "Materializer state target does not match sink target")

    classified: list[dict[str, Any]] = []
    summary = {
        "preserve": 0,
        "preserve_not_submitted": 0,
        "suppress_unsubmitted": 0,
        "cancel_scheduled": 0,
        "already_cancelled": 0,
        "reconcile_required": 0,
    }

    for item in deliveries:
        gid = item["goal_id"]
        due_dt = parse_instant(item["due"])
        status = item["status"]
        attempts = item["attempts"]
        before_cutoff = due_dt < cutoff_dt

        entry: dict[str, Any] = {
            "goal_id": gid,
            "occurrence_id": item["occurrence_id"],
            "due": item["due"],
            "ledger_status": status,
            "attempts": attempts,
            "target_status": None,
            "external_effect_uncertain": False,
            "external_effect_retracted": False,
        }

        if status == "not_submitted":
            entry["action"] = "preserve_not_submitted"
            entry["reason"] = "historical_skip_or_misfire"
        elif before_cutoff and status == "acknowledged":
            entry["action"] = "preserve"
            entry["reason"] = "acknowledged_before_cutoff"
        elif (not before_cutoff) and status == "pending" and attempts == 0:
            entry["action"] = "suppress_unsubmitted"
            entry["reason"] = "pending_unattempted_at_or_after_cutoff"
        elif status == "acknowledged" or attempts > 0:
            # Must read back from target BEFORE classifying cancellation vs running/uncertain!
            if _sink_identity_str(sink) != expected_target:
                raise URTError("target_conflict", "Sink identity changed during read-only preview")
            try:
                goal_readback = sink.get_goal(gid)
            except Exception as exc:
                entry["action"] = "reconcile_required"
                entry["external_effect_uncertain"] = True
                entry["reason"] = f"readback_error:{type(exc).__name__}"
            else:
                if _sink_identity_str(sink) != expected_target:
                    raise URTError("target_conflict", "Sink identity changed during readback")
                t_status = goal_readback.get("status") if isinstance(goal_readback, dict) else None
                entry["target_status"] = t_status
                if not isinstance(goal_readback, dict) or goal_readback.get("id") != gid:
                    entry["action"] = "reconcile_required"
                    entry["external_effect_uncertain"] = True
                    entry["reason"] = "readback_goal_id_mismatch"
                elif before_cutoff:
                    entry["action"] = "reconcile_required" if t_status in {"running", "claimed"} or status == "unconfirmed" else "preserve"
                    entry["external_effect_uncertain"] = entry["action"] == "reconcile_required"
                    entry["reason"] = "pre_cutoff_target_state"
                elif t_status in _SCHEDULED_STATES:
                    entry["action"] = "cancel_scheduled"
                    entry["reason"] = "scheduled_after_cutoff_cancellable"
                    entry["cancel_idempotency_key"] = "urt-cancel:" + digest({
                        "schema": "urt.cancel-key/v1",
                        "target_id": expected_target,
                        "old_binding_id": old_binding_id,
                        "new_binding_id": norm_new["id"],
                        "goal_id": gid,
                        "cutoff_at": cutoff_iso,
                    })
                elif t_status == "cancelled":
                    entry["action"] = "already_cancelled"
                    entry["reason"] = "target_already_cancelled"
                else:
                    entry["action"] = "reconcile_required"
                    entry["external_effect_uncertain"] = True
                    entry["reason"] = f"target_state_{t_status}_requires_reconciliation"
        else:
            entry["action"] = "reconcile_required"
            entry["external_effect_uncertain"] = True
            entry["reason"] = "unclassified_delivery_state"

        summary[entry["action"]] += 1
        classified.append(entry)

    lineage = {
        "schema": "urt.binding-lineage/v1",
        "old_binding_id": old_binding_id,
        "old_binding_digest": old_binding_digest,
        "old_reference": old_reference,
        "new_binding_id": norm_new["id"],
        "new_binding_digest": digest(norm_new),
        "new_reference": reference_uri(new_doc),
        "parent_lineage": list(parent_lineage or []) + [old_binding_id],
        "cutoff_at": cutoff_iso,
        "target_id": expected_target,
    }
    plan_core = {
        "schema": _PLAN_SCHEMA,
        "read_only": True,
        "execution_triggered": False,
        "lineage": lineage,
        "new_binding": norm_new,
        "new_descriptor": new_doc,
        "old_materializer": old_mat_status,
        "summary": summary,
        "goals": classified,
    }
    plan_digest = digest(plan_core)
    return {"plan_id": "sup-" + plan_digest[:24], "plan_digest": plan_digest, **plan_core}


def _cancel_on_sink(sink: Any, *, goal_id: str, expected_target: str, idempotency_key: str, reason: str, now_dt: datetime) -> dict[str, Any]:
    if _sink_identity_str(sink) != expected_target:
        raise URTError("target_conflict", "Sink target UUID/generation drifted before cancel request")

    if callable(getattr(sink, "cancel_goal", None)):
        reply = sink.cancel_goal(goal_id, idempotency_key=idempotency_key, reason=reason)
    elif getattr(sink, "store", None) is not None and callable(getattr(sink.store, "cancel_goal", None)):
        reply = sink.store.cancel_goal(goal_id, idempotency_key=idempotency_key, reason=reason)
    elif isinstance(sink, StoreSink) and callable(getattr(sink.store, "control", None)):
        live = sink.get_goal(goal_id)
        if isinstance(live, dict) and live.get("status") not in _SCHEDULED_STATES | {"cancelled"}:
            reply = live
        else:
            reply = sink.store.control(goal_id, "cancel", now=now_dt.timestamp())
    else:
        raise URTError("cancel_endpoint_unavailable", "Sink exposes neither cancel_goal nor Autodo Store.control")

    if _sink_identity_str(sink) != expected_target:
        raise URTError("target_conflict", "Sink target UUID/generation drifted after cancel request")
    if not isinstance(reply, dict) or reply.get("id") != goal_id:
        raise URTError("cancel_receipt_mismatch", f"Cancel reply id does not match requested goal {goal_id}")
    return reply


def execute_binding_supersede(
    *,
    journal_path: str | Path,
    plan: dict[str, Any],
    ledger_path: str | Path,
    sink: Any,
    now: datetime | str,
    owner: str = "urt-supersede",
    old_state_path: str | Path | None = None,
    expected_old_fence: int | None = None,
    new_state_path: str | Path | None = None,
    new_materializer_config: dict[str, Any] | None = None,
    fault_hook: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Fenced, resumable execution of a binding supersede plan without overwriting old histories or cursors."""
    if not isinstance(plan, dict) or plan.get("schema") != _PLAN_SCHEMA:
        raise URTError("invalid_supersede_plan", "Expected closed urt.binding-supersede-plan/v1")

    expected_core = {k: v for k, v in plan.items() if k not in {"plan_id", "plan_digest"}}
    if digest(expected_core) != plan.get("plan_digest"):
        raise URTError("invalid_supersede_plan", "Supersede plan digest mismatch")

    now_dt = _ensure_dt(now)
    lineage = plan["lineage"]
    plan_id = plan["plan_id"]
    old_binding_id = lineage["old_binding_id"]
    new_binding_id = lineage["new_binding_id"]
    expected_target = lineage["target_id"]

    if _sink_identity_str(sink) != expected_target:
        raise URTError("target_conflict", "Sink target UUID/generation does not match supersede plan")

    journal = BindingSupersedeJournal(journal_path)
    existing_tx = journal.get_transition(plan_id)
    if existing_tx is None:
        with journal._transaction() as db:
            db.execute(
                "INSERT INTO transitions VALUES(?,?,?,?,?,?,?,?,?,NULL)",
                (
                    plan_id,
                    plan["plan_digest"],
                    old_binding_id,
                    new_binding_id,
                    lineage["cutoff_at"],
                    expected_target,
                    "planned",
                    canonical_bytes(plan).decode(),
                    canonical_bytes(lineage).decode(),
                ),
            )
        if fault_hook is not None:
            fault_hook("after_plan_saved")
        tx_status = "planned"
    else:
        if existing_tx["plan_digest"] != plan["plan_digest"]:
            raise URTError("supersede_plan_conflict", "Existing transition journal belongs to a different plan")
        tx_status = existing_tx["status"]
        if tx_status == "completed" and existing_tx["result_json"]:
            saved_res = json.loads(existing_tx["result_json"])
            return {**saved_res, "replayed": True}

    ledger = DeliveryLedger(_check_nonsymlink(ledger_path))

    # Step 1: Fence old Materializer + invalidate old binding BEFORE cancellations or new revision activation.
    if tx_status == "planned":
        retirement_rec = None
        if old_state_path is not None:
            old_mat = Materializer(_check_nonsymlink(old_state_path))
            st_status = old_mat.status()
            prior_ret = st_status.get("retirement")
            already_retired_by_us = prior_ret is not None and prior_ret.get("superseded_by_id") == new_binding_id
            if expected_old_fence is not None and (not already_retired_by_us) and st_status["fence"] != expected_old_fence:
                raise URTError(
                    "stale_supersede_fence",
                    f"Expected Materializer fence {expected_old_fence}, observed {st_status['fence']}",
                )
            retirement_rec = old_mat.retire(
                reason=f"Superseded by {new_binding_id} at cutoff {lineage['cutoff_at']}",
                now=now_dt,
                owner=owner,
                superseded_by_id=new_binding_id,
            )

        inv_rec = ledger.invalidate_binding(
            old_binding_id,
            reason=f"Superseded by {new_binding_id} at cutoff {lineage['cutoff_at']}",
            now=now_dt,
            mode="superseded",
            superseded_by_binding_id=new_binding_id,
        )
        with journal._transaction() as db:
            db.execute("UPDATE transitions SET status='old_fenced' WHERE plan_id=?", (plan_id,))
        if fault_hook is not None:
            fault_hook("after_old_fenced")
        tx_status = "old_fenced"
    else:
        inv_rec = ledger.binding_control(old_binding_id)
        retirement_rec = Materializer(_check_nonsymlink(old_state_path)).retirement() if old_state_path is not None else None

    # Step 2: Idempotently cancel only post-cutoff scheduled goals; preserve reconciliations explicitly.
    cancel_results: list[dict[str, Any]] = []
    reconciliations: list[dict[str, Any]] = []
    preserved: list[dict[str, Any]] = []

    for item in plan["goals"]:
        action = item["action"]
        gid = item["goal_id"]
        if action in {"preserve", "preserve_not_submitted", "suppress_unsubmitted", "already_cancelled"}:
            preserved.append(item)
            continue
        if action == "reconcile_required":
            reconciliations.append({
                "goal_id": gid,
                "occurrence_id": item["occurrence_id"],
                "target_status": item["target_status"],
                "reason": item["reason"],
                "external_effect_uncertain": True,
                "external_effect_retracted": False,
            })
            continue
        if action == "cancel_scheduled":
            ikey = item["cancel_idempotency_key"]
            cached = journal.get_receipt(ikey)
            if cached is not None:
                cancel_results.append({**cached, "replayed_receipt": True})
                continue
            reply = _cancel_on_sink(
                sink,
                goal_id=gid,
                expected_target=expected_target,
                idempotency_key=ikey,
                reason=f"superseded:{plan_id}",
                now_dt=now_dt,
            )
            r_status = reply.get("status")
            if r_status == "cancelled":
                outcome = "cancelled_before_execution"
                uncertain = False
            else:
                outcome = "reconcile_required"
                uncertain = True
                reconciliations.append({
                    "goal_id": gid,
                    "occurrence_id": item["occurrence_id"],
                    "target_status": r_status,
                    "reason": "goal_entered_non_cancellable_state_before_cancel",
                    "external_effect_uncertain": True,
                    "external_effect_retracted": False,
                })
            rec_row = {
                "idempotency_key": ikey,
                "plan_id": plan_id,
                "goal_id": gid,
                "target_id": expected_target,
                "outcome": outcome,
                "external_effect_uncertain": uncertain,
                "external_effect_retracted": False,
                "receipt": reply,
            }
            with journal._transaction() as db:
                db.execute(
                    "INSERT OR IGNORE INTO cancel_receipts VALUES(?,?,?,?,?,?,?)",
                    (ikey, plan_id, gid, expected_target, outcome, int(uncertain), canonical_bytes(reply).decode()),
                )
            if fault_hook is not None:
                fault_hook(f"during_cancel:{gid}")
            cancel_results.append({**rec_row, "replayed_receipt": False})

    # Step 3: Optionally activate a distinct new Materializer file cleanly (never overwrites old_state_path!).
    new_mat_status = None
    if new_state_path is not None:
        npath = _check_nonsymlink(new_state_path, allow_missing=True)
        if old_state_path is not None and npath == _check_nonsymlink(old_state_path):
            raise URTError("materializer_path_reuse_forbidden", "Superseding Materializer must use a new state file, keeping old cursor intact")
        if fault_hook is not None:
            fault_hook("before_new_activation")
        cfg = deepcopy(new_materializer_config) if new_materializer_config is not None else {
            "schema": "urt.materializer/v1",
            "id": new_binding_id,
            "descriptor": plan["new_descriptor"],
            "binding": plan["new_binding"],
            "target_id": expected_target,
            "start": lineage["cutoff_at"],
        }
        norm_cfg = normalize_config(cfg)
        if norm_cfg["binding"]["id"] != new_binding_id or norm_cfg["target_id"] != expected_target:
            raise URTError("invalid_materializer_config", "New Materializer configuration must match superseding binding_id and target_id")
        new_mat_status = Materializer(npath, norm_cfg).status()

    result = {
        "schema": _EXEC_SCHEMA,
        "plan_id": plan_id,
        "plan_digest": plan["plan_digest"],
        "status": "completed",
        "replayed": False,
        "lineage": lineage,
        "old_fenced": {"retirement": retirement_rec, "invalidation": inv_rec},
        "cancel_results": cancel_results,
        "reconciliations": reconciliations,
        "preserved_count": len(preserved),
        "new_materializer": new_mat_status,
        "external_effect_retracted": False,
    }
    with journal._transaction() as db:
        db.execute(
            "UPDATE transitions SET status='completed', result_json=? WHERE plan_id=?",
            (canonical_bytes(result).decode(), plan_id),
        )
    return result


def plan_supersede_rollback(
    *,
    ledger_path: str | Path,
    current_binding_id: str,
    rollback_binding: dict[str, Any],
    rollback_descriptor: dict[str, Any],
    cutoff_at: datetime | str,
    sink: Any,
    current_state_path: str | Path | None = None,
    previous_execution: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute a forward-only rollback supersede plan requiring a fresh binding ID and live target readback."""
    prior_lineage = list((previous_execution or {}).get("lineage", {}).get("parent_lineage", []))
    rb_id = rollback_binding.get("id") if isinstance(rollback_binding, dict) else None
    if not isinstance(rb_id, str) or rb_id == current_binding_id or rb_id in prior_lineage:
        raise URTError(
            "rollback_requires_new_binding_id",
            "Rollback must allocate a fresh forward binding ID rather than reactivating a historical binding",
        )
    plan = preview_binding_supersede(
        ledger_path=ledger_path,
        old_binding_id=current_binding_id,
        new_binding=rollback_binding,
        new_descriptor=rollback_descriptor,
        cutoff_at=cutoff_at,
        sink=sink,
        old_state_path=current_state_path,
        parent_lineage=prior_lineage,
    )
    unresolved = list((previous_execution or {}).get("reconciliations", []))
    return {
        **plan,
        "rollback_mode": "forward_only_supersede",
        "rewinds_cursor": False,
        "reactivates_cancelled_goals": False,
        "carried_reconciliations": unresolved,
    }


__all__ = [
    "BindingSupersedeJournal",
    "execute_binding_supersede",
    "plan_supersede_rollback",
    "preview_binding_supersede",
]
