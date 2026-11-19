"""Qualification tests for CQRS-019 fenced plan-to-materializer handoff, cancellation, and revision replacement."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

from uritime_urt import (
    PlanHandoffController,
    URTError,
    build_plan_handoff_binding,
    build_plan_materializer_config,
)
from uritime_urt.autodo import DeliveryLedger, StoreSink, normalize_binding, plan_goals
from uritime_urt.canonical import digest, reference_uri
from uritime_urt.materializer import Materializer
from uritime_urt.model import normalize
from uritime_urt.timeutil import format_instant

AUTODO_SOURCE = os.environ.get("AUTODO_SOURCE")


def _load_autodo():
    if not AUTODO_SOURCE:
        return None
    src_dir = str(Path(AUTODO_SOURCE).expanduser().resolve() / "src")
    if src_dir not in sys.path:
        sys.path.insert(0, src_dir)
    from subactor_autonomy.store import Store, advance_generation
    from subactor_autonomy.registry import Registry
    from subactor_autonomy.execution import Executor

    return Store, advance_generation, Registry, Executor


class _StubSink:
    def __init__(self, target_id: str = "autodo-store/v1:11111111-1111-4111-8111-111111111111:1") -> None:
        self._target_id = target_id
        self.goals: dict[str, dict] = {}
        self.calls: list[dict] = []
        self.before_create = None

    @property
    def target_id(self) -> str:
        return self._target_id

    def create_goal(self, spec: dict, *, now: datetime) -> dict:
        if callable(self.before_create):
            self.before_create(spec, now)
        self.calls.append(deepcopy(spec))
        goal_id = spec["id"]
        if goal_id not in self.goals:
            self.goals[goal_id] = {
                "id": goal_id,
                "spec": deepcopy(spec),
                "status": "scheduled",
                "revision": 0,
                "reason": "created",
            }
        return deepcopy(self.goals[goal_id])

    def get_goal(self, goal_id: str) -> dict:
        if goal_id not in self.goals:
            raise KeyError(goal_id)
        return deepcopy(self.goals[goal_id])


class Cqrs019PlanHandoffUnitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.base = datetime(2026, 11, 19, 10, 0, tzinfo=timezone.utc)
        self.hourly_doc = {"urt": "1", "kind": "rate", "start": format_instant(self.base), "every": "PT3600S"}
        self.instant_doc = {"urt": "1", "kind": "instant", "at": format_instant(self.base)}
        self.template = {
            "objective": "Run planned workflow safely.",
            "input": {"job": "nightly"},
            "success": {"path": "/result/status", "equals": "succeeded"},
            "allowed_operations": ["math.add"],
            "outputs_expected": [{"name": "summary", "logical_urn": "urn:uritime:outputs:summary", "media_type": "application/json"}],
        }

    def test_backward_compatibility_and_outputs_expected_guards(self):
        doc = normalize(self.instant_doc)
        legacy_binding = {
            "schema": "urt.autodo-binding/v1",
            "id": "legacy-only",
            "reference": reference_uri(doc),
            "window": "PT300S",
            "goal_template": {
                "objective": "Legacy binding check",
                "input": {"a": 1},
                "success": {"path": "/result", "equals": 2},
            },
            "misfire": {"policy": "skip", "grace": "PT30S", "max_catch_up": 2},
        }
        planned = plan_goals(
            legacy_binding,
            doc,
            after=self.base - timedelta(seconds=1),
            before=self.base + timedelta(seconds=1),
            now=self.base,
        )
        self.assertEqual(len(planned), 1)
        self.assertNotIn("idempotency_key", planned[0])
        self.assertEqual(planned[0]["goal_spec"]["input"], {"a": 1})

        sink = _StubSink()
        mat = Materializer(
            self.root / "legacy_mat.db",
            build_plan_materializer_config(
                materializer_id="legacy-mat",
                descriptor=doc,
                binding=legacy_binding,
                target_id=sink.target_id,
                start=format_instant(self.base - timedelta(seconds=1)),
            ),
        )
        self.assertNotIn("retirement", mat.status())

        for bad_out in (
            {"name": "o", "data_urn": "urn:uritime:out:v1"},
            {"name": "o", "content_sha256": "a" * 64},
            {"name": "o", "logical_urn": "urn:uritime:out:v1"},
            {"name": "o", "logical_urn": "urn:sha256:" + ("a" * 64)},
        ):
            bad_tmpl = deepcopy(self.template)
            bad_tmpl["outputs_expected"] = [bad_out]
            with self.subTest(bad_out=bad_out), self.assertRaises(URTError) as caught:
                build_plan_handoff_binding(
                    binding_id="b-bad",
                    document=doc,
                    plan_id="plan-bad",
                    plan_revision=1,
                    owner_generation=1,
                    goal_template=bad_tmpl,
                )
            self.assertEqual(caught.exception.code, "invalid_goal_template")

    def test_ac03_cancellation_across_staging_dispatch_ack_and_url_rejection_boundary(self):
        ledger = DeliveryLedger(self.root / "ledger_ac03.db")
        controller = PlanHandoffController(self.root / "ctrl_ac03.db")
        sink = _StubSink()

        # 1. Cancellation during staging window: zero rows staged or dispatched.
        b_stage = build_plan_handoff_binding(
            binding_id="b-stage",
            document=self.instant_doc,
            plan_id="plan-stage",
            plan_revision=1,
            owner_generation=1,
            goal_template=self.template,
            recipient_capabilities={"remote_fencing_supported": False, "remote_cancel_supported": False},
        )
        m_stage = Materializer(
            self.root / "m_stage.db",
            build_plan_materializer_config(
                materializer_id="plan-stage-rev-1",
                descriptor=self.instant_doc,
                binding=b_stage,
                target_id=sink.target_id,
                start=format_instant(self.base),
                lookahead_seconds=60,
            ),
        )
        controller.register_revision(
            plan_id="plan-stage",
            revision=1,
            owner_generation=1,
            binding_id="b-stage",
            materializer=m_stage,
            now=self.base,
        )
        ctrl_res = controller.cancel_plan(
            plan_id="plan-stage",
            ledger=ledger,
            materializer=m_stage,
            reason="cancelled_in_staging",
            now=self.base,
            owner="planner-ctrl",
        )
        self.assertEqual(ctrl_res["binding_control"]["mode"], "cancelled")
        with self.assertRaises(URTError) as c1:
            controller.tick_plan(
                plan_id="plan-stage",
                revision=1,
                owner_generation=1,
                materializer=m_stage,
                ledger=ledger,
                sink=sink,
                now=self.base + timedelta(seconds=5),
                owner="worker-1",
            )
        self.assertEqual(c1.exception.code, "plan_cancelled")
        with self.assertRaises(URTError) as c2:
            ledger.materialize(
                b_stage,
                self.instant_doc,
                after=self.base - timedelta(seconds=1),
                before=self.base + timedelta(seconds=1),
                now=self.base,
                sink=sink,
            )
        self.assertEqual(c2.exception.code, "binding_invalidated")
        self.assertEqual(len(sink.calls), 0)

        # 2. Cancellation during dispatch window (mid-batch between occurrence #1 and #2).
        b_disp = build_plan_handoff_binding(
            binding_id="b-disp",
            document=self.hourly_doc,
            plan_id="plan-disp",
            plan_revision=1,
            owner_generation=1,
            goal_template=self.template,
            recipient_capabilities={"remote_fencing_supported": False, "remote_cancel_supported": False},
        )
        m_disp = Materializer(
            self.root / "m_disp.db",
            build_plan_materializer_config(
                materializer_id="plan-disp-rev-1",
                descriptor=self.hourly_doc,
                binding=b_disp,
                target_id=sink.target_id,
                start=format_instant(self.base),
                batch_seconds=7200,
                lookahead_seconds=7200,
            ),
        )
        controller.register_revision(
            plan_id="plan-disp",
            revision=1,
            owner_generation=1,
            binding_id="b-disp",
            materializer=m_disp,
            now=self.base,
        )

        # Cancel as soon as 1st goal is created during pre_create/dispatch hook on 2nd occurrence.
        def cancel_after_first(ctx: dict) -> None:
            if ctx.get("stage") == "dispatch" and len(sink.calls) >= 1:
                ledger.invalidate_binding(
                    "b-disp",
                    reason="cancelled_mid_batch",
                    now=self.base + timedelta(seconds=10),
                )

        with self.assertRaises(URTError) as c_mid:
            controller.tick_plan(
                plan_id="plan-disp",
                revision=1,
                owner_generation=1,
                materializer=m_disp,
                ledger=ledger,
                sink=sink,
                now=self.base + timedelta(seconds=10),
                owner="worker-disp",
                extra_fence_check=cancel_after_first,
            )
        self.assertEqual(c_mid.exception.code, "binding_invalidated")
        self.assertEqual(len(sink.calls), 1)
        rows = ledger.deliveries("b-disp")
        self.assertEqual(rows[0]["status"], "acknowledged")
        self.assertEqual(rows[1]["status"], "not_submitted")
        self.assertEqual(rows[1]["decision"], "cancelled")

        # Claiming URL rejection without remote_fencing_supported fails closed; works ONLY with verified proof.
        with self.assertRaises(URTError) as c_url:
            ledger.invalidate_binding(
                "b-disp",
                reason="attempt_false_url_claim",
                now=self.base,
                claim_url_rejection=True,
            )
        self.assertEqual(c_url.exception.code, "unsupported_remote_fencing")
        non_fenced_ctrl = ledger.binding_control("b-disp")
        self.assertEqual(non_fenced_ctrl["in_flight_deliveries"][0]["url_rejection_declared"], False)
        self.assertEqual(non_fenced_ctrl["in_flight_deliveries"][0]["disposition"], "explicit_readback_reconcile_required")

        # Now test recipient with remote_fencing_supported=True + remote_fence_verifier.
        b_rem = build_plan_handoff_binding(
            binding_id="b-rem",
            document=self.instant_doc,
            plan_id="plan-rem",
            plan_revision=1,
            owner_generation=1,
            goal_template=self.template,
            recipient_capabilities={
                "remote_fencing_supported": True,
                "remote_cancel_supported": True,
                "fencing_protocol": "generation-header/v1",
            },
        )
        m_rem = Materializer(
            self.root / "m_rem.db",
            build_plan_materializer_config(
                materializer_id="plan-rem-rev-1",
                descriptor=self.instant_doc,
                binding=b_rem,
                target_id=sink.target_id,
                start=format_instant(self.base),
                lookahead_seconds=60,
            ),
        )
        controller.register_revision(
            plan_id="plan-rem",
            revision=1,
            owner_generation=1,
            binding_id="b-rem",
            materializer=m_rem,
            now=self.base,
        )
        controller.tick_plan(
            plan_id="plan-rem",
            revision=1,
            owner_generation=1,
            materializer=m_rem,
            ledger=ledger,
            sink=sink,
            now=self.base + timedelta(seconds=10),
            owner="worker-rem",
        )
        rem_cancel = controller.cancel_plan(
            plan_id="plan-rem",
            ledger=ledger,
            materializer=m_rem,
            reason="remote_fenced_cancel",
            now=self.base + timedelta(minutes=3),
            owner="ctrl-rem",
            claim_url_rejection=True,
            remote_fence_verifier=lambda row: {"fenced": True, "goal_id": row["goal_id"], "protocol": "generation-header/v1"},
        )
        in_flight_rem = rem_cancel["binding_control"]["in_flight_deliveries"][0]
        self.assertTrue(in_flight_rem["url_rejection_declared"])
        self.assertEqual(in_flight_rem["disposition"], "remote_fenced")

    def test_ac05_revision_replacement_fences_in_flight_worker_and_preserves_old_config_and_cursor(self):
        ledger = DeliveryLedger(self.root / "ledger_ac05.db")
        controller = PlanHandoffController(self.root / "ctrl_ac05.db")
        sink = _StubSink()
        b1 = build_plan_handoff_binding(
            binding_id="b-rev-1",
            document=self.hourly_doc,
            plan_id="plan-rep",
            plan_revision=1,
            owner_generation=1,
            goal_template=self.template,
        )
        m1_path = self.root / "m_rev1.db"
        m1 = Materializer(
            m1_path,
            build_plan_materializer_config(
                materializer_id="plan-rep-rev-1",
                descriptor=self.hourly_doc,
                binding=b1,
                target_id=sink.target_id,
                start=format_instant(self.base),
                batch_seconds=3600,
                lookahead_seconds=3600,
            ),
        )
        controller.register_revision(
            plan_id="plan-rep",
            revision=1,
            owner_generation=1,
            binding_id="b-rev-1",
            materializer=m1,
            now=self.base,
        )
        # Advance rev 1 by 1 hour.
        res1 = controller.tick_plan(
            plan_id="plan-rep",
            revision=1,
            owner_generation=1,
            materializer=m1,
            ledger=ledger,
            sink=sink,
            now=self.base + timedelta(seconds=5),
            owner="w-rev1",
            max_batches=1,
        )
        self.assertEqual(res1["completed_batches"], 1)
        m1_status_before = m1.status()

        # While m1 runs a new batch, replace_plan_revision retires m1 before sink.create_goal executes!
        b2 = build_plan_handoff_binding(
            binding_id="b-rev-2",
            document=self.hourly_doc,
            plan_id="plan-rep",
            plan_revision=2,
            owner_generation=2,
            goal_template={**self.template, "input": {"job": "nightly-v2"}},
        )
        m2_holder: list[Materializer] = []

        def retire_in_flight(ctx: dict) -> None:
            if ctx.get("stage") == "pre_create" and not m2_holder:
                m2_new, _rep = controller.replace_plan_revision(
                    plan_id="plan-rep",
                    old_materializer=m1,
                    new_revision=2,
                    new_owner_generation=2,
                    new_binding=b2,
                    new_descriptor=self.hourly_doc,
                    new_materializer_path=self.root / "m_rev2.db",
                    target_id=sink.target_id,
                    ledger=ledger,
                    reason="superseded_by_revision_2",
                    now=self.base + timedelta(hours=1, seconds=5),
                    owner="ctrl-rep",
                    batch_seconds=3600,
                    lookahead_seconds=3600,
                )
                m2_holder.append(m2_new)

        with self.assertRaises(URTError) as fenced_err:
            m1.tick(
                now=self.base + timedelta(hours=1, seconds=5),
                owner="stale-worker",
                ledger=ledger,
                sink=sink,
                fence_check=retire_in_flight,
            )
        self.assertEqual(fenced_err.exception.code, "materializer_lease_lost")
        self.assertEqual(len(sink.calls), 1)

        # Restart/reopen m1 from disk: immutable config, config_digest, and cursor are completely preserved.
        reopened_m1 = Materializer(m1_path)
        self.assertEqual(reopened_m1.config, m1.config)
        self.assertEqual(reopened_m1.status()["config_digest"], m1_status_before["config_digest"])
        self.assertEqual(reopened_m1.status()["cursor"], m1_status_before["cursor"])
        self.assertIsNotNone(reopened_m1.status()["retirement"])
        self.assertEqual(reopened_m1.status()["retirement"]["next_plan_revision"], 2)

        with self.assertRaises(URTError) as retired_err:
            reopened_m1.tick(now=self.base + timedelta(hours=2), owner="late-worker", ledger=ledger, sink=sink)
        self.assertEqual(retired_err.exception.code, "materializer_retired")
        with self.assertRaises(URTError) as stale_ctrl_err:
            controller.assert_fenced_active(plan_id="plan-rep", revision=1, owner_generation=1)
        self.assertIn(stale_ctrl_err.exception.code, {"plan_superseded", "generation_fenced"})

        m2 = m2_holder[0]
        res2 = controller.tick_plan(
            plan_id="plan-rep",
            revision=2,
            owner_generation=2,
            materializer=m2,
            ledger=ledger,
            sink=sink,
            now=self.base + timedelta(hours=1, seconds=10),
            owner="w-rev2",
            max_batches=1,
        )
        self.assertEqual(res2["completed_batches"], 1)
        self.assertEqual(len(sink.calls), 2)
        self.assertEqual(sink.calls[-1]["ownership"]["accepted_plan_revision"], 2)
        self.assertEqual(sink.calls[-1]["ownership"]["owner_generation"], 2)


@unittest.skipUnless(AUTODO_SOURCE, "Set AUTODO_SOURCE to run real Autodo Store CQRS-019 qualification")
class Cqrs019RealAutodoTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        Store, advance_generation, Registry, Executor = _load_autodo()
        self.Store = Store
        self.advance_generation = advance_generation
        self.Registry = Registry
        self.Executor = Executor
        self.base = datetime(2026, 11, 19, 12, 0, tzinfo=timezone.utc)
        self.doc = {"urt": "1", "kind": "instant", "at": format_instant(self.base)}
        self.pin_sha = hashlib.sha256(b'{"v":1}').hexdigest()
        self.binding = build_plan_handoff_binding(
            binding_id="real-plan-handoff-v1",
            document=self.doc,
            plan_id="plan:real:nightly",
            plan_revision=1,
            owner_generation=1,
            run_id="run:real:nightly",
            proposal_id="prop:real:1",
            pinned_inputs=[
                {
                    "name": "dataset",
                    "urn": "urn:uritime:dataset:real:v1",
                    "logical_urn": "urn:uritime:dataset:real",
                    "media_type": "application/json",
                    "size_bytes": 7,
                    "content_sha256": self.pin_sha,
                    "inject_into": "payload",
                }
            ],
            recipient_capabilities={"remote_fencing_supported": False, "remote_cancel_supported": False},
            goal_template={
                "objective": "Execute real pinned Autodo handoff.",
                "input": {"task": "verify"},
                "success": {"path": "/result/status", "equals": "succeeded"},
                "allowed_operations": ["math.add"],
                "outputs_expected": [
                    {"name": "report", "logical_urn": "urn:uritime:autodo:report", "media_type": "application/json"}
                ],
            },
        )

    def test_ac01_ac02_ac04_real_autodo_idempotency_fencing_and_reconcile_recovery(self):
        db_path = self.root / "autodo_real.db"
        store = self.Store(db_path)
        sink = StoreSink(store)
        ledger = DeliveryLedger(self.root / "ledger_real.db")
        controller = PlanHandoffController(self.root / "ctrl_real.db")
        mat_path = self.root / "mat_real.db"
        mat = Materializer(
            mat_path,
            build_plan_materializer_config(
                materializer_id="plan-real-rev-1",
                descriptor=self.doc,
                binding=self.binding,
                target_id=sink.target_id,
                start=format_instant(self.base - timedelta(seconds=1)),
                lookahead_seconds=120,
            ),
        )
        controller.register_revision(
            plan_id="plan:real:nightly",
            revision=1,
            owner_generation=1,
            binding_id=self.binding["id"],
            materializer=mat,
            now=self.base,
        )

        # AC-01: Repeat handoffs across lost reply & restart produce exactly 1 Goal in Autodo Store.
        class _LostReplySink(StoreSink):
            def __init__(self, inner_store):
                super().__init__(inner_store)
                self._failed_once = False

            def create_goal(self, spec: dict, *, now: datetime) -> dict:
                res = super().create_goal(spec, now=now)
                if not self._failed_once:
                    self._failed_once = True
                    raise OSError("Simulated network drop after Autodo SQLite commit")
                return res

        lost_sink = _LostReplySink(store)
        with self.assertRaises(URTError) as dropped:
            controller.tick_plan(
                plan_id="plan:real:nightly",
                revision=1,
                owner_generation=1,
                materializer=mat,
                ledger=ledger,
                sink=lost_sink,
                now=self.base + timedelta(seconds=5),
                owner="worker-a",
            )
        self.assertEqual(dropped.exception.code, "delivery_unconfirmed")

        # Cancel while delivery is unconfirmed with remote_fencing_supported=False, then recover via readback.
        cancel_res = controller.cancel_plan(
            plan_id="plan:real:nightly",
            ledger=ledger,
            materializer=mat,
            reason="operator_cancelled_after_timeout",
            now=self.base + timedelta(seconds=10),
            owner="operator",
            claim_url_rejection=False,
        )
        self.assertEqual(cancel_res["binding_control"]["in_flight_deliveries"][0]["status"], "unconfirmed")
        self.assertEqual(
            cancel_res["binding_control"]["in_flight_deliveries"][0]["disposition"],
            "explicit_readback_reconcile_required",
        )
        reconcile_res = controller.reconcile_in_flight_deliveries(
            binding_id=self.binding["id"],
            ledger=ledger,
            sink=sink,
        )
        self.assertEqual(reconcile_res["recovered"], 1)
        self.assertEqual(reconcile_res["acknowledged"], 1)

        goals = store.goals()
        self.assertEqual(len(goals), 1)
        g = goals[0]
        self.assertEqual(g["ownership"]["mode"], "integrated")
        self.assertEqual(g["ownership"]["plan_owner"], "uritime")
        self.assertEqual(g["ownership"]["execution_owner"], "autodo")
        self.assertEqual(g["ownership"]["accepted_plan_revision"], 1)
        self.assertEqual(g["data_binding"]["pinned_inputs"][0]["data_urn"], "urn:uritime:dataset:real:v1")
        self.assertEqual(g["outputs_expected"][0]["name"], "report")
        self.assertIn("handoff_idempotency_key", g["input"])

        # AC-02: Swapping Store UUID or advancing generation raises target_conflict with 0 writes to foreign DB.
        other_store = self.Store(self.root / "other_autodo.db")
        with self.assertRaises(URTError) as uuid_conflict:
            ledger.deliveries(self.binding["id"])  # baseline still intact
            controller.reconcile_in_flight_deliveries(
                binding_id=self.binding["id"],
                ledger=ledger,
                sink=StoreSink(other_store),
            )
        self.assertEqual(uuid_conflict.exception.code, "target_conflict")
        self.assertEqual(other_store.goals(), [])

        ident_before = store.identity()
        self.advance_generation(
            db_path,
            expected_uuid=ident_before["database_uuid"],
            expected_generation=ident_before["generation"],
        )
        with self.assertRaises(URTError) as gen_conflict:
            sink.get_goal(g["id"])
        self.assertEqual(gen_conflict.exception.code, "target_conflict")

        # AC-02: Stale owner_generation rejected by StoreSink -> URTError('generation_fenced').
        gen2_store = self.Store(self.root / "gen_fence.db")
        b_gen2 = build_plan_handoff_binding(
            binding_id="b-gen2",
            document=self.doc,
            plan_id="plan:gen:test",
            plan_revision=2,
            owner_generation=2,
            run_id="run:gen:shared",
            goal_template=self.template if hasattr(self, "template") else {
                "objective": "Higher generation goal",
                "input": {},
                "success": {"path": "/result", "equals": 2},
            },
        )
        ledger_g = DeliveryLedger(self.root / "ledger_gen.db")
        ledger_g.materialize(
            b_gen2,
            self.doc,
            after=self.base - timedelta(seconds=1),
            before=self.base + timedelta(seconds=1),
            now=self.base,
            sink=StoreSink(gen2_store),
        )
        doc_occ2 = {"urt": "1", "kind": "instant", "at": format_instant(self.base + timedelta(minutes=5))}
        b_gen1_stale = build_plan_handoff_binding(
            binding_id="b-gen1-stale",
            document=doc_occ2,
            plan_id="plan:gen:test",
            plan_revision=1,
            owner_generation=1,
            run_id="run:gen:shared",
            goal_template={
                "objective": "Stale generation goal",
                "input": {},
                "success": {"path": "/result", "equals": 2},
            },
        )
        with self.assertRaises(URTError) as gf_err:
            ledger_g.materialize(
                b_gen1_stale,
                doc_occ2,
                after=self.base + timedelta(minutes=4),
                before=self.base + timedelta(minutes=6),
                now=self.base,
                sink=StoreSink(gen2_store),
            )
        self.assertEqual(gf_err.exception.code, "generation_fenced")


if __name__ == "__main__":
    unittest.main()
