"""Tests for read-only 3-store manifest inspection and URT-002 Materializer qualification."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from contextlib import closing
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from uritime_urt import to_uri
from uritime_urt.autodo import DeliveryLedger
from uritime_urt.errors import URTError
from uritime_urt.materializer import Materializer
from uritime_urt.materializer_qualification import (
    _load_autodo_store_cls,
    inspect_three_store_manifest,
    run_materializer_qualification,
)


ROOT = Path(__file__).resolve().parents[1]
AUTODO = os.environ.get("AUTODO_SOURCE")


class ThreeStoreManifestOfflineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.doc = {"urt": "1", "kind": "rate", "start": "2026-11-18T12:00:00Z", "every": "PT60S", "count": 2}
        self.binding = {
            "schema": "urt.autodo-binding/v1",
            "id": "offline-manifest-v1",
            "reference": to_uri(self.doc),
            "window": "PT120S",
            "misfire": {"policy": "skip", "grace": "PT30S", "max_catch_up": 5},
            "goal_template": {
                "objective": "Verify read-only inspection.",
                "input": {"a": 1},
                "success": {"path": "/ok", "equals": True},
                "allowed_operations": ["math.add"],
            },
        }
        self.state_path = self.dir / "state.sqlite"
        self.ledger_path = self.dir / "ledger.sqlite"
        cfg = {
            "schema": "urt.materializer/v1",
            "id": "offline-job",
            "descriptor": self.doc,
            "binding": self.binding,
            "anchors": {},
            "target_id": "test:target-v1",
            "start": self.doc["start"],
            "batch_seconds": 60,
        }
        Materializer(self.state_path, cfg)
        DeliveryLedger(self.ledger_path)

    def test_inspect_manifest_without_autodo_does_not_mutate_files(self) -> None:
        state_sha = hashlib.sha256(self.state_path.read_bytes()).hexdigest()
        ledger_sha = hashlib.sha256(self.ledger_path.read_bytes()).hexdigest()

        manifest = inspect_three_store_manifest(self.state_path, self.ledger_path)

        self.assertEqual(manifest["schema"], "urt.materializer-manifest/v1")
        self.assertTrue(manifest["read_only"])
        self.assertTrue(manifest["consistent"])
        self.assertIsNone(manifest["target_store"])
        self.assertEqual(manifest["ledger"]["total_deliveries"], 0)
        self.assertEqual(hashlib.sha256(self.state_path.read_bytes()).hexdigest(), state_sha)
        self.assertEqual(hashlib.sha256(self.ledger_path.read_bytes()).hexdigest(), ledger_sha)

    def test_inspect_manifest_rejects_symlinks_overlap_and_foreign_autodo_db(self) -> None:
        with self.assertRaises(URTError) as overlap:
            inspect_three_store_manifest(self.state_path, self.state_path)
        self.assertEqual(overlap.exception.code, "state_path_conflict")

        link = self.dir / "link.sqlite"
        link.symlink_to(self.state_path)
        with self.assertRaises(URTError) as sym:
            inspect_three_store_manifest(link, self.ledger_path)
        self.assertEqual(sym.exception.code, "materializer_path")

        foreign = self.dir / "foreign.db"
        with closing(sqlite3.connect(foreign)) as db, db:
            db.execute("CREATE TABLE other(x TEXT)")
        before = foreign.read_bytes()
        with self.assertRaises(URTError) as schema_err:
            inspect_three_store_manifest(self.state_path, self.ledger_path, foreign)
        self.assertEqual(schema_err.exception.code, "autodo_schema")
        self.assertEqual(foreign.read_bytes(), before)

    def test_cli_inspect_manifest_emits_json_and_errors_cleanly(self) -> None:
        env = os.environ.copy()
        env["PYTHONPATH"] = str(ROOT / "src")
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        ok = subprocess.run(
            [
                sys.executable,
                "-m",
                "uritime_urt",
                "materializer",
                "inspect-manifest",
                "--state",
                str(self.state_path),
                "--ledger",
                str(self.ledger_path),
            ],
            cwd=self.dir,
            env=env,
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
        payload = json.loads(ok.stdout)
        self.assertTrue(payload["consistent"])

        bad = subprocess.run(
            [
                sys.executable,
                "-m",
                "uritime_urt",
                "materializer",
                "inspect-manifest",
                "--state",
                str(self.state_path),
                "--ledger",
                str(self.ledger_path),
                "--autodo-db",
                str(self.dir / "missing.db"),
            ],
            cwd=self.dir,
            env=env,
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(bad.returncode, 2)
        self.assertEqual(json.loads(bad.stderr)["code"], "autodo_missing")


@unittest.skipUnless(AUTODO, "Set AUTODO_SOURCE for live Autodo Store URT-002 qualification")
class RealMaterializerQualificationTests(unittest.TestCase):
    def test_run_materializer_qualification_passes_all_boundaries_and_gates(self) -> None:
        report = run_materializer_qualification()
        self.assertEqual(report["schema"], "urt.materializer-qualification/v1")
        self.assertEqual(report["proposal_id"], "URT-002")
        self.assertTrue(report["overall_passed"])

        mp = report["multiprocess_fault_injection"]
        self.assertTrue(mp["passed"])
        self.assertEqual(mp["boundaries_verified"], 4)
        self.assertEqual(mp["total_duplicate_goals"], 0)
        self.assertEqual(
            [c["boundary"] for c in mp["cases"]],
            [
                "state_claim_commit",
                "target_create_before_ledger_ack",
                "ledger_ack_before_cursor_complete",
                "after_cursor_complete",
            ],
        )
        self.assertTrue(report["lease_fencing_and_unlocked_sink"]["sqlite_write_lock_free_during_sink"])
        self.assertTrue(report["clock_horizon_mutation_and_unconfirmed_blocking"]["passed"])
        self.assertEqual(report["batch_supervision_benchmark"]["batches_completed"], 10)
        self.assertEqual(report["batch_supervision_benchmark"]["goals_submitted"], 10)
        self.assertEqual(report["non_claims"]["live_model_inference"], "not_run")

    def test_cli_qualify_and_three_store_inspect_manifest_with_autodo(self) -> None:
        with TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "urt-002.json"
            env = os.environ.copy()
            env["PYTHONPATH"] = os.pathsep.join(
                [str(ROOT / "src"), str(Path(AUTODO).resolve() / "src")]
            )
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            res = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "uritime_urt",
                    "materializer",
                    "qualify",
                    "--output",
                    str(out_path),
                ],
                cwd=tmp,
                env=env,
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            report = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertTrue(report["overall_passed"])

            Store = _load_autodo_store_cls()

            tmp_path = Path(tmp)
            autodo_db = tmp_path / "autonomy.db"
            store = Store(autodo_db)
            doc = {"urt": "1", "kind": "rate", "start": "2026-11-18T12:00:00Z", "every": "PT60S", "count": 1}
            binding = {
                "schema": "urt.autodo-binding/v1",
                "id": "cli-three-store",
                "reference": to_uri(doc),
                "window": "PT120S",
                "misfire": {"policy": "skip", "grace": "PT30S", "max_catch_up": 5},
                "goal_template": {
                    "objective": "CLI 3-store inspect.",
                    "input": {"x": 1},
                    "success": {"path": "/x", "equals": 1},
                    "allowed_operations": ["math.add"],
                },
            }
            ident = store.identity()
            target_id = f"autodo-store/v1:{ident['database_uuid']}:{ident['generation']}"
            state_path = tmp_path / "state.sqlite"
            ledger_path = tmp_path / "ledger.sqlite"
            Materializer(
                state_path,
                {
                    "schema": "urt.materializer/v1",
                    "id": "cli-three",
                    "descriptor": doc,
                    "binding": binding,
                    "anchors": {},
                    "target_id": target_id,
                    "start": doc["start"],
                    "batch_seconds": 60,
                },
            )
            DeliveryLedger(ledger_path)
            manifest = inspect_three_store_manifest(state_path, ledger_path, autodo_db)
            self.assertTrue(manifest["consistent"])
            self.assertTrue(manifest["target_store"]["target_matches_state"])
            self.assertEqual(manifest["target_store"]["target_id"], target_id)


if __name__ == "__main__":
    unittest.main()
