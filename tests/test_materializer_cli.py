"""Public CLI workflows for persistent horizons and explicit identity upgrades."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from uritime_urt import to_uri

ROOT = Path(__file__).resolve().parents[1]
AUTODO = os.environ.get("AUTODO_SOURCE")


class MaterializerCLIBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)
        self.environment = os.environ.copy()
        self.environment["PYTHONPATH"] = str(ROOT / "src")
        self.environment["PYTHONDONTWRITEBYTECODE"] = "1"
        if AUTODO:
            self.environment["PYTHONPATH"] += os.pathsep + str(Path(AUTODO).resolve() / "src")
        self.doc = {"urt": "1", "kind": "rate", "start": "2026-11-18T12:00:00Z", "every": "PT60S", "count": 4}
        self.binding = {"schema": "urt.autodo-binding/v1", "id": "cli-materializer-v1", "reference": to_uri(self.doc),
                        "window": "PT120S", "misfire": {"policy": "skip", "grace": "PT30S", "max_catch_up": 10},
                        "goal_template": {"objective": "Dodaj a i b dla wystąpienia.", "input": {"a": 2, "b": 3},
                                          "success": {"path": "/result", "equals": 5}, "allowed_operations": ["math.add"]}}
        self.write("descriptor.json", self.doc); self.write("binding.json", self.binding)

    def write(self, name, value):
        target = self.path / name
        target.write_text(json.dumps(value), encoding="utf-8")
        return target

    def cli(self, *args, code=0):
        outcome = subprocess.run([sys.executable, "-m", "uritime_urt", *map(str, args)], cwd=self.path,
                                 env=self.environment, capture_output=True, text=True, timeout=30)
        self.assertEqual(code, outcome.returncode, outcome.stdout + outcome.stderr)
        output = outcome.stdout if code == 0 else outcome.stderr
        return json.loads(output) if output.strip() else None

    def configure(self, target="fixture:materializer-cli"):
        self.cli("materializer", "config", "descriptor.json", "--binding", "binding.json", "--id", "office-test",
                 "--target-id", target, "--start", self.doc["start"], "--batch-seconds", "60",
                 "--lookahead-seconds", "120", "--max-batches", "2", "--output", "config.json")
        return json.loads((self.path / "config.json").read_text())


class MaterializerConfigCLITests(MaterializerCLIBase):
    def test_config_init_and_readonly_status_without_target(self):
        config = self.configure()
        self.assertFalse((self.path / "state.sqlite").exists())
        first = self.cli("materializer", "init", "--config", "config.json", "--state", "state.sqlite")
        second = self.cli("materializer", "status", "--state", "state.sqlite")
        self.assertEqual(first["config_digest"], second["config_digest"])
        self.assertEqual(second["cursor"], config["start"])
        self.assertIsNone(second["active_batch"])

    def test_invalid_configuration_and_missing_status_create_no_state(self):
        config = self.configure(); config["batch_seconds"] = 0
        self.write("invalid.json", config)
        self.cli("materializer", "init", "--config", "invalid.json", "--state", "missing/state.sqlite", code=2)
        self.assertFalse((self.path / "missing").exists())
        self.cli("materializer", "status", "--state", "missing/state.sqlite", code=2)
        self.assertFalse((self.path / "missing").exists())

    def test_new_id_or_target_does_not_silently_replace_existing_configuration(self):
        config = self.configure()
        self.cli("materializer", "init", "--config", "config.json", "--state", "state.sqlite")
        before = (self.path / "state.sqlite").read_bytes()
        config["target_id"] = "fixture:other-target"; self.write("changed.json", config)
        self.cli("materializer", "init", "--config", "changed.json", "--state", "state.sqlite", code=2)
        self.assertEqual(before, (self.path / "state.sqlite").read_bytes())


@unittest.skipUnless(AUTODO, "Set AUTODO_SOURCE for real Store materializer CLI integration")
class RealMaterializerCLITests(MaterializerCLIBase):
    def setUp(self):
        super().setUp()
        sys.path.insert(0, str(Path(AUTODO).resolve() / "src"))
        from subactor_autonomy.store import Store
        self.Store = Store
        self.store = Store(self.path / "autonomy.db")
        info = self.cli("autodo", "identity", "--autodo-db", "autonomy.db")
        self.target_id = info["target_id"]
        self.assertTrue(self.target_id.startswith("autodo-store/v1:"))
        self.configure(self.target_id)
        self.cli("materializer", "init", "--config", "config.json", "--state", "state.sqlite")

    def tick(self, now, *extra, code=0):
        return self.cli("materializer", "tick", "--state", "state.sqlite", "--ledger", "deliveries.sqlite",
                        "--autodo-db", "autonomy.db", "--now", now, *extra, code=code)

    def test_public_tick_restarts_and_advances_without_duplicate_goals(self):
        first = self.tick("2026-11-18T12:00:00Z")
        self.assertEqual(first["completed_batches"], 2)
        self.assertEqual(first["cursor"], "2026-11-18T12:02:00Z")
        second = self.tick("2026-11-18T12:01:00Z")
        self.assertEqual(second["cursor"], "2026-11-18T12:03:00Z")
        self.tick("2026-11-18T12:01:00Z")
        goals = self.store.goals()
        self.assertEqual(len(goals), 3)
        self.assertTrue(all(g["status"] == "scheduled" for g in goals))
        self.assertEqual(sum(e["type"] == "goal.created" for e in self.store.events()), 3)
        self.assertEqual(sum(len(self.store.actions(g["id"])) for g in goals), 0)

    def test_target_replacement_is_refused_before_ledger_creation(self):
        # Closed Store methods open their own connection; no live handle is held.
        (self.path / "autonomy.db").rename(self.path / "previous.db")
        self.Store(self.path / "autonomy.db")
        outcome = self.tick("2026-11-18T12:00:00Z", code=2)
        self.assertEqual(outcome["code"], "target_conflict")
        self.assertFalse((self.path / "deliveries.sqlite").exists())

    def test_invalid_budget_and_overlapping_paths_create_no_ledger(self):
        self.tick("2026-11-18T12:00:00Z", "--max-batches", "0", code=2)
        self.assertFalse((self.path / "deliveries.sqlite").exists())
        self.cli("materializer", "tick", "--state", "state.sqlite", "--ledger", "state.sqlite",
                 "--autodo-db", "autonomy.db", "--now", "2026-11-18T12:00:00Z", code=2)
        self.assertEqual(self.cli("materializer", "status", "--state", "state.sqlite")["cursor"], self.doc["start"])

    def test_run_is_bounded_by_max_ticks(self):
        outcome = self.cli("materializer", "run", "--state", "state.sqlite", "--ledger", "deliveries.sqlite",
                           "--autodo-db", "autonomy.db", "--max-ticks", "1", "--poll-seconds", "0.05")
        self.assertIn("cursor", outcome)
        self.assertLessEqual(outcome["completed_batches"], 2)

    def test_public_upgrade_target_verifies_previous_handoff(self):
        from uritime_urt.autodo import DeliveryLedger
        from uritime_urt.timeutil import parse_instant
        store = self.store
        class LegacySink:
            target_id = "autodo-sqlite-path/v1:" + store.path.as_uri()
            def create_goal(self, spec, *, now):
                return store.create_goal(spec, now=now.timestamp())
            def get_goal(self, goal_id):
                return store.get_goal(goal_id)
        ledger = DeliveryLedger(self.path / "old-ledger.sqlite")
        ledger.materialize(self.binding, self.doc, after=parse_instant("2026-11-18T12:00:00Z"),
                           before=parse_instant("2026-11-18T12:01:00Z"), now=parse_instant("2026-11-18T12:00:00Z"), sink=LegacySink())
        self.cli("autodo", "upgrade-target", "--autodo-db", "autonomy.db", "--ledger", "old-ledger.sqlite",
                 "--binding-id", self.binding["id"], "--expected-old-target", LegacySink.target_id)
        self.assertEqual(ledger.deliveries()[0]["target_id"], self.target_id)
        self.assertEqual(len(self.store.goals()), 1)


if __name__ == "__main__":
    unittest.main()
