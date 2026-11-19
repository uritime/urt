"""Crash, concurrency and finite-horizon tests; no worker, model or network."""
from __future__ import annotations

import hashlib
from contextlib import closing
import sqlite3
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from uritime_urt.autodo import DeliveryLedger, StoreSink
from uritime_urt.canonical import canonical_bytes, reference_uri
from uritime_urt.errors import URTError
from uritime_urt.materializer import Materializer, normalize_config
from uritime_urt.model import normalize
from uritime_urt.timeutil import format_instant, parse_instant


class Crash(BaseException):
    """A process dies without normal exception cleanup or lease release."""


class IdempotentSink:
    def __init__(self, target_id="test:store-v1"):
        self.target_id = target_id
        self.goals = {}
        self.calls = []
        self.readbacks = 0
        self.before_create = None
        self.after_create = None
        self.lock = threading.Lock()

    def create_goal(self, spec, *, now):
        with self.lock:
            self.calls.append(spec["id"])
            call_number = len(self.calls)
        if self.before_create:
            self.before_create(call_number, spec)
        with self.lock:
            previous = self.goals.get(spec["id"])
            if previous is not None and canonical_bytes(previous["spec"]) != canonical_bytes(spec):
                raise ValueError("Immutable goal conflict")
            self.goals.setdefault(spec["id"], {"id": spec["id"], "spec": deepcopy(spec),
                                               "status": "scheduled", "revision": 1})
            receipt = deepcopy(self.goals[spec["id"]])
        if self.after_create:
            self.after_create(call_number, spec)
        return receipt

    def get_goal(self, goal_id):
        with self.lock:
            self.readbacks += 1
            return deepcopy(self.goals[goal_id])


class MaterializerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory(prefix="urt-materializer-")
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)
        self.state_path = self.path / "cursor.sqlite"
        self.ledger = DeliveryLedger(self.path / "deliveries.sqlite")
        self.sink = IdempotentSink()
        self.base = parse_instant("2026-11-18T09:00:00Z")

    def at(self, seconds):
        return self.base + timedelta(seconds=seconds)

    def config(self, *, document=None, policy="catch_up", window="PT600S", **changes):
        document = normalize(document or {"urt": "1", "kind": "instant", "at": format_instant(self.at(10))})
        binding = {"schema": "urt.autodo-binding/v1", "id": "materializer-math-v1",
                   "reference": reference_uri(document), "window": window,
                   "goal_template": {"objective": "Dodaj 2 i 3.", "input": {"a": 2, "b": 3},
                                     "success": {"path": "/result", "equals": 5}, "allowed_operations": ["math.add"]},
                   "misfire": {"policy": policy, "grace": "PT0S", "max_catch_up": 100}}
        return {"schema": "urt.materializer/v1", "id": "math-schedule-v1", "descriptor": document,
                "binding": binding, "target_id": self.sink.target_id, "start": format_instant(self.base),
                "batch_seconds": 60, "lookahead_seconds": 0, "lease_seconds": 30, **changes}

    def materializer(self, **changes):
        return Materializer(self.state_path, self.config(**changes))

    def tick(self, materializer, seconds=30, **changes):
        return materializer.tick(now=self.at(seconds), owner="worker-a", ledger=self.ledger, sink=self.sink, **changes)

    def assert_error(self, code, function, *args, **kwargs):
        with self.assertRaises(URTError) as raised:
            function(*args, **kwargs)
        self.assertEqual(raised.exception.code, code)

    def test_configuration_validation_precedes_directory_and_sqlite_creation(self):
        invalid = [dict(self.config(), max_batches=0), dict(self.config(), limit=True),
                   dict(self.config(), max_scan=1000001), dict(self.config(), lease_seconds=0),
                   dict(self.config(), lookahead_seconds=-1), dict(self.config(), target_id=""),
                   dict(self.config(), anchors={"urn:unused": format_instant(self.base)}),
                   dict(self.config(), schema="urt.materializer/v999"), dict(self.config(), surprise=True)]
        for value in invalid:
            with self.subTest(value=value), patch("sqlite3.connect", side_effect=AssertionError("No DB I/O")):
                with self.assertRaises(URTError):
                    Materializer(self.path / "not-created" / "state.sqlite", value)
        self.assertFalse((self.path / "not-created").exists())

    def test_configuration_is_normalized_frozen_and_returned_as_a_copy(self):
        config = self.config()
        m = Materializer(self.state_path, config)
        self.assertEqual(normalize_config(m.config), m.config)
        config["binding"]["goal_template"]["input"]["a"] = 99
        copy = m.config
        copy["binding"]["goal_template"]["input"]["a"] = 100
        self.assertEqual(m.config["binding"]["goal_template"]["input"]["a"], 2)
        before = self.state_path.read_bytes()
        self.assert_error("materializer_conflict", Materializer, self.state_path, self.config(lookahead_seconds=1))
        self.assertEqual(self.state_path.read_bytes(), before)
        self.assertEqual(Materializer(self.state_path).config, m.config)

    def test_batch_is_durable_before_first_sink_call(self):
        m = self.materializer()
        observations = []
        self.sink.before_create = lambda *_: observations.append(Materializer(self.state_path).status())
        result = self.tick(m)
        self.assertEqual(len(observations), 1)
        staged = observations[0]
        self.assertEqual(staged["cursor"], format_instant(self.base))
        self.assertEqual(staged["active_batch"]["after"], format_instant(self.base))
        self.assertEqual(staged["active_batch"]["before"], format_instant(self.at(30)))
        self.assertEqual(staged["lease"]["owner"], "worker-a")
        self.assertEqual(result["cursor"], format_instant(self.at(30)))
        self.assertIsNone(m.status()["active_batch"])

    def test_restart_after_crash_before_ledger_resumes_exact_saved_range(self):
        m = self.materializer()
        with patch.object(self.ledger, "materialize", side_effect=Crash("before ledger")):
            with self.assertRaises(Crash):
                self.tick(m)
        saved = m.status()["active_batch"]
        restarted = Materializer(self.state_path)
        result = self.tick(restarted, 61, max_batches=1)
        self.assertEqual((result["results"][0]["after"], result["results"][0]["before"]),
                         (saved["after"], saved["before"]))
        self.assertEqual(result["results"][0]["batch_id"], saved["id"])
        self.assertEqual(result["cursor"], format_instant(self.at(30)))
        self.assertEqual(len(self.sink.goals), 1)

    def test_target_failure_before_commit_retries_without_cursor_advance(self):
        m = self.materializer()

        def fail_once(number, spec):
            if number == 1:
                raise OSError("Target failed before commit")

        self.sink.before_create = fail_once
        self.assert_error("delivery_unconfirmed", self.tick, m)
        self.assertEqual(m.status()["cursor"], format_instant(self.base))
        self.assertEqual(len(self.sink.goals), 0)
        result = self.tick(Materializer(self.state_path), 31, max_batches=1)
        self.assertEqual(result["cursor"], format_instant(self.at(30)))
        self.assertEqual(len(self.sink.goals), 1)
        self.assertEqual(len(self.sink.calls), 2)

    def test_lost_reply_after_target_commit_recovers_with_readback(self):
        m = self.materializer()

        def lose_reply(number, spec):
            if number == 1:
                raise OSError("Target committed, reply lost")

        self.sink.after_create = lose_reply
        self.assert_error("delivery_unconfirmed", self.tick, m)
        self.assertEqual(m.status()["cursor"], format_instant(self.base))
        result = self.tick(Materializer(self.state_path), 31, max_batches=1)
        self.assertEqual(result["results"][0]["recovered"], 1)
        self.assertEqual(len(self.sink.goals), 1)
        self.assertEqual(len(self.sink.calls), 1)

    def test_hard_crash_after_target_commit_recovers_after_lease_expiry(self):
        m = self.materializer()
        self.sink.after_create = lambda *_: (_ for _ in ()).throw(Crash("after target commit"))
        with self.assertRaises(Crash):
            self.tick(m)
        self.assertEqual(self.ledger.deliveries()[0]["status"], "unconfirmed")
        self.sink.after_create = None
        result = self.tick(Materializer(self.state_path), 61, max_batches=1)
        self.assertEqual(result["results"][0]["recovered"], 1)
        self.assertEqual(len(self.sink.calls), 1)

    def test_restart_after_ledger_ack_before_cursor_commit_replays_ack(self):
        m = self.materializer()
        with patch.object(m, "_complete", side_effect=Crash("ledger ACK exists, cursor not committed")):
            with self.assertRaises(Crash):
                self.tick(m)
        saved = m.status()["active_batch"]
        self.assertEqual(self.ledger.deliveries()[0]["status"], "acknowledged")
        self.assertEqual(m.status()["cursor"], format_instant(self.base))
        restarted = Materializer(self.state_path)
        result = self.tick(restarted, 61, max_batches=1)
        self.assertEqual(result["results"][0]["batch_id"], saved["id"])
        self.assertEqual(result["results"][0]["replayed"], 1)
        self.assertEqual(result["cursor"], saved["before"])
        self.assertEqual(len(self.sink.calls), 1)

    def test_all_acknowledged_restart_is_not_blocked_by_new_catch_up_limit(self):
        dense = {"urt": "1", "kind": "rate", "start": format_instant(self.base), "every": "PT1S", "count": 3}
        config = self.config(document=dense, lookahead_seconds=60)
        config["binding"]["misfire"]["max_catch_up"] = 1
        m = Materializer(self.state_path, config)
        with patch.object(m, "_complete", side_effect=Crash("all three ACKed before cursor commit")):
            with self.assertRaises(Crash):
                self.tick(m, -1)
        self.assertEqual(len(self.sink.goals), 3)
        # Now all three would violate max_catch_up=1, although their handoffs
        # have already committed.  Recovery must only read terminal evidence.
        with patch.object(self.ledger, "materialize", side_effect=AssertionError("No new handoff on terminal recovery")):
            result = self.tick(Materializer(self.state_path), 31, max_batches=1)
        self.assertEqual(result["cursor"], format_instant(self.at(59)))
        self.assertEqual(result["results"][0]["replayed"], 3)
        self.assertIs(result["results"][0]["terminal_replay"], True)
        self.assertEqual(len(self.sink.calls), 3)

    def test_partial_receipts_cannot_bypass_current_catch_up_policy(self):
        dense = {"urt": "1", "kind": "rate", "start": format_instant(self.base), "every": "PT1S", "count": 3}
        config = self.config(document=dense, lookahead_seconds=60)
        config["binding"]["misfire"]["max_catch_up"] = 1
        m = Materializer(self.state_path, config)

        def fail_second(number, spec):
            if number == 2:
                raise OSError("Second target acceptance unknown")

        self.sink.before_create = fail_second
        self.assert_error("delivery_unconfirmed", self.tick, m, -1)
        self.assert_error("catch_up_limit", self.tick, Materializer(self.state_path), 31, max_batches=1)
        self.assertEqual(m.status()["cursor"], format_instant(self.base))
        self.assertEqual(len(self.sink.goals), 1)

    def test_changed_same_id_binding_is_refused_on_both_first_and_terminal_retry(self):
        original = self.config()
        self.ledger.materialize(original["binding"], original["descriptor"], after=self.base,
                                before=self.at(30), now=self.at(30), sink=self.sink)
        for variant in ("input", "policy"):
            with self.subTest(variant=variant):
                changed = deepcopy(original)
                if variant == "input":
                    changed["binding"]["goal_template"]["input"]["a"] = 999
                else:
                    # The goal spec itself stays byte-for-byte identical.  A
                    # spec-digest-only fix would miss this binding mutation.
                    changed["binding"]["misfire"]["grace"] = "PT60S"
                path = self.path / (variant + "-cursor.sqlite")
                m = Materializer(path, changed)
                self.assert_error("binding_conflict", self.tick, m)
                self.assertIsNotNone(m.status()["active_batch"])
                self.assert_error("binding_conflict", self.tick, Materializer(path))
                self.assertEqual(m.status()["cursor"], format_instant(self.base))
        self.assertEqual(len(self.sink.calls), 1)
        self.assertEqual(next(iter(self.sink.goals.values()))["spec"]["input"]["a"], 2)

    def test_changed_relative_anchor_cannot_terminal_replay_an_empty_batch(self):
        relative = {"urt": "1", "kind": "relative", "anchor": "urn:test:scope-event", "offset": "PT0S"}
        original = self.config(document=relative, anchors={"urn:test:scope-event": format_instant(self.at(10))})
        self.ledger.materialize(original["binding"], original["descriptor"], after=self.base,
                                before=self.at(30), now=self.at(30), sink=self.sink, anchors=original["anchors"])
        changed = deepcopy(original)
        changed["anchors"]["urn:test:scope-event"] = format_instant(self.at(120))
        m = Materializer(self.state_path, changed)
        self.assert_error("anchor_conflict", self.tick, m)
        self.assertEqual(m.status()["active_batch"]["planned"], 0)
        # No plan spec_digest exists in this empty horizon: the ledger's frozen
        # anchor/context proof must still be enforced before advancing it.
        self.assert_error("anchor_conflict", self.tick, Materializer(self.state_path))
        self.assertEqual(m.status()["cursor"], format_instant(self.base))
        self.assertEqual(len(self.sink.calls), 1)

    def test_unknown_effect_after_window_expiry_blocks_the_cursor(self):
        m = self.materializer()
        self.sink.before_create = lambda *_: (_ for _ in ()).throw(OSError("No authoritative commit receipt"))
        self.assert_error("delivery_unconfirmed", self.tick, m)
        self.sink.before_create = None
        self.assert_error("delivery_unconfirmed", self.tick, Materializer(self.state_path), 1000)
        status = m.status()
        self.assertEqual(status["cursor"], format_instant(self.base))
        self.assertIsNotNone(status["active_batch"])
        self.assertEqual(status["last_error"]["code"], "delivery_unconfirmed")
        self.assertEqual(len(self.sink.goals), 0)

    def test_explicit_not_submitted_and_empty_horizons_can_advance(self):
        m = self.materializer(window="PT60S")
        result = self.tick(m, 100)
        self.assertEqual(result["cursor"], format_instant(self.at(100)))
        self.assertEqual(result["completed_batches"], 2)
        self.assertEqual(self.ledger.deliveries()[0]["status"], "not_submitted")
        self.assertEqual(self.ledger.deliveries()[0]["decision"], "expired")
        self.assertEqual(self.sink.calls, [])

    def test_partial_horizons_keep_the_original_phase_without_dead_windows(self):
        m = self.materializer()
        first = self.tick(m, 25)
        second = self.tick(m, 75)
        self.assertEqual([(r["after"], r["before"]) for r in first["results"] + second["results"]],
                         [(format_instant(self.base), format_instant(self.at(25))),
                          (format_instant(self.at(25)), format_instant(self.at(60))),
                          (format_instant(self.at(60)), format_instant(self.at(75)))])
        same = self.tick(m, 75)
        self.assertEqual(same["completed_batches"], 0)
        self.assertEqual(same["stop_reason"], "caught_up")
        self.assertEqual(len(self.sink.goals), 1)

    def test_forward_jump_is_bounded_and_backward_clock_does_not_rewind(self):
        m = self.materializer(max_batches=2)
        result = self.tick(m, 3 * 86400)
        self.assertEqual(result["completed_batches"], 2)
        self.assertEqual(result["stop_reason"], "max_batches")
        self.assertEqual(result["cursor"], format_instant(self.at(120)))
        earlier = self.tick(m, -10)
        self.assertEqual(earlier["cursor"], result["cursor"])
        self.assertEqual(earlier["completed_batches"], 0)

    def test_lookahead_is_a_hard_upper_bound_and_pending_range_is_not_retimed(self):
        m = self.materializer(lookahead_seconds=30)
        with patch.object(self.ledger, "materialize", side_effect=URTError("delivery_unconfirmed", "interrupted")):
            self.assert_error("delivery_unconfirmed", self.tick, m, 30)
        saved = m.status()["active_batch"]
        self.assertEqual(saved["before"], format_instant(self.at(60)))
        backward = self.tick(Materializer(self.state_path), 0)
        self.assertEqual(backward["stop_reason"], "waiting_clock")
        self.assertEqual(backward["completed_batches"], 0)
        result = self.tick(Materializer(self.state_path), 31, max_batches=1)
        self.assertEqual(result["results"][0]["before"], saved["before"])
        self.assertLessEqual(parse_instant(result["results"][0]["before"]), self.at(61))

    def test_active_lease_returns_busy_without_a_second_handoff(self):
        m = self.materializer()
        entered, release = threading.Event(), threading.Event()

        def block(number, spec):
            entered.set()
            if not release.wait(5):
                raise AssertionError("Test release timeout")

        self.sink.before_create = block
        with ThreadPoolExecutor(max_workers=1) as pool:
            first = pool.submit(self.tick, m)
            try:
                self.assertTrue(entered.wait(5))
                second = Materializer(self.state_path).tick(now=self.at(30), owner="worker-b",
                         ledger=DeliveryLedger(self.ledger.path), sink=self.sink)
                self.assertEqual(second["stop_reason"], "busy")
                self.assertEqual(second["completed_batches"], 0)
                self.assertEqual(len(self.sink.calls), 1)
            finally:
                release.set()
            self.assertEqual(first.result(timeout=5)["completed_batches"], 1)

    def test_expired_claim_is_fenced_without_holding_sql_lock_during_sink_call(self):
        m = self.materializer()
        entered, release = threading.Event(), threading.Event()

        def block_first(number, spec):
            if number == 1:
                entered.set()
                if not release.wait(8):
                    raise AssertionError("Test release timeout")

        self.sink.before_create = block_first
        with ThreadPoolExecutor(max_workers=2) as pool:
            original = pool.submit(self.tick, m)
            try:
                self.assertTrue(entered.wait(5))
                takeover = pool.submit(Materializer(self.state_path).tick, now=self.at(61), owner="worker-b",
                                       ledger=DeliveryLedger(self.ledger.path), sink=self.sink, max_batches=1)
                result = takeover.result(timeout=5)  # Would block if A held the cursor DB write lock.
                self.assertEqual(result["cursor"], format_instant(self.at(30)))
                completed_fence = m.status()["fence"]
            finally:
                release.set()
            with self.assertRaises(URTError) as raised:
                original.result(timeout=5)
            self.assertEqual(raised.exception.code, "materializer_lease_lost")
        self.assertEqual(m.status()["cursor"], format_instant(self.at(30)))
        self.assertEqual(m.status()["fence"], completed_fence)
        self.assertEqual(len(self.sink.goals), 1)

    def test_elapsed_lease_expiry_without_a_contender_cannot_commit_cursor(self):
        m = self.materializer(lease_seconds=1)
        clock = [0.0]
        self.sink.after_create = lambda *_: clock.__setitem__(0, 2.0)
        with patch("uritime_urt.materializer.time.monotonic", side_effect=lambda: clock[0]):
            self.assert_error("materializer_lease_lost", self.tick, m)
        self.assertEqual(m.status()["cursor"], format_instant(self.base))
        self.assertEqual(self.ledger.deliveries()[0]["status"], "acknowledged")
        self.sink.after_create = None
        result = self.tick(Materializer(self.state_path), 33, max_batches=1)
        self.assertEqual(result["results"][0]["replayed"], 1)

    def test_target_change_during_a_call_keeps_effect_unconfirmed(self):
        m = self.materializer()
        self.sink.after_create = lambda *_: setattr(self.sink, "target_id", "test:replacement")
        self.assert_error("target_conflict", self.tick, m)
        self.assertEqual(m.status()["cursor"], format_instant(self.base))
        self.assertEqual(self.ledger.deliveries()[0]["status"], "unconfirmed")

    def test_frozen_anchor_target_ledger_and_budget_cannot_change(self):
        m = self.materializer()
        self.assert_error("invalid_materializer_config", self.tick, m, max_batches=11)
        other = IdempotentSink("test:other")
        self.assert_error("target_conflict", m.tick, now=self.at(30), owner="worker-b", ledger=self.ledger, sink=other)
        self.assertEqual(m.status()["fence"], 0)
        self.tick(m)
        other_ledger = DeliveryLedger(self.path / "different-ledger.sqlite")
        self.assert_error("materializer_ledger_conflict", m.tick, now=self.at(90), owner="worker-b",
                          ledger=other_ledger, sink=self.sink)
        relative = {"urt": "1", "kind": "relative", "anchor": "urn:test:observed", "offset": "PT10S"}
        config = self.config(document=relative, anchors={"urn:test:observed": format_instant(self.base)})
        path = self.path / "relative.sqlite"
        Materializer(path, config)
        config["anchors"]["urn:test:observed"] = format_instant(self.at(1))
        self.assert_error("materializer_conflict", Materializer, path, config)

    def test_incomplete_delivery_report_cannot_advance_cursor(self):
        m = self.materializer()
        result = {"target_id": self.sink.target_id, "binding_id": m.config["binding"]["id"],
                  "planned": 1, "submitted": 0, "replayed": 0, "recovered": 0,
                  "decisions": {"submit": 1}, "deliveries": []}
        with patch.object(self.ledger, "materialize", return_value=result):
            self.assert_error("delivery_unconfirmed", self.tick, m)
        self.assertEqual(m.status()["cursor"], format_instant(self.base))

    def test_invalid_plan_does_not_claim_or_stage_a_batch(self):
        dense = {"urt": "1", "kind": "rate", "start": format_instant(self.base), "every": "PT1S"}
        m = self.materializer(document=dense, limit=1)
        before = self.state_path.read_bytes()
        self.assert_error("occurrence_limit", self.tick, m)
        self.assertEqual(self.state_path.read_bytes(), before)
        self.assertIsNone(m.status()["active_batch"])
        self.assertEqual(self.sink.calls, [])

    def test_unknown_database_and_changed_schema_are_left_unchanged(self):
        foreign = self.path / "foreign.sqlite"
        with closing(sqlite3.connect(foreign)) as db, db:
            db.execute("CREATE TABLE unrelated(data TEXT)")
        before = foreign.read_bytes()
        self.assert_error("materializer_schema", Materializer, foreign, self.config())
        self.assertEqual(foreign.read_bytes(), before)
        m = self.materializer()
        with closing(sqlite3.connect(self.state_path)) as db, db:
            db.execute("UPDATE meta SET value='999' WHERE key='schema_version'")
        before = self.state_path.read_bytes()
        self.assert_error("materializer_schema", self.tick, m)
        self.assertEqual(self.state_path.read_bytes(), before)

    def test_atomic_creation_refuses_a_competing_foreign_database(self):
        original_exists = Path.exists
        state = {"injected": False}

        def race(candidate):
            if candidate == self.state_path and not state["injected"]:
                state["injected"] = True
                with closing(sqlite3.connect(self.state_path)) as db, db:
                    db.execute("CREATE TABLE foreign_data(payload TEXT)")
                state["hash"] = hashlib.sha256(self.state_path.read_bytes()).hexdigest()
                return False
            return original_exists(candidate)

        with patch.object(Path, "exists", race):
            self.assert_error("materializer_schema", Materializer, self.state_path, self.config())
        self.assertTrue(state["injected"])
        self.assertEqual(hashlib.sha256(self.state_path.read_bytes()).hexdigest(), state["hash"])

    def test_legacy_acknowledgement_target_upgrade_can_replay_in_materializer(self):
        store = IdempotentSink()
        store.path = self.path / "fake-store.sqlite"
        legacy = StoreSink(store, legacy_path_identity=True)
        config = self.config()
        first = self.ledger.materialize(config["binding"], config["descriptor"], after=self.base,
                                        before=self.at(30), now=self.at(30), sink=legacy)
        self.assertEqual(first["submitted"], 1)
        old_target = legacy.target_id
        store.identity = lambda: {"schema": "autodo.store-identity/v1",
                                  "database_uuid": "b9ab6db0-aa68-44d9-99c4-c5c532b12270", "generation": 1}
        modern = StoreSink(store)
        self.ledger.upgrade_target(config["binding"]["id"], expected_old_target=old_target, sink=modern)
        receipt = self.ledger.deliveries()[0]["receipt"]
        self.assertEqual(receipt["target_id"], modern.target_id)
        self.assertEqual(receipt["previous_receipt_target_id"], old_target)
        config["target_id"] = modern.target_id
        m = Materializer(self.state_path, config)
        result = m.tick(now=self.at(30), owner="worker-a", ledger=self.ledger, sink=modern)
        self.assertEqual(result["cursor"], format_instant(self.at(30)))
        self.assertEqual(result["results"][0]["replayed"], 1)
        self.assertEqual(len(store.calls), 1)


if __name__ == "__main__":
    unittest.main()
