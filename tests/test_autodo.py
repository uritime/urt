from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from uritime_urt.autodo import DeliveryLedger, normalize_binding, plan_goals, preflight_autodo_store
from uritime_urt.canonical import reference_uri
from uritime_urt.errors import URTError
from uritime_urt.model import normalize
from uritime_urt.timeutil import format_instant


BASE = datetime(2026, 11, 18, 12, tzinfo=timezone.utc)


def at(seconds=0):
    return BASE + timedelta(seconds=seconds)


def instant(seconds=0):
    return {"urt": "1", "kind": "instant", "at": format_instant(at(seconds))}


def rate(count=3):
    return {"urt": "1", "kind": "rate", "start": format_instant(BASE), "every": "PT10S", "count": count}


def binding(document, *, policy="skip", grace="PT30S", catch_up=10, window="PT300S"):
    result = {"schema": "urt.autodo-binding/v1", "id": "orders-daily-v1",
              "reference": reference_uri(normalize(document)),
              "goal_template": {"objective": "Przelicz zamówienie i potwierdź wynik.",
                                "input": {"amount": 100.0, "rate": 1.25},
                                "success": {"path": "/result", "equals": 125}},
              "misfire": {"policy": policy, "grace": grace, "max_catch_up": catch_up}}
    if window is not None:
        result["window"] = window
    return result


def params(now=0, **extra):
    return {"after": at(-1), "before": at(100), "now": at(now), **extra}


class IdempotentSink:
    def __init__(self, *, lose_reply=False, fail=False, bad_receipt=False, target_id="fixture:autodo-target"):
        self.goals = {}
        self.calls = 0
        self.reads = 0
        self.target_id = target_id
        self.lose_reply, self.fail, self.bad_receipt = lose_reply, fail, bad_receipt
        self.lock = threading.Lock()

    def create_goal(self, spec, *, now):
        with self.lock:
            self.calls += 1
            if self.fail:
                raise OSError("fixture offline before commit")
            if spec["id"] in self.goals:
                self_check = json.dumps(self.goals[spec["id"]]["spec"], sort_keys=True)
                if self_check != json.dumps(spec, sort_keys=True):
                    raise ValueError("different immutable spec")
            else:
                self.goals[spec["id"]] = {"id": spec["id"], "spec": deepcopy(spec),
                                           "status": "scheduled", "revision": 0, "reason": "created"}
            if self.lose_reply:
                self.lose_reply = False
                raise OSError("fixture reply lost after commit")
            receipt = deepcopy(self.goals[spec["id"]])
            if self.bad_receipt:
                receipt["spec"]["objective"] = "Wrong target specification"
            return receipt

    def get_goal(self, goal_id):
        with self.lock:
            self.reads += 1
            return deepcopy(self.goals[goal_id])


class PlanningTests(unittest.TestCase):
    def assert_code(self, code, call):
        with self.assertRaises(URTError) as caught:
            call()
        self.assertEqual(code, caught.exception.code)

    def test_instant_one_shot_unicode_float_and_public_fields(self):
        doc = instant(); b = binding(doc); original = deepcopy(b)
        row = plan_goals(b, doc, **params())[0]
        spec = row["goal_spec"]
        self.assertEqual("submit", row["decision"])
        self.assertEqual(format_instant(BASE), spec["not_before"])
        self.assertEqual(format_instant(at(300)), spec["deadline"])
        self.assertEqual(1, spec["max_runs"])
        self.assertNotIn("repeat_seconds", spec); self.assertNotIn("start_at", spec)
        self.assertNotIn("urt", spec["input"])
        self.assertIn("zamówienie", spec["objective"])
        self.assertEqual(1.25, spec["input"]["rate"])
        self.assertIs(type(spec["input"]["amount"]), int)
        self.assertEqual(original, b)
        self.assertRegex(row["goal_id"], r"^urt-[0-9a-f]{64}$")

    def test_normalize_binding_needs_no_clock_or_resolved_anchor(self):
        doc = {"urt": "1", "kind": "relative", "anchor": "urn:example:not-observed-yet", "offset": "PT10S"}
        value = binding(doc, window="PT5M")
        normalized = normalize_binding(value, doc)
        self.assertEqual("PT300S", normalized["window"])
        self.assertIs(type(normalized["goal_template"]["input"]["amount"]), int)
        self.assertEqual(100.0, value["goal_template"]["input"]["amount"])

    def test_interval_uses_own_half_open_end(self):
        doc = {"urt": "1", "kind": "interval", "start": format_instant(BASE), "end": format_instant(at(20))}
        b = binding(doc, window=None)
        before = plan_goals(b, doc, **params(19))[0]
        exact = plan_goals(b, doc, **params(20))[0]
        self.assertEqual("submit", before["decision"])
        self.assertEqual("expired", exact["decision"])
        self.assertIsNone(exact["goal_spec"])
        self.assertEqual(before["goal_id"], exact["goal_id"])
        self.assert_code("invalid_window", lambda: plan_goals(binding(doc), doc, **params()))

    def test_grace_is_inclusive_and_future_is_submitted(self):
        doc = instant(); b = binding(doc)
        self.assertEqual("submit", plan_goals(b, doc, **params(-1))[0]["decision"])
        self.assertEqual("submit", plan_goals(b, doc, **params(30))[0]["decision"])
        self.assertEqual("skipped", plan_goals(b, doc, **params(31))[0]["decision"])

    def test_catch_up_never_reopens_expired_window(self):
        doc = rate(); b = binding(doc, policy="catch_up", window="PT15S", grace="PT0S")
        rows = plan_goals(b, doc, **params(21))
        self.assertEqual(["expired", "submit", "submit"], [r["decision"] for r in rows])
        self.assertEqual(format_instant(at(10)), rows[1]["goal_spec"]["not_before"])
        self.assertEqual(format_instant(at(25)), rows[1]["goal_spec"]["deadline"])

    def test_catch_up_overflow_returns_no_partial_plan(self):
        doc = rate(); b = binding(doc, policy="catch_up", grace="PT0S", catch_up=2)
        self.assert_code("catch_up_limit", lambda: plan_goals(b, doc, **params(50)))

    def test_coalesce_retains_latest_valid_late_occurrence(self):
        doc = rate(); b = binding(doc, policy="coalesce", grace="PT0S")
        rows = plan_goals(b, doc, **params(50))
        self.assertEqual(["coalesced", "coalesced", "submit"], [r["decision"] for r in rows])
        self.assertEqual(format_instant(at(20)), rows[-1]["goal_spec"]["not_before"])
        self.assertTrue(all(r["goal_spec"] is None for r in rows[:-1]))

    def test_partitioned_horizons_preserve_identity(self):
        doc = rate(); b = binding(doc)
        all_rows = plan_goals(b, doc, **params())
        pieces = plan_goals(b, doc, **params(before=at(10))) + plan_goals(b, doc, **params(after=at(10)))
        self.assertEqual(all_rows, pieces)

    def test_reference_must_match_descriptor(self):
        b = binding(instant())
        self.assert_code("reference_mismatch", lambda: plan_goals(b, instant(1), **params()))

    def test_template_disallows_owned_fields_and_invalid_contracts(self):
        doc = instant()
        for mutation in ({"id": "x"}, {"start_at": 0}, {"not_before": "x"}, {"deadline": "x"},
                         {"repeat_seconds": 3}, {"max_runs": 2}, {"max_steps": True},
                         {"success": {"path": "invalid", "equals": 1}}, {"input": []},
                         {"require_independent_tests": True}):
            with self.subTest(mutation=mutation):
                b = binding(doc); b["goal_template"].update(mutation)
                self.assert_code("invalid_goal_template", lambda: plan_goals(b, doc, **params()))

    def test_window_and_datetime_precision_refusals(self):
        doc = instant()
        self.assert_code("invalid_window", lambda: plan_goals(binding(doc, window=None), doc, **params()))
        self.assert_code("invalid_duration", lambda: plan_goals(binding(doc, window="PT0.5S"), doc, **params()))
        bad = {"urt": "1", "kind": "instant", "at": "2026-11-18T12:00:00.0000001Z"}
        with self.assertRaises(URTError):
            binding(bad)
        far = {"urt": "1", "kind": "instant", "at": "3000-01-01T00:00:00.000001Z"}
        self.assert_code("target_precision", lambda: plan_goals(binding(far), far,
                         after=datetime(2999, 1, 1, tzinfo=timezone.utc), before=datetime(3001, 1, 1, tzinfo=timezone.utc),
                         now=datetime(2999, 1, 1, tzinfo=timezone.utc)))

    def test_invalid_bounds_and_nonfinite_json(self):
        doc = instant(); b = binding(doc)
        for field, value in (("limit", True), ("limit", 10001), ("max_scan", 1000001)):
            self.assert_code("invalid_budget", lambda: plan_goals(b, doc, **params(**{field: value})))
        b["goal_template"]["input"]["bad"] = float("inf")
        with self.assertRaises(URTError):
            plan_goals(b, doc, **params())


class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "deliveries.db"
        self.ledger = DeliveryLedger(self.path)
        self.doc = instant(); self.binding = binding(self.doc)

    def tearDown(self):
        self.tmp.cleanup()

    def deliver(self, sink, **changes):
        return self.ledger.materialize(self.binding, self.doc, sink=sink, **params(**changes))

    def test_replay_and_restart_acknowledge_without_new_create(self):
        sink = IdempotentSink()
        first = self.deliver(sink)
        self.ledger = DeliveryLedger(self.path)
        second = self.deliver(sink)
        self.assertEqual(1, first["submitted"])
        self.assertEqual(0, second["submitted"])
        self.assertEqual(1, second["replayed"])
        self.assertEqual(1, sink.calls)
        self.assertEqual("acknowledged", second["deliveries"][0]["status"])
        self.assertEqual("scheduled", second["deliveries"][0]["receipt"]["status"])

    def test_delivery_snapshot_is_bounded_unique_and_preserves_requested_order(self):
        self.doc = rate(2); self.binding = binding(self.doc)
        rows = self.deliver(IdempotentSink())["deliveries"]
        ids = [r["goal_id"] for r in rows]
        snapshot = self.ledger.delivery_snapshot([ids[1], "missing-goal", ids[0]])
        self.assertEqual([ids[1], ids[0]], [r["goal_id"] for r in snapshot])
        self.assertEqual([], self.ledger.delivery_snapshot([]))
        for values in ([ids[0], ids[0]], [None], [["nested"]], ["bad id"], ["x" + str(i) for i in range(10001)]):
            with self.subTest(values_count=len(values)), self.assertRaises(URTError) as caught:
                self.ledger.delivery_snapshot(values)
            self.assertEqual("invalid_goal_ids", caught.exception.code)

    def test_delivery_snapshot_chunks_share_one_read_snapshot(self):
        self.doc = rate(2); self.binding = binding(self.doc)
        rows = self.deliver(IdempotentSink())["deliveries"]
        ids = [r["goal_id"] for r in rows]
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("PRAGMA journal_mode=WAL")
        original = self.ledger._connection
        sizes = []
        path = self.path

        @contextmanager
        def interleave_writer():
            with original() as db:
                class Proxy:
                    def execute(inner, sql, values):
                        sizes.append(len(values))
                        if len(sizes) == 2:
                            with closing(sqlite3.connect(path)) as writer, writer:
                                writer.execute("UPDATE bindings SET target_id='fixture:changed-after-snapshot'")
                        return db.execute(sql, values)
                yield Proxy()

        query = [ids[0], *["missing-" + str(i) for i in range(499)], ids[1]]
        with patch.object(self.ledger, "_connection", interleave_writer):
            snapshot = self.ledger.delivery_snapshot(query)
        self.assertEqual([500, 1], sizes)
        self.assertEqual([ids[0], ids[1]], [r["goal_id"] for r in snapshot])
        self.assertEqual({"fixture:autodo-target"}, {r["target_id"] for r in snapshot})
        self.assertEqual({"fixture:changed-after-snapshot"}, {r["target_id"] for r in self.ledger.deliveries()})

    def test_verified_snapshot_requires_exact_binding_even_with_empty_requested_ids(self):
        sink = IdempotentSink()
        self.assertIsNone(self.ledger.verified_delivery_snapshot(
            self.binding, self.doc, target_id=sink.target_id, goal_ids=[]))
        rows = self.deliver(sink)["deliveries"]
        ids = [row["goal_id"] for row in rows]
        self.assertEqual(rows, self.ledger.verified_delivery_snapshot(
            self.binding, self.doc, target_id=sink.target_id, goal_ids=ids))
        self.assertEqual([], self.ledger.verified_delivery_snapshot(
            self.binding, self.doc, target_id=sink.target_id, goal_ids=[]))
        changed = deepcopy(self.binding); changed["goal_template"]["input"]["amount"] = 999
        before = self.path.read_bytes()
        for query in (ids, []):
            with self.subTest(query=query), self.assertRaises(URTError) as caught:
                self.ledger.verified_delivery_snapshot(changed, self.doc, target_id=sink.target_id, goal_ids=query)
            self.assertEqual("binding_conflict", caught.exception.code)
        with self.assertRaises(URTError) as caught:
            self.ledger.verified_delivery_snapshot(self.binding, self.doc, target_id="fixture:foreign", goal_ids=[])
        self.assertEqual("target_conflict", caught.exception.code)
        self.assertEqual(before, self.path.read_bytes())

    def test_verified_snapshot_checks_anchor_and_rejects_other_binding_rows(self):
        sink = IdempotentSink()
        first = self.deliver(sink)["deliveries"][0]
        relative = {"urt": "1", "kind": "relative", "anchor": "urn:example:fixed-event", "offset": "PT0S"}
        current_binding = binding(relative); current_binding["id"] = "another-binding"
        anchors = {relative["anchor"]: format_instant(BASE)}
        self.ledger.materialize(current_binding, relative, sink=sink, anchors=anchors, **params())
        before = self.path.read_bytes()
        with self.assertRaises(URTError) as caught:
            self.ledger.verified_delivery_snapshot(current_binding, relative, target_id=sink.target_id,
                goal_ids=[], anchors={relative["anchor"]: format_instant(at(1))})
        self.assertEqual("anchor_conflict", caught.exception.code)
        with self.assertRaises(URTError) as caught:
            self.ledger.verified_delivery_snapshot(current_binding, relative, target_id=sink.target_id,
                goal_ids=[first["goal_id"]], anchors=anchors)
        self.assertEqual("binding_conflict", caught.exception.code)
        self.assertEqual(before, self.path.read_bytes())

    def test_lost_ack_readback_recovers_same_goal_after_deadline(self):
        sink = IdempotentSink(lose_reply=True)
        with self.assertRaises(URTError) as caught:
            self.deliver(sink)
        self.assertEqual("delivery_unconfirmed", caught.exception.code)
        self.assertEqual("unconfirmed", self.ledger.deliveries()[0]["status"])
        self.ledger = DeliveryLedger(self.path)
        report = self.deliver(sink, now=301)
        self.assertEqual(1, report["recovered"])
        self.assertEqual(1, len(sink.goals)); self.assertEqual(1, sink.calls)

    def test_lost_ack_without_readback_retries_identical_frozen_spec(self):
        real = IdempotentSink(lose_reply=True)
        sink = SimpleNamespace(create_goal=real.create_goal, target_id=real.target_id)
        with self.assertRaises(URTError):
            self.deliver(sink)
        self.binding["goal_template"]["input"]["amount"] = 100
        self.ledger = DeliveryLedger(self.path)
        report = self.deliver(sink, now=1)
        self.assertEqual(1, report["submitted"])
        self.assertEqual(2, real.calls); self.assertEqual(1, len(real.goals))
        self.assertIs(type(report["deliveries"][0]["goal_spec"]["input"]["amount"]), int)

    def test_expired_unconfirmed_without_readback_never_creates_again(self):
        real = IdempotentSink(lose_reply=True); sink = SimpleNamespace(create_goal=real.create_goal, target_id=real.target_id)
        with self.assertRaises(URTError): self.deliver(sink)
        with self.assertRaises(URTError) as caught: self.deliver(sink, now=300)
        self.assertEqual("delivery_unconfirmed", caught.exception.code)
        self.assertEqual(1, real.calls)

    def test_changed_binding_refused_before_sink(self):
        sink = IdempotentSink(); self.deliver(sink)
        self.binding["goal_template"]["objective"] = "Changed business meaning"
        with self.assertRaises(URTError) as caught: self.deliver(sink)
        self.assertEqual("binding_conflict", caught.exception.code)
        self.assertEqual(1, sink.calls)

    def test_acknowledged_binding_cannot_silently_switch_target(self):
        first = IdempotentSink(target_id="fixture:target-a")
        report = self.deliver(first)
        other = IdempotentSink(target_id="fixture:target-b")
        self.ledger = DeliveryLedger(self.path)
        with self.assertRaises(URTError) as caught:
            self.deliver(other)
        self.assertEqual("target_conflict", caught.exception.code)
        self.assertEqual(0, other.calls); self.assertEqual(0, other.reads)
        self.assertEqual(first.target_id, report["target_id"])
        self.assertEqual(first.target_id, report["deliveries"][0]["target_id"])
        self.assertEqual(first.target_id, report["deliveries"][0]["receipt"]["target_id"])

    def test_target_is_pinned_before_first_uncertain_create(self):
        first = IdempotentSink(target_id="fixture:target-a", lose_reply=True)
        with self.assertRaises(URTError):
            self.deliver(first)
        other = IdempotentSink(target_id="fixture:target-b")
        with self.assertRaises(URTError) as caught:
            self.deliver(other)
        self.assertEqual("target_conflict", caught.exception.code)
        self.assertEqual(0, other.calls); self.assertEqual(0, other.reads)
        self.assertEqual(1, self.deliver(first)["recovered"])

    def test_target_is_pinned_even_for_empty_horizon(self):
        first = IdempotentSink(target_id="fixture:target-a")
        self.deliver(first, after=at(1), before=at(2))
        other = IdempotentSink(target_id="fixture:target-b")
        with self.assertRaises(URTError) as caught:
            self.deliver(other)
        self.assertEqual("target_conflict", caught.exception.code)
        self.assertEqual(0, other.calls)

    def test_generic_sink_requires_explicit_stable_target(self):
        real = IdempotentSink()
        for value in (None, "", " target ", "unsafe\nvalue", [], 42):
            with self.subTest(target_id=value):
                sink = SimpleNamespace(create_goal=real.create_goal, target_id=value)
                with self.assertRaises(URTError) as caught:
                    self.deliver(sink)
                self.assertEqual("invalid_sink_target", caught.exception.code)
        self.assertEqual(0, real.calls)
        self.assertEqual([], self.ledger.deliveries())

    def test_generic_sink_cannot_change_target_mid_batch(self):
        self.doc = rate(2); self.binding = binding(self.doc)
        real = IdempotentSink(target_id="fixture:target-a")

        def switch_after_first(spec, *, now):
            receipt = real.create_goal(spec, now=now)
            sink.target_id = "fixture:target-b"
            return receipt

        sink = SimpleNamespace(create_goal=switch_after_first, target_id=real.target_id)
        with self.assertRaises(URTError) as caught:
            self.deliver(sink)
        self.assertEqual("target_conflict", caught.exception.code)
        self.assertEqual(1, real.calls)

    def test_relative_anchor_is_frozen_but_unrelated_anchors_are_not(self):
        self.doc = {"urt": "1", "kind": "relative", "anchor": "urn:example:observed-order", "offset": "PT10S"}
        self.binding = binding(self.doc)
        sink = IdempotentSink()
        anchors = {self.doc["anchor"]: format_instant(BASE), "urn:example:irrelevant": format_instant(at(2))}
        self.deliver(sink, anchors=anchors)
        anchors["urn:example:irrelevant"] = format_instant(at(3))
        self.assertEqual(1, self.deliver(sink, anchors=anchors)["replayed"])
        anchors[self.doc["anchor"]] = format_instant(at(1))
        with self.assertRaises(URTError) as caught: self.deliver(sink, anchors=anchors)
        self.assertEqual("anchor_conflict", caught.exception.code)
        self.assertEqual(1, len(sink.goals)); self.assertEqual(1, sink.calls)

    def test_whole_plan_staged_before_first_sink_failure(self):
        self.doc = rate(); self.binding = binding(self.doc)
        sink = IdempotentSink(fail=True)
        with self.assertRaises(URTError): self.deliver(sink)
        rows = self.ledger.deliveries()
        self.assertEqual(3, len(rows))
        self.assertEqual([1, 0, 0], [r["attempts"] for r in rows])
        sink.fail = False
        report = self.deliver(sink)
        self.assertEqual(3, report["submitted"])
        self.assertEqual(3, len(sink.goals))

    def test_expansion_failure_stages_nothing(self):
        self.doc = rate(); self.binding = binding(self.doc, policy="catch_up", grace="PT0S", catch_up=2)
        sink = IdempotentSink()
        with self.assertRaises(URTError): self.deliver(sink, now=50)
        self.assertEqual([], self.ledger.deliveries()); self.assertEqual(0, sink.calls)
        with closing(sqlite3.connect(self.path)) as db, db:
            self.assertEqual(0, db.execute("SELECT COUNT(*) FROM bindings").fetchone()[0])

    def test_invalid_receipt_is_never_acknowledged(self):
        sink = IdempotentSink(bad_receipt=True)
        with self.assertRaises(URTError) as caught: self.deliver(sink)
        self.assertEqual("receipt_mismatch", caught.exception.code)
        self.assertEqual("unconfirmed", self.ledger.deliveries()[0]["status"])

    def test_skipped_decision_does_not_resurrect_when_clock_moves_back(self):
        sink = IdempotentSink()
        self.assertEqual(1, self.deliver(sink, now=31)["decisions"]["skipped"])
        self.assertEqual(1, self.deliver(sink, now=0)["decisions"]["skipped"])
        self.assertEqual(0, sink.calls)

    def test_concurrent_materializers_rely_on_endpoint_idempotency(self):
        sink = IdempotentSink()
        with ThreadPoolExecutor(max_workers=2) as pool:
            reports = list(pool.map(lambda _: DeliveryLedger(self.path).materialize(
                self.binding, self.doc, sink=sink, **params()), range(2)))
        self.assertEqual(1, len(sink.goals))
        self.assertEqual(1, len(self.ledger.deliveries()))
        self.assertTrue(all(r["deliveries"][0]["status"] == "acknowledged" for r in reports))

    def test_future_schema_guard_does_not_change_database(self):
        path = Path(self.tmp.name) / "future.db"
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE meta(key TEXT PRIMARY KEY,value TEXT NOT NULL)")
            db.executemany("INSERT INTO meta VALUES(?,?)", [("kind", "urt.autodo-delivery-ledger"), ("schema_version", "999")])
        before = path.read_bytes()
        with self.assertRaises(URTError) as caught: DeliveryLedger(path)
        self.assertEqual("ledger_schema", caught.exception.code)
        self.assertEqual(before, path.read_bytes())
        with closing(sqlite3.connect(path)) as db, db:
            self.assertEqual([("meta",)], db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall())
            self.assertEqual("delete", db.execute("PRAGMA journal_mode").fetchone()[0])

    def test_unbound_legacy_ledger_is_not_auto_migrated_to_current_target(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE meta SET value='1' WHERE key='schema_version'")
        before = self.path.read_bytes()
        with self.assertRaises(URTError) as caught:
            DeliveryLedger(self.path)
        self.assertEqual("ledger_schema", caught.exception.code)
        self.assertEqual(before, self.path.read_bytes())

    def test_live_handle_refuses_version_drift_before_new_mutation(self):
        sink = IdempotentSink()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE meta SET value='999' WHERE key='schema_version'")
        before = self.path.read_bytes()
        with self.assertRaises(URTError) as caught:
            self.deliver(sink)
        self.assertEqual("ledger_schema", caught.exception.code)
        self.assertEqual(0, sink.calls)
        self.assertEqual(before, self.path.read_bytes())
        with closing(sqlite3.connect(self.path)) as db, db:
            self.assertEqual(0, db.execute("SELECT COUNT(*) FROM bindings").fetchone()[0])
            self.assertEqual(0, db.execute("SELECT COUNT(*) FROM deliveries").fetchone()[0])
        with self.assertRaises(URTError) as caught:
            self.ledger.deliveries()
        self.assertEqual("ledger_schema", caught.exception.code)

    def test_version_drift_after_target_commit_prevents_receipt_write(self):
        real = IdempotentSink()

        def create_then_drift(spec, *, now):
            result = real.create_goal(spec, now=now)
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute("UPDATE meta SET value='999' WHERE key='schema_version'")
            return result

        sink = SimpleNamespace(target_id=real.target_id, create_goal=create_then_drift)
        with self.assertRaises(URTError) as caught:
            self.deliver(sink)
        self.assertEqual("ledger_schema", caught.exception.code)
        self.assertEqual(1, len(real.goals))
        with closing(sqlite3.connect(self.path)) as db, db:
            row = db.execute("SELECT status,attempts,receipt,last_error FROM deliveries").fetchone()
            self.assertEqual(("unconfirmed", 1, None, None), row)
            self.assertEqual("999", db.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0])

    def test_malformed_v2_layout_is_typed_at_constructor_and_live_handle(self):
        for table, column in (("meta", "value"), ("bindings", "digest"), ("deliveries", "status")):
            with self.subTest(table=table):
                path = Path(self.tmp.name) / ("malformed-" + table + ".db")
                live = DeliveryLedger(path)
                with closing(sqlite3.connect(path)) as db, db:
                    db.execute(f"ALTER TABLE {table} RENAME COLUMN {column} TO broken_column")
                before = path.read_bytes()
                with self.assertRaises(URTError) as caught:
                    DeliveryLedger(path)
                self.assertEqual("ledger_schema", caught.exception.code)
                sink = IdempotentSink()
                with self.assertRaises(URTError) as caught:
                    live.materialize(self.binding, self.doc, sink=sink, **params())
                self.assertEqual("ledger_schema", caught.exception.code)
                self.assertEqual(0, sink.calls)
                self.assertEqual(before, path.read_bytes())

    def test_foreign_schema_appearing_after_reservation_receives_no_ddl(self):
        path = Path(self.tmp.name) / "racing.db"
        native_open = os.open
        snapshot = []

        def reserve_then_foreign_writer(filename, flags, mode=0o777):
            fd = native_open(filename, flags, mode)
            # The competing writer wins after O_EXCL reservation but before
            # ledger BEGIN IMMEDIATE.  The locked guard must re-check reality.
            with closing(sqlite3.connect(filename)) as db, db:
                db.execute("CREATE TABLE foreign_data(value TEXT NOT NULL)")
                db.execute("INSERT INTO foreign_data VALUES('preserve this')")
            snapshot.append(Path(filename).read_bytes())
            return fd

        with patch("uritime_urt.autodo.os.open", side_effect=reserve_then_foreign_writer):
            with self.assertRaises(URTError) as caught:
                DeliveryLedger(path)
        self.assertEqual("ledger_schema", caught.exception.code)
        self.assertEqual(snapshot[0], path.read_bytes())
        with closing(sqlite3.connect(path)) as db, db:
            self.assertEqual([("foreign_data",)], db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall())
            self.assertEqual("preserve this", db.execute("SELECT value FROM foreign_data").fetchone()[0])
            self.assertEqual("delete", db.execute("PRAGMA journal_mode").fetchone()[0])

    def test_autodo_preflight_refuses_foreign_or_future_schema_without_mutation(self):
        for version in ("999", "1"):
            with self.subTest(version=version):
                path = Path(self.tmp.name) / ("autodo-" + version + ".db")
                with closing(sqlite3.connect(path)) as db, db:
                    db.execute("CREATE TABLE meta(key TEXT PRIMARY KEY,value TEXT NOT NULL)")
                    db.execute("INSERT INTO meta VALUES('schema_version',?)", (version,))
                before = path.read_bytes()
                with self.assertRaises(URTError) as caught:
                    preflight_autodo_store(path)
                self.assertEqual("autodo_schema", caught.exception.code)
                self.assertEqual(before, path.read_bytes())
                with closing(sqlite3.connect(path)) as db, db:
                    self.assertEqual("delete", db.execute("PRAGMA journal_mode").fetchone()[0])

    def test_autodo_preflight_new_path_does_not_create_file_or_directory(self):
        path = Path(self.tmp.name) / "not-created" / "autodo.db"
        self.assertEqual(path.resolve(), preflight_autodo_store(path))
        self.assertFalse(path.parent.exists())


if __name__ == "__main__":
    unittest.main()
