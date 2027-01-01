"""Negative controls for the local test run record. Do not invoke the suite recursively."""

from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools import test_run_record as runner


BINDING = {
    "sources": {"urt": {"commit": "a" * 40, "state": "clean", "inputs_sha256": "b" * 64}},
    "python": "3.12.0", "implementation": "CPython", "dependencies": {"tzdata": "2026.6"},
}
GOOD = {"run": 2, "passed": 2, "failed": 0, "skipped": 0}


class RunRecordTests(unittest.TestCase):
    def observe(self, results=None, before=BINDING, after=BINDING):
        with patch.object(runner, "binding", side_effect=[before, after]), \
                patch.object(runner, "run_suite", side_effect=results or [(0, GOOD), (0, GOOD)]):
            return runner.run()

    def verify(self, record, current=BINDING, expected=None):
        with patch.object(runner, "binding", return_value=current), \
                patch.object(runner, "run_suite", side_effect=AssertionError("check must be read only")):
            return runner.check(runner.encode(record), expected=expected)

    def test_round_trip_and_external_pin(self):
        record = self.observe()
        self.assertEqual(record["outcome"], "PASS")
        self.assertTrue(self.verify(record, expected=record["sha256"]))
        self.assertFalse(self.verify(record, expected="0" * 64))
        self.assertEqual(record["suites"], {"core": GOOD, "graph": GOOD})
        self.assertFalse(record["acceptance"])
        self.assertEqual(record["production"], "HOLD")

    def test_modified_moving_or_unrelated_sources_cannot_pass(self):
        record = self.observe()
        for key, value in (("commit", "c" * 40), ("state", "modified"), ("inputs_sha256", "d" * 64)):
            current = deepcopy(BINDING)
            current["sources"]["urt"][key] = value
            self.assertFalse(self.verify(record, current))
            self.assertEqual(self.observe(after=current)["outcome"], "UNBOUND")
        dirty = deepcopy(BINDING)
        dirty["sources"]["urt"]["state"] = "modified"
        self.assertEqual(self.observe(before=dirty, after=dirty)["outcome"], "UNBOUND")
        self.assertFalse(self.verify(record, dict(BINDING, python="3.11.0")))
        self.assertFalse(self.verify(record, dict(BINDING, dependencies={"tzdata": "different"})))

    def test_changed_fields_and_impossible_counts_are_rejected(self):
        record = self.observe()
        for field in record:
            with self.subTest(field=field):
                self.assertFalse(self.verify({**record, field: None}))
        for invalid in (None, {}, "bad", dict(GOOD, run=True), dict(GOOD, passed=0), dict(GOOD, skipped=-1)):
            changed = deepcopy(record)
            changed["suites"]["core"] = invalid
            del changed["sha256"]
            changed["sha256"] = sha256(runner.encode(changed)).hexdigest()
            self.assertFalse(self.verify(changed))

    def test_failures_interruptions_and_missing_counts(self):
        for result, outcome in (
            ((1, dict(GOOD, passed=1, failed=1)), "FAILED"),
            ((0, dict(GOOD, passed=1, failed=1)), "FAILED"),
            ((130, None), "INTERRUPTED"),
            (KeyboardInterrupt(), "INTERRUPTED"),
            ((0, None), "INCOMPLETE"),
            ((0, dict(GOOD, passed=1, skipped=1)), "INCOMPLETE"),
        ):
            with self.subTest(outcome=outcome):
                record = self.observe([result, (0, GOOD)])
                self.assertEqual(record["outcome"], outcome)
                self.assertFalse(self.verify(record))

    def test_malformed_and_extended_records_rejected_even_with_new_checksum(self):
        record = self.observe()
        self.assertFalse(runner.check(b"garbage"))
        self.assertFalse(runner.check(runner.encode(record) + b" "))
        for field, value in (("debug", "host"), ("started_at", "invalid"), ("exit_code", False),
                             ("ended_at", "2000-01-01T00:00:00+00:00"), ("suites", []),
                             ("suites", {"core": GOOD}), ("acceptance", True), ("production", "OK")):
            changed = {**record, field: value}
            del changed["sha256"]
            changed["sha256"] = sha256(runner.encode(changed)).hexdigest()
            with self.subTest(field=field):
                self.assertFalse(self.verify(changed))

    def test_cli_writes_new_files_only_and_checks_without_mutation(self):
        from contextlib import redirect_stdout, redirect_stderr
        import io
        from tempfile import TemporaryDirectory
        record = self.observe()
        with TemporaryDirectory() as folder, redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            target = Path(folder) / "record.json"
            with patch.object(sys, "argv", ["tool", "run", "--output", str(target)]), \
                    patch.object(runner, "run", return_value=record) as run:
                self.assertEqual(runner.main(), 0)
                self.assertEqual(runner.main(), 2)
                run.assert_called_once()
            raw = target.read_bytes()
            self.assertEqual(raw, runner.encode(record))
            with patch.object(sys, "argv", ["tool", "check", str(target), "--expect-sha256", record["sha256"]]), \
                    patch.object(runner, "binding", return_value=BINDING):
                self.assertEqual(runner.main(), 0)
                self.assertEqual(target.read_bytes(), raw)
                target.write_bytes(raw + b"\n")
                self.assertEqual(runner.main(), 1)
                self.assertEqual(target.read_bytes(), raw + b"\n")

    def test_child_diagnostics_do_not_enter_the_record(self):
        from subprocess import CompletedProcess
        for output in (b"secret", b'{"detail":"host"}', b'{"run":0,"passed":0,"failed":0,"skipped":0}'):
            with patch.object(runner.subprocess, "run", return_value=CompletedProcess([], 0, stdout=output)):
                self.assertEqual(runner.run_suite("core", None), (0, None))

    def test_source_digest_uses_actual_bytes_without_disclosing_paths(self):
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as folder:
            root = Path(folder)
            name = "private-host-name"
            args = [b"a" * 40, b"", name.encode() + b"\0"]
            with patch.object(runner, "git", side_effect=args * 2):
                (root / name).write_bytes(b"first")
                old = runner.source(root)
                (root / name).write_bytes(b"second")
                new = runner.source(root)
            self.assertNotEqual(old["inputs_sha256"], new["inputs_sha256"])
            self.assertNotIn(folder, json.dumps(old))
            self.assertNotIn(name, json.dumps(old))
