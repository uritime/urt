"""Public CLI integration tests, using subprocesses and temporary state only.

The optional AUTODO_SOURCE smoke test materializes one goal and replays the
handoff.  It never starts a worker, model, proxy, or operation executor.
"""

from __future__ import annotations

import hashlib
import json
import os
from contextlib import closing
import sqlite3
import subprocess
import sys
import unittest
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory


PROJECT = Path(__file__).resolve().parents[1]
AUTODO_SOURCE = os.environ.get("AUTODO_SOURCE")
INSTANT = {"urt": "1", "kind": "instant", "at": "2026-11-18T09:00:00Z"}
TEMPLATE = {
    "objective": "Dodaj 2 i 3 i zachowaj wynik.",
    "input": {"a": 2, "b": 3},
    "success": {"path": "/result", "equals": 5},
    "allowed_operations": ["math.add"],
}
HORIZON = ("--after", "2026-11-18T08:59:00Z", "--before", "2026-11-18T09:01:00Z",
           "--now", "2026-11-18T09:00:00Z")


class CLITests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory(prefix="urt-cli-")
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)
        # This package wins over any installed Autodo SDK.  A plan succeeds only
        # if no attempt is made to import the external execution package.
        self.import_guard = self.base / "forbid-sdk"
        guard_package = self.import_guard / "subactor_autonomy"
        guard_package.mkdir(parents=True)
        (guard_package / "__init__.py").write_text(
            "raise RuntimeError('Autodo SDK import forbidden in this CLI test')\n", encoding="utf-8")

    def json_file(self, name, value):
        path = self.base / name
        path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
        return path

    def cli(self, *arguments, stdin=None, forbid_sdk=False, autodo_source=None):
        env = os.environ.copy()
        paths = [str(PROJECT / "src")]
        if forbid_sdk:
            paths.append(str(self.import_guard))
        if autodo_source:
            paths.append(str(Path(autodo_source).resolve() / "src"))
        env["PYTHONPATH"] = os.pathsep.join(paths)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        return subprocess.run([sys.executable, "-m", "uritime_urt", *map(str, arguments)],
                              input=stdin, text=True, encoding="utf-8", capture_output=True,
                              cwd=self.base, env=env, timeout=30, check=False)

    def success(self, result):
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        return json.loads(result.stdout)

    def error(self, result, code=None):
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertNotIn("Traceback", result.stderr)
        value = json.loads(result.stderr)
        self.assertIs(value["ok"], False)
        self.assertIsInstance(value["code"], str)
        if code:
            self.assertEqual(value["code"], code)
        return value

    def binding_files(self, *, forbid_sdk=False):
        descriptor = self.json_file("instant.json", INSTANT)
        template = self.json_file("goal-template.json", TEMPLATE)
        binding = self.base / "binding.json"
        created = self.cli("binding", descriptor, "--id", "cli-math-v1", "--template", template,
                           "--window", "PT300S", "--output", binding, forbid_sdk=forbid_sdk)
        self.assertEqual(created.returncode, 0, created.stderr)
        self.assertEqual(created.stdout, "")
        payload = json.loads(binding.read_text(encoding="utf-8"))
        self.assertEqual(payload["goal_template"], TEMPLATE)
        return descriptor, binding, payload

    def test_schedule_inline_validate_expand_pipeline(self):
        scheduled = self.cli("schedule", "--dtstart", "2026-03-28T02:30:00", "--tzid", "Europe/Warsaw",
                             "--rrule", "FREQ=DAILY;COUNT=3", forbid_sdk=True)
        document = self.success(scheduled)
        self.assertEqual(document["kind"], "schedule")
        self.assertEqual(set(document["tzdb"]), {"iana", "sha256"})

        encoded = self.cli("encode", "-", "--inline", stdin=scheduled.stdout, forbid_sdk=True)
        self.assertEqual(encoded.returncode, 0, encoded.stderr)
        uri = encoded.stdout.strip()
        self.assertTrue(uri.startswith("urt:v1:json:"))
        validated = self.success(self.cli("validate", uri, forbid_sdk=True))
        self.assertIs(validated["valid"], True)
        self.assertEqual(validated["document"], document)

        expanded = self.success(self.cli("expand", uri, "--after", "2026-03-28T00:00:00Z",
                                        "--before", "2026-04-01T00:00:00Z", forbid_sdk=True))
        self.assertIs(expanded["complete"], True)
        self.assertEqual(expanded["reference"], validated["reference"])
        self.assertEqual([row["due"] for row in expanded["occurrences"]],
                         ["2026-03-28T01:30:00Z", "2026-03-30T00:30:00Z", "2026-03-31T00:30:00Z"])
        self.assertEqual(len({row["occurrence_id"] for row in expanded["occurrences"]}), 3)

    def test_malformed_json_is_exit_two_without_a_traceback(self):
        self.error(self.cli("validate", "-", stdin='{"urt":"1",', forbid_sdk=True), "invalid_json")

    def test_hash_reference_requires_explicit_existing_registry(self):
        descriptor = self.json_file("instant.json", INSTANT)
        encoded = self.cli("encode", descriptor, forbid_sdk=True)
        self.assertEqual(encoded.returncode, 0, encoded.stderr)
        reference = encoded.stdout.strip()
        self.assertTrue(reference.startswith("urt:v1:sha256:"))
        self.error(self.cli("validate", reference, forbid_sdk=True), "unresolved_reference")

        registry = self.base / "references.sqlite"
        self.error(self.cli("validate", reference, "--registry", registry, forbid_sdk=True), "registry_missing")
        self.assertFalse(registry.exists())
        registered = self.success(self.cli("register", descriptor, "--registry", registry, forbid_sdk=True))
        self.assertEqual(registered["reference"], reference)
        validated = self.success(self.cli("validate", reference, "--registry", registry, forbid_sdk=True))
        self.assertEqual(validated["document"], INSTANT)

    def test_anchor_and_relative_expansion_use_immutable_observed_time(self):
        registry = self.base / "anchors.sqlite"
        anchor_id = "urn:example:order:cli-42"
        descriptor = self.json_file("relative.json", {"urt": "1", "kind": "relative",
                                                       "anchor": anchor_id, "offset": "PT30S"})
        query = ("expand", descriptor, "--after", "2026-11-18T09:00:00Z", "--before", "2026-11-18T09:01:00Z")
        self.error(self.cli(*query, forbid_sdk=True), "unresolved_anchor")
        created = self.success(self.cli("anchor", "--registry", registry, "--id", anchor_id,
                                       "--at", "2026-11-18T10:00:00+01:00", "--evidence", "test observation",
                                       forbid_sdk=True))
        self.assertEqual(created["instant"], "2026-11-18T09:00:00Z")
        first = self.success(self.cli(*query, "--registry", registry, forbid_sdk=True))
        self.assertEqual([item["due"] for item in first["occurrences"]], ["2026-11-18T09:00:30Z"])
        self.error(self.cli("anchor", "--registry", registry, "--id", anchor_id,
                            "--at", "2026-11-18T09:01:00Z", "--evidence", "test observation", forbid_sdk=True),
                   "anchor_conflict")
        replay = self.success(self.cli(*query, "--registry", registry, forbid_sdk=True))
        self.assertEqual(replay, first)

    def test_binding_and_plan_need_no_autodo_import_or_database(self):
        descriptor, binding, _ = self.binding_files(forbid_sdk=True)
        before = {str(path.relative_to(self.base)) for path in self.base.rglob("*")}
        result = self.success(self.cli("autodo", "plan", descriptor, "--binding", binding, *HORIZON,
                                       forbid_sdk=True))
        self.assertEqual(result["mode"], "plan")
        self.assertIs(result["state_mutated"], False)
        self.assertIs(result["autodo_imported"], False)
        self.assertEqual(len(result["plan"]), 1)
        item = result["plan"][0]
        self.assertEqual(item["decision"], "submit")
        spec = item["goal_spec"]
        for key, value in TEMPLATE.items():
            self.assertEqual(spec[key], value)
        self.assertEqual(spec["not_before"], "2026-11-18T09:00:00Z")
        self.assertEqual(spec["deadline"], "2026-11-18T09:05:00Z")
        self.assertEqual(spec["max_runs"], 1)
        self.assertNotIn("repeat_seconds", spec)
        self.assertEqual({str(path.relative_to(self.base)) for path in self.base.rglob("*")}, before)

    def test_invalid_plan_cannot_create_ledger_or_autodo_database(self):
        descriptor, binding, payload = self.binding_files(forbid_sdk=True)
        payload["goal_template"]["repeat_seconds"] = 60
        binding.write_text(json.dumps(payload), encoding="utf-8")
        ledger = self.base / "state" / "deliveries.sqlite"
        autodo = self.base / "state" / "autodo.sqlite"
        self.error(self.cli("autodo", "plan", descriptor, "--binding", binding, *HORIZON, forbid_sdk=True),
                   "invalid_goal_template")
        self.error(self.cli("autodo", "apply", descriptor, "--binding", binding, *HORIZON,
                            "--ledger", ledger, "--autodo-db", autodo, forbid_sdk=True), "invalid_goal_template")
        self.assertFalse(ledger.exists())
        self.assertFalse(autodo.exists())
        self.assertFalse(ledger.parent.exists())

    def test_unknown_autodo_database_is_checked_before_sdk_or_ledger_creation(self):
        descriptor, binding, _ = self.binding_files(forbid_sdk=True)
        ledger = self.base / "deliveries.sqlite"
        autodo = self.base / "foreign.sqlite"
        with closing(sqlite3.connect(autodo)) as db, db:
            db.execute("CREATE TABLE foreign_data(payload TEXT)")
            db.execute("INSERT INTO foreign_data VALUES('preserve')")
        before = hashlib.sha256(autodo.read_bytes()).hexdigest()
        self.error(self.cli("autodo", "apply", descriptor, "--binding", binding, *HORIZON,
                            "--ledger", ledger, "--autodo-db", autodo, forbid_sdk=True), "autodo_schema")
        self.assertFalse(ledger.exists())
        self.assertEqual(hashlib.sha256(autodo.read_bytes()).hexdigest(), before)

    @unittest.skipUnless(AUTODO_SOURCE, "Set AUTODO_SOURCE for the explicit real Store CLI smoke test")
    def test_real_autodo_apply_then_replay_creates_one_unexecuted_goal(self):
        source = Path(AUTODO_SOURCE).resolve()
        self.assertTrue((source / "src/subactor_autonomy/store.py").is_file(),
                        "AUTODO_SOURCE must name the reviewed Autodo source checkout")
        descriptor, binding, _ = self.binding_files(forbid_sdk=True)
        ledger = self.base / "deliveries.sqlite"
        autodo = self.base / "autodo.sqlite"
        arguments = ("autodo", "apply", descriptor, "--binding", binding, *HORIZON,
                     "--ledger", ledger, "--autodo-db", autodo)
        first = self.success(self.cli(*arguments, autodo_source=source))
        replay = self.success(self.cli(*arguments, autodo_source=source))
        self.assertEqual((first["planned"], first["submitted"], first["replayed"]), (1, 1, 0))
        self.assertEqual((replay["planned"], replay["submitted"], replay["replayed"]), (1, 0, 1))
        goal_id = first["deliveries"][0]["goal_id"]
        self.assertEqual(replay["deliveries"][0]["goal_id"], goal_id)
        self.assertEqual(first["deliveries"][0]["status"], "acknowledged")
        with closing(sqlite3.connect(autodo.as_uri() + "?mode=ro", uri=True)) as db, db:
            rows = db.execute("SELECT id,status,payload FROM goals").fetchall()
            self.assertEqual(len(rows), 1)
            self.assertEqual((rows[0][0], rows[0][1]), (goal_id, "scheduled"))
            goal = json.loads(rows[0][2])
            for key, value in TEMPLATE.items():
                self.assertEqual(goal["spec"][key], value)
            self.assertIsNone(goal["repeat_seconds"])
            self.assertEqual(goal["start_at"], datetime.fromisoformat("2026-11-18T09:00:00+00:00").timestamp())
            self.assertEqual(goal["deadline_at"], datetime.fromisoformat("2026-11-18T09:05:00+00:00").timestamp())
            self.assertEqual(db.execute("SELECT type FROM events").fetchall(), [("goal.created",)])
            self.assertEqual(db.execute("SELECT COUNT(*) FROM actions").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
