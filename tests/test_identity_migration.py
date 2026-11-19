"""Durable target identity and explicit legacy-pin upgrade.

Real tests use only local SQLite Stores selected by AUTODO_SOURCE. No worker,
LLM, model, proxy, connector or external operation is started.
"""
from __future__ import annotations

import json
import os
from contextlib import closing
import sqlite3
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from uritime_urt.autodo import DeliveryLedger, StoreSink, preflight_autodo_store
from uritime_urt.canonical import digest
from uritime_urt.errors import URTError
from test_autodo import BASE, binding, instant, params, rate


SOURCE = os.environ.get("AUTODO_SOURCE")
IDENTITY = {"schema": "autodo.store-identity/v1",
            "database_uuid": "01234567-89ab-4cde-8f01-23456789abcd", "generation": 1}


class LegacyFacade:
    """Controlled old SDK surface over a real Store; deliberately no identity()."""
    def __init__(self, store, *, lose_reply=False):
        self.store = store
        self.path = store.path
        self.lose_reply = lose_reply

    def create_goal(self, spec, *, now):
        result = self.store.create_goal(spec, now=now)
        if self.lose_reply:
            self.lose_reply = False
            raise OSError("controlled lost reply after local commit")
        return result

    def get_goal(self, goal_id):
        return self.store.get_goal(goal_id)


class IdentityContractTests(unittest.TestCase):
    def fake(self, identity=None):
        value = SimpleNamespace(path=Path("/controlled-fixture/autodo.db"),
                                create_goal=lambda *a, **k: None, get_goal=lambda *a: None)
        if identity is not None:
            value.identity = lambda: deepcopy(identity)
        return value

    def test_old_sdk_requires_explicit_legacy_mode(self):
        store = self.fake()
        with self.assertRaises(URTError) as caught:
            StoreSink(store)
        self.assertEqual("store_identity_required", caught.exception.code)
        sink = StoreSink(store, legacy_path_identity=True)
        self.assertEqual("autodo-sqlite-path/v1:" + store.path.as_uri(), sink.target_id)

    def test_identity_method_never_falls_back_to_path(self):
        store = self.fake(IDENTITY)
        sink = StoreSink(store, legacy_path_identity=True)
        self.assertEqual("autodo-store/v1:" + IDENTITY["database_uuid"] + ":1", sink.target_id)
        store.identity = lambda: (_ for _ in ()).throw(OSError("unavailable"))
        with self.assertRaises(URTError) as caught:
            StoreSink(store, legacy_path_identity=True)
        self.assertEqual("target_identity_unavailable", caught.exception.code)

    def test_identity_is_closed_canonical_and_positive(self):
        cases = [
            {**IDENTITY, "database_uuid": IDENTITY["database_uuid"].upper()},
            {**IDENTITY, "database_uuid": "not-a-uuid"},
            {**IDENTITY, "generation": True},
            {**IDENTITY, "generation": 0},
            {**IDENTITY, "generation": 2**53},
            {**IDENTITY, "extra": "not in the identity contract"},
        ]
        for identity in cases:
            with self.subTest(identity=identity), self.assertRaises(URTError) as caught:
                StoreSink(self.fake(identity), legacy_path_identity=True)
            self.assertEqual("invalid_store_identity", caught.exception.code)

    def test_identity_is_checked_before_both_operations(self):
        store = self.fake(IDENTITY)
        sink = StoreSink(store)
        store.identity = lambda: {**IDENTITY, "generation": 2}
        with patch.object(store, "create_goal", side_effect=AssertionError("must not create")), \
                patch.object(store, "get_goal", side_effect=AssertionError("must not read")):
            for call in (lambda: sink.create_goal({}, now=BASE), lambda: sink.get_goal("any")):
                with self.assertRaises(URTError) as caught:
                    call()
                self.assertEqual("target_conflict", caught.exception.code)


@unittest.skipUnless(SOURCE, "Set AUTODO_SOURCE to the reviewed local schema-v2 Autodo checkout")
class RealIdentityMigrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = Path(SOURCE).resolve()
        if not (source / "src/subactor_autonomy/store.py").is_file():
            raise RuntimeError("AUTODO_SOURCE must point to a local Autodo checkout")
        sys.path.insert(0, str(source / "src"))
        from subactor_autonomy.store import Store, migrate_v1, advance_generation
        cls.Store = Store
        cls.migrate_v1 = staticmethod(migrate_v1)
        cls.advance_generation = staticmethod(advance_generation)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "autodo.db"
        self.store = self.Store(self.path)
        self.ledger = DeliveryLedger(Path(self.tmp.name) / "delivery.db")
        self.doc = instant()
        self.binding = binding(self.doc)

    def tearDown(self):
        self.tmp.cleanup()

    def deliver(self, sink, **options):
        return self.ledger.materialize(self.binding, self.doc, sink=sink, **params(**options))

    def legacy(self, *, lose_reply=False):
        return StoreSink(LegacyFacade(self.store, lose_reply=lose_reply), legacy_path_identity=True)

    def pin(self):
        with closing(sqlite3.connect(self.ledger.path)) as db, db:
            return db.execute("SELECT target_id FROM bindings WHERE id=?", (self.binding["id"],)).fetchone()[0]

    def downgrade_fixture_to_v1(self):
        # Produce the exact old table layout from real persisted goal state.
        # This is test-only fixture setup, not an application migration API.
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("DROP INDEX goals_deadline")
            db.execute("ALTER TABLE goals DROP COLUMN deadline_at")
            db.execute("DELETE FROM meta WHERE key IN ('database_uuid','generation')")
            db.execute("UPDATE meta SET value='1' WHERE key='schema_version'")

    def test_reopen_and_path_move_preserve_the_uuid_target(self):
        sink = StoreSink(self.store)
        target = sink.target_id
        self.deliver(sink)
        self.assertEqual(target, StoreSink(self.Store(self.path)).target_id)
        moved = self.path.with_name("moved.db")
        self.path.rename(moved)
        self.store.path = moved
        self.assertEqual(target, sink.target_id)
        report = self.deliver(StoreSink(self.Store(moved)))
        self.assertEqual(1, report["replayed"])
        self.assertEqual(target, self.pin())

    def test_replacement_at_same_path_is_refused_before_create_or_read(self):
        sink = StoreSink(self.store)
        self.deliver(sink)
        pinned = self.pin()
        self.path.rename(self.path.with_name("original.db"))
        replacement = self.Store(self.path)
        snapshot = self.ledger.path.read_bytes()
        with patch.object(self.store, "create_goal", side_effect=AssertionError("wrong create")), \
                patch.object(self.store, "get_goal", side_effect=AssertionError("wrong read")):
            for call in (lambda: sink.create_goal({}, now=BASE), lambda: sink.get_goal("any")):
                with self.assertRaises(URTError) as caught:
                    call()
                self.assertEqual("target_conflict", caught.exception.code)
        with self.assertRaises(URTError) as caught:
            self.deliver(StoreSink(replacement))
        self.assertEqual("target_conflict", caught.exception.code)
        self.assertEqual(snapshot, self.ledger.path.read_bytes())
        self.assertEqual(pinned, self.pin())
        self.assertEqual([], replacement.goals())

    def test_generation_drift_never_automatically_rebinds(self):
        sink = StoreSink(self.store)
        self.deliver(sink)
        identity = self.store.identity()
        pinned = self.pin()
        self.advance_generation(self.path, expected_uuid=identity["database_uuid"], expected_generation=1)
        with self.assertRaises(URTError) as caught:
            sink.get_goal("any")
        self.assertEqual("target_conflict", caught.exception.code)
        fresh = StoreSink(self.Store(self.path))
        snapshot = self.ledger.path.read_bytes()
        with self.assertRaises(URTError) as caught:
            self.deliver(fresh)
        self.assertEqual("target_conflict", caught.exception.code)
        with self.assertRaises(URTError) as caught:
            self.ledger.upgrade_target(self.binding["id"], expected_old_target=fresh.legacy_path_target_id, sink=fresh)
        self.assertEqual("target_conflict", caught.exception.code)
        self.assertEqual(snapshot, self.ledger.path.read_bytes())
        self.assertEqual(pinned, self.pin())

    def test_real_v1_store_migration_then_verified_receipt_upgrade_and_replay(self):
        legacy = self.legacy()
        self.deliver(legacy)
        old_target = legacy.target_id
        previous = self.ledger.deliveries()[0]["receipt"]
        self.downgrade_fixture_to_v1()
        snapshot = self.path.read_bytes()
        with self.assertRaises(URTError) as caught:
            preflight_autodo_store(self.path)
        self.assertEqual("autodo_migration_required", caught.exception.code)
        self.assertEqual(self.path, preflight_autodo_store(self.path, legacy_path_identity=True))
        self.assertEqual(snapshot, self.path.read_bytes())
        migration = self.migrate_v1(self.path, self.path.with_name("v1-backup.db"))
        current = self.Store(self.path)
        sink = StoreSink(current)
        self.assertEqual(migration["identity"], current.identity())
        with patch.object(current, "create_goal", side_effect=AssertionError("upgrade never creates")):
            result = self.ledger.upgrade_target(self.binding["id"], expected_old_target=old_target, sink=sink)
            replay = self.deliver(sink)
        self.assertEqual(1, result["verified_existing_goals"])
        self.assertEqual(1, result["upgraded_receipts"])
        self.assertEqual(1, replay["replayed"])
        row = self.ledger.deliveries()[0]
        self.assertEqual("acknowledged", row["status"])
        self.assertEqual(sink.target_id, row["target_id"])
        self.assertEqual(sink.target_id, row["receipt"]["target_id"])
        self.assertEqual(old_target, row["receipt"]["previous_receipt_target_id"])
        self.assertEqual(digest(previous), row["receipt"]["previous_receipt_digest"])
        after = self.ledger.path.read_bytes()
        again = self.ledger.upgrade_target(self.binding["id"], expected_old_target=old_target, sink=sink)
        self.assertTrue(again["already_upgraded"])
        self.assertEqual(after, self.ledger.path.read_bytes())

    def test_attempted_goal_requires_readback_pending_and_no_submit_do_not(self):
        self.doc = rate(4)
        self.binding = binding(self.doc, grace="PT0S")
        legacy = self.legacy(lose_reply=True)
        with self.assertRaises(URTError):
            self.deliver(legacy, now=15)
        original = self.ledger.deliveries()
        self.assertEqual(["not_submitted", "not_submitted", "unconfirmed", "pending"], [r["status"] for r in original])
        sink = StoreSink(self.store)
        with patch.object(self.store, "get_goal", wraps=self.store.get_goal) as reads, \
                patch.object(self.store, "create_goal", side_effect=AssertionError("migration must not create")):
            result = self.ledger.upgrade_target(self.binding["id"], expected_old_target=legacy.target_id, sink=sink)
        self.assertEqual(1, reads.call_count)
        self.assertEqual(1, result["verified_existing_goals"])
        self.assertEqual(1, result["unattempted_pending_goals"])
        self.assertEqual(2, result["unsubmitted_decisions"])
        self.assertEqual([r["status"] for r in original], [r["status"] for r in self.ledger.deliveries()])
        report = self.deliver(sink, now=15)
        self.assertEqual(1, report["recovered"])
        self.assertEqual(1, report["submitted"])

    def test_missing_goal_after_earlier_success_changes_no_ledger_bytes(self):
        self.doc = rate(2)
        self.binding = binding(self.doc)
        legacy = self.legacy()
        self.deliver(legacy)
        rows = sorted(self.ledger.deliveries(), key=lambda r: r["goal_id"])
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("DELETE FROM goals WHERE id=?", (rows[-1]["goal_id"],))
        before = self.ledger.path.read_bytes()
        with patch.object(self.store, "get_goal", wraps=self.store.get_goal) as reads:
            with self.assertRaises(URTError) as caught:
                self.ledger.upgrade_target(self.binding["id"], expected_old_target=legacy.target_id, sink=StoreSink(self.store))
        self.assertEqual("target_upgrade_missing_goal", caught.exception.code)
        self.assertEqual(2, reads.call_count)
        self.assertEqual(before, self.ledger.path.read_bytes())
        self.assertEqual(legacy.target_id, self.pin())

    def test_mismatched_readback_changes_no_ledger_bytes(self):
        legacy = self.legacy()
        first = self.deliver(legacy)
        goal_id = first["deliveries"][0]["goal_id"]
        with closing(sqlite3.connect(self.path)) as db, db:
            value = json.loads(db.execute("SELECT payload FROM goals WHERE id=?", (goal_id,)).fetchone()[0])
            value["spec"]["objective"] = "different frozen objective"
            db.execute("UPDATE goals SET payload=? WHERE id=?", (json.dumps(value), goal_id))
        before = self.ledger.path.read_bytes()
        with self.assertRaises(URTError) as caught:
            self.ledger.upgrade_target(self.binding["id"], expected_old_target=legacy.target_id, sink=StoreSink(self.store))
        self.assertEqual("target_upgrade_receipt_mismatch", caught.exception.code)
        self.assertEqual(before, self.ledger.path.read_bytes())

    def test_foreign_path_is_rejected_before_any_goal_readback(self):
        legacy = self.legacy()
        self.deliver(legacy)
        other = self.Store(self.path.with_name("foreign.db"))
        before = self.ledger.path.read_bytes()
        with patch.object(other, "get_goal", side_effect=AssertionError("foreign readback is forbidden")):
            with self.assertRaises(URTError) as caught:
                self.ledger.upgrade_target(self.binding["id"], expected_old_target=legacy.target_id, sink=StoreSink(other))
        self.assertEqual("target_conflict", caught.exception.code)
        self.assertEqual(before, self.ledger.path.read_bytes())
        self.assertEqual([], other.goals())

    def test_identity_change_during_readback_rolls_back_all_changes(self):
        legacy = self.legacy()
        self.deliver(legacy)
        before = self.ledger.path.read_bytes()
        original = self.store.get_goal
        identity = self.store.identity()

        def read_then_advance(goal_id):
            receipt = original(goal_id)
            self.advance_generation(self.path, expected_uuid=identity["database_uuid"], expected_generation=1)
            return receipt

        with patch.object(self.store, "get_goal", side_effect=read_then_advance):
            with self.assertRaises(URTError) as caught:
                self.ledger.upgrade_target(self.binding["id"], expected_old_target=legacy.target_id, sink=StoreSink(self.store))
        self.assertEqual("target_conflict", caught.exception.code)
        self.assertEqual(before, self.ledger.path.read_bytes())

    def test_stale_ack_cannot_revert_an_upgraded_receipt(self):
        legacy = self.legacy()
        self.deliver(legacy)
        stale = self.ledger.deliveries()[0]
        receipt = self.store.get_goal(stale["goal_id"])
        self.ledger.upgrade_target(self.binding["id"], expected_old_target=legacy.target_id, sink=StoreSink(self.store))
        before = self.ledger.path.read_bytes()
        with self.assertRaises(URTError) as caught:
            self.ledger._ack(stale, receipt)
        self.assertEqual("target_conflict", caught.exception.code)
        self.assertEqual(before, self.ledger.path.read_bytes())

    def test_preflight_rejects_bad_v2_identity_and_empty_file_read_only(self):
        for field, value in (("database_uuid", "bad"), ("generation", "0"), ("generation", "9007199254740992")):
            path = self.path.with_name(field + "-" + value + ".db")
            store = self.Store(path)
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("UPDATE meta SET value=? WHERE key=?", (value, field))
            before = path.read_bytes()
            with self.assertRaises(URTError) as caught:
                preflight_autodo_store(path, legacy_path_identity=True)
            self.assertEqual("autodo_schema", caught.exception.code)
            self.assertEqual(before, path.read_bytes())
        path = self.path.with_name("empty.db")
        path.touch()
        with self.assertRaises(URTError) as caught:
            preflight_autodo_store(path)
        self.assertEqual("autodo_schema", caught.exception.code)
        self.assertEqual(b"", path.read_bytes())


if __name__ == "__main__":
    unittest.main()
