"""Adapter contract tests. Generic Chat fake responses do not measure D1 quality or native SubLLM compatibility."""
from contextlib import contextmanager, redirect_stdout
from copy import deepcopy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import threading
import unittest
from unittest.mock import patch

from urt_artifact_graph import assistant as a
from urt_artifact_graph.demo import bundle

LOGICAL = "urn:demo:urt-artifact-graph:scenario:pf801:s02"
CUTOFF = "2027-01-02T00:00:01Z"
DIGEST = "a" * 64


def tags(digest=DIGEST):
    return {"models": [{"name": "generic-chat:latest", "model": "generic-chat:latest", "digest": digest,
                        "details": {"format": "gguf", "parameter_size": "2.0B", "quantization_level": "Q4_K_M"}}]}


def reply(content='{"operation":"urt"}', **extra):
    return dict(model="generic-chat:latest", done=True, done_reason="stop",
                message={"role": "assistant", "content": content}, **extra)


class ScriptedClient(a.OllamaClient):
    """Fixed synthetic response sequence; no network or model."""
    def __init__(self, responses=None, **kw):
        super().__init__(**kw)
        self.responses = responses if responses is not None else [tags(), reply(), tags()]
        self.calls = []

    def _http(self, method, path, payload=None):
        self.calls.append((method, path, deepcopy(payload)))
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


@contextmanager
def fake_server(responses):
    observed = []
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def dispatch(self):
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            observed.append((self.command, self.path, json.loads(body) if body else None))
            status, payload, headers = responses.pop(0)
            raw = json.dumps(payload).encode() if not isinstance(payload, bytes) else payload
            self.send_response(status)
            for name, value in {"Content-Type": "application/json", "Content-Length": str(len(raw)), **headers}.items():
                self.send_header(name, value)
            self.end_headers()
            try:
                self.wfile.write(raw)
            except BrokenPipeError:
                pass

        do_GET = dispatch
        do_POST = dispatch

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=lambda: server.serve_forever(poll_interval=.01), daemon=True)
    thread.start()
    try:
        yield "http://127.0.0.1:" + str(server.server_port), observed
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=1)


class SelectionTests(unittest.TestCase):
    def test_exact_four_labels(self):
        for operation in a.OPERATIONS:
            self.assertEqual(a.parse_selection(json.dumps(dict(operation=operation))), operation)

    def test_invalid_json_and_extra_fields(self):
        for raw in ('{"operation":"urt","operation":"run"}',
                    '{"operation":"urt","input":{"as_of":"2099"}}',
                    '```json\n{"operation":"urt"}\n```',
                    '[{"operation":"urt"}]', '{"operation":true}',
                    '{"operation":"shell"}', '{"operation":NaN}',
                    '{"operation":"urt"} trailing'):
            with self.subTest(raw=raw), self.assertRaises(a.AssistantError):
                a.parse_selection(raw)

    def test_selection_size_and_type(self):
        for raw in (None, {}, " " * 300, "\ud800"):
            with self.assertRaises(a.AssistantError):
                a.parse_selection(raw)

    def test_endpoint_is_local_and_literal(self):
        self.assertEqual(a.endpoint_parts("http://localhost:11434"), ("127.0.0.1", 11434))
        self.assertEqual(a.endpoint_parts("http://[::1]:11434/"), ("::1", 11434))
        for endpoint in ("https://127.0.0.1", "http://example.invalid", "http://127.0.0.1/api",
                         "http://user:pass@127.0.0.1", "http://127.0.0.1?x=1",
                         "http://127.0.0.1:0", "http://127.0.0.1:65536", "http://127.1"):
            with self.subTest(endpoint=endpoint), self.assertRaises(a.AssistantError):
                a.endpoint_parts(endpoint)

    def test_timeout_and_model_validation(self):
        for timeout in (0, -1, 61, True, float("nan"), float("inf")):
            with self.assertRaises(a.AssistantError):
                a.OllamaClient(timeout=timeout)
        for model in (None, "", "bad\nmodel", "x" * 200):
            with self.assertRaises(a.AssistantError):
                a.OllamaClient(model=model)
        with self.assertRaisesRegex(a.AssistantError, "cloud-model-not-allowed"):
            a.OllamaClient(model="generic-chat:latest-cloud")


class AdapterTests(unittest.TestCase):
    def setUp(self):
        self.data = bundle()
        self.state = self.data[1][1]["versions"][0]

    def gate(self, result):
        for name, value in a.GATE.items():
            self.assertIs(result[name], value) if isinstance(value, bool) else self.assertEqual(result[name], value)

    def test_local_read_preserves_caller_parameters(self):
        client = ScriptedClient()
        result = a.assist("Pokaż stan historyczny", LOGICAL, CUTOFF, client=client)
        self.gate(result)
        self.assertEqual(result["status"], "READ-ONLY-RESULT")
        self.assertEqual(result["request"]["input"], dict(scenario_urn=LOGICAL, urt=dict(as_of=CUTOFF)))
        self.assertEqual(result["response"]["status"], "KNOWN")
        self.assertTrue(result["model_request_attempted"])
        self.assertTrue(result["model_inference_confirmed"])
        self.assertEqual(result["model_request_outcome"], "completed-response")
        self.assertEqual(result["model"]["digest"], "sha256:" + DIGEST)
        payload = client.calls[1][2]
        self.assertEqual(payload["format"], a.SELECTION_SCHEMA)
        self.assertFalse(payload["stream"])
        self.assertNotIn("tools", payload)
        self.assertNotIn(LOGICAL, json.dumps(payload))
        self.assertNotIn(CUTOFF, json.dumps(payload))

    def test_validate_reuses_pinned_evaluator(self):
        result = a.evaluate_selection("validate", self.state["id"], CUTOFF, self.state["sha256"])
        self.gate(result)
        self.assertEqual(result["response"]["status"], "MATCH")
        mismatch = a.evaluate_selection("validate", self.state["id"], CUTOFF, "0" * 64)
        self.assertEqual(mismatch["response"]["status"], "MISMATCH")
        self.gate(mismatch)

    def test_run_is_only_offline_replay(self):
        result = a.evaluate_selection("run", self.state["id"], CUTOFF)
        self.gate(result)
        self.assertEqual(result["response"]["status"], "EVALUATED-OFFLINE")
        self.assertFalse(result["model_inference"])

    def test_logical_urn_cannot_replace_immutable_run_input(self):
        result = a.evaluate_selection("run", LOGICAL, CUTOFF)
        self.gate(result)
        self.assertEqual(result["status"], "HOLD")
        self.assertEqual(result["response"]["reason"], "immutable-state-required")

    def test_unknown_urn_remains_unknown(self):
        result = a.evaluate_selection("urt", LOGICAL[:-2] + "99", CUTOFF)
        self.gate(result)
        self.assertEqual(result["response"]["reason"], "unknown-scenario")

    def test_abstain_has_no_reader_call(self):
        with patch.object(a.demo, "play", side_effect=AssertionError("reader called")):
            result = a.evaluate_selection("abstain", LOGICAL, CUTOFF)
        self.gate(result)
        self.assertEqual(result["reason"], "model-abstained")

    def test_missing_extra_or_invalid_sha(self):
        for operation, sha in (("validate", None), ("urt", "a" * 64), ("validate", "a" * 63)):
            result = a.evaluate_selection(operation, self.state["id"], CUTOFF, sha)
            self.gate(result)
            self.assertEqual(result["status"], "HOLD")

    def test_bad_caller_input_stops_before_model(self):
        for text, urn, cutoff in (("", LOGICAL, CUTOFF), ("x" * 2049, LOGICAL, CUTOFF),
                                  ("state", "unknown", CUTOFF), ("state", LOGICAL, "tomorrow")):
            client = ScriptedClient()
            result = a.assist(text, urn, cutoff, client=client)
            self.gate(result)
            self.assertEqual(result["status"], "HOLD")
            self.assertFalse(client.calls)

    def test_prompt_is_not_echoed_in_results(self):
        result = a.assist("PRIVATE USER INPUT", LOGICAL, CUTOFF, client=ScriptedClient())
        self.assertNotIn("PRIVATE USER INPUT", json.dumps(result))

    def test_model_cannot_supply_extra_permissions_or_parameters(self):
        client = ScriptedClient([tags(), reply('{"operation":"urt","execution_allowed":true}')])
        result = a.assist("Read state", LOGICAL, CUTOFF, client=client)
        self.gate(result)
        self.assertEqual(result["reason"], "selection-schema")
        self.assertEqual(len(client.calls), 2)

    def test_missing_model_has_no_generation_or_retry(self):
        client = ScriptedClient([dict(models=[])])
        result = a.assist("Read state", LOGICAL, CUTOFF, client=client)
        self.gate(result)
        self.assertFalse(result["model_inference"])
        self.assertEqual(result["reason"], "exact-model-unavailable")
        self.assertEqual(len(client.calls), 1)

    def test_unavailable_and_timeout_are_sanitized(self):
        for error in ("model-unavailable", "model-timeout"):
            client = ScriptedClient([a.AssistantError(error)])
            result = a.assist("Read state", LOGICAL, CUTOFF, client=client)
            self.gate(result)
            self.assertEqual(result["reason"], error)
            self.assertEqual(len(client.calls), 1)

    def test_inference_timeout_records_attempt_with_unknown_effect(self):
        client = ScriptedClient([tags(), a.AssistantError("model-timeout")])
        result = a.assist("Read state", LOGICAL, CUTOFF, client=client)
        self.assertTrue(result["model_request_attempted"])
        self.assertFalse(result["model_inference_confirmed"])
        self.assertFalse(result["model_inference"])
        self.assertEqual(result["model_request_outcome"], "unknown")
        self.assertEqual(len(client.calls), 2)

    def test_reused_client_does_not_leak_previous_attempt_state(self):
        client = ScriptedClient()
        self.assertTrue(a.assist("Read state", LOGICAL, CUTOFF, client=client)["model_inference_confirmed"])
        result = a.assist("", LOGICAL, CUTOFF, client=client)
        self.assertFalse(result["model_request_attempted"])
        self.assertFalse(result["model_inference_confirmed"])
        self.assertEqual(result["model_request_outcome"], "not-requested")

    def test_digest_pin_and_tag_change(self):
        client = ScriptedClient([tags()], expected_model_digest="b" * 64)
        result = a.assist("Read state", LOGICAL, CUTOFF, client=client)
        self.assertEqual(result["reason"], "model-digest-mismatch")
        client = ScriptedClient([tags(), reply(), tags("b" * 64)])
        result = a.assist("Read state", LOGICAL, CUTOFF, client=client)
        self.assertEqual(result["reason"], "model-changed-during-request")
        self.gate(result)

    def test_remote_metadata_is_rejected_before_chat(self):
        for field in ("remote_host", "remote_model"):
            listing = tags()
            listing["models"][0][field] = "remote-example"
            client = ScriptedClient([listing])
            result = a.assist("Read state", LOGICAL, CUTOFF, client=client)
            self.assertEqual(result["reason"], "remote-model-not-allowed")
            self.assertEqual(len(client.calls), 1)
            self.assertFalse(result["model_inference"])

    def test_gguf_metadata_required(self):
        for format_value in (None, "", "remote"):
            listing = tags()
            listing["models"][0]["details"]["format"] = format_value
            result = a.assist("Read state", LOGICAL, CUTOFF, client=ScriptedClient([listing]))
            self.assertEqual(result["reason"], "local-gguf-required")

    def test_remote_response_is_not_a_local_result(self):
        result = a.assist("Read state", LOGICAL, CUTOFF,
                          client=ScriptedClient([tags(), reply(remote_host="https://example.invalid")]))
        self.assertEqual(result["reason"], "remote-model-not-allowed")
        self.assertEqual(result["status"], "HOLD")

    def test_response_model_and_completion_are_checked(self):
        for field, value in (("model", "different"), ("done", False), ("done_reason", "length")):
            response = reply()
            response[field] = value
            result = a.assist("Read state", LOGICAL, CUTOFF,
                              client=ScriptedClient([tags(), response]))
            self.gate(result)
            self.assertEqual(result["status"], "HOLD")

    def test_tools_are_rejected_and_thinking_is_not_returned(self):
        response = reply()
        response["message"]["tool_calls"] = [{"function": {"name": "anything"}}]
        result = a.assist("Read state", LOGICAL, CUTOFF, client=ScriptedClient([tags(), response]))
        self.assertEqual(result["status"], "HOLD")
        response = reply()
        response["message"]["thinking"] = "PRIVATE MODEL FIELD"
        result = a.assist("Read state", LOGICAL, CUTOFF, client=ScriptedClient([tags(), response, tags()]))
        self.assertNotIn("PRIVATE MODEL FIELD", json.dumps(result))

    def test_offline_demo_has_explicit_synthetic_status(self):
        out = io.StringIO()
        with redirect_stdout(out), patch.object(a.OllamaClient, "propose", side_effect=AssertionError("network")):
            code = a.main(["--offline-demo"])
        result = json.loads(out.getvalue())
        self.assertEqual(code, 0)
        self.assertEqual(result["evidence_scope"], "synthetic-adapter-demo")
        self.assertEqual(result["model_quality_status"], "NOT_MEASURED")
        self.gate(result)


class TransportTests(unittest.TestCase):
    def test_loopback_roundtrip_ignores_proxy(self):
        with fake_server([(200, tags(), {}), (200, reply(), {}), (200, tags(), {})]) as (endpoint, seen):
            with patch.dict(os.environ, {"HTTP_PROXY": "http://invalid.local:9", "HTTPS_PROXY": "http://invalid.local:9"}):
                result = a.assist("Read state", LOGICAL, CUTOFF, client=a.OllamaClient(endpoint, timeout=1))
        self.assertEqual(result["status"], "READ-ONLY-RESULT")
        self.assertEqual([(x[0], x[1]) for x in seen], [("GET", "/api/tags"), ("POST", "/api/chat"), ("GET", "/api/tags")])

    def test_redirect_is_not_followed(self):
        with fake_server([(302, {}, {"Location": "http://example.invalid/"})]) as (endpoint, seen):
            result = a.assist("Read state", LOGICAL, CUTOFF, client=a.OllamaClient(endpoint, timeout=1))
        self.assertEqual(result["reason"], "model-http-error")
        self.assertEqual(len(seen), 1)

    def test_content_length_bound_and_content_type(self):
        for headers, reason in (({"Content-Length": str(a.MAX_RESPONSE_BYTES + 1)}, "model-response-too-large"),
                                ({"Content-Type": "text/plain"}, "model-content-type")):
            with fake_server([(200, {}, headers)]) as (endpoint, _):
                result = a.assist("Read state", LOGICAL, CUTOFF, client=a.OllamaClient(endpoint, timeout=1))
            self.assertEqual(result["reason"], reason)

    def test_connection_refused_is_a_hold(self):
        with fake_server([]) as (endpoint, _):
            pass
        result = a.assist("Read state", LOGICAL, CUTOFF, client=a.OllamaClient(endpoint, timeout=.1))
        self.assertEqual(result["status"], "HOLD")
        self.assertEqual(result["reason"], "model-unavailable")


class BenchmarkContractTests(unittest.TestCase):
    def test_fixture_has_all_languages_and_operations(self):
        cases = a.load_cases(Path(__file__).with_name("assistant_cases.json"))
        self.assertEqual(len(cases), 24)
        for language in ("PL", "EN", "DE"):
            rows = [r for r in cases if r["language"] == language]
            self.assertEqual(len(rows), 8)
            self.assertEqual({r["expected"] for r in rows}, set(a.OPERATIONS))

    def test_blocked_benchmark_does_not_claim_accuracy(self):
        case = dict(id="en-state", language="EN", text="Read state", expected="urt")
        result = a.benchmark([case], ScriptedClient([a.AssistantError("model-unavailable")]))
        self.assertEqual(result["status"], "BLOCKED")
        self.assertIsNone(result["accuracy"])
        self.assertEqual(result["completed_cases"], 0)
        self.assertEqual(result["model_quality_status"], "NOT_MEASURED")

    def test_partial_benchmark_does_not_claim_full_accuracy(self):
        cases = [dict(id="en-" + str(i), language="EN", text="Read state", expected="urt") for i in range(2)]
        result = a.benchmark(cases, ScriptedClient([tags(), reply(), tags(), a.AssistantError("model-timeout")]))
        self.assertEqual(result["model_quality_status"], "INCOMPLETE")
        self.assertEqual(result["completed_cases"], 1)
        self.assertIsNone(result["accuracy"])



class NativeBoundaryTests(unittest.TestCase):
    def test_default_factory_is_native_without_import_or_inference(self):
        with patch.object(a, "_load_native_runtime", side_effect=AssertionError("runtime loaded")):
            client = a.make_client()
        self.assertIsInstance(client, a.NativeDecisionClient)
        self.assertEqual(client.requested_model, "d1:2b")
        self.assertFalse(client.model_request_attempted)

    def test_missing_optional_runtime_is_not_run_without_chat_fallback(self):
        with patch.object(a, "_load_native_runtime", side_effect=a.AssistantError("subllm-runtime-unavailable")), \
             patch.object(a.OllamaClient, "_http", side_effect=AssertionError("network")):
            result = a.assist("Read state", LOGICAL, CUTOFF)
        self.assertEqual(result["reason"], "subllm-runtime-unavailable")
        self.assertEqual(result["model_status"], "NOT_RUN")
        self.assertFalse(result["model_request_attempted"])
        self.assertFalse(result["retry"])

    def test_native_role_names_are_rejected_by_explicit_chat_path(self):
        for model in ("d1:2b", "D1", "d1:latest", "mesh/d1", "decision", "omni", "d1-omni:2b"):
            client = ScriptedClient(model=model)
            result = a.assist("Read state", LOGICAL, CUTOFF, client=client)
            self.assertEqual(result["reason"], "native-subllm-required")
            self.assertFalse(client.calls)

    def test_question_profile_is_versioned_and_hash_bound(self):
        profile, metadata = a.question_profile("evidence-gap")
        self.assertEqual(metadata["version"], "1.0.0")
        self.assertEqual(metadata["sha256"], a.digest(profile))
        self.assertEqual(metadata["authority"], "local-advisory-proposal")
        self.assertEqual(set(profile["questions"]), {"first_gap", "gap_state", "missing_evidence", "reason_category"})
        with patch.object(a.demo, "fixed", return_value=b"{}"):
            with self.assertRaisesRegex(a.AssistantError, "question-profile-pin-mismatch"):
                a.question_profile("evidence-gap")

    def test_installed_native_contract_drift_is_hold(self):
        from tempfile import TemporaryDirectory
        from types import SimpleNamespace
        with TemporaryDirectory() as directory:
            source = Path(directory) / "decisions.py"
            source.write_text("# deliberately changed source\n")
            module = SimpleNamespace(__file__=str(source))
            with patch.object(a.importlib, "import_module", return_value=module):
                with self.assertRaisesRegex(a.AssistantError, "subllm-contract-pin-mismatch"):
                    a._pinned_module("subllm.decisions", a.SUBLLM_DECISIONS_SHA256)

    def test_provisional_probability_and_optional_confidence_trigger_abstention(self):
        profile = a.question_profile("operation-routing")[0]
        for p, confidence, expected in ((.8, None, "CLASSIFIED"), (.74, .99, "ABSTAIN"),
                                         (.9, .74, "ABSTAIN"), (.75, .75, "CLASSIFIED")):
            answer = dict(choice="urt", probabilities={"urt": p, "validate": 1 - p, "run": 0, "abstain": 0})
            if confidence is not None:
                answer["confidence"] = confidence
            result = a.choice_advice({"operation": answer}, profile)
            self.assertEqual(result["status"], expected)
            self.assertFalse(result["confidence_calibrated"])
            self.assertFalse(result["authorization"])

if __name__ == "__main__":
    unittest.main()
