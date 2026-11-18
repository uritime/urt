"""URT-001 tests: portable URT v1 conformance manifest, dual runners, and isolation."""
from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from uritime_urt.canonical import digest
from uritime_urt.model import make_schedule

ROOT = Path(__file__).resolve().parents[1]
MANIFEST_PATH = ROOT / "tests" / "vectors" / "conformance-v1.json"
BUNDLE_PATH = ROOT / "tests" / "vectors" / "tzif-2026f.json"
RECURRENCE_PATH = ROOT / "tests" / "vectors" / "recurrence.json"
NODE_RUNNER_PATH = ROOT / "tools" / "urt_conformance_runner.mjs"

FORBIDDEN_PY_MODULES = (
    "uritime_urt.autodo",
    "uritime_urt.materializer",
    "uritime_urt.registry",
    "sqlite3",
    "http",
    "urllib.request",
    "socket",
)


class ConformanceV1Tests(unittest.TestCase):
    """Verify portable conformance manifest, dual Python/Node runners, and isolation."""

    def _run_py_cli(
        self,
        manifest: Path,
        bundle: Path,
        *,
        extra_env: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "PYTHONDONTWRITEBYTECODE": "1"}
        if extra_env:
            env.update(extra_env)
        return subprocess.run(
            [
                sys.executable,
                "-m",
                "uritime_urt.conformance",
                "--manifest",
                str(manifest),
                "--tzif-bundle",
                str(bundle),
            ],
            capture_output=True,
            text=True,
            timeout=30,
            env=env,
        )

    def _run_node_cli(
        self,
        manifest: Path,
        bundle: Path,
        *,
        extra_env: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        node_bin = shutil.which("node")
        self.assertIsNotNone(node_bin, "Node.js >= 20 is required for independent URT-001 runner parity")
        assert node_bin is not None
        env = dict(os.environ)
        if extra_env:
            env.update(extra_env)
        return subprocess.run(
            [
                node_bin,
                str(NODE_RUNNER_PATH),
                "--manifest",
                str(manifest),
                "--tzif-bundle",
                str(bundle),
            ],
            capture_output=True,
            text=True,
            timeout=30,
            env=env,
        )

    def test_manifest_structure_and_recurrence_vector_parity(self) -> None:
        bundle_bytes = BUNDLE_PATH.read_bytes()
        bundle_sha = hashlib.sha256(bundle_bytes).hexdigest()
        bundle = json.loads(bundle_bytes.decode("utf-8"))
        manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        recurrence = json.loads(RECURRENCE_PATH.read_text(encoding="utf-8"))

        self.assertEqual("urt.tzif-bundle/v1", bundle["schema"])
        self.assertEqual("urt.conformance-suite/v1", manifest["schema"])
        self.assertEqual("urt/v1", manifest["profile"])
        self.assertEqual(bundle_sha, manifest["specification"]["tzif_bundle_sha256"])

        for tzid, expected_sha in recurrence["zones"].items():
            self.assertEqual(expected_sha, bundle["zones"][tzid]["sha256"])

        cats = manifest["categories"]
        self.assertEqual({"jcs", "descriptor", "uri", "error"}, set(cats))
        all_cases = [c for items in cats.values() for c in items]
        all_ids = [c["id"] for c in all_cases]
        self.assertEqual(len(all_ids), len(set(all_ids)), "Case IDs must be unique and immutable")

        kinds = {c["document"]["kind"] for c in cats["descriptor"]}
        self.assertEqual({"instant", "interval", "relative", "rate", "schedule"}, kinds)

        # Verify all 18 recurrence.json cases exist in conformance-v1.json with identical outputs.
        sched_by_id = {c["id"]: c for c in cats["descriptor"] if c["document"]["kind"] == "schedule"}
        for idx, rc in enumerate(recurrence["cases"], 1):
            cid = f"sched-rec-{idx:02d}-{rc['name']}"
            self.assertIn(cid, sched_by_id)
            case = sched_by_id[cid]
            self.assertEqual(
                make_schedule(rc["dtstart"], rc["tzid"], rc["rrule"], rc.get("exdates", ())),
                case["document"],
            )
            dues = [o["due"] for o in case["expand"]["expected_occurrences"]]
            self.assertEqual(rc["expected"], dues)
            if "ordinals" in rc:
                self.assertEqual(rc["ordinals"], [o["ordinal"] for o in case["expand"]["expected_occurrences"]])

    def test_dual_runner_byte_for_byte_parity_and_hostile_tz_locale(self) -> None:
        env_a = {
            "TZ": "Pacific/Kiritimati",
            "TZDIR": "/nonexistent-tzdir",
            "TZPATH": "/nonexistent-tzpath",
            "LC_ALL": "C",
        }
        env_b = {
            "TZ": "America/Los_Angeles",
            "TZDIR": "/nonexistent-tzdir-b",
            "TZPATH": "/nonexistent-tzpath-b",
            "LC_ALL": "C.UTF-8",
        }

        py_a = self._run_py_cli(MANIFEST_PATH, BUNDLE_PATH, extra_env=env_a)
        py_b = self._run_py_cli(MANIFEST_PATH, BUNDLE_PATH, extra_env=env_b)
        node_a = self._run_node_cli(MANIFEST_PATH, BUNDLE_PATH, extra_env=env_a)
        node_b = self._run_node_cli(MANIFEST_PATH, BUNDLE_PATH, extra_env=env_b)

        for label, proc in (("py_a", py_a), ("py_b", py_b), ("node_a", node_a), ("node_b", node_b)):
            self.assertEqual(0, proc.returncode, f"{label} failed: {proc.stderr}\n{proc.stdout}")

        rep_py_a = json.loads(py_a.stdout)
        rep_py_b = json.loads(py_b.stdout)
        rep_node_a = json.loads(node_a.stdout)
        rep_node_b = json.loads(node_b.stdout)

        for rep in (rep_py_a, rep_py_b, rep_node_a, rep_node_b):
            self.assertEqual("urt.conformance-report/v1", rep["schema"])
            self.assertTrue(rep["passed"], rep["failures"])
            self.assertEqual(0, rep["failed_cases"])
            self.assertEqual(rep["total_cases"], rep["passed_cases"])
            self.assertEqual(
                {
                    "goal_execution": "not_applicable",
                    "autodo_store": "not_used",
                    "live_model_inference": "not_run",
                    "external_network_effects": "none",
                },
                rep["non_claims"],
            )

        self.assertEqual(rep_py_a["results"], rep_py_b["results"])
        self.assertEqual(rep_node_a["results"], rep_node_b["results"])
        self.assertEqual(digest(rep_py_a["results"]), digest(rep_node_a["results"]))
        self.assertEqual(rep_py_a["manifest_sha256"], rep_node_a["manifest_sha256"])
        self.assertEqual(rep_py_a["tzif_bundle_sha256"], rep_node_a["tzif_bundle_sha256"])

    def test_missing_or_corrupted_tzif_bundle_fails_closed_without_host_fallback(self) -> None:
        with tempfile.TemporaryDirectory(prefix="urt-conformance-tzif-") as tmp:
            root = Path(tmp)
            bundle = json.loads(BUNDLE_PATH.read_text(encoding="utf-8"))
            bundle_no_warsaw = copy.deepcopy(bundle)
            del bundle_no_warsaw["zones"]["Europe/Warsaw"]
            no_warsaw_path = root / "tzif-no-warsaw.json"
            no_warsaw_bytes = (json.dumps(bundle_no_warsaw, sort_keys=True, indent=2) + "\n").encode("utf-8")
            no_warsaw_path.write_bytes(no_warsaw_bytes)

            manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
            warsaw_case = next(
                c for c in manifest["categories"]["descriptor"] if c["id"] == "desc-instant-rfc9557-zone"
            )
            mini_manifest = {
                "schema": "urt.conformance-suite/v1",
                "profile": "urt/v1",
                "version": "1.0.0",
                "specification": {
                    **manifest["specification"],
                    "tzif_bundle_sha256": hashlib.sha256(no_warsaw_bytes).hexdigest(),
                },
                "categories": {"descriptor": [warsaw_case], "jcs": [], "uri": [], "error": []},
            }
            mini_path = root / "mini-warsaw.json"
            mini_path.write_text(json.dumps(mini_manifest, indent=2) + "\n", encoding="utf-8")

            # Missing zone from bundle must fail even when host system timezone data is present.
            for runner in (self._run_py_cli, self._run_node_cli):
                proc = runner(mini_path, no_warsaw_path)
                self.assertEqual(1, proc.returncode)
                rep = json.loads(proc.stdout)
                self.assertFalse(rep["passed"])
                self.assertIn("timezone_unavailable", rep["failures"][0]["reason"])

            # Bundle hash mismatch against manifest pin must abort cleanly.
            for runner in (self._run_py_cli, self._run_node_cli):
                proc = runner(MANIFEST_PATH, no_warsaw_path)
                self.assertEqual(1, proc.returncode)
                err = json.loads(proc.stderr)
                self.assertEqual("tzif_bundle_mismatch", err["error"])

    def test_runners_isolated_from_autodo_sqlite_and_network(self) -> None:
        probe_script = (
            "import importlib.util, json, sys, types; "
            "from pathlib import Path; "
            f"conformance_file = Path({str(ROOT / 'src' / 'uritime_urt' / 'conformance.py')!r}); "
            "pkg = types.ModuleType('uritime_urt'); "
            "pkg.__path__ = [str(conformance_file.parent)]; "
            "sys.modules['uritime_urt'] = pkg; "
            "spec = importlib.util.spec_from_file_location('uritime_urt.conformance', conformance_file); "
            "mod = importlib.util.module_from_spec(spec); "
            "spec.loader.exec_module(mod); "
            f"rep = mod.run_conformance(Path({str(MANIFEST_PATH)!r}), Path({str(BUNDLE_PATH)!r})); "
            "assert rep['passed']; "
            "print(json.dumps(sorted(sys.modules.keys())))"
        )
        env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
        env.pop("PYTHONPATH", None)
        proc = subprocess.run([sys.executable, "-c", probe_script], capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual(0, proc.returncode, proc.stderr)
        loaded_modules = set(json.loads(proc.stdout))
        for forbidden in FORBIDDEN_PY_MODULES:
            self.assertNotIn(forbidden, loaded_modules)

        # Direct script invocation also works cleanly without uritime_urt/__init__.py.
        script_proc = subprocess.run(
            [
                sys.executable,
                str(ROOT / "src" / "uritime_urt" / "conformance.py"),
                "--manifest",
                str(MANIFEST_PATH),
                "--tzif-bundle",
                str(BUNDLE_PATH),
            ],
            capture_output=True,
            text=True,
            env=env,
            timeout=30,
        )
        self.assertEqual(0, script_proc.returncode, script_proc.stderr)
        self.assertTrue(json.loads(script_proc.stdout)["passed"])

        node_src = NODE_RUNNER_PATH.read_text(encoding="utf-8")
        imports = set(
            line.split(" from ")[-1].strip().strip('";')
            for line in node_src.splitlines()
            if line.startswith("import ")
        )
        self.assertEqual({"node:crypto", "node:fs", "node:process"}, imports)
        for forbidden_token in ("Intl.", "node:http", "node:https", "node:net", "sqlite", "subactor_autonomy", "fetch(", "require("):
            self.assertNotIn(forbidden_token, node_src)


if __name__ == "__main__":
    unittest.main()
