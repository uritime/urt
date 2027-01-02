"""Verify the standalone deployment manifest for urt-artifact-graph."""

from __future__ import annotations

import hashlib
import json
import re
import tomllib
import unittest
from pathlib import Path

PACKAGE_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = PACKAGE_ROOT.parents[1]
GRAPH_MANIFEST = PACKAGE_ROOT / "deployment.json"
CORE_MANIFEST = REPO_ROOT / "deployment.json"
PYPROJECT = PACKAGE_ROOT / "pyproject.toml"
BINDING = REPO_ROOT / ".governance" / "deployment-bindings" / "urt-local-venv-nvidia.json"
ZERO_DIGEST = "sha256:" + "0" * 64
DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")


def _load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


class DeploymentManifestTests(unittest.TestCase):
    def setUp(self) -> None:
        self.graph = _load_json(GRAPH_MANIFEST)
        self.core = _load_json(CORE_MANIFEST)
        self.binding = _load_json(BINDING)
        with PYPROJECT.open("rb") as handle:
            self.pyproject = tomllib.load(handle)

    def test_schema_and_non_placeholder_digests(self) -> None:
        self.assertEqual(self.graph["schema"], "wellmanifest.deployment/v1")
        for digest in (
            self.graph["source"]["artifactDigest"],
            self.graph["target"]["bindingDigest"],
        ):
            self.assertRegex(digest, DIGEST_RE)
            self.assertNotEqual(digest, ZERO_DIGEST)

    def test_identity_matches_pyproject(self) -> None:
        self.assertEqual(self.graph["id"], "urt-artifact-graph")
        self.assertEqual(self.graph["version"], self.pyproject["project"]["version"])
        self.assertEqual(self.graph["verify"]["activation"][2]["id"], "urt-artifact-graph-health-smoke")

    def test_distinct_from_core_uritime_urt_manifest(self) -> None:
        self.assertNotEqual(self.graph["id"], self.core["id"])
        self.assertNotEqual(self.graph["version"], self.core["version"])
        self.assertNotEqual(self.graph["source"]["revision"], self.core["source"]["revision"])
        self.assertNotEqual(self.graph["source"]["artifactDigest"], self.core["source"]["artifactDigest"])
        self.assertNotEqual(self.graph["source"]["entrypoint"], self.core["source"]["entrypoint"])

    def test_matches_local_venv_binding(self) -> None:
        distributions = {item["name"]: item for item in self.binding["distributions"]}
        self.assertIn("urt-artifact-graph", distributions)
        graph_dist = distributions["urt-artifact-graph"]
        self.assertEqual(self.graph["version"], graph_dist["version"])
        self.assertEqual(self.graph["source"]["revision"], graph_dist["sourceRevision"])
        self.assertEqual(self.graph["source"]["artifactDigest"], graph_dist["wheelSha256"])

        expected_binding_digest = "sha256:" + hashlib.sha256(BINDING.read_bytes()).hexdigest()
        self.assertEqual(self.graph["target"]["bindingRef"], self.binding["id"])
        self.assertEqual(self.graph["target"]["bindingDigest"], expected_binding_digest)

    def test_entrypoint_exists(self) -> None:
        entrypoint = REPO_ROOT / self.graph["source"]["entrypoint"]
        self.assertTrue(entrypoint.is_file(), f"Missing entrypoint: {entrypoint}")


if __name__ == "__main__":
    unittest.main()
