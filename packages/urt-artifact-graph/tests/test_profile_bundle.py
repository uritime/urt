"""Independent owner policy and synthetic PR records. No runtime, network or dispatch."""
from copy import deepcopy
from hashlib import sha256
import json
import unittest

from urt_artifact_graph import diagnostics, profiles, profile_bundle as owner
from urt_artifact_graph.replay import digest, observation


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
        self.subject = dict(repository=declaration["repository"], pr=1, base="2" * 40, head="3" * 40)
        ctx = dict(correlation="pr:1:attempt:1", required_checks=list(declaration["required_checks"]),
                   required_checks_source=self.content["required_checks_source"])
        policy = declaration["policy"]
        self.query = dict(subject=deepcopy(self.subject), context=ctx, allowed_scopes=[self.content["scope"]],
                          as_of="2027-01-01T13:00:10Z", max_age_seconds=policy["max_age_seconds"],
                          policy_sha256=policy["sha256"])
        data = dict(state="APPROVED", commit_id=self.subject["head"],
                    url="https://github.com/example/widgets/pull/1#pullrequestreview-112",
                    submitted_at="2027-01-01T13:00:00Z", superseded_checks=[],
                    observed_checks=[name + "=PASS" for name in ctx["required_checks"]])
        self.payload = dict(subject=deepcopy(self.subject), context=deepcopy(ctx), data=data)
        self.log = [observation("report", self.payload, "2027-01-01T13:00:01Z")]

    def trace(self):
        data = diagnostics.load_cases()[0]["trace"]
        data["subject"] = deepcopy(self.subject)
        data["id"] = "synthetic-project-example"
        for k in ("profile_state", "max_age_seconds"):
            del data[k]
        for stage in data["stages"]:
            stage["subject"] = deepcopy(self.subject)
            if stage["stage"] == "checks":
                stage["details"]["checks"] = [dict(name=n, state="PASS")
                                              for n in self.content["required_checks"]]
        return owner.bind_trace(data, self.state, **self.options)

    def compare(self, **kw):
        return profiles.compare_profile(self.log, self.query, self.state, **self.options, **kw)

    def gated(self, result):
        self.assertEqual(result["production_gate"], "HOLD")
        for field in ("execution_allowed", "acceptance_granted", "retry", "authorization",
                      "validator_acceptance", "dispatched", "dispatch", "merge"):
            self.assertFalse(result.get(field), field)

    def test_self_contained_catalog_exact_state_and_source(self):
        fields = self.options
        rows = owner.load_bundle(fields["profile_bundle"], fields["profile_sha256"])
        self.assertEqual(list(rows), [self.state])
        self.assertEqual(rows[self.state]["content"]["source"]["sha256"], digest(self.declaration))
        self.assertTrue(self.state.endswith(":v:1:sha256:" + digest(self.content)))
        rows[self.state]["content"]["required_checks"].clear()
        result = self.compare()
        self.assertEqual(result["metadata"], "READY")
        self.assertEqual(result["evidence_comparison"]["authority"], "owner-declared-policy")
        self.assertEqual(result["profile"]["source"]["revision"], self.declaration["revision"])
        self.assertEqual(result["profile_bundle_sha256"], fields["profile_sha256"])
        self.assertEqual(result["projection_status"], "DECLARED_ARGUMENTS_ONLY")
        self.gated(result)

    def test_complete_pr_and_receipt_do_not_grant_acceptance(self):
        trace = self.trace()
        original = deepcopy(trace)
        result = diagnostics.diagnose(trace, **self.options)
        self.assertEqual(result["completeness"], "EIGHT_OBSERVATIONS_CONSISTENT")
        self.assertIsNone(result["first_gap"])
        self.assertEqual(result["profile_state"], self.state)
        self.assertEqual(result["project_profile"]["policy"], self.declaration["policy"])
        self.assertEqual(result["stage_results"][-1]["state"], "CONFIRMED")
        self.assertEqual(result["deployment"]["status"], "NOT_ESTABLISHED")
        self.assertEqual(trace, original)
        self.gated(result)

    def test_declaration_cannot_impersonate_a_captured_review(self):
        for kind in ("captured-public-review", profiles.AUTHORITY, "live-protection"):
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

    def test_modified_owner_policy_needs_a_new_pin_and_state(self):
        updated = dict(self.declaration, policy=dict(self.content["policy"], max_age_seconds=7200))
        opts = pinned(encoded(owner.build_bundle([updated])))
        self.assertEqual(diagnostics.diagnose(self.trace(), **opts)["reason"], "unknown-owner-profile-state")
        self.assertEqual(profiles.compare_profile(self.log, self.query, self.state, **opts)["metadata"],
                         "UNKNOWN/HOLD")

    def test_invalid_claims(self):
        for changes in (dict(version=True), dict(profile_id=""), dict(repository="../widgets"),
                        dict(revision="main"), dict(required_checks=[]), dict(required_checks=["x", "x"]),
                        dict(required_checks=["lint\n"]), dict(required_checks=[{}]),
                        dict(policy=dict(self.content["policy"], max_age_seconds=False)),
                        dict(policy=dict(self.content["policy"], max_age_seconds=0)),
                        dict(policy=dict(self.content["policy"], sha256="none"))):
            with self.subTest(keys=list(changes)), self.assertRaises(owner.BundleError):
                owner.build_bundle([dict(self.declaration, **changes)])

    def test_no_historical_fallback_or_combined_sources(self):
        catalog, lock = profiles.load_profiles()
        self.assertEqual(self.compare(catalog=catalog, lock=lock)["reason"], "profile-source-conflict")
        historical = diagnostics.load_cases()[0]["trace"]
        self.assertEqual(diagnostics.diagnose(historical, **self.options)["status"], "INVALID_PROFILE")
        self.assertEqual(diagnostics.diagnose(self.trace())["reason"], "profile-bundle-pin-required")
        self.assertEqual(diagnostics.diagnose(historical)["status"], "DIAGNOSED")

    def test_foreign_repository_scope_age_and_policy_rejected(self):
        for change in (dict(subject=dict(self.subject, repository="example/elsewhere")),
                       dict(scope="scope://github.com/example/other"), dict(max_age_seconds=3601),
                       dict(max_age_seconds=3599), dict(profile_state=None)):
            trace = dict(self.trace(), **change)
            with self.subTest(keys=list(change)):
                result = diagnostics.diagnose(trace, **self.options)
                self.assertEqual(result["status"], "INVALID_PROFILE")
                self.assertEqual(result["first_gap"]["stage"], "decision")
                self.gated(result)
        trace = self.trace()
        trace["binding"]["policy_sha256"] = "e"*64
        self.assertEqual(diagnostics.diagnose(trace, **self.options)["reason"], "profile-policy-mismatch")

    def test_adapter_preserves_missing_data_and_cannot_retarget(self):
        trace = self.trace()
        del trace["stages"][-1]
        trace["binding"]["policy_sha256"] = None
        before = deepcopy(trace)
        attached = owner.bind_trace(trace, self.state, **self.options)
        self.assertEqual(attached, before)
        self.assertEqual(trace, before)
        outcome = diagnostics.diagnose(attached, **self.options)
        self.assertEqual(outcome["first_gap"]["state"], "UNKNOWN")
        self.assertEqual(outcome["reason"], "profile-policy-unavailable")
        for k, v in (("max_age_seconds", 99999), ("scope", "foreign"), ("profile_state", "latest")):
            with self.assertRaises(owner.BundleError):
                owner.bind_trace(dict(trace, **{k: v}), self.state, **self.options)

    def test_stale_head_and_non_integer_pr_are_rejected(self):
        for patch in (dict(head="a"*40), dict(base="c"*40), dict(pr=True)):
            trace = self.trace()
            trace["stages"][3]["subject"].update(patch)
            gap = diagnostics.diagnose(trace, **self.options)["first_gap"]
            self.assertEqual((gap["stage"], gap["reason"]), ("runner", "subject-mismatch"))

    def test_required_checks_are_exact(self):
        trace = self.trace()
        for bad in ([], [dict(name="lint", state="PASS")] * 2,
                    [dict(name="lint", state="PASS"), dict(name="compile", state="PASS")]):
            trace["stages"][4]["details"]["checks"] = bad
            self.assertEqual(diagnostics.diagnose(trace, **self.options)["first_gap"]["reason"],
                             "required-checks-conflict")

    def test_missing_receipt_and_late_read(self):
        trace = self.trace()
        saved = trace["stages"].pop()
        self.assertEqual(diagnostics.diagnose(trace, **self.options)["first_gap"]["reason"],
                         "missing-stage-evidence")
        saved["observed_at"] = "2027-01-01T13:00:10.000000000000000001Z"
        trace["stages"].append(saved)
        self.assertEqual(diagnostics.diagnose(trace, **self.options)["first_gap"]["reason"],
                         "not-observed-by-cutoff")

    def test_duplicate_never_renews_a_receipt(self):
        trace = self.trace()
        trace["stages"].append(dict(trace["stages"][-1], observed_at=trace["as_of"]))
        outcome = diagnostics.diagnose(trace, **self.options)
        self.assertIsNone(outcome["first_gap"])
        self.assertEqual(outcome["stage_results"][-1]["observed_at"], "2027-01-01T13:00:07.100000001Z")
        trace["stages"][-1]["event_id"] = "another-receipt"
        self.assertEqual(diagnostics.diagnose(trace, **self.options)["first_gap"]["reason"],
                         "competing-stage-evidence")

    def test_owner_age_is_enforced_exactly_even_below_one_hour(self):
        self.select(dict(self.declaration, policy=dict(self.declaration["policy"], max_age_seconds=10)))
        result = self.compare()
        self.assertEqual(result["metadata"], "READY")
        self.assertIsNone(result["projection_request"])
        self.assertIsNone(result["source_replay"]["projection_request"])
        self.query["as_of"] = "2027-01-01T13:00:10.000000000000000001Z"
        self.log.append(observation("report", self.payload, self.query["as_of"]))
        self.assertEqual(self.compare()["reason"], "stale-report")
        trace = self.trace()
        trace["as_of"] = "2027-01-01T13:00:10.000000001000000001Z"
        self.assertEqual(diagnostics.diagnose(trace, **self.options)["first_gap"]["reason"], "stale-evidence")

    def test_exact_import_and_lossy_projection(self):
        self.query["as_of"] = "2027-01-01T13:00:01.100000001Z"
        self.log[0]["observed_at"] = self.query["as_of"]
        result = self.compare()
        self.assertEqual(result["reason"], "projection-precision-loss")
        self.assertIsNone(result["projection_request"])
        self.assertIsNone(result["source_replay"]["projection_request"])

    def test_fractional_cutoff_cannot_leak_a_seconds_only_projection(self):
        self.query["as_of"] = "2027-01-01T13:00:10.000000001Z"
        candidate = self.compare()
        self.assertEqual(candidate["metadata"], "READY")
        self.assertEqual(candidate["projection_status"], "HOLD")
        self.assertIsNone(candidate["projection_request"])
        self.assertIsNone(candidate["source_replay"]["projection_request"])

    def test_wrong_report_url_and_query_policy(self):
        self.payload["data"]["url"] = "https://github.com/example/widgets/pull/9#pullrequestreview-112"
        self.log = [observation("report", self.payload, "2027-01-01T13:00:01Z")]
        self.assertEqual(self.compare()["reason"], "profile-review-subject-mismatch")
        self.query["policy_sha256"] = "f"*64
        self.assertEqual(self.compare()["reason"], "profile-policy-mismatch")
        self.query["max_age_hours"] = 1
        self.assertEqual(self.compare()["reason"], "profile-query-schema")

    def test_context_and_foreign_query(self):
        self.query["context"]["required_checks_source"] = "captured-public-review"
        self.assertEqual(self.compare()["reason"], "profile-check-context-mismatch")
        self.query["subject"]["repository"] = "other/repo"
        self.assertEqual(self.compare()["reason"], "cross-project-profile")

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
