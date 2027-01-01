"""Pinned project profiles and read-only comparisons; public facts stay unchanged."""
from contextlib import redirect_stdout
from copy import deepcopy
from hashlib import sha256
import io
import json
import unittest
from unittest.mock import patch

from urt_artifact_graph import profiles as p
from urt_artifact_graph.replay import digest, history, load_facts, observation, query, replay, shift


def reseal(row):
    row["sha256"] = digest(row["content"])
    c = row["content"]
    row["id"] = f'{c["logical_urn"]}:v:{c["version"]}:sha256:{row["sha256"]}'
    return dict(profile_id=c["profile_id"], logical_urn=c["logical_urn"], version=c["version"],
                state_urn=row["id"], content_sha256=row["sha256"])


class ProfileTests(unittest.TestCase):
    def setUp(self):
        self.catalog, self.lock = p.load_profiles()
        self.row = self.catalog["profiles"][0]
        self.pin = self.row["id"]
        self.facts = load_facts()
        self.fact = next(f for f in self.facts if f["subject"]["repository"] == "cotutorial/cotutorial")
        self.other = next(f for f in self.facts if f is not self.fact)
        self.t = self.fact["review"]["submitted_at"]
        self.q = query(self.fact, shift(self.t, 1), 1)
        self.log = history(self.facts)

    def compare(self, pin=None):
        return p.compare_profile(self.log, self.q, self.pin if pin is None else pin,
                                 catalog=self.catalog, lock=self.lock)

    def gate(self, result):
        for key, value in p.GATE.items():
            self.assertEqual(result[key], value)
        self.assertEqual(result["actions"], [])

    def hold(self, reason=None, pin=None):
        result = self.compare(pin)
        self.gate(result)
        self.assertEqual(result["metadata"], "UNKNOWN/HOLD")
        self.assertIsNone(result["projection_request"])
        if reason:
            self.assertEqual(result["reason"], reason)
        return result

    def report_index(self):
        return next(i for i, row in enumerate(self.log) if row["kind"] == "report"
                    and row["payload"]["subject"] == self.fact["subject"])

    def test_exact_profiles_match_captured_public_contexts(self):
        self.assertEqual([x["content"]["repository"] for x in self.catalog["profiles"]],
                         ["cotutorial/cotutorial", "semcod/planfile"])
        for row, count in zip(self.catalog["profiles"], [3, 8]):
            c = row["content"]
            f = next(f for f in self.facts if f["subject"]["repository"] == c["repository"])
            self.assertEqual(c["required_checks"], f["context"]["required_checks"])
            self.assertEqual(len(c["required_checks"]), count)
            self.assertEqual(c["required_checks_source"], f["context"]["required_checks_source"])
            self.assertEqual(c["authority"], "declared-public-review-context")
            self.assertEqual(c["source"]["fact_sha256"], digest(f))
            self.assertEqual(c["source"]["context_sha256"], digest(f["context"]))
            self.assertEqual(row["sha256"], digest(c))
        self.assertEqual(self.lock["public_facts_sha256"], sha256((p.HERE / "public.json").read_bytes()).hexdigest())

    def test_exact_comparison_reuses_replay(self):
        result = self.compare()
        self.gate(result)
        self.assertEqual(result["metadata"], "READY")
        self.assertEqual(result["source_replay"], replay(self.log, self.q))
        self.assertTrue(result["request_comparison"]["match"])
        self.assertTrue(result["evidence_comparison"]["match"])
        self.assertEqual(result["evidence_comparison"]["missing_reported_results"], [])
        self.assertEqual(result["projection_status"], "DECLARED_ARGUMENTS_ONLY")

    def test_call_requires_full_pinned_state(self):
        for pin in (None, "latest", self.row["content"]["logical_urn"]):
            result = p.compare_profile(self.log, self.q, pin, catalog=self.catalog, lock=self.lock)
            self.assertEqual(result["reason"], "pinned-profile-state-required")
            self.gate(result)
        self.hold("unknown-pinned-profile-state", self.pin[:-1] + ("0" if self.pin[-1] != "0" else "1"))

    def test_caller_cannot_pass_only_a_catalog(self):
        result = p.compare_profile(self.log, self.q, self.pin, catalog=self.catalog)
        self.assertEqual(result["reason"], "profile-catalog-lock-pair-required")

    def test_query_check_order_is_semantically_equal(self):
        self.q["context"]["required_checks"].reverse()
        self.assertEqual(self.compare()["metadata"], "READY")

    def test_profile_order_change_changes_immutable_revision(self):
        self.row["content"]["required_checks"].reverse()
        self.lock["profiles"][0] = reseal(self.row)
        self.hold(pin=self.row["id"])

    def test_same_version_changes_cannot_be_hidden_by_new_lock(self):
        for kind in ("check", "source", "policy", "scope"):
            self.setUp()
            c = self.row["content"]
            if kind == "check":
                c["required_checks"][0] = "different-name-same-count"
            elif kind == "source":
                c["required_checks_source"] = "different-declared-source"
            elif kind == "policy":
                c["policy"]["max_age_hours"] = 2
            else:
                c["scope"] = "scope://workspace/demo"
            self.lock["profiles"][0] = reseal(self.row)
            self.hold(pin=self.row["id"])

    def test_new_version_is_explicit_and_preserves_old_pin(self):
        updated = deepcopy(self.row)
        updated["content"]["version"] = 2
        updated["content"]["policy"] = dict(id="public-review-metadata", version=2, max_age_hours=2)
        self.lock["profiles"].append(reseal(updated))
        self.catalog["profiles"].append(updated)
        self.assertEqual(self.compare()["metadata"], "READY")
        self.q["max_age_hours"] = 2
        self.hold("profile-policy-mismatch")
        result = self.compare(updated["id"])
        self.assertEqual(result["metadata"], "READY")
        self.assertEqual(result["profile"]["version"], 2)
        self.assertEqual(result["profile"]["logical_urn"], self.row["content"]["logical_urn"])

    def test_repository_change_cannot_relabel_source_review(self):
        changed = deepcopy(self.row)
        c = changed["content"]
        c["version"] = 2
        c["repository"] = "synthetic/renamed-project"
        c["scope"] = "scope://github.com/synthetic/renamed-project"
        c["source"]["subject"]["repository"] = c["repository"]
        c["source"]["url"] = f'https://github.com/{c["repository"]}/pull/458#pullrequestreview-6582471405'
        self.lock["profiles"].append(reseal(changed))
        self.catalog["profiles"].append(changed)
        self.hold("profile-source-fact-mismatch", changed["id"])

    def test_new_version_preserves_released_logical_identity_without_old_row(self):
        changed = deepcopy(self.row)
        changed["content"]["version"] = 2
        changed["content"]["logical_urn"] = p.PREFIX + "other:identity"
        self.catalog["profiles"][0] = changed
        self.lock["profiles"][0] = reseal(changed)
        self.hold("ambiguous-profile-identity", changed["id"])

    def test_new_version_context_digest_must_match_source_fact(self):
        changed = deepcopy(self.row)
        changed["content"]["version"] = 2
        changed["content"]["source"]["context_sha256"] = "0" * 64
        self.catalog["profiles"][0] = changed
        self.lock["profiles"][0] = reseal(changed)
        self.hold("profile-source-fact-mismatch", changed["id"])

    def test_new_required_check_needs_new_source_fact(self):
        changed = deepcopy(self.row)
        changed["content"]["version"] = 2
        changed["content"]["required_checks"].append("new-declared-check")
        self.catalog["profiles"][0] = changed
        self.lock["profiles"][0] = reseal(changed)
        self.hold("profile-declared-context-source-mismatch", changed["id"])

    def test_boolean_versions_and_ages_are_not_integers(self):
        for target in ("version", "policy_version", "age"):
            self.setUp()
            if target == "version":
                self.row["content"]["version"] = True
            elif target == "policy_version":
                self.row["content"]["policy"]["version"] = True
            else:
                self.row["content"]["policy"]["max_age_hours"] = True
            self.lock["profiles"][0] = reseal(self.row)
            self.hold(pin=self.row["id"])
        self.setUp()
        self.q["max_age_hours"] = True
        self.hold("profile-policy-mismatch")

    def test_duplicate_profile_state_and_version_are_ambiguous(self):
        self.catalog["profiles"].append(deepcopy(self.row))
        self.lock["profiles"].append(deepcopy(self.lock["profiles"][0]))
        self.hold("ambiguous-profile-version")

    def test_duplicate_profile_pin_is_ambiguous(self):
        self.lock["profiles"][1] = deepcopy(self.lock["profiles"][0])
        self.hold("ambiguous-profile-pin")

    def test_lock_does_not_cover_changed_profile_state(self):
        self.lock["profiles"][0]["content_sha256"] = "0" * 64
        self.hold("profile-lock-mismatch")

    def test_authority_cannot_be_promoted(self):
        self.row["content"]["authority"] = "independent-acceptance"
        self.lock["profiles"][0] = reseal(self.row)
        self.hold("profile-authority", self.row["id"])

    def test_cross_project_is_not_rewritten(self):
        self.q = query(self.other, shift(self.other["review"]["submitted_at"], 1), 1)
        before = deepcopy(self.q)
        self.hold("cross-project-profile")
        self.assertEqual(self.q, before)

    def test_workspace_scope_is_not_project_scope(self):
        self.q["allowed_scopes"] = ["scope://workspace/demo"]
        self.hold("profile-scope-mismatch")

    def test_full_subject_validation_stays_with_replay(self):
        for field in ("base", "head"):
            old = self.q["subject"][field]
            for value in (old[:12], old[:39], True, "A" * 40):
                self.q["subject"][field] = value
                self.hold("invalid-or-missing-input" if value is True else "invalid-subject")
            self.q["subject"][field] = old

    def test_context_drift_has_exact_name_and_source_differences(self):
        self.q["context"]["required_checks"][0] = "same-count-other-check"
        result = self.hold("profile-check-context-mismatch")
        self.assertEqual(result["request_comparison"]["missing_checks"], ["onedev/local-verify"])
        self.assertEqual(result["request_comparison"]["unexpected_checks"], ["same-count-other-check"])
        self.setUp()
        self.q["context"]["required_checks_source"] = "unverified-new-source"
        self.assertFalse(self.hold("profile-check-context-mismatch")["request_comparison"]["source_match"])

    def test_duplicate_context_checks_are_rejected(self):
        self.q["context"]["required_checks"].append(self.q["context"]["required_checks"][0])
        self.hold("invalid-profile-or-query")

    def test_observed_foreign_context_is_reported_without_rewriting(self):
        i = self.report_index()
        payload = deepcopy(self.log[i]["payload"])
        payload["context"] = deepcopy(self.other["context"])
        self.log[i] = observation("report", payload, self.log[i]["observed_at"])
        result = self.hold("different-check-context")
        self.assertFalse(result["evidence_comparison"]["match"])
        self.assertFalse(result["evidence_comparison"]["source_match"])

    def test_missing_result_lists_the_exact_missing_check(self):
        i = self.report_index()
        payload = deepcopy(self.log[i]["payload"])
        missing = payload["data"]["observed_checks"].pop()
        self.log[i] = observation("report", payload, self.log[i]["observed_at"])
        result = self.hold("incomplete-or-conflicting-checks")
        self.assertEqual(result["evidence_comparison"]["missing_reported_results"], [missing])

    def test_reimport_does_not_renew_age(self):
        original = self.log[self.report_index()]
        self.log.append(observation("report", original["payload"], shift(self.t, 3600)))
        self.q["as_of"] = shift(self.t, 3601)
        self.hold("stale-report")

    def test_original_import_boundary_does_not_lose_nanoseconds(self):
        self.q["as_of"] = self.t[:-1] + ".125000000Z"
        self.hold("no-visible-exact-report")
        for fraction in ("125000001", "125000002"):
            self.q["as_of"] = self.t[:-1] + "." + fraction + "Z"
            result = self.hold("projection-precision-loss")
            self.assertEqual(result["source_replay"]["metadata"], "READY")
            self.assertEqual(result["projection_timing"]["source_as_of"], self.q["as_of"])

    def test_eighteen_digits_are_preserved_and_nineteen_rejected(self):
        i = self.report_index()
        self.log[i]["observed_at"] = self.t[:-1] + ".125000001000000001Z"
        self.q["as_of"] = self.t[:-1] + ".125000001000000000Z"
        self.hold("no-visible-exact-report")
        self.q["as_of"] = self.log[i]["observed_at"]
        self.assertEqual(self.hold("projection-precision-loss")["source_replay"]["metadata"], "READY")
        self.q["as_of"] = self.t[:-1] + ".1250000010000000001Z"
        self.hold("invalid-or-missing-input")

    def test_future_conflict_is_invisible_before_arrival(self):
        original = self.log[self.report_index()]
        payload = deepcopy(original["payload"])
        payload["data"]["decision"] = "SYNTHETIC-CONFLICT"
        self.log.append(observation("report", payload, shift(self.t, 2)))
        self.assertEqual(self.compare()["metadata"], "READY")
        self.q["as_of"] = shift(self.t, 2)
        result = self.hold("ambiguous-reports")
        self.log.reverse()
        self.assertEqual(self.compare(), result)

    def test_future_unselected_payload_cannot_change_comparison(self):
        self.log.append(dict(observed_at=shift(self.t, 2), payload={"unread": True}))
        self.assertEqual(self.compare()["metadata"], "READY")

    def test_input_and_returned_data_are_separate(self):
        before = deepcopy((self.catalog, self.lock, self.log, self.q))
        result = self.compare()
        result["request_comparison"]["missing_checks"].append("synthetic-change")
        result["projection_request"]["allowed_scopes"].clear()
        self.assertEqual(before, (self.catalog, self.lock, self.log, self.q))

    def test_changed_release_lock_file_is_refused(self):
        original = p.fixed
        with patch.object(p, "fixed", side_effect=lambda path: b"{}" if path.name == "project-profiles.lock.json" else original(path)):
            with self.assertRaisesRegex(p.ProfileError, "profile-lock-file-changed"):
                p.load_profiles()

    def test_changed_public_bytes_are_refused(self):
        original = p.fixed
        with patch.object(p, "fixed", side_effect=lambda path: original(path) + b" " if path.name == "public.json" else original(path)):
            with self.assertRaisesRegex(p.ProfileError, "public-facts-file-changed"):
                p.load_profiles()

    def test_existing_core_source_pin_still_required(self):
        changed = dict(p.demo.PINS, history="0" * 64)
        with patch.object(p.demo, "PINS", changed):
            self.hold("core-source-pin-mismatch")

    def test_matrix_has_22_cases_without_mutating_sources(self):
        raw = (p.HERE / "public.json").read_bytes()
        result = p.matrix_report()
        self.assertEqual(result["summary"], dict(cases=22, ready=6, hold=16, projects=[
            dict(repository="cotutorial/cotutorial", cases=11, ready=3, hold=8),
            dict(repository="semcod/planfile", cases=11, ready=3, hold=8)]))
        expected = ["exact-pair", "after-merge", "reimport-identical", "before-publication", "published-before-import",
                    "changed-base", "foreign-check-context", "missing-cutoff", "stale", "missing-check", "conflicting-reports"]
        self.assertEqual([x["scenario"] for x in result["results"]], expected * 2)
        for row in result["results"]:
            self.gate(row["result"])
        self.assertEqual(sum(row["result"]["projection_request"] is not None for row in result["results"]), 6)
        self.assertEqual(raw, (p.HERE / "public.json").read_bytes())

    def test_cli_json_has_machine_readable_summary(self):
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(p.main(["--matrix", "--json"]), 0)
        report = json.loads(output.getvalue())
        self.assertEqual(report["summary"]["cases"], 22)
        self.assertFalse(report["profiles_registered"] or report["validator_acceptance"])


if __name__ == "__main__":
    unittest.main()
