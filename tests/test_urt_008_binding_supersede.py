import io
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path

from uritime_urt import (
    BindingSupersedeJournal,
    URTError,
    execute_binding_supersede,
    plan_supersede_rollback,
    preview_binding_supersede,
)
from uritime_urt.autodo import DeliveryLedger, StoreSink, normalize_binding
from uritime_urt.canonical import canonical_bytes, digest, reference_uri
from uritime_urt.cli import main as cli_main
from uritime_urt.materializer import Materializer
from uritime_urt.model import normalize

AUTODO_SOURCE = os.environ.get("AUTODO_SOURCE")
_UUID = "01234567-89ab-4cde-8f01-23456789abcd"
_T0 = datetime(2026, 9, 1, 9, 55, tzinfo=timezone.utc)
_CUTOFF = "2026-09-01T10:30:00Z"


def _doc(start="2026-09-01T10:00:00Z", every="PT30M", count=4):
    return normalize({"urt": "1", "kind": "rate", "start": start, "every": every, "count": count})


def _binding(bid: str, doc: dict, *, grace: str = "PT4H") -> dict:
    return {
        "schema": "urt.autodo-binding/v1",
        "id": bid,
        "reference": reference_uri(doc),
        "goal_template": {
            "objective": f"Execute {bid}",
            "input": {"binding": bid},
            "success": {"path": "/status", "equals": "ok"},
            "max_runs": 1,
            "max_steps": 4,
            "max_failures": 1,
            "max_syntheses": 1,
            "allowed_operations": ["test.noop"],
        },
        "window": "PT5M",
        "misfire": {"policy": "skip", "grace": grace, "max_catch_up": 5},
    }


class _ControlledIdempotentStore:
    def __init__(self, path: Path, uuid_val: str = _UUID, generation: int = 1):
        self.path = path
        self._uuid = uuid_val
        self._gen = generation
        self.goals = {}
        self.create_calls = 0
        self.cancel_log = []
        self.seen_cancel_keys = {}
        self.corrupt_reply_goal = None

    def identity(self):
        return {"schema": "autodo.store-identity/v1", "database_uuid": self._uuid, "generation": self._gen}

    def create_goal(self, spec, *, now):
        self.create_calls += 1
        gid = spec["id"]
        if gid not in self.goals:
            self.goals[gid] = {"id": gid, "spec": deepcopy(spec), "status": "queued", "revision": 1}
        return deepcopy(self.goals[gid])

    def get_goal(self, goal_id):
        if goal_id not in self.goals:
            raise KeyError(goal_id)
        return deepcopy(self.goals[goal_id])

    def cancel_goal(self, goal_id, *, idempotency_key: str, reason: str):
        self.cancel_log.append((goal_id, idempotency_key, self._gen))
        if idempotency_key in self.seen_cancel_keys:
            return deepcopy(self.seen_cancel_keys[idempotency_key])
        if self.corrupt_reply_goal == goal_id:
            return {"id": "wrong-goal-id", "status": "cancelled"}
        g = self.goals[goal_id]
        if g["status"] in {"queued", "scheduled", "waiting", "paused"}:
            g["status"] = "cancelled"
            g["revision"] += 1
        reply = deepcopy(g)
        self.seen_cancel_keys[idempotency_key] = reply
        return deepcopy(reply)


def _seed_ledger_with_states(root: Path):
    store = _ControlledIdempotentStore(root / "autodo.db")
    sink = StoreSink(store)
    ledger_p = root / "ledger.sqlite3"
    ledger = DeliveryLedger(ledger_p)
    doc1 = _doc()
    b1 = _binding("bind-v1", doc1)

    # Admit all 4 occurrences ahead of cutoff (`future` horizon before 10:00Z)
    ledger.materialize(
        b1,
        doc1,
        sink=sink,
        after=datetime(2026, 9, 1, 9, 50, tzinfo=timezone.utc),
        before=datetime(2026, 9, 1, 12, 0, tzinfo=timezone.utc),
        now=datetime(2026, 9, 1, 9, 55, tzinfo=timezone.utc),
        limit=10,
    )
    rows = sorted(ledger.deliveries("bind-v1"), key=lambda r: r["due"])
    # rows: 10:00 (ack), 10:30 (ack), 11:00 (ack), 11:30 (ack)
    # Mark 11:00 as running in target, and make 11:30 still queued (cancellable)
    store.goals[rows[2]["goal_id"]]["status"] = "running"

    # Also pre-initialize old Materializer at 11:35Z (0 pending left on old horizon or separate)
    old_st_p = root / "mat_v1.sqlite3"
    cfg1 = {
        "schema": "urt.materializer/v1",
        "id": "mat-v1",
        "descriptor": doc1,
        "binding": b1,
        "target_id": sink.target_id,
        "start": "2026-09-01T10:00:00Z",
    }
    Materializer(old_st_p, cfg1)
    return store, sink, ledger_p, old_st_p, doc1, b1, rows


class URT008BindingSupersedeTests(unittest.TestCase):
    def test_ac01_ac02_ac03_ac04_preview_execute_replay_and_reconcile(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store, sink, ledger_p, old_st_p, doc1, b1, rows = _seed_ledger_with_states(root)
            doc2 = _doc(start="2026-09-01T10:30:00Z", every="PT15M", count=4)
            b2 = _binding("bind-v2", doc2)
            journal_p = root / "supersede.sqlite3"
            new_st_p = root / "mat_v2.sqlite3"

            creates_before = store.create_calls
            ledger_bytes_before = ledger_p.read_bytes()

            # AC-01: Must reject reusing old binding id
            with self.assertRaises(URTError) as exc:
                preview_binding_supersede(
                    ledger_path=ledger_p,
                    old_binding_id="bind-v1",
                    new_binding={**b1, "reference": reference_uri(doc2)},
                    new_descriptor=doc2,
                    cutoff_at=_CUTOFF,
                    sink=sink,
                    old_state_path=old_st_p,
                )
            self.assertEqual(exc.exception.code, "binding_id_reuse_forbidden")

            # Valid read-only preview makes ZERO mutations
            plan = preview_binding_supersede(
                ledger_path=ledger_p,
                old_binding_id="bind-v1",
                new_binding=b2,
                new_descriptor=doc2,
                cutoff_at=_CUTOFF,
                sink=sink,
                old_state_path=old_st_p,
            )
            self.assertEqual(ledger_p.read_bytes(), ledger_bytes_before)
            self.assertEqual(store.cancel_log, [])
            self.assertEqual(plan["summary"]["preserve"], 1)  # 10:00
            self.assertEqual(plan["summary"]["reconcile_required"], 1)  # 11:00 running
            self.assertEqual(plan["summary"]["cancel_scheduled"], 2)  # 10:30, 11:30 queued >= cutoff

            old_cursor_before = Materializer(old_st_p).status()["cursor"]
            res = execute_binding_supersede(
                journal_path=journal_p,
                plan=plan,
                ledger_path=ledger_p,
                sink=sink,
                now=_T0,
                old_state_path=old_st_p,
                expected_old_fence=0,
                new_state_path=new_st_p,
            )
            # AC-02 & AC-03: zero additional goals created; old ledger rows/specs preserved; old cursor untouched
            self.assertEqual(store.create_calls, creates_before)
            self.assertEqual(Materializer(old_st_p).status()["cursor"], old_cursor_before)
            self.assertEqual(DeliveryLedger(ledger_p).deliveries("bind-v1")[0]["goal_spec"], rows[0]["goal_spec"])
            self.assertEqual(len(res["cancel_results"]), 2)
            self.assertEqual(len(res["reconciliations"]), 1)
            self.assertEqual(res["reconciliations"][0]["goal_id"], rows[2]["goal_id"])
            self.assertFalse(res["external_effect_retracted"])
            self.assertEqual(Materializer(new_st_p).status()["cursor"], _CUTOFF)

            # AC-03: Idempotent replay makes NO new cancel or create calls
            cancel_calls_before = len(store.cancel_log)
            replay = execute_binding_supersede(
                journal_path=journal_p,
                plan=plan,
                ledger_path=ledger_p,
                sink=sink,
                now=_T0,
                old_state_path=old_st_p,
                new_state_path=new_st_p,
            )
            self.assertTrue(replay["replayed"])
            self.assertEqual(len(store.cancel_log), cancel_calls_before)
            self.assertEqual(store.create_calls, creates_before)

    def test_ac05_tick_vs_supersede_race_and_stale_fence_refusal(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store, sink, ledger_p, old_st_p, doc1, b1, rows = _seed_ledger_with_states(root)
            doc2 = _doc(start="2026-09-01T10:30:00Z")
            b2 = _binding("bind-v2", doc2)
            plan = preview_binding_supersede(
                ledger_path=ledger_p,
                old_binding_id="bind-v1",
                new_binding=b2,
                new_descriptor=doc2,
                cutoff_at=_CUTOFF,
                sink=sink,
                old_state_path=old_st_p,
            )

            # Wrong expected_old_fence must be rejected without retiring old materializer
            with self.assertRaises(URTError) as exc:
                execute_binding_supersede(
                    journal_path=root / "j1.sqlite3",
                    plan=plan,
                    ledger_path=ledger_p,
                    sink=sink,
                    now=_T0,
                    old_state_path=old_st_p,
                    expected_old_fence=99,
                )
            self.assertEqual(exc.exception.code, "stale_supersede_fence")
            self.assertIsNone(Materializer(old_st_p).retirement())

            # Proper execution retires old materializer and invalidates old binding BEFORE tick
            execute_binding_supersede(
                journal_path=root / "j2.sqlite3",
                plan=plan,
                ledger_path=ledger_p,
                sink=sink,
                now=_T0,
                old_state_path=old_st_p,
                expected_old_fence=0,
            )
            with self.assertRaises(URTError) as exc:
                Materializer(old_st_p).tick(
                    now=datetime(2026, 9, 1, 10, 45, tzinfo=timezone.utc),
                    owner="late-worker",
                    ledger=DeliveryLedger(ledger_p),
                    sink=sink,
                )
            self.assertEqual(exc.exception.code, "materializer_retired")

    def test_ac06_fault_injection_recovery_across_every_boundary(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store, sink, ledger_p, old_st_p, doc1, b1, rows = _seed_ledger_with_states(root)
            doc2 = _doc(start="2026-09-01T10:30:00Z")
            b2 = _binding("bind-v2", doc2)
            journal_p = root / "fault_journal.sqlite3"
            new_st_p = root / "mat_v2.sqlite3"
            plan = preview_binding_supersede(
                ledger_path=ledger_p,
                old_binding_id="bind-v1",
                new_binding=b2,
                new_descriptor=doc2,
                cutoff_at=_CUTOFF,
                sink=sink,
                old_state_path=old_st_p,
            )

            for stage in ("after_plan_saved", "after_old_fenced", f"during_cancel:{rows[1]['goal_id']}", "before_new_activation"):
                with self.assertRaises(RuntimeError):
                    execute_binding_supersede(
                        journal_path=journal_p,
                        plan=plan,
                        ledger_path=ledger_p,
                        sink=sink,
                        now=_T0,
                        old_state_path=old_st_p,
                        expected_old_fence=0,
                        new_state_path=new_st_p,
                        fault_hook=lambda s, target=stage: (_ for _ in ()).throw(RuntimeError(s)) if s == target else None,
                    )

            final = execute_binding_supersede(
                journal_path=journal_p,
                plan=plan,
                ledger_path=ledger_p,
                sink=sink,
                now=_T0,
                old_state_path=old_st_p,
                new_state_path=new_st_p,
            )
            self.assertEqual(final["status"], "completed")
            # Every cancel_scheduled goal got cancelled at most once on the target
            cancelled_goals = [c[0] for c in store.cancel_log]
            self.assertEqual(len(cancelled_goals), 2)
            self.assertEqual(len(set(cancelled_goals)), 2)

    def test_ac07_target_drift_and_forward_only_rollback_planning(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store, sink, ledger_p, old_st_p, doc1, b1, rows = _seed_ledger_with_states(root)
            doc2 = _doc(start="2026-09-01T10:30:00Z")
            b2 = _binding("bind-v2", doc2)
            plan = preview_binding_supersede(
                ledger_path=ledger_p,
                old_binding_id="bind-v1",
                new_binding=b2,
                new_descriptor=doc2,
                cutoff_at=_CUTOFF,
                sink=sink,
                old_state_path=old_st_p,
            )

            # Wrong reply goal_id refused
            store.corrupt_reply_goal = rows[1]["goal_id"]
            with self.assertRaises(URTError) as exc:
                execute_binding_supersede(
                    journal_path=root / "bad_reply.sqlite3",
                    plan=plan,
                    ledger_path=ledger_p,
                    sink=sink,
                    now=_T0,
                )
            self.assertEqual(exc.exception.code, "cancel_receipt_mismatch")
            store.corrupt_reply_goal = None

            # Succeeds cleanly
            exec_res = execute_binding_supersede(
                journal_path=root / "ok.sqlite3",
                plan=plan,
                ledger_path=ledger_p,
                sink=sink,
                now=_T0,
                old_state_path=old_st_p,
            )

            # Target generation drift detected BEFORE execution
            store._gen = 2
            drifted_sink = StoreSink(store)
            with self.assertRaises(URTError) as exc:
                preview_binding_supersede(
                    ledger_path=ledger_p,
                    old_binding_id="bind-v1",
                    new_binding=b2,
                    new_descriptor=doc2,
                    cutoff_at=_CUTOFF,
                    sink=drifted_sink,
                )
            self.assertEqual(exc.exception.code, "target_conflict")
            store._gen = 1
            sink_ok = StoreSink(store)

            # Stage b2 and plan forward-only rollback b3; reusing b1 must be refused
            DeliveryLedger(ledger_p).materialize(
                b2,
                doc2,
                sink=sink_ok,
                after=datetime(2026, 9, 1, 10, 25, tzinfo=timezone.utc),
                before=datetime(2026, 9, 1, 10, 45, tzinfo=timezone.utc),
                now=datetime(2026, 9, 1, 10, 28, tzinfo=timezone.utc),
                limit=5,
            )
            with self.assertRaises(URTError) as exc:
                plan_supersede_rollback(
                    ledger_path=ledger_p,
                    current_binding_id="bind-v2",
                    rollback_binding=b1,
                    rollback_descriptor=doc1,
                    cutoff_at="2026-09-01T10:35:00Z",
                    sink=sink_ok,
                    previous_execution=exec_res,
                )
            self.assertEqual(exc.exception.code, "rollback_requires_new_binding_id")

            b3 = _binding("bind-v3-rollback", doc1)
            rb_plan = plan_supersede_rollback(
                ledger_path=ledger_p,
                current_binding_id="bind-v2",
                rollback_binding=b3,
                rollback_descriptor=doc1,
                cutoff_at="2026-09-01T10:35:00Z",
                sink=sink_ok,
                previous_execution=exec_res,
            )
            self.assertEqual(rb_plan["rollback_mode"], "forward_only_supersede")
            self.assertFalse(rb_plan["rewinds_cursor"])
            self.assertFalse(rb_plan["reactivates_cancelled_goals"])
            self.assertEqual(len(rb_plan["carried_reconciliations"]), 1)

    @unittest.skipUnless(AUTODO_SOURCE, "Set AUTODO_SOURCE to run real Autodo Store supersede test")
    def test_real_autodo_store_cli_preview_and_execute(self):
        src_dir = str(Path(AUTODO_SOURCE).expanduser().resolve() / "src")
        if src_dir not in sys.path:
            sys.path.insert(0, src_dir)
        from subactor_autonomy.store import Store

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_p = root / "autodo.db"
            ledger_p = root / "ledger.sqlite3"
            journal_p = root / "journal.sqlite3"
            old_st_p = root / "mat_v1.sqlite3"
            new_st_p = root / "mat_v2.sqlite3"
            store = Store(db_p)
            sink = StoreSink(store)
            doc1 = _doc(start="2026-09-01T10:00:00Z", every="PT30M", count=3)
            b1 = _binding("bind-real-v1", doc1)
            doc2 = _doc(start="2026-09-01T10:30:00Z", every="PT15M", count=3)
            b2 = _binding("bind-real-v2", doc2)

            ledger = DeliveryLedger(ledger_p)
            ledger.materialize(
                b1,
                doc1,
                sink=sink,
                after=datetime(2026, 9, 1, 9, 55, tzinfo=timezone.utc),
                before=datetime(2026, 9, 1, 11, 30, tzinfo=timezone.utc),
                now=datetime(2026, 9, 1, 9, 55, tzinfo=timezone.utc),
                limit=10,
            )
            Materializer(
                old_st_p,
                {
                    "schema": "urt.materializer/v1",
                    "id": "mat-real-v1",
                    "descriptor": doc1,
                    "binding": b1,
                    "target_id": sink.target_id,
                    "start": "2026-09-01T10:00:00Z",
                },
            )

            b2_file = root / "b2.json"
            d2_file = root / "d2.json"
            plan_file = root / "plan.json"
            b2_file.write_text(json.dumps(b2), encoding="utf-8")
            d2_file.write_text(json.dumps(doc2), encoding="utf-8")

            self.assertEqual(
                cli_main([
                    "supersede",
                    "preview",
                    "--ledger",
                    str(ledger_p),
                    "--autodo-db",
                    str(db_p),
                    "--old-binding-id",
                    "bind-real-v1",
                    "--new-binding",
                    str(b2_file),
                    "--new-descriptor",
                    str(d2_file),
                    "--cutoff-at",
                    "2026-09-01T10:30:00Z",
                    "--old-state",
                    str(old_st_p),
                    "--output",
                    str(plan_file),
                ]),
                0,
            )
            plan = json.loads(plan_file.read_text(encoding="utf-8"))
            self.assertEqual(plan["summary"]["cancel_scheduled"], 2)

            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli_main([
                    "supersede",
                    "execute",
                    "--journal",
                    str(journal_p),
                    "--plan",
                    str(plan_file),
                    "--ledger",
                    str(ledger_p),
                    "--autodo-db",
                    str(db_p),
                    "--now",
                    "2026-09-01T10:29:00Z",
                    "--old-state",
                    str(old_st_p),
                    "--expected-old-fence",
                    "0",
                    "--new-state",
                    str(new_st_p),
                ])
            self.assertEqual(rc, 0)
            res = json.loads(buf.getvalue())
            self.assertEqual(res["status"], "completed")
            self.assertEqual(len(res["cancel_results"]), 2)
            self.assertEqual(Materializer(new_st_p).status()["cursor"], "2026-09-01T10:30:00Z")


if __name__ == "__main__":
    unittest.main()
