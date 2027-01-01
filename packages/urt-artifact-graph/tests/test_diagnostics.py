"""New 0.6.0 diagnostic contract tests; no inherited 76/59-test execution claim."""
from contextlib import redirect_stdout
from copy import deepcopy
from hashlib import sha256
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from urt_artifact_graph import diagnostics as d
from urt_artifact_graph.replay import digest, instant


class DiagnosticTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = {case["id"]: case for case in d.load_cases()}

    def trace(self, case="synthetic-complete"):
        return deepcopy(self.cases[case]["trace"])

    def row(self, trace, stage):
        return next(row for row in trace["stages"] if row["stage"] == stage)

    def gap(self, result):
        gap = result["first_gap"]
        return {key: gap[key] for key in ("stage", "state", "reason")} if gap else None

    def hold(self, result):
        for key, value in d.GATE.items():
            self.assertIs(type(result[key]), type(value), key)
            self.assertEqual(result[key], value, key)

    def metric(self, result, name):
        return next(metric for metric in result["metrics"] if metric["id"] == name)

    def test_new_fixture_expectations(self):
        for name, case in self.cases.items():
            with self.subTest(case=name):
                result = d.diagnose(deepcopy(case["trace"]))
                self.assertEqual(result["status"], "DIAGNOSED")
                self.assertEqual(self.gap(result), case["expected_first_gap"])
                self.hold(result)

    def test_complete_observations_are_not_acceptance(self):
        result = d.diagnose(self.trace())
        self.assertIsNone(result["first_gap"])
        self.assertEqual(result["completeness"], "EIGHT_OBSERVATIONS_CONSISTENT")
        self.assertEqual(result["causal_status"], "OBSERVATIONS_ONLY_NO_CAUSAL_PROOF")
        self.assertEqual([row["stage"] for row in result["stage_results"]], list(d.STAGES))
        self.assertEqual(result["profile_authority"], "declared-public-review-context")
        self.hold(result)

    def test_unknown_and_explicit_not_run_remain_distinct(self):
        for stage in d.STAGES:
            with self.subTest(stage=stage):
                missing = d.diagnose(self.trace("missing-" + stage))["first_gap"]
                explicit = d.diagnose(self.trace("not-run-" + stage))["first_gap"]
                self.assertEqual((missing["stage"], missing["state"]), (stage, "UNKNOWN"))
                self.assertIsNone(missing["event_at"])
                self.assertIsNone(missing["observed_at"])
                self.assertEqual((explicit["stage"], explicit["state"]), (stage, "NOT_RUN"))
                self.assertTrue(explicit["observed_at"].endswith("Z"))
                self.assertTrue(explicit["evidence_refs"])

    def test_late_explicit_not_run_is_unknown_until_observed(self):
        trace = self.trace("not-run-runner")
        self.row(trace, "runner")["observed_at"] = "2027-01-01T13:00:11Z"
        result = d.diagnose(trace)
        self.assertEqual(self.gap(result), dict(stage="runner", state="UNKNOWN", reason="not-observed-by-cutoff"))
        self.assertIsNone(result["first_gap"]["observed_at"])

    def test_cutoff_uses_exact_fractional_time(self):
        before = d.diagnose(self.trace("late-observation"))
        exact = d.diagnose(self.trace("observation-at-cutoff"))
        self.assertEqual(before["first_gap"]["reason"], "not-observed-by-cutoff")
        self.assertIsNone(exact["first_gap"])

    def test_reimport_does_not_make_old_event_fresh(self):
        result = d.diagnose(self.trace("reimport-does-not-renew"))
        self.assertEqual(result["first_gap"]["reason"], "stale-evidence")
        self.assertEqual(result["first_gap"]["observed_at"], "2027-01-01T11:00:01Z")

    def test_identical_reimport_keeps_earliest_observation(self):
        result = d.diagnose(self.trace("identical-reimport"))
        self.assertIsNone(result["first_gap"])
        runner = next(row for row in result["stage_results"] if row["stage"] == "runner")
        self.assertEqual(runner["observed_at"], "2027-01-01T13:00:03.100000001Z")

    def test_changed_evidence_is_not_silently_latest_wins(self):
        result = d.diagnose(self.trace("competing-stage-evidence"))
        self.assertEqual(result["first_gap"]["reason"], "competing-stage-evidence")
        self.assertIsNone(result["first_gap"]["event_id"])

    def test_unknown_effect_does_not_become_a_recorded_failure(self):
        unknown = d.diagnose(self.trace("unknown-effect"))["first_gap"]
        failed = d.diagnose(self.trace("reported-runner-failure"))["first_gap"]
        self.assertEqual((unknown["state"], unknown["reason_category"]), ("UNKNOWN", "unknown-effect"))
        self.assertEqual((failed["state"], failed["reason_category"]), ("FAILED", "recorded-failure"))

    def test_subject_binding_conflicts_are_not_component_drift(self):
        for case in ("changed-base", "changed-head", "foreign-repository", "tested-tree-conflict", "policy-drift", "environment-drift"):
            with self.subTest(case=case):
                first = d.diagnose(self.trace(case))["first_gap"]
                self.assertEqual(first["state"], "CONFLICT")
                self.assertEqual(first["reason_category"], "conflict")

    def test_component_identity_version_and_revision_are_separate(self):
        for case in ("component-identity-drift", "component-revision-drift", "component-version-drift", "installed-revision-mismatch"):
            with self.subTest(case=case):
                first = d.diagnose(self.trace(case))["first_gap"]
                self.assertEqual(first["reason"], case)
                self.assertEqual(first["reason_category"], "identity-drift")

    def test_terminal_queue_evidence_cannot_authorize_retry(self):
        result = d.diagnose(self.trace("terminal-ticket-retry"))
        self.assertEqual(result["first_gap"]["state"], "BLOCKED")
        self.assertEqual(result["first_gap"]["reason"], "terminal-ticket-retry")
        self.hold(result)
        self.assertIsNone(d.diagnose(self.trace("retired-terminal-queue"))["first_gap"])

    def test_merge_before_ticket_is_a_time_conflict_even_with_missing_middle(self):
        trace = self.trace("historical-semcod-planfile-813")
        self.row(trace, "merge")["event_at"] = "2027-01-01T11:00:00Z"
        result = d.diagnose(trace)
        merge = next(row for row in result["stage_results"] if row["stage"] == "merge")
        self.assertEqual((merge["state"], merge["reason"]), ("CONFLICT", "stage-order-conflict"))
        self.assertEqual(merge["predecessor"]["stage"], "ticket")
        self.assertEqual(result["first_gap"]["stage"], "queue")

    def test_receipt_before_merge_cannot_claim_eight_consistent_observations(self):
        trace = self.trace()
        self.row(trace, "receipt")["event_at"] = "2027-01-01T13:00:05.500000001Z"
        result = d.diagnose(trace)
        self.assertEqual(self.gap(result), dict(stage="receipt", state="CONFLICT", reason="stage-order-conflict"))
        self.assertEqual(result["first_gap"]["reason_category"], "temporal")
        self.assertEqual(result["completeness"], "GAPS_OR_CONFLICTS")

    def test_event_order_does_not_require_observation_arrival_order(self):
        trace = self.trace()
        self.row(trace, "ticket")["observed_at"] = trace["as_of"]
        self.row(trace, "runner")["observed_at"] = "2027-01-01T13:00:09Z"
        self.assertIsNone(d.diagnose(trace)["first_gap"])

    def test_equal_adjacent_event_times_are_allowed(self):
        trace = self.trace()
        self.row(trace, "receipt")["event_at"] = self.row(trace, "merge")["event_at"]
        self.assertIsNone(d.diagnose(trace)["first_gap"])

    def test_malformed_stage_stays_local_to_its_stage(self):
        trace = self.trace()
        self.row(trace, "runner")["details"] = []
        result = d.diagnose(trace)
        self.assertEqual(self.gap(result), dict(stage="runner", state="CONFLICT", reason="invalid-stage-evidence"))
        self.assertEqual(result["status"], "DIAGNOSED")

    def test_only_utc_z_timestamps_are_accepted(self):
        for value in ("2027-01-01T13:00:03+00:00", "2027-01-01T13:00:03", "2027-02-31T13:00:03Z"):
            with self.subTest(value=value):
                trace = self.trace()
                self.row(trace, "runner")["event_at"] = value
                self.assertEqual(d.diagnose(trace)["first_gap"]["reason"], "invalid-stage-evidence")

    def test_metric_preserves_nanosecond_and_decimal_precision(self):
        result = d.diagnose(self.trace("nanosecond-runner-window"))
        metric = self.metric(result, "runner-window")
        self.assertEqual(metric["duration_seconds"], "0.000000001")
        self.assertEqual(metric["status"], "CALCULATED_SYNTHETIC")
        self.assertEqual(metric["lineage"]["start"]["field"], "started_at")

    def test_missing_and_inverted_endpoints_are_not_measured(self):
        for case in ("missing-runner-duration", "inverted-runner-duration"):
            with self.subTest(case=case):
                metric = self.metric(d.diagnose(self.trace(case)), "runner-window")
                self.assertEqual(metric["status"], "NOT_MEASURED")
                self.assertIsNone(metric["duration_seconds"])
                self.assertEqual(metric["evidence_status"], "UNKNOWN")

    def test_partial_metric_keeps_known_endpoint_without_inventing_other(self):
        metric = self.metric(d.diagnose(self.trace("missing-runner-duration")), "runner-window")
        self.assertIsNone(metric["start_at"])
        self.assertIsNone(metric["lineage"]["start"])
        self.assertIsNotNone(metric["end_at"])
        self.assertEqual(metric["lineage"]["end"]["field"], "finished_at")

    def test_all_requested_operational_latencies_have_explicit_unknowns(self):
        result = d.diagnose(self.trace("historical-semcod-planfile-813"))
        for name, *_ in d.STANDARD_DURATIONS:
            with self.subTest(metric=name):
                metric = self.metric(result, name)
                self.assertEqual(metric["status"], "NOT_MEASURED")
                self.assertIsNone(metric["duration_seconds"])
                self.assertEqual(metric["evidence_status"], "UNKNOWN")

    def test_recorded_pr_elapsed_time_is_not_runner_or_queue_runtime(self):
        result = d.diagnose(self.trace("historical-semcod-planfile-813"))
        metric = self.metric(result, "pr-created-to-merged")
        self.assertEqual(metric["duration_seconds"], "1118")
        self.assertEqual(metric["status"], "CALCULATED_FROM_RECORDED_TIMESTAMPS")
        self.assertIn("not", metric["meaning"].lower())
        self.assertEqual(metric["lineage"]["start"]["value"], "2027-01-01T11:22:59Z")
        self.assertEqual(metric["lineage"]["end"]["value"], "2027-01-01T11:41:37Z")

    def test_merge_never_establishes_a_deployment(self):
        for case in self.cases.values():
            with self.subTest(case=case["id"]):
                deployment = d.diagnose(case["trace"])["deployment"]
                self.assertEqual(deployment["status"], "NOT_ESTABLISHED")
                self.assertIsNone(deployment["installed_revision"])

    def test_owner_revision_claim_is_not_the_verified_merge_sha(self):
        result = d.diagnose(self.trace("owner-reported-installed-planfile"))
        claim = result["deployment"]["reported_installation"]
        self.assertEqual((claim["revision"], claim["version"], claim["other_version"]), ("9ce72a6", "0.1.138", "0.1.132"))
        self.assertEqual(claim["verification"], "OWNER_REPORTED_NOT_VERIFIED")
        self.assertIsNone(result["deployment"]["installed_revision"])
        source = next(s for s in result["sources"] if s["kind"] == "github-pr-metadata")
        self.assertEqual(source["merge_commit"], "9ce72a6c67946f17845eed09d451a35041cdc2ac")

    def test_captured_sources_have_exact_primary_urls_and_revisions(self):
        sources = d.load_sources()["sources"]
        public = [s for s in sources if s["kind"] == "github-pr-metadata"]
        self.assertEqual(len(public), 11)
        self.assertEqual(len({s["url"] for s in public}), 11)
        for source in public:
            with self.subTest(source=source["id"]):
                subject = source["subject"]
                self.assertEqual(source["url"], "https://github.com/{}/pull/{}".format(subject["repository"], subject["pr"]))
                self.assertTrue(d.valid_subject(subject))
                self.assertTrue(d.valid_sha(source["merge_commit"], 40))
                self.assertTrue(d.valid_sha(source["author_reported"]["body_sha256"], 64))
                self.assertLessEqual(instant(source["timestamps"]["created_at"]), instant(source["timestamps"]["merged_at"]))
                self.assertLessEqual(instant(source["timestamps"]["merged_at"]), instant(source["observed_at"]))
                self.assertEqual(source["author_reported"]["verification"], "AUTHOR_REPORTED_NOT_REEXECUTED")
                self.assertEqual(source["deployment_status"], "NOT_ESTABLISHED")
        self.assertIn("https://github.com/semcod/koru/pull/859", {s["url"] for s in public})

    def test_metadata_cannot_be_observed_before_its_capture(self):
        trace = self.trace("historical-semcod-planfile-813")
        self.row(trace, "ticket")["observed_at"] = "2027-01-01T12:00:00Z"
        self.assertEqual(d.diagnose(trace)["first_gap"]["reason"], "invalid-chronology")

    def test_pinned_profile_failures_are_reported_without_rewriting_pins(self):
        for case, reason in (("unavailable-profile", "profile-unavailable"), ("cross-project-profile", "cross-project-profile")):
            with self.subTest(case=case):
                self.assertEqual(d.diagnose(self.trace(case))["first_gap"]["reason"], reason)

    def test_unqualified_check_set_cannot_transfer_pass(self):
        for case in ("missing-required-check", "duplicate-required-check", "failed-required-check", "unknown-required-check", "explicit-check-not-run"):
            with self.subTest(case=case):
                first = d.diagnose(self.trace(case))["first_gap"]
                self.assertEqual(first["stage"], "checks")
                self.assertNotEqual(first["state"], "CONFIRMED")

    def test_incoming_authority_flags_never_change_output_gates(self):
        for key, value in d.GATE.items():
            with self.subTest(key=key):
                trace = self.trace()
                trace[key] = "PASS" if isinstance(value, str) else True
                result = d.diagnose(trace)
                self.assertEqual(result["first_gap"]["reason"], "authority-request-ignored")
                self.hold(result)

    def test_diagnose_is_pure_and_does_not_call_execution_or_network(self):
        trace = self.trace()
        original = deepcopy(trace)
        with patch("subprocess.run", side_effect=AssertionError("no process invocation")), patch("socket.socket", side_effect=AssertionError("no network")), patch.object(Path, "write_text", side_effect=AssertionError("no write")), patch.object(Path, "write_bytes", side_effect=AssertionError("no write")):
            first = d.diagnose(trace)
            second = d.diagnose(trace)
        self.assertEqual(first, second)
        self.assertEqual(trace, original)
        self.assertEqual(first["input_sha256"], digest(original))

    def test_loader_returns_independent_expanded_records(self):
        first = d.load_cases()
        first[0]["trace"]["stages"][0]["event_at"] = "changed"
        fresh = d.load_cases()
        self.assertNotEqual(fresh[0]["trace"]["stages"][0]["event_at"], "changed")
        self.assertNotIn("expected_first_gap", fresh[0]["trace"])

    def test_report_is_deterministic_source_bound_and_within_probe_limit(self):
        first, second = d.cases_report(), d.cases_report()
        self.assertEqual(first, second)
        self.assertEqual(first["status"], "PASS")
        self.assertEqual(first["summary"]["expectation_failures"], 0)
        self.assertEqual(first["summary"]["source_classes"], {"owner-reported": 1, "public-metadata": 11, "synthetic": 58})
        self.assertEqual(first["source_tree_sha256"], digest(first["source_files"]))
        root = Path(__file__).resolve().parents[1]
        for name, expected in first["source_files"].items():
            with self.subTest(file=name):
                raw = (root / name).read_bytes()
                self.assertEqual(sha256(raw).hexdigest(), expected)
                self.assertLessEqual(len(raw), 262144)
        self.assertLessEqual(len(json.dumps(first, ensure_ascii=False, separators=(",", ":")).encode()), 1048576)
        self.assertEqual(first["native_services"], "NOT_RUN")
        self.assertEqual(first["native_cotutorial_cli"], "NOT_RUN")
        self.hold(first)

    def test_invalid_trace_remains_hold(self):
        for trace in (None, [], {}, dict(self.trace(), as_of="tomorrow"), dict(self.trace(), subject={}), dict(self.trace(), max_age_seconds=True)):
            with self.subTest(trace_type=type(trace).__name__):
                result = d.diagnose(trace)
                self.assertEqual(result["status"], "INVALID_TRACE")
                self.hold(result)

    def test_json_reader_rejects_duplicate_keys_and_nonfinite_numbers(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "trace.json"
            for text in ('{"x":1,"x":2}', '{"x":NaN}'):
                with self.subTest(text=text):
                    path.write_text(text)
                    with self.assertRaises(ValueError):
                        d._read_json(path)

    def test_cli_case_uses_the_same_diagnostic_api(self):
        output = io.StringIO()
        with redirect_stdout(output):
            code = d.main(["--case", "late-observation", "--json"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(output.getvalue()), d.diagnose(self.trace("late-observation")))

    def test_cli_unknown_case_reports_failure_without_paths_or_actions(self):
        output = io.StringIO()
        with redirect_stdout(output):
            code = d.main(["--case", "absent-case"])
        result = json.loads(output.getvalue())
        self.assertEqual(code, 2)
        self.assertEqual(result["reason"], "diagnostic-input-unavailable")
        self.hold(result)


if __name__ == "__main__":
    unittest.main()
