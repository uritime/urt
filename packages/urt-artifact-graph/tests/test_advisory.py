"""Synthetic advisory envelope tests; no installed runtime or real inference."""
from contextlib import redirect_stdout
from copy import deepcopy
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from urt_artifact_graph import advisory as v, assistant as a, diagnostics as d


def trace():
    return dict(schema=d.TRACE_SCHEMA, id="advisory-synthetic", source_class="synthetic",
                subject=dict(repository="cotutorial/cotutorial", pr=1, base="a" * 40, head="b" * 40),
                as_of="2027-01-02T00:00:01.125000003Z", max_age_seconds=3600,
                binding=dict(tested_tree="b" * 40, policy_sha256="c" * 64, environment_sha256="d" * 64),
                attempt_id="synthetic-attempt", stages=[], sources=[])


class SyntheticAdviceClient:
    synthetic = True
    requested_model = "d1:2b"
    def __init__(self, choices=None, probability=.95, confidence=.9, error=None, attempted=False):
        self.choices = dict(first_gap="ticket", gap_state="UNKNOWN", missing_evidence="ticket",
                            reason_category="evidence-gap")
        self.choices.update(choices or {})
        self.probability, self.confidence = probability, confidence
        self.error, self.attempted = error, attempted
        self.model_request_attempted = False
        self.model_inference_confirmed = False
        self.last_identity = None
        self.calls = []

    def classify(self, state, profile_id):
        self.calls.append(deepcopy(state))
        self.model_request_attempted = self.attempted
        self.model_inference_confirmed = False
        if self.error:
            raise a.AssistantError(self.error)
        profile, metadata = a.question_profile(profile_id)
        answers = {}
        for name, question in profile["questions"].items():
            selected = self.choices[name]
            options = question["criteria"]
            other = (1 - self.probability) / (len(options) - 1)
            probabilities = {key: self.probability if key == selected else other for key in options}
            answers[name] = dict(type="choice", choice=selected, probabilities=probabilities)
            if self.confidence is not None:
                answers[name]["confidence"] = self.confidence
        result = a.choice_advice(answers, profile)
        identity = dict(name="d1:2b", digest="sha256:" + "a" * 64,
                        identity_source="synthetic-test", model_revision=None,
                        model_identity_authenticated=False, contract_revision=a.SUBLLM_REVISION)
        self.model_request_attempted = self.model_inference_confirmed = True
        self.last_identity = identity
        return dict(result, model=identity, question_profile=metadata, state_input_sha256=a.digest(state),
                    model_usage=dict(input_tokens=42, output_tokens=0))


class AdvisoryEnvelopeTests(unittest.TestCase):
    def gate(self, result):
        for name, value in v.GATE.items():
            self.assertEqual(result[name], value)
        self.assertFalse(result["deterministic"]["validator_acceptance"])

    def test_explicit_no_model_keeps_deterministic_diagnosis_and_no_import(self):
        with patch.object(a, "NativeDecisionClient", side_effect=AssertionError("model created")):
            result = v.advise(trace(), use_model=False)
        self.gate(result)
        self.assertEqual(result["advisory"]["status"], "NOT_RUN")
        self.assertEqual(result["deterministic"]["first_gap"]["stage"], "ticket")
        self.assertEqual(result["deterministic"]["first_gap"]["state"], "UNKNOWN")
        self.assertFalse(result["model_request_attempted"])
        self.assertIsNone(result["model"]["digest"])
        self.assertEqual(result["agreement"]["status"], "NOT_ASSESSED")
        self.assertIsNone(result["agreement"]["stage_state_match"])
        self.assertIsNone(result["urt"]["event_at"])
        self.assertIsNone(result["urt"]["observed_at"])

    def test_missing_native_runtime_is_explicit_not_run_no_fallback(self):
        with patch.object(a, "_load_native_runtime", side_effect=a.AssistantError("subllm-runtime-unavailable")), \
             patch.object(a.OllamaClient, "_http", side_effect=AssertionError("network")):
            result = v.advise(trace())
        self.gate(result)
        self.assertEqual(result["advisory"]["status"], "NOT_RUN")
        self.assertEqual(result["advisory"]["reason"], "subllm-runtime-unavailable")
        self.assertEqual(result["model_status"], "NOT_RUN")

    def test_model_input_contains_same_trace_without_deterministic_answer(self):
        source = trace()
        original = deepcopy(source)
        client = SyntheticAdviceClient()
        result = v.advise(source, client=client)
        self.gate(result)
        self.assertEqual(client.calls, [{"trace": original}])
        self.assertEqual(source, original)
        self.assertEqual(result["state_input_sha256"], a.digest(client.calls[0]))
        self.assertEqual(result["trace_input_sha256"], result["deterministic"]["input_sha256"])
        self.assertNotIn("expected_first_gap", json.dumps(client.calls))
        self.assertNotIn("first_gap", client.calls[0])
        self.assertEqual(result["evidence_scope"], "synthetic-advisory-contract")

    def test_disagreeing_advice_never_overwrites_deterministic_gap(self):
        result = v.advise(trace(), client=SyntheticAdviceClient({"first_gap": "queue", "missing_evidence": "queue"}))
        self.gate(result)
        self.assertEqual(result["advisory"]["classification"]["first_gap"], "queue")
        self.assertEqual(result["deterministic"]["first_gap"]["stage"], "ticket")
        self.assertEqual(result["status"], "HOLD")

    def test_confident_wrong_no_gap_advice_exposes_disagreement_without_authority(self):
        client = SyntheticAdviceClient({"first_gap": "none", "gap_state": "none", "missing_evidence": "none",
                                        "reason_category": "none"}, probability=.99, confidence=.99)
        result = v.advise(trace(), client=client)
        self.gate(result)
        self.assertEqual(result["advisory"]["status"], "CLASSIFIED")
        self.assertEqual(result["agreement"]["status"], "DISAGREEMENT")
        self.assertFalse(result["agreement"]["stage_state_match"])
        self.assertEqual(result["deterministic"]["first_gap"]["stage"], "ticket")

    def test_envelope_has_profile_revision_sources_and_original_urt_precision(self):
        result = v.advise(trace(), client=SyntheticAdviceClient(),
                          event_at="2027-01-02T00:00:01.125000001Z", observed_at="2027-01-02T00:00:01.125000002Z")
        self.assertEqual(result["urt"]["event_at"], "2027-01-02T00:00:01.125000001Z")
        self.assertEqual(result["urt"]["observed_at"], "2027-01-02T00:00:01.125000002Z")
        self.assertEqual(result["urt"]["as_of"], trace()["as_of"])
        self.assertEqual(result["question_profile"]["version"], "1.0.0")
        self.assertEqual(result["model"]["contract_revision"], a.SUBLLM_REVISION)
        self.assertIn(a.SUBLLM_REVISION, result["sources"]["subllm"])
        self.assertFalse(result["model"]["model_identity_authenticated"])
        self.assertFalse(result["advisory"]["confidence_calibrated"])
        self.assertTrue(result["limitations"])

    def test_reversed_fractional_urt_times_block_before_model(self):
        client = SyntheticAdviceClient()
        result = v.advise(trace(), client=client, event_at="2027-01-02T00:00:01.125000002Z",
                          observed_at="2027-01-02T00:00:01.125000001Z")
        self.assertEqual(result["advisory"]["reason"], "advisory-observed-before-event")
        self.assertEqual(result["advisory"]["status"], "NOT_RUN")
        self.assertFalse(client.calls)

    def test_below_threshold_abstains_and_retains_distributions(self):
        result = v.advise(trace(), client=SyntheticAdviceClient(probability=.7))
        self.gate(result)
        self.assertEqual(result["advisory"]["status"], "ABSTAIN")
        self.assertIsNone(result["advisory"]["classification"])
        self.assertIn("below-provisional-threshold", result["advisory"]["reasons"])
        self.assertEqual(result["advisory"]["answers"]["first_gap"]["selected_probability"], .7)

    def test_explicit_abstention_unknown_and_not_run_remain_distinct(self):
        cases = [(SyntheticAdviceClient({"reason_category": "abstain"}), "ABSTAIN"),
                 (SyntheticAdviceClient({"reason_category": "unknown"}), "UNKNOWN"),
                 (SyntheticAdviceClient(error="exact-model-unavailable"), "NOT_RUN")]
        for client, expected in cases:
            result = v.advise(trace(), client=client)
            self.assertEqual(result["advisory"]["status"], expected)
            self.gate(result)

    def test_timeout_records_unknown_effect_without_retry(self):
        client = SyntheticAdviceClient(error="model-timeout", attempted=True)
        result = v.advise(trace(), client=client)
        self.gate(result)
        self.assertEqual(result["advisory"]["status"], "UNKNOWN")
        self.assertTrue(result["model_request_attempted"])
        self.assertFalse(result["model_inference_confirmed"])
        self.assertEqual(result["model_request_outcome"], "unknown")
        self.assertEqual(len(client.calls), 1)

    def test_inconsistent_stage_and_evidence_answers_abstain(self):
        result = v.advise(trace(), client=SyntheticAdviceClient({"missing_evidence": "merge"}))
        self.assertEqual(result["advisory"]["status"], "ABSTAIN")
        self.assertIn("inconsistent-advisory-choices", result["advisory"]["reasons"])

    def test_input_binding_mismatch_does_not_accept_classification(self):
        client = SyntheticAdviceClient()
        original = client.classify
        def changed(state, profile_id):
            result = original(state, profile_id)
            result["state_input_sha256"] = "0" * 64
            return result
        client.classify = changed
        result = v.advise(trace(), client=client)
        self.assertEqual(result["advisory"]["status"], "UNKNOWN")
        self.assertEqual(result["advisory"]["reason"], "advisory-input-binding-mismatch")
        self.assertIsNone(result["advisory"]["classification"])

    def test_invalid_trace_blocks_model_with_visible_deterministic_result(self):
        source = trace(); source["subject"]["head"] = "short"
        client = SyntheticAdviceClient()
        result = v.advise(source, client=client)
        self.assertEqual(result["deterministic"]["status"], "INVALID_TRACE")
        self.assertEqual(result["advisory"]["status"], "NOT_RUN")
        self.assertFalse(client.calls)


class AdvisoryBenchmarkTests(unittest.TestCase):
    def cases(self):
        return [dict(id="advisory-synthetic", trace=trace(), expected_first_gap=dict(
            stage="ticket", state="UNKNOWN", reason="missing-stage-evidence"))]

    def test_same_corpus_no_model_has_null_accuracy(self):
        cases = self.cases()
        with patch.object(a, "NativeDecisionClient", side_effect=AssertionError("model created")):
            result = v.benchmark(cases, use_model=False)
        self.assertEqual(result["corpus_sha256"], a.digest(cases))
        self.assertEqual(result["summary"]["deterministic_expected_matches"], 1)
        self.assertEqual(result["summary"]["model_not_run"], 1)
        self.assertIsNone(result["summary"]["model_accuracy"])
        self.assertEqual(result["model_quality_status"], "NOT_RUN")

    def test_synthetic_model_test_is_not_reported_as_model_accuracy(self):
        client = SyntheticAdviceClient()
        result = v.benchmark(self.cases(), client=client)
        self.assertTrue(result["cases"][0]["model_matches_expected"])
        self.assertEqual(result["model_quality_status"], "NOT_MEASURED_SYNTHETIC")
        self.assertIsNone(result["summary"]["model_accuracy"])
        self.assertEqual(client.calls, [{"trace": trace()}])

    def test_missing_model_and_timeout_have_different_counts(self):
        for client, status, count in ((SyntheticAdviceClient(error="exact-model-unavailable"), "NOT_RUN", "model_not_run"),
                                       (SyntheticAdviceClient(error="model-timeout", attempted=True), "UNKNOWN", "model_unknown")):
            result = v.benchmark(self.cases(), client=client)
            self.assertEqual(result["cases"][0]["advisory"]["advisory"]["status"], status)
            self.assertEqual(result["summary"][count], 1)
            self.assertIsNone(result["summary"]["model_accuracy"])

    def test_duplicate_case_identity_is_rejected(self):
        with self.assertRaisesRegex(a.AssistantError, "duplicate-diagnostic-case"):
            v.benchmark(self.cases() * 2, use_model=False)

    def test_trace_cli_no_model_has_same_input_hash(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "trace.json"
            path.write_text(json.dumps(trace()))
            stdout = io.StringIO()
            with redirect_stdout(stdout), patch.object(a, "NativeDecisionClient", side_effect=AssertionError("model created")):
                code = v.main(["--trace", str(path), "--no-model"])
        result = json.loads(stdout.getvalue())
        self.assertEqual(code, 0)
        self.assertEqual(result["trace_input_sha256"], a.digest(trace()))
        self.assertEqual(result["advisory"]["status"], "NOT_RUN")

    def test_offline_cli_and_benchmark_use_one_bundled_corpus(self):
        with patch.object(d, "load_cases", return_value=self.cases()), \
             patch.object(a, "NativeDecisionClient", side_effect=AssertionError("model created")):
            for args in (["--offline-demo"], ["--benchmark", "--no-model"], ["--case", "advisory-synthetic", "--no-model"]):
                stdout = io.StringIO()
                with redirect_stdout(stdout):
                    code = v.main(args)
                result = json.loads(stdout.getvalue())
                self.assertEqual(code, 0)
                self.assertEqual(result["production_gate"], "HOLD")
                self.assertFalse(result["execution_allowed"])


if __name__ == "__main__":
    unittest.main()
