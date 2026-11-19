"""Read-only 3-store inspection and multiprocess fault-injection qualification for URT Materializer (`URT-002`)."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import json
import math
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
import time
from typing import Any
import uuid

from . import __version__
from ._sqlite import sqlite_connection
from .autodo import DeliveryLedger, StoreSink
from .canonical import digest, reference_uri
from .errors import URTError
from .materializer import Materializer, normalize_config
from .timeutil import format_instant, parse_instant


_MAX_SAFE_INT = 2**53 - 1
_AUTODO_REQUIRED_TABLES = ("meta", "events", "goals", "actions", "operations")


def _load_autodo_store_cls():
    """Import Subactor Autodo `Store`, honoring `AUTODO_SOURCE` when uninstalled."""
    try:
        from subactor_autonomy.store import Store

        return Store
    except ImportError:
        source = os.environ.get("AUTODO_SOURCE")
        if source:
            src_dir = str(Path(source).expanduser().resolve() / "src")
            if src_dir not in sys.path:
                sys.path.insert(0, src_dir)
            try:
                from subactor_autonomy.store import Store

                return Store
            except ImportError as exc:
                raise URTError(
                    "autodo_unavailable",
                    f"Cannot import subactor_autonomy.store from AUTODO_SOURCE={source}",
                ) from exc
        raise URTError(
            "autodo_unavailable",
            "Install Autodo or set AUTODO_SOURCE before running live Store qualification",
        )


def _check_existing_sqlite_path(raw: str | Path, *, missing_code: str, symlink_code: str) -> Path:
    path = Path(raw).expanduser()
    for candidate in (path, *path.parents):
        if candidate.is_symlink():
            raise URTError(symlink_code, f"Symlink SQLite paths are refused: {candidate}")
    resolved = path.resolve()
    if not resolved.is_file():
        raise URTError(missing_code, f"SQLite file does not exist: {resolved}")
    return resolved


def _read_ledger_manifest(ledger_path: Path) -> dict[str, Any]:
    with sqlite_connection(ledger_path, mode="ro", error_code="ledger_io") as db:
        DeliveryLedger._guard(db)
        bindings = [
            {
                "id": row["id"],
                "digest": row["digest"],
                "context_digest": row["context_digest"],
                "target_id": row["target_id"],
            }
            for row in db.execute("SELECT id, digest, context_digest, target_id FROM bindings ORDER BY id")
        ]
        rows = [
            DeliveryLedger._decode(row)
            for row in db.execute(
                "SELECT d.*, b.target_id FROM deliveries d JOIN bindings b ON b.id=d.binding_id "
                "ORDER BY d.due, d.goal_id"
            )
        ]
    counts = {status: 0 for status in ("acknowledged", "unconfirmed", "pending", "not_submitted")}
    blocking: list[dict[str, Any]] = []
    for row in rows:
        status = row["status"]
        if status in counts:
            counts[status] += 1
        if status in {"unconfirmed", "pending"}:
            blocking.append(
                {
                    "goal_id": row["goal_id"],
                    "binding_id": row["binding_id"],
                    "occurrence_id": row["occurrence_id"],
                    "due": row["due"],
                    "end": row["end"],
                    "status": status,
                    "decision": row["decision"],
                    "reason": row["reason"],
                    "attempts": row["attempts"],
                    "spec_digest": row["spec_digest"],
                    "last_error": row["last_error"],
                }
            )
    return {
        "schema_version": "2",
        "bindings": bindings,
        "total_deliveries": len(rows),
        "counts": counts,
        "blocking_deliveries": blocking,
    }


def _read_autodo_manifest(autodo_path: Path) -> dict[str, Any]:
    with sqlite_connection(autodo_path, mode="ro", error_code="autodo_io") as db:
        tables = {
            r[0]
            for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")
        }
        if any(table not in tables for table in _AUTODO_REQUIRED_TABLES):
            raise URTError("autodo_schema", "Autodo database lacks required schema v2 tables")
        meta = dict(db.execute("SELECT key, value FROM meta"))
        if meta.get("schema_version") != "2":
            raise URTError("autodo_schema", f"Unsupported Autodo schema_version: {meta.get('schema_version')!r}")
        raw_uuid = meta.get("database_uuid")
        try:
            if not isinstance(raw_uuid, str) or str(uuid.UUID(raw_uuid)) != raw_uuid:
                raise ValueError
        except (ValueError, TypeError) as exc:
            raise URTError("autodo_schema", "Invalid Autodo database_uuid in meta") from exc
        raw_gen = meta.get("generation")
        if (
            not isinstance(raw_gen, str)
            or not raw_gen.isascii()
            or not raw_gen.isdigit()
            or raw_gen != str(int(raw_gen))
            or not 1 <= int(raw_gen) <= _MAX_SAFE_INT
        ):
            raise URTError("autodo_schema", "Invalid Autodo generation in meta")
        goal_counts = {
            str(row[0]): int(row[1])
            for row in db.execute("SELECT status, COUNT(*) FROM goals GROUP BY status ORDER BY status")
        }
        created_events = int(db.execute("SELECT COUNT(*) FROM events WHERE type='goal.created'").fetchone()[0])
        action_count = int(db.execute("SELECT COUNT(*) FROM actions").fetchone()[0])
    generation = int(raw_gen)
    return {
        "schema_version": "2",
        "database_uuid": raw_uuid,
        "generation": generation,
        "target_id": f"autodo-store/v1:{raw_uuid}:{generation}",
        "total_goals": sum(goal_counts.values()),
        "goals_by_status": goal_counts,
        "goal_created_events": created_events,
        "total_actions": action_count,
    }


def inspect_three_store_manifest(
    state_path: str | Path,
    ledger_path: str | Path,
    autodo_db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Inspect Materializer cursor, DeliveryLedger, and optional Autodo Store strictly read-only."""
    state_resolved = _check_existing_sqlite_path(
        state_path, missing_code="materializer_missing", symlink_code="materializer_path"
    )
    ledger_resolved = _check_existing_sqlite_path(
        ledger_path, missing_code="ledger_missing", symlink_code="invalid_ledger"
    )
    if state_resolved == ledger_resolved:
        raise URTError("state_path_conflict", "Cursor state and delivery ledger must use separate files")
    autodo_resolved: Path | None = None
    if autodo_db_path is not None:
        autodo_resolved = _check_existing_sqlite_path(
            autodo_db_path, missing_code="autodo_missing", symlink_code="autodo_path"
        )
        if autodo_resolved in {state_resolved, ledger_resolved}:
            raise URTError("state_path_conflict", "Autodo Store must use a separate SQLite file")

    state_status = Materializer(state_resolved).status()
    ledger_info = _read_ledger_manifest(ledger_resolved)
    target_store: dict[str, Any] | None = None
    targets_match = True
    if autodo_resolved is not None:
        raw_store = _read_autodo_manifest(autodo_resolved)
        matches_state = raw_store["target_id"] == state_status["target_id"]
        matches_ledger = (
            all(entry["target_id"] == raw_store["target_id"] for entry in ledger_info["bindings"])
            if ledger_info["bindings"]
            else True
        )
        targets_match = matches_state and matches_ledger
        target_store = {
            **raw_store,
            "target_matches_state": matches_state,
            "target_matches_ledger": matches_ledger,
        }
    ledger_pin_ok = (
        state_status["ledger_path"] is None or Path(state_status["ledger_path"]).resolve() == ledger_resolved
    )
    return {
        "schema": "urt.materializer-manifest/v1",
        "read_only": True,
        "state": state_status,
        "ledger": ledger_info,
        "target_store": target_store,
        "targets_consistent": bool(targets_match and ledger_pin_ok),
        "cursor_unblocked": len(ledger_info["blocking_deliveries"]) == 0,
        "consistent": bool(
            targets_match
            and ledger_pin_ok
            and state_status["active_batch"] is None
            and len(ledger_info["blocking_deliveries"]) == 0
        ),
    }


def _rate_schedule(start_iso: str, *, every: str = "PT60S", count: int = 1) -> dict[str, Any]:
    return {"urt": "1", "kind": "rate", "start": start_iso, "every": every, "count": count}


def _binding_for(
    doc: dict[str, Any],
    binding_id: str,
    *,
    policy: str = "skip",
    window: str = "PT180S",
    grace: str = "PT120S",
    max_catch_up: int = 10,
) -> dict[str, Any]:
    return {
        "schema": "urt.autodo-binding/v1",
        "id": binding_id,
        "reference": reference_uri(doc),
        "window": window,
        "misfire": {"policy": policy, "grace": grace, "max_catch_up": max_catch_up},
        "goal_template": {
            "objective": "Qualify bounded URT materializer handoff.",
            "input": {"a": 2, "b": 3},
            "success": {"path": "/result", "equals": 5},
            "allowed_operations": ["math.add"],
        },
    }


def _base_config(
    config_id: str,
    doc: dict[str, Any],
    binding: dict[str, Any],
    target_id: str,
    *,
    start: str,
    batch_seconds: int = 60,
    lookahead_seconds: int = 0,
    max_batches: int = 1,
    lease_seconds: int = 30,
    anchors: dict[str, str] | None = None,
) -> dict[str, Any]:
    return normalize_config(
        {
            "schema": "urt.materializer/v1",
            "id": config_id,
            "descriptor": doc,
            "binding": binding,
            "anchors": {} if anchors is None else anchors,
            "target_id": target_id,
            "start": start,
            "batch_seconds": batch_seconds,
            "lookahead_seconds": lookahead_seconds,
            "max_batches": max_batches,
            "lease_seconds": lease_seconds,
        }
    )


def _child_env(store_cls: Any) -> dict[str, str]:
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    urt_src = str(Path(__file__).resolve().parents[1])
    autodo_mod = sys.modules.get(store_cls.__module__)
    paths = [urt_src]
    if autodo_mod is not None and getattr(autodo_mod, "__file__", None):
        paths.append(str(Path(autodo_mod.__file__).resolve().parents[1]))
    elif os.environ.get("AUTODO_SOURCE"):
        paths.append(str(Path(os.environ["AUTODO_SOURCE"]).expanduser().resolve() / "src"))
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = os.pathsep.join([*paths, *(existing.split(os.pathsep) if existing else [])])
    return env


def _run_fault_subprocess(
    *,
    state_path: Path,
    ledger_path: Path,
    autodo_path: Path,
    now_iso: str,
    owner: str,
    fault_point: str | None,
    max_batches: int = 1,
    store_cls: Any,
) -> subprocess.CompletedProcess[str]:
    cmd = [
        sys.executable,
        "-m",
        "uritime_urt.materializer_qualification",
        "--fault-worker",
        "--state",
        str(state_path),
        "--ledger",
        str(ledger_path),
        "--autodo-db",
        str(autodo_path),
        "--now",
        now_iso,
        "--owner",
        owner,
        "--max-batches",
        str(max_batches),
    ]
    if fault_point is not None:
        cmd.extend(["--fault-point", fault_point])
    return subprocess.run(cmd, env=_child_env(store_cls), capture_output=True, text=True, timeout=30)


def _qualify_boundary(boundary: str, root: Path, store_cls: Any) -> dict[str, Any]:
    case_dir = root / f"fault_{boundary}"
    case_dir.mkdir(parents=True, exist_ok=True)
    autodo_path = case_dir / "autonomy.db"
    state_path = case_dir / "state.sqlite"
    ledger_path = case_dir / "ledger.sqlite"
    store = store_cls(autodo_path)
    sink = StoreSink(store)
    start_iso = "2026-11-18T12:00:00Z"
    doc = _rate_schedule(start_iso, every="PT60S", count=1)
    binding = _binding_for(doc, f"qual-{boundary}", policy="skip", window="PT180S", grace="PT120S")
    cfg = _base_config(f"qual-{boundary}", doc, binding, sink.target_id, start=start_iso)
    Materializer(state_path, cfg)

    crash = _run_fault_subprocess(
        state_path=state_path,
        ledger_path=ledger_path,
        autodo_path=autodo_path,
        now_iso="2026-11-18T12:01:00Z",
        owner="worker-crash",
        fault_point=boundary,
        store_cls=store_cls,
    )
    assert crash.returncode == 99, f"Expected os._exit(99) at {boundary}, got {crash.returncode}: {crash.stderr}"
    after_crash_state = Materializer(state_path).status()
    after_crash_goals = len(store.goals())

    resume_now = "2026-11-18T12:15:00Z" if boundary == "ledger_ack_before_cursor_complete" else "2026-11-18T12:01:31Z"
    recover = _run_fault_subprocess(
        state_path=state_path,
        ledger_path=ledger_path,
        autodo_path=autodo_path,
        now_iso=resume_now,
        owner="worker-recover",
        fault_point=None,
        store_cls=store_cls,
    )
    assert recover.returncode == 0, recover.stdout + recover.stderr
    recovery_tick = json.loads(recover.stdout)
    manifest = inspect_three_store_manifest(state_path, ledger_path, autodo_path)
    goals = store.goals()
    created_events = sum(1 for ev in store.events() if ev["type"] == "goal.created")
    duplicate_goals = max(0, created_events - 1)
    assert len(goals) == 1 and duplicate_goals == 0, manifest
    expected_cursor = "2026-11-18T12:01:31Z" if boundary == "after_cursor_complete" else "2026-11-18T12:01:00Z"
    assert manifest["consistent"] is True and manifest["state"]["cursor"] == expected_cursor, manifest
    return {
        "boundary": boundary,
        "passed": True,
        "crash_exit_code": crash.returncode,
        "cursor_after_crash": after_crash_state["cursor"],
        "active_batch_after_crash": after_crash_state["active_batch"] is not None,
        "goals_after_crash": after_crash_goals,
        "cursor_after_recovery": manifest["state"]["cursor"],
        "goals_after_recovery": len(goals),
        "goal_created_events": created_events,
        "duplicate_goals": duplicate_goals,
        "recovery_result": recovery_tick["results"][0] if recovery_tick["results"] else None,
        "manifest_digest": digest(manifest),
    }


def _qualify_fencing_and_unlocked_sink(root: Path, store_cls: Any) -> dict[str, Any]:
    case_dir = root / "fencing_unlocked"
    case_dir.mkdir(parents=True, exist_ok=True)
    autodo_path = case_dir / "autonomy.db"
    state_path = case_dir / "state.sqlite"
    ledger_path = case_dir / "ledger.sqlite"
    store = store_cls(autodo_path)
    real_sink = StoreSink(store)
    start_iso = "2026-11-18T12:00:00Z"
    doc = _rate_schedule(start_iso, every="PT60S", count=1)
    binding = _binding_for(doc, "qual-fence", policy="skip", window="PT180S", grace="PT120S")
    Materializer(state_path, _base_config("qual-fence", doc, binding, real_sink.target_id, start=start_iso))
    ledger = DeliveryLedger(ledger_path)

    entered = threading.Event()
    release = threading.Event()
    lock_free_ok = False
    busy_stop_reason = None

    class FencedSink:
        target_id = real_sink.target_id

        def create_goal(self, spec: dict[str, Any], *, now: Any) -> dict[str, Any]:
            nonlocal lock_free_ok
            probe = sqlite3.connect(f"{state_path.as_uri()}?mode=rw", uri=True, timeout=0.5, isolation_level=None)
            try:
                probe.execute("BEGIN IMMEDIATE")
                probe.rollback()
                lock_free_ok = True
            finally:
                probe.close()
            entered.set()
            if not release.wait(10):
                raise RuntimeError("Fencing barrier timed out")
            return real_sink.create_goal(spec, now=now)

        def get_goal(self, goal_id: str) -> dict[str, Any]:
            return real_sink.get_goal(goal_id)

    holder_result: list[Any] = []

    def run_holder() -> None:
        try:
            holder_result.append(
                Materializer(state_path).tick(
                    now=parse_instant("2026-11-18T12:01:00Z"),
                    owner="worker-a",
                    ledger=ledger,
                    sink=FencedSink(),
                )
            )
        except Exception as exc:  # noqa: BLE001
            holder_result.append(exc)

    thread = threading.Thread(target=run_holder)
    thread.start()
    try:
        assert entered.wait(5), "Holder did not reach sink call"
        busy_tick = Materializer(state_path).tick(
            now=parse_instant("2026-11-18T12:01:10Z"),
            owner="worker-busy",
            ledger=DeliveryLedger(ledger_path),
            sink=real_sink,
        )
        busy_stop_reason = busy_tick["stop_reason"]
        takeover_tick = Materializer(state_path).tick(
            now=parse_instant("2026-11-18T12:01:31Z"),
            owner="worker-b",
            ledger=DeliveryLedger(ledger_path),
            sink=real_sink,
        )
    finally:
        release.set()
    thread.join(timeout=10)

    assert len(holder_result) == 1 and isinstance(holder_result[0], URTError)
    stale_code = holder_result[0].code
    assert lock_free_ok is True and busy_stop_reason == "busy" and stale_code == "materializer_lease_lost"
    assert takeover_tick["cursor"] == "2026-11-18T12:01:00Z" and len(store.goals()) == 1
    return {
        "passed": True,
        "sqlite_write_lock_free_during_sink": lock_free_ok,
        "overlapping_active_lease_stop_reason": busy_stop_reason,
        "takeover_fence": Materializer(state_path).status()["fence"],
        "stale_worker_error_code": stale_code,
        "goals_created": len(store.goals()),
    }


def _qualify_clock_mutations_and_blocking(root: Path, store_cls: Any) -> dict[str, Any]:
    case_dir = root / "clock_mutation"
    case_dir.mkdir(parents=True, exist_ok=True)
    start_iso = "2026-11-18T12:00:00Z"

    # 1. Forward jump max_batches + backward jump non-rewind + empty/partial horizons.
    s1 = store_cls(case_dir / "autodo_jump.db")
    sink1 = StoreSink(s1)
    doc_sparse = _rate_schedule(start_iso, every="PT300S", count=2)
    b_sparse = _binding_for(doc_sparse, "qual-jump", policy="catch_up", window="PT600S", grace="PT60S")
    m1 = Materializer(
        case_dir / "state_jump.sqlite",
        _base_config("qual-jump", doc_sparse, b_sparse, sink1.target_id, start=start_iso, max_batches=2),
    )
    l1 = DeliveryLedger(case_dir / "ledger_jump.sqlite")
    fwd = m1.tick(now=parse_instant("2026-11-18T12:05:00Z"), owner="w", ledger=l1, sink=sink1)
    bwd = m1.tick(now=parse_instant("2026-11-18T12:00:30Z"), owner="w", ledger=l1, sink=sink1)
    assert fwd["completed_batches"] == 2 and fwd["stop_reason"] == "max_batches" and fwd["cursor"] == "2026-11-18T12:02:00Z"
    assert bwd["completed_batches"] == 0 and bwd["stop_reason"] == "caught_up" and bwd["cursor"] == "2026-11-18T12:02:00Z"

    # Advance across empty batches and confirm second occurrence at 12:05:00Z is delivered with no gap.
    m1.tick(now=parse_instant("2026-11-18T12:06:00Z"), owner="w", ledger=l1, sink=sink1)
    m1.tick(now=parse_instant("2026-11-18T12:06:00Z"), owner="w", ledger=l1, sink=sink1)
    assert len(s1.goals()) == 2 and m1.status()["cursor"] == "2026-11-18T12:06:00Z"

    # 2. Mutated same-ID binding fails closed even on an empty-goal batch.
    mutated_b = _binding_for(doc_sparse, "qual-jump", policy="coalesce", window="PT600S", grace="PT60S")
    mutated_error = None
    try:
        l1.verified_delivery_snapshot(mutated_b, doc_sparse, target_id=sink1.target_id, goal_ids=[])
    except URTError as exc:
        mutated_error = exc.code
    assert mutated_error == "binding_conflict"

    # 3. Unconfirmed effect after window close blocks cursor & surfaces diagnostic + URT-003 upgrade consistency.
    s_block = store_cls(case_dir / "autodo_block.db")
    real_sink_b = StoreSink(s_block)
    doc_b = _rate_schedule(start_iso, every="PT60S", count=1)
    b_block = _binding_for(doc_b, "qual-block", policy="skip", window="PT120S", grace="PT90S")
    state_b = case_dir / "state_block.sqlite"
    ledger_b_path = case_dir / "ledger_block.sqlite"
    m_block = Materializer(state_b, _base_config("qual-block", doc_b, b_block, real_sink_b.target_id, start=start_iso))
    ledger_b = DeliveryLedger(ledger_b_path)

    class FailingSink:
        target_id = real_sink_b.target_id

        def create_goal(self, spec: dict[str, Any], *, now: Any) -> dict[str, Any]:
            raise RuntimeError("simulated transport loss")

        def get_goal(self, goal_id: str) -> dict[str, Any]:
            raise KeyError(goal_id)

    unconfirmed_err = None
    try:
        m_block.tick(now=parse_instant("2026-11-18T12:01:00Z"), owner="w", ledger=ledger_b, sink=FailingSink())
    except URTError as exc:
        unconfirmed_err = exc.code
    late_err = None
    try:
        m_block.tick(now=parse_instant("2026-11-18T12:15:00Z"), owner="w", ledger=ledger_b, sink=real_sink_b)
    except URTError as exc:
        late_err = exc.code
    manifest_blocked = inspect_three_store_manifest(state_b, ledger_b_path, case_dir / "autodo_block.db")
    assert unconfirmed_err == "delivery_unconfirmed" and late_err == "delivery_unconfirmed"
    assert manifest_blocked["cursor_unblocked"] is False
    assert manifest_blocked["ledger"]["counts"]["unconfirmed"] == 1

    # 4. URT-003 target upgrade preserves manifest consistency with Store UUID/generation.
    class _LegacyStoreAdapter:
        def __init__(self, inner: Any) -> None:
            self._inner = inner
            self.path = inner.path

        def create_goal(self, spec: dict[str, Any], *, now: Any) -> dict[str, Any]:
            return self._inner.create_goal(spec, now=now)

        def get_goal(self, goal_id: str) -> dict[str, Any]:
            return self._inner.get_goal(goal_id)

    s_up = store_cls(case_dir / "autodo_upgrade.db")
    legacy_sink = StoreSink(_LegacyStoreAdapter(s_up), legacy_path_identity=True)
    modern_sink = StoreSink(s_up)
    doc_up = _rate_schedule(start_iso, every="PT60S", count=1)
    b_up = _binding_for(doc_up, "qual-upgrade", policy="skip", window="PT180S", grace="PT120S")
    l_up_path = case_dir / "ledger_upgrade.sqlite"
    l_up = DeliveryLedger(l_up_path)
    l_up.materialize(
        b_up,
        doc_up,
        after=parse_instant(start_iso),
        before=parse_instant("2026-11-18T12:01:00Z"),
        now=parse_instant("2026-11-18T12:01:00Z"),
        sink=legacy_sink,
    )
    upgrade_ev = l_up.upgrade_target(b_up["id"], expected_old_target=legacy_sink.target_id, sink=modern_sink)
    s_up_state = case_dir / "state_upgrade.sqlite"
    m_up = Materializer(s_up_state, _base_config("qual-upgrade", doc_up, b_up, modern_sink.target_id, start=start_iso))
    replay_tick = m_up.tick(now=parse_instant("2026-11-18T12:01:00Z"), owner="w", ledger=l_up, sink=modern_sink)
    manifest_up = inspect_three_store_manifest(s_up_state, l_up_path, case_dir / "autodo_upgrade.db")
    assert manifest_up["consistent"] is True and replay_tick["results"][0]["replayed"] == 1
    return {
        "passed": True,
        "forward_jump_stop_reason": fwd["stop_reason"],
        "backward_jump_rewound": False,
        "empty_window_resumed_total_goals": len(s1.goals()),
        "mutated_same_id_error_code": mutated_error,
        "unconfirmed_late_error_code": late_err,
        "unconfirmed_blocking_count": len(manifest_blocked["ledger"]["blocking_deliveries"]),
        "urt003_upgraded_receipts": upgrade_ev["upgraded_receipts"],
        "urt003_post_upgrade_manifest_consistent": manifest_up["consistent"],
    }


def _percentile(values: list[float], fraction: float) -> float:
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, math.ceil(len(ordered) * fraction) - 1))
    return round(ordered[index], 3)


def _qualify_batch_benchmark(root: Path, store_cls: Any) -> dict[str, Any]:
    case_dir = root / "benchmark"
    case_dir.mkdir(parents=True, exist_ok=True)
    autodo_path = case_dir / "autonomy.db"
    state_path = case_dir / "state.sqlite"
    ledger_path = case_dir / "ledger.sqlite"
    store = store_cls(autodo_path)
    sink = StoreSink(store)
    start_iso = "2026-11-18T12:00:00Z"
    doc = _rate_schedule(start_iso, every="PT60S", count=10)
    binding = _binding_for(doc, "qual-bench", policy="skip", window="PT1200S", grace="PT120S")
    cfg = _base_config(
        "qual-bench",
        doc,
        binding,
        sink.target_id,
        start=start_iso,
        batch_seconds=60,
        lookahead_seconds=0,
        max_batches=1,
        lease_seconds=30,
    )
    job = Materializer(state_path, cfg)
    ledger = DeliveryLedger(ledger_path)

    latencies_ms: list[float] = []
    submitted = 0
    for minute in range(1, 11):
        tick_now = parse_instant(f"2026-11-18T12:{minute:02d}:00Z")
        t0 = time.perf_counter()
        res = job.tick(now=tick_now, owner="bench-worker", ledger=ledger, sink=sink)
        latencies_ms.append(round((time.perf_counter() - t0) * 1000.0, 3))
        submitted += sum(item["submitted"] for item in res["results"])
    manifest = inspect_three_store_manifest(state_path, ledger_path, autodo_path)
    assert submitted == 10 and manifest["consistent"] is True and manifest["target_store"]["total_goals"] == 10
    return {
        "passed": True,
        "batches_completed": manifest["state"]["completed_batches"],
        "goals_submitted": submitted,
        "store_identity": store.identity(),
        "batch_seconds": 60,
        "lease_seconds": 30,
        "min_ms": round(min(latencies_ms), 3),
        "p50_ms": _percentile(latencies_ms, 0.50),
        "p95_ms": _percentile(latencies_ms, 0.95),
        "max_ms": round(max(latencies_ms), 3),
        "total_ms": round(sum(latencies_ms), 3),
        "manifest_consistent": manifest["consistent"],
    }


def run_materializer_qualification(work_dir: str | Path | None = None) -> dict[str, Any]:
    """Execute reproducible URT-002 multiprocess crash recovery, fencing, clock, and batch qualification."""
    store_cls = _load_autodo_store_cls()
    boundaries = (
        "state_claim_commit",
        "target_create_before_ledger_ack",
        "ledger_ack_before_cursor_complete",
        "after_cursor_complete",
    )

    @contextmanager
    def _workspace():
        if work_dir is not None:
            path = Path(work_dir).expanduser().resolve()
            path.mkdir(parents=True, exist_ok=True)
            yield path
        else:
            with TemporaryDirectory(prefix="urt002-qual-") as tmp:
                yield Path(tmp)

    with _workspace() as root:
        fault_results = [_qualify_boundary(boundary, root, store_cls) for boundary in boundaries]
        fencing = _qualify_fencing_and_unlocked_sink(root, store_cls)
        clock_and_mutations = _qualify_clock_mutations_and_blocking(root, store_cls)
        benchmark = _qualify_batch_benchmark(root, store_cls)

    overall = (
        all(item["passed"] for item in fault_results)
        and fencing["passed"]
        and clock_and_mutations["passed"]
        and benchmark["passed"]
    )
    return {
        "schema": "urt.materializer-qualification/v1",
        "proposal_id": "URT-002",
        "issue_ref": "semcod/planfile#390",
        "urt_version": __version__,
        "python_version": sys.version.split()[0],
        "overall_passed": bool(overall),
        "multiprocess_fault_injection": {
            "passed": all(item["passed"] for item in fault_results),
            "boundaries_verified": len(fault_results),
            "total_duplicate_goals": sum(item["duplicate_goals"] for item in fault_results),
            "cases": fault_results,
        },
        "lease_fencing_and_unlocked_sink": fencing,
        "clock_horizon_mutation_and_unconfirmed_blocking": clock_and_mutations,
        "batch_supervision_benchmark": benchmark,
        "non_claims": {
            "goal_execution": "handoff_only_zero_actions_dispatched",
            "live_model_inference": "not_run",
            "gpu_hardware_telemetry": "not_run",
            "external_network_effects": "none",
        },
    }


def _fault_worker_main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Internal URT-002 fault-injection worker")
    ap.add_argument("--fault-worker", action="store_true", required=True)
    ap.add_argument("--state", required=True)
    ap.add_argument("--ledger", required=True)
    ap.add_argument("--autodo-db", required=True)
    ap.add_argument("--now", required=True)
    ap.add_argument("--owner", required=True)
    ap.add_argument("--max-batches", type=int, default=1)
    ap.add_argument(
        "--fault-point",
        choices=[
            "state_claim_commit",
            "target_create_before_ledger_ack",
            "ledger_ack_before_cursor_complete",
            "after_cursor_complete",
        ],
    )
    args = ap.parse_args(argv)
    store_cls = _load_autodo_store_cls()
    store = store_cls(args.autodo_db)
    sink = StoreSink(store)
    ledger = DeliveryLedger(args.ledger)
    job = Materializer(args.state)

    if args.fault_point == "state_claim_commit":
        ledger._stage = lambda *a, **kw: os._exit(99)  # type: ignore[method-assign]
    elif args.fault_point == "target_create_before_ledger_ack":
        ledger._ack = lambda *a, **kw: os._exit(99)  # type: ignore[method-assign]
    elif args.fault_point == "ledger_ack_before_cursor_complete":
        job._complete = lambda *a, **kw: os._exit(99)  # type: ignore[method-assign]
    elif args.fault_point == "after_cursor_complete":
        orig_complete = job._complete

        def complete_then_crash(*a: Any, **kw: Any) -> Any:
            orig_complete(*a, **kw)
            os._exit(99)

        job._complete = complete_then_crash  # type: ignore[method-assign]

    result = job.tick(
        now=parse_instant(args.now),
        owner=args.owner,
        ledger=ledger,
        sink=sink,
        max_batches=args.max_batches,
    )
    print(json.dumps(result, ensure_ascii=False, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(_fault_worker_main())
