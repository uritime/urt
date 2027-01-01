"""Exercise the three installed entry points with an independent PR policy."""
from contextlib import redirect_stdout
from hashlib import sha256
import io
import json
from pathlib import Path
import tempfile
import unittest

from urt_artifact_graph import advisory, diagnostics, profiles, profile_bundle as owner
from urt_artifact_graph.replay import digest, observation


class ProfileCommands(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        declaration = dict(kind="owner-declared-policy", source_urn="urn:example:ci-policy", revision="8"*40,
                           profile_id="ci", version=3, repository="example/cli", scope="scope://github.com/example/cli",
                           required_checks=["check"], policy=dict(id="pr", version=2, sha256="d"*64,
                                                                  max_age_seconds=7200))
        data = owner.build_bundle([declaration])
        raw = json.dumps(data).encode()
        self.file = self.root / "profile.json"
        self.file.write_bytes(raw)
        self.options = dict(profile_bundle=raw, profile_sha256=sha256(raw).hexdigest())
        self.flags = ["--profile-bundle", str(self.file), "--profile-sha256", sha256(raw).hexdigest()]
        row = data["catalog"][0]
        self.state = row["id"]
        subject = dict(repository=declaration["repository"], pr=33, base="a"*40, head="b"*40)
        ctx = dict(required_checks=["check"], required_checks_source=row["content"]["required_checks_source"],
                   correlation="pr:33:1")
        query = dict(subject=subject, allowed_scopes=[declaration["scope"]], as_of="2027-01-01T10:00:02Z",
                     max_age_seconds=7200, policy_sha256="d"*64, context=ctx)
        payload = dict(subject=subject, context=ctx,
                       data=dict(state="APPROVED", submitted_at="2027-01-01T10:00:00Z",
                                 url="https://github.com/example/cli/pull/33#pullrequestreview-12121",
                                 observed_checks=["check=PASS"], superseded_checks=[], commit_id=subject["head"]))
        request = dict(profile_state=self.state, query=query,
                       log=[observation("report", payload, "2027-01-01T10:00:01Z")])
        self.request = self.root / "comparison.json"
        self.request.write_text(json.dumps(request))
        trace = dict(schema=diagnostics.TRACE_SCHEMA, id="third", subject=subject, source_class="synthetic",
                     profile_state=self.state, scope=declaration["scope"], as_of=query["as_of"],
                     binding=dict(tested_tree=None, policy_sha256="d"*64, environment_sha256=None),
                     max_age_seconds=7200, stages=[], sources=[])
        self.trace = self.root / "trace.json"
        self.trace.write_text(json.dumps(trace))
        self.commands = [(profiles.main, ["--compare", str(self.request)]),
                         (diagnostics.main, ["--trace", str(self.trace)]),
                         (advisory.main, ["--trace", str(self.trace), "--no-model"])]

    def invoke(self, entry, args, expected):
        stream = io.StringIO()
        with redirect_stdout(stream):
            code = entry(args)
        result = json.loads(stream.getvalue())
        self.assertEqual(code, expected, result.get("reason"))
        self.assertEqual(result["production_gate"], "HOLD")
        self.assertFalse(any(result.get(k) for k in ("execution_allowed", "acceptance_granted",
                                                      "dispatched", "model_request_attempted", "retry")))
        return result

    def gated(self, result):
        self.assertEqual(result["production_gate"], "HOLD")
        for field in ("execution_allowed", "acceptance_granted", "retry", "authorization",
                      "validator_acceptance", "dispatched", "dispatch", "merge"):
            self.assertFalse(result.get(field), field)

    def test_advisory_inherits_the_exact_project_without_model(self):
        trace = json.loads(self.trace.read_bytes())
        result = advisory.advise(trace, use_model=False, **self.options)
        self.assertEqual(result["deterministic"], diagnostics.diagnose(trace, **self.options))
        self.assertEqual(result["trace_input_sha256"], digest(trace))
        self.assertEqual(result["sources"]["project_profile"]["state"], self.state)
        self.assertEqual(result["state_input_sha256"],
                         digest(dict(trace=trace, project_profile=result["sources"]["project_profile"])))
        self.assertFalse(result["model_request_attempted"])
        self.gated(result)

    def test_client_reply_is_bound_to_both_trace_and_owner_profile(self):
        trace = json.loads(self.trace.read_bytes())
        baseline = advisory.advise(trace, use_model=False, **self.options)
        expected = dict(trace=trace, project_profile=baseline["sources"]["project_profile"])
        calls = []

        class Client:
            synthetic = True

            def __init__(self, reply_digest):
                self.reply_digest = reply_digest

            def classify(self, state, profile_id):
                calls.append((state, profile_id))
                return dict(state_input_sha256=self.reply_digest,
                            question_profile=baseline["question_profile"],
                            status="ABSTAIN", reasons=["synthetic-control"], answers={},
                            threshold=baseline["advisory"]["threshold"],
                            model={"identity_source": "synthetic-test"}, model_usage={})

        current = advisory.advise(trace, client=Client(digest(expected)), **self.options)
        stale = advisory.advise(trace, client=Client(digest({"trace": trace})), **self.options)
        self.assertEqual(calls, [(expected, "evidence-gap")] * 2)
        self.assertEqual(current["advisory"]["reasons"], ["synthetic-control"])
        self.assertEqual(current["advisory"]["status"], "ABSTAIN")
        self.assertEqual(stale["advisory"]["reason"], "advisory-input-binding-mismatch")
        self.assertIsNone(stale["advisory"]["classification"])
        for result in (current, stale):
            self.assertEqual(result["deterministic"], baseline["deterministic"])
            self.assertFalse(result["model_inference_confirmed"])
            self.gated(result)

    def test_mismatch_prevents_a_model_request(self):
        class Forbidden:
            def classify(self, *args):
                raise AssertionError("attempted model invocation")
        trace = json.loads(self.trace.read_bytes())
        for kw in ({}, dict(self.options, profile_sha256="a"*64), dict(profile_bundle=b"x")):
            out = advisory.advise(trace, client=Forbidden(), **kw)
            self.assertFalse(out["model_request_attempted"])
            self.assertEqual(out["advisory"]["status"], "NOT_RUN")
            self.assertEqual(out["deterministic"]["status"], "INVALID_PROFILE")
            self.gated(out)

    def test_same_pinned_state_across_all_commands(self):
        compare, diagnosis, advice = [self.invoke(f, args + self.flags, 0) for f, args in self.commands]
        self.assertEqual(compare["metadata"], "READY")
        self.assertEqual(compare["profile"]["state_urn"], self.state)
        self.assertEqual(diagnosis["profile_state"], self.state)
        self.assertEqual(diagnosis["first_gap"]["stage"], "ticket")
        self.assertEqual(advice["deterministic"], diagnosis)
        self.assertEqual(advice["sources"]["project_profile"]["bundle_sha256"], self.flags[-1])

    def test_partial_or_wrong_pin_and_missing_file_never_fall_back(self):
        for entry, args in self.commands:
            for opts in ([], self.flags[:2], self.flags[2:], self.flags[:-1]+["0"*64],
                         [self.flags[0], str(self.root / "absent")] + self.flags[2:]):
                with self.subTest(entry=entry.__module__, flags=len(opts)):
                    self.invoke(entry, args + opts, 2)

    def test_no_external_file_for_bundled_modes(self):
        for entry, flag in ((profiles.main, "--matrix"), (diagnostics.main, "--cases"),
                            (advisory.main, "--offline-demo"), (advisory.main, "--benchmark")):
            with self.subTest(mode=flag):
                self.invoke(entry, [flag] + self.flags, 2)

    def test_symbolic_link_is_not_a_pinned_input(self):
        link = self.root / "alias"
        link.symlink_to(self.file)
        for entry, args in self.commands:
            self.invoke(entry, args + [self.flags[0], str(link)] + self.flags[2:], 2)

    def test_duplicate_keys_in_bundle_or_request(self):
        bad = b'{"x":0,"x":1}'
        self.file.write_bytes(bad)
        for entry, args in self.commands:
            self.invoke(entry, args + self.flags[:-1] + [sha256(bad).hexdigest()], 2)
        self.request.write_bytes(bad)
        self.invoke(profiles.main, ["--compare", str(self.request)], 2)

    def test_explicit_comparison_has_no_matrix_fallback(self):
        self.invoke(profiles.main, ["--matrix", "--compare", str(self.request)] + self.flags, 2)
        self.request.write_text('{"log":[]}')
        self.invoke(profiles.main, ["--compare", str(self.request)] + self.flags, 2)


if __name__ == "__main__":
    unittest.main()
