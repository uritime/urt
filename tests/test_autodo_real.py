"""Optional real Autodo Store tests, explicitly selected with AUTODO_SOURCE.

No worker, model, proxy, GPU, Docker, action execution or network is started.
"""
from __future__ import annotations

import os
from contextlib import closing
import sqlite3
import sys
import tempfile
import unittest
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from uritime_urt.autodo import DeliveryLedger, StoreSink, preflight_autodo_store
from uritime_urt.canonical import reference_uri
from uritime_urt.errors import URTError
from uritime_urt.model import normalize
from uritime_urt.timeutil import format_instant


SOURCE = os.environ.get("AUTODO_SOURCE")


@unittest.skipUnless(SOURCE, "Set AUTODO_SOURCE to the reviewed local Autodo checkout; no model tests implied")
class RealAutodoTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = Path(SOURCE).resolve()
        if not (source / "src/subactor_autonomy/store.py").is_file():
            raise RuntimeError("AUTODO_SOURCE must point to the reviewed Autodo checkout")
        sys.path.insert(0, str(source / "src"))
        from subactor_autonomy.store import Store
        cls.Store = Store

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = datetime(2026, 11, 18, 12, tzinfo=timezone.utc)
        self.store = self.Store(Path(self.tmp.name) / "autodo.db")
        self.ledger = DeliveryLedger(Path(self.tmp.name) / "urt.db")
        self.doc = {"urt": "1", "kind": "instant", "at": format_instant(self.base)}
        self.binding = {"schema": "urt.autodo-binding/v1", "id": "real-store-contract",
                        "reference": reference_uri(normalize(self.doc)), "window": "PT300S",
                        "goal_template": {"objective": "Przelicz kwotę bez wykonywania testowego celu.",
                                          "input": {"amount": 100.0}, "success": {"path": "/result", "equals": 100}},
                        "misfire": {"policy": "skip", "grace": "PT30S", "max_catch_up": 10}}
        self.args = {"after": self.base - timedelta(seconds=1), "before": self.base + timedelta(seconds=1), "now": self.base}

    def tearDown(self):
        self.tmp.cleanup()

    def test_real_store_creation_replay_and_goal_projection(self):
        with patch.object(self.Store, "claim", side_effect=AssertionError("Adapter must never execute a goal")):
            first = self.ledger.materialize(self.binding, self.doc, sink=StoreSink(self.store), **self.args)
            second = DeliveryLedger(self.ledger.path).materialize(self.binding, self.doc, sink=StoreSink(self.store), **self.args)
        goal_id = first["deliveries"][0]["goal_id"]
        goal = self.store.get_goal(goal_id)
        self.assertEqual(1, len(self.store.events(goal_id=goal_id)))
        self.assertEqual(self.base.timestamp(), goal["start_at"])
        self.assertEqual((self.base + timedelta(seconds=300)).timestamp(), goal["deadline_at"])
        self.assertIsNone(goal["repeat_seconds"])
        self.assertEqual("scheduled", goal["status"])
        self.assertEqual(1, second["replayed"])

    def test_real_lost_reply_and_numeric_representation_replay(self):
        class LostReply(StoreSink):
            def create_goal(inner, spec, *, now):
                super(LostReply, inner).create_goal(spec, now=now)
                raise OSError("simulated reply loss after actual Store commit")
        with self.assertRaises(URTError):
            self.ledger.materialize(self.binding, self.doc, sink=LostReply(self.store), **self.args)
        changed = deepcopy(self.binding); changed["goal_template"]["input"]["amount"] = 100
        result = DeliveryLedger(self.ledger.path).materialize(changed, self.doc, sink=StoreSink(self.store), **self.args)
        goal_id = result["deliveries"][0]["goal_id"]
        self.assertEqual(1, result["recovered"])
        self.assertEqual(1, len(self.store.events(goal_id=goal_id)))
        self.assertIs(type(self.store.get_goal(goal_id)["spec"]["input"]["amount"]), int)

    def test_terminal_goal_is_not_reset_by_materialization_replay(self):
        first = self.ledger.materialize(self.binding, self.doc, sink=StoreSink(self.store), **self.args)
        goal_id = first["deliveries"][0]["goal_id"]
        self.store.control(goal_id, "cancel", now=self.base.timestamp())
        self.ledger.materialize(self.binding, self.doc, sink=StoreSink(self.store), **self.args)
        self.assertEqual("cancelled", self.store.get_goal(goal_id)["status"])
        self.assertEqual(1, sum(e["type"] == "goal.created" for e in self.store.events(goal_id=goal_id)))

    def test_changed_anchor_cannot_create_second_shifted_real_goal(self):
        self.doc = {"urt": "1", "kind": "relative", "anchor": "urn:example:immutable-order", "offset": "PT0S"}
        self.binding["reference"] = reference_uri(normalize(self.doc))
        self.args["before"] = self.base + timedelta(seconds=20)
        self.ledger.materialize(self.binding, self.doc, sink=StoreSink(self.store),
                                anchors={self.doc["anchor"]: format_instant(self.base)}, **self.args)
        with self.assertRaises(URTError) as caught:
            self.ledger.materialize(self.binding, self.doc, sink=StoreSink(self.store),
                                    anchors={self.doc["anchor"]: format_instant(self.base + timedelta(seconds=10))}, **self.args)
        self.assertEqual("anchor_conflict", caught.exception.code)
        self.assertEqual(1, len(self.store.goals()))

    def test_real_store_uuid_is_pinned_before_ack_loss(self):
        class LostReply(StoreSink):
            def create_goal(inner, spec, *, now):
                super(LostReply, inner).create_goal(spec, now=now)
                raise OSError("reply lost after actual Store commit")

        with self.assertRaises(URTError):
            self.ledger.materialize(self.binding, self.doc, sink=LostReply(self.store), **self.args)
        other = self.Store(Path(self.tmp.name) / "other-autodo.db")
        with patch.object(other, "create_goal", side_effect=AssertionError("Wrong target must not be called")), \
                patch.object(other, "get_goal", side_effect=AssertionError("Wrong target must not be read")):
            with self.assertRaises(URTError) as caught:
                DeliveryLedger(self.ledger.path).materialize(self.binding, self.doc, sink=StoreSink(other), **self.args)
        self.assertEqual("target_conflict", caught.exception.code)
        self.assertEqual([], other.goals())
        result = self.ledger.materialize(self.binding, self.doc, sink=StoreSink(self.store), **self.args)
        self.assertEqual(1, result["recovered"])

    def test_real_store_sink_uuid_and_missing_new_path_are_checked(self):
        sink = StoreSink(self.store)
        identity = self.store.identity()
        self.assertEqual("autodo-store/v1:" + identity["database_uuid"] + ":" + str(identity["generation"]), sink.target_id)
        self.store.path = Path(self.tmp.name) / "different.db"
        with self.assertRaises(URTError) as caught:
            sink.get_goal("any-goal")
        self.assertEqual("target_conflict", caught.exception.code)
        self.assertFalse(self.store.path.exists())

    def test_real_autodo_preflight_checks_schema_without_store_constructor(self):
        self.assertEqual(self.store.path, preflight_autodo_store(self.store.path))
        with closing(sqlite3.connect(self.store.path)) as db, db:
            db.execute("UPDATE meta SET value='999' WHERE key='schema_version'")
        with self.assertRaises(URTError) as caught:
            preflight_autodo_store(self.store.path)
        self.assertEqual("autodo_schema", caught.exception.code)


if __name__ == "__main__":
    unittest.main()
