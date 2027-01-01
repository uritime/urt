"""Independent owner policy and synthetic PR records. No runtime, network or dispatch."""
from copy import deepcopy
from hashlib import sha256
import json
import unittest

from urt_artifact_graph import profile_bundle as owner
from urt_artifact_graph.replay import digest


def encoded(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def pinned(raw):
    return dict(profile_bundle=raw, profile_sha256=sha256(raw).hexdigest())


class OwnerProfiles(unittest.TestCase):
    def setUp(self):
        self.declaration = dict(
            kind="owner-declared-policy", source_urn="urn:example:review-policy",
            revision="b" * 40, profile_id="review", version=1, repository="example/widgets",
            scope="scope://github.com/example/widgets", required_checks=["lint", "tests (3.12)"],
            policy=dict(id="quality", version=4, max_age_seconds=3600, sha256="d" * 64))
        self.select(self.declaration)

    def select(self, declaration):
        self.bundle = owner.build_bundle([declaration])
        self.options = pinned(encoded(self.bundle))
        self.state = self.bundle["catalog"][0]["id"]
        self.content = self.bundle["catalog"][0]["content"]

    def test_self_contained_catalog_exact_state_and_source(self):
        fields = self.options
        rows = owner.load_bundle(fields["profile_bundle"], fields["profile_sha256"])
        self.assertEqual(list(rows), [self.state])
        self.assertEqual(rows[self.state]["content"]["source"]["sha256"], digest(self.declaration))
        self.assertTrue(self.state.endswith(":v:1:sha256:" + digest(self.content)))
        rows[self.state]["content"]["required_checks"].clear()
        self.assertEqual(owner.resolve(self.state, **self.options)["content"], self.content)

    def test_declaration_cannot_impersonate_a_captured_review(self):
        for kind in ("captured-public-review", "declared-public-review-context", "live-protection"):
            with self.subTest(kind=kind), self.assertRaises(owner.BundleError):
                owner.build_bundle([dict(self.declaration, kind=kind)])

    def test_pin_must_match_exact_bytes(self):
        data = self.options["profile_bundle"]
        for raw, pin in [(data+b"\n", self.options["profile_sha256"]), (data, "0"*64),
                         (bytearray(data), self.options["profile_sha256"]), (data, None), (None, None)]:
            with self.subTest(pin=pin), self.assertRaises(owner.BundleError):
                owner.load_bundle(raw, pin)

    def test_repinning_only_outer_document_does_not_hide_tampering(self):
        for place, key, value in [("lock", "state_urn", "latest"), ("lock", "source_sha256", "9"*64),
                                  ("evidence", "revision", "c"*40), ("catalog", "sha256", "0"*64),
                                  ("evidence", "required_checks", ["lint"]), ("evidence", "scope", "other")]:
            doc = deepcopy(self.bundle)
            doc[place][0][key] = value
            with self.subTest(place=place, key=key), self.assertRaises(owner.BundleError):
                owner.resolve(self.state, **pinned(encoded(doc)))

    def test_rejects_noncanonical_types_and_unknown_keys(self):
        doc = deepcopy(self.bundle)
        doc["catalog"][0]["content"]["version"] = True
        other = deepcopy(self.bundle)
        other["lock"].append(deepcopy(other["lock"][0]))
        for obj in (doc, other, dict(self.bundle, execution_allowed=True), [], {}):
            with self.assertRaises(owner.BundleError):
                owner.resolve(self.state, **pinned(encoded(obj)))

    def test_ambiguous_malformed_or_oversized_input(self):
        raw = encoded(self.bundle)
        for data in (raw.replace(b'"kind":', b'"kind":"x","kind":'), b"\xff", b"null",
                     b"[" * 1500 + b"]" * 1500, raw + b" " * owner.MAX_BYTES):
            with self.assertRaises(owner.BundleError):
                owner.resolve(self.state, **pinned(data))

    def test_no_aliases_or_multiple_definitions_of_one_version(self):
        changed = dict(self.declaration, revision="e"*40)
        with self.assertRaisesRegex(owner.BundleError, "ambiguous-owner-revision"):
            owner.build_bundle([self.declaration, changed])
        versions = owner.build_bundle([dict(changed, version=2), self.declaration])
        options = pinned(encoded(versions))
        self.assertEqual(owner.resolve(self.state, **options)["content"], self.content)
        for state in ("latest", self.content["logical_urn"], "", None):
            with self.assertRaises(owner.BundleError):
                owner.resolve(state, **options)

    def test_invalid_claims(self):
        for changes in (dict(version=True), dict(profile_id=""), dict(repository="../widgets"),
                        dict(revision="main"), dict(required_checks=[]), dict(required_checks=["x", "x"]),
                        dict(required_checks=["lint\n"]), dict(required_checks=[{}]),
                        dict(policy=dict(self.content["policy"], max_age_seconds=False)),
                        dict(policy=dict(self.content["policy"], max_age_seconds=0)),
                        dict(policy=dict(self.content["policy"], sha256="none"))):
            with self.subTest(keys=list(changes)), self.assertRaises(owner.BundleError):
                owner.build_bundle([dict(self.declaration, **changes)])

    def test_binding_a_scope_preserves_recorded_fields_and_missing_evidence(self):
        readings = dict(subject=dict(repository="example/widgets"),
                        binding=dict(policy_sha256=None), stages=[])
        bound = owner.bind_trace(readings, self.state, **self.options)
        self.assertEqual(bound["profile_state"], self.state)
        self.assertEqual(bound["max_age_seconds"], 3600)
        self.assertEqual(bound["scope"], self.declaration["scope"])
        self.assertIsNone(bound["binding"]["policy_sha256"])
        self.assertEqual(bound["stages"], [])
        self.assertNotIn("profile_state", readings)
        with self.assertRaises(owner.BundleError):
            owner.bind_trace(dict(readings, max_age_seconds=7200), self.state, **self.options)

    def test_graph_to_urt_boundary_preserves_input_and_identity(self):
        for n in (0, 1, 6, 7, 9, 18):
            value = "2027-01-01T00:00:00" + ("." + "0"*n if n else "") + "Z"
            result = owner.urt_instant(value)
            self.assertEqual(result["source"], value)
            self.assertEqual(result["urt_input"], value if n <= 6 else None)
            self.assertEqual(result["status"], "EXACT" if n <= 6 else "UNSUPPORTED_PRECISION")
        with self.assertRaises(ValueError):
            owner.urt_instant("2027-01-01T00:00:00.1234567890123456789Z")


if __name__ == "__main__":
    unittest.main()
