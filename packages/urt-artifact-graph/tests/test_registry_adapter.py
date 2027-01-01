"""Boundary tests with synthetic runtime replies. Native qualification is separate."""

import copy
import json
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from zipfile import ZipFile

from urt_artifact_graph import registry_adapter as registry
from urt_artifact_graph.profiles import load_profiles
from urt_artifact_graph.replay import digest


def checksum(path):
    return sha256(path.read_bytes()).hexdigest()


class RegistryReadTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        wheel = "urt_artifact_graph-0.6.0-py3-none-any.whl"
        revision = "a" * 40
        _, lock = load_profiles()
        with ZipFile(self.root / wheel, "w") as archive:
            archive.writestr("urt_artifact_graph-0.6.0.dist-info/METADATA",
                             "Name: urt-artifact-graph\nVersion: 0.6.0\n\n")
            for name in registry.PROFILE_FILES:
                raw = Path(registry.__file__).with_name(name).read_bytes()
                (self.root / name).write_bytes(raw)
                archive.writestr("urt_artifact_graph/" + name, raw)
        self.sources = sorted([wheel, *registry.PROFILE_FILES])
        self.identity = dict(logical_urn=registry.LOGICAL, version="0.6.0",
                             repository="uritime/urt", revision=revision,
                             wheel_sha256=checksum(self.root / wheel),
                             profiles=sorted(lock["profiles"], key=lambda p: p["state_urn"]))
        self.keys = dict(organization_id="org_example", binding_id=registry.LOGICAL,
                         owner="uritime/urt", revision=revision, contract_version="0.6.0",
                         digest="sha256:" + digest(self.identity))
        self.binding = dict(self.keys, schema=registry.BINDING, payload=self.identity,
                            allowed_runners=["tests"], transport="stdio-local",
                            layers=dict(instance_id="fixture", process_uri="proc://local/review",
                                        standard_ref="https://example.invalid/standard",
                                        schema_ref="https://example.invalid/schema"))
        self.pin = dict(schema="urt-artifact-graph.registry-pin/v1", owner="uritime/urt",
                        organization_id="org_example", binding_id=registry.LOGICAL,
                        version="0.6.0", revision=revision, observed_at="2027-01-01T00:00:00.000000001Z",
                        valid_until="2027-01-01T00:00:00.000000001000000002Z")
        (self.root / registry.SPEC).write_bytes(b"synthetic test source")
        self.entries = [dict(id=name, uri="artifact://" + name, source_path=name,
                             revision=revision, repository="uritime/urt", effects=["read"],
                             source_kind="artifact", sensitivity="public",
                             content_sha256="sha256:" + checksum(self.root / name)) for name in self.sources]
        self.meta = dict(schema="wellmanifest.registry/sidecar/v1", source=registry.SPEC,
                         projectionId="GRAPH", target=registry.INDEX, targetFormat="repo-json@1",
                         semanticSha256="sha256:" + "e" * 64,
                         sourceDigests=[dict(path=e["id"], sha256=e["content_sha256"]) for e in self.entries])
        self.catalog = dict(schema=registry.CATALOG, source_dsl=registry.SPEC, ttl=None,
                            projection_id="GRAPH", authority="catalog_only_no_execution_grant",
                            grants_execution_authority=False, entries=self.entries)
        gates = dict(discovery_only=True, execution_authorized=False,
                     deployment_authorized=False, peer_authorized=False)
        row = dict(self.keys, **gates, schema=registry.BINDING, qualified=True)
        self.reply = dict(gates, schema=registry.DISCOVERY, count=1, bindings=[row])
        self.reader = Mock(side_effect=self.load)
        self.runtime = Mock(return_value=self.reply)
        self.sign()

    def sign(self):
        for name, value in [(registry.META, self.meta), (registry.INDEX, self.catalog),
                            ("binding.json", self.binding)]:
            (self.root / name).write_text(json.dumps(value), encoding="utf-8")
        self.pin["files"] = {p.name: checksum(p) for p in self.root.iterdir() if p.name != "identity.json"}
        self.pin_path = self.root / "identity.json"
        self.pin_path.write_text(json.dumps(self.pin), encoding="utf-8")
        self.sha = checksum(self.pin_path)

    def load(self, path, **options):
        self.assertEqual(self.root / registry.INDEX, path)
        self.assertEqual(dict(root=self.root, spec_path=self.root / registry.SPEC,
                              check_sources=True, check_ttl=True,
                              expected_target_schema=registry.CATALOG), options)
        return SimpleNamespace(authority=self.catalog["authority"], grants_execution_authority=False,
                               artifact_sha256="sha256:" + checksum(path), semantic_sha256=self.meta["semanticSha256"],
                               spec_sha256="sha256:" + checksum(self.root / registry.SPEC),
                               projection_id="GRAPH", target_schema=registry.CATALOG,
                               entries=tuple(self.entries), entry_count=len(self.entries))

    def read(self, **overrides):
        args = dict(directory=self.root, pin_sha256=self.sha, as_of=self.pin["observed_at"],
                    load_projection=self.reader, discover=self.runtime)
        actual = registry.read_identity(**(args | overrides))
        self.assertEqual(actual["production_gate"], "HOLD")
        for key in ("acceptance_granted", "execution_allowed", "dispatch", "authorization", "retry"):
            self.assertIs(actual[key], False)
        self.assertEqual(actual["registration"], "UNKNOWN")
        return actual

    def reject(self, phase, **overrides):
        result = self.read(**overrides)
        self.assertEqual((result["status"], result["reason"]), ("UNKNOWN", phase))
        self.assertNotIn("identity", result)
        self.assertNotIn("binding", result)

    def test_exact_identity_with_historical_profile_states(self):
        result = self.read()
        self.assertEqual(result["status"], "METADATA_VERIFIED")
        self.assertEqual(result["identity"], self.identity)
        self.assertEqual(result["binding"], self.keys)
        self.assertEqual(result["pin_sha256"], self.sha)
        self.reader.assert_called_once()
        records, query = self.runtime.call_args.args
        self.assertEqual(records, [self.binding])
        self.assertEqual(query["expectedRevision"], self.keys["revision"])
        self.assertEqual(query["expectedDigest"], self.keys["digest"])
        self.assertEqual(query["expectedContractVersion"], "0.6.0")
        self.assertEqual(query["selectedTransport"], "stdio-local")

    def test_validity_is_exact_and_half_open(self):
        self.reject("freshness", as_of="2027-01-01T00:00:00Z")
        self.reject("freshness", as_of=self.pin["valid_until"])
        self.reject("freshness", as_of=None)
        self.assertEqual(self.read(as_of="2027-01-01T00:00:00.000000001000000001Z")["status"],
                         "METADATA_VERIFIED")

    def test_pin_mismatch_does_not_invoke_readers(self):
        self.reject("pin", pin_sha256="0" * 64)
        self.reject("pin", pin_sha256=None)
        self.reader.assert_not_called()
        self.runtime.assert_not_called()

    def test_changed_file_even_with_unchanged_projection(self):
        for name in self.pin["files"]:
            with self.subTest(file=name):
                path = self.root / name
                raw = path.read_bytes()
                path.write_bytes(raw + b" ")
                self.reject("pin")
                path.write_bytes(raw)
        self.reader.assert_not_called()

    def test_duplicate_key_cannot_replace_the_scope(self):
        self.pin_path.write_bytes(b'{"owner":"other/repo",' + self.pin_path.read_bytes()[1:])
        self.reject("pin", pin_sha256=checksum(self.pin_path))

    def test_symlink_to_identical_bytes_is_rejected(self):
        member = self.root / registry.SPEC
        copy_path = self.root / "saved"
        member.rename(copy_path)
        try:
            member.symlink_to(copy_path)
        except OSError as error:
            self.skipTest(str(error))
        self.reject("pin")
        self.reader.assert_not_called()

    def test_sidecar_cannot_redirect_the_reader(self):
        self.meta["sourceDigests"][0]["path"] = "../outside"
        self.sign()
        self.reject("catalog")
        self.reader.assert_not_called()

    def test_read_only_closed_scope(self):
        for field, value in (("effects", ["write"]), ("repository", "other/repo"),
                             ("revision", "b" * 40), ("source_kind", "service"),
                             ("uri", "https://example.invalid"), ("sensitivity", "private")):
            with self.subTest(field=field):
                entry = self.entries[0]
                old = entry[field]
                entry[field] = value
                self.sign()
                self.reject("catalog")
                entry[field] = old
        self.runtime.assert_not_called()

    def test_ambiguous_projection(self):
        self.entries[-1] = self.entries[0].copy()
        self.sign()
        self.reject("catalog")

    def test_reject_authority_and_alternative_transport(self):
        self.catalog["grants_execution_authority"] = True
        self.sign()
        self.reject("catalog")
        self.catalog["grants_execution_authority"] = False
        self.binding["fallback_transport"] = "tls"
        self.sign()
        self.reject("discovery")
        self.runtime.assert_not_called()

    def test_different_package_under_the_same_name(self):
        wheel, = self.root.glob("*.whl")
        with ZipFile(wheel, "a") as archive:
            archive.writestr("other.dist-info/METADATA", "Version: 999\n")
        self.entries[-1]["content_sha256"] = "sha256:" + checksum(wheel)
        self.meta["sourceDigests"][-1]["sha256"] = self.entries[-1]["content_sha256"]
        self.sign()
        self.reject("package")

    def test_mismatched_runtime_identity_and_authority(self):
        for field, value in (("revision", "latest"), ("owner", "other/repo"), ("digest", "0" * 64),
                             ("binding_id", "other"), ("organization_id", "org_other"),
                             ("contract_version", "0.7.0"), ("qualified", 1),
                             ("peer_authorized", True), ("merge_authorized", True)):
            with self.subTest(field=field):
                reply = copy.deepcopy(self.reply)
                reply["bindings"][0][field] = value
                self.reject("discovery", discover=Mock(return_value=reply))

    def test_ambiguous_empty_and_lying_runtime_results(self):
        for count, rows in [(0, []), (1, []), (True, self.reply["bindings"]),
                            (1, self.reply["bindings"] * 2), (2, self.reply["bindings"] * 2)]:
            self.reject("discovery", discover=Mock(return_value=dict(self.reply, count=count, bindings=rows)))

    def test_reject_post_read_mutation(self):
        def replace(*_):
            self.pin_path.write_bytes(b"{}")
            return self.reply

        self.reject("changed-during-read", discover=replace)

    def test_runtime_failure_leaks_no_detail(self):
        self.runtime.side_effect = RuntimeError("sensitive provider context")
        self.reject("discovery")
        self.assertNotIn("sensitive", json.dumps(self.read()))

    def test_changed_profile_payload_never_reaches_discovery(self):
        self.binding["payload"]["profiles"][0]["version"] = 2
        self.sign()
        self.reject("discovery")
        self.runtime.assert_not_called()


if __name__ == "__main__":
    unittest.main()
