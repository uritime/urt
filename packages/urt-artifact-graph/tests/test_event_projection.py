"""Test the adapter boundary without requiring URTLog or URI Bus at install time."""

from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
import json
import unittest

from urt_artifact_graph import diagnostics as dx, event_projection as ep
from urt_artifact_graph.replay import digest


def classify(fact, *, ticket_id):
    return dict(fact, schema=ep.LOG, evidence_ref="urtlog://event/" + fact["event_id"],
                ticket_id=ticket_id, candidate_key=None, terminal=False, attributed=True,
                counts_as_success=False, reason="not_terminal")


def metadata(log, **options):
    if options["observed_at"] is None:
        del options["observed_at"]
    options["missing_capabilities"] = sorted([*options["missing_capabilities"], "terminal_success_status"])
    return dict(options, authority=ep.AUTHORITY, grants_execution_authority=False,
                acceptance_granted=False, schema_version=ep.LOG, uri_namespace=log["evidence_ref"],
                evidence_digest="sha256:" + digest(log))


def view(records, *, allowed_scopes):
    entries = []
    for record in records:
        if record["scope"] not in allowed_scopes:
            raise ValueError("outside scope")
        for key in ("authority", "grants_execution_authority", "acceptance_granted", "observed_at"):
            record.pop(key, None)
        entries.append(dict(record, freshness="unknown"))
    n = len(entries)
    reply = dict(schema=ep.VIEW, valid=True, status="HOLD", authority=ep.AUTHORITY,
                 entry_count=n, entries=entries[::-1], excluded_scope_count=0, findings=[],
                 ambiguous_mappings=[], counts_by_state={"unknown_or_not_run": n},
                 counts_by_freshness={"unknown": n}, execution_allowed=False, auto_import=False,
                 grants_execution_authority=False, acceptance_granted=False, production_gate="HOLD")
    return dict(reply, view_digest="sha256:" + digest(reply))


READERS = ep.Readers(classify, metadata, view)


def document(trace):
    return dict(schema=ep.REQUEST, ticket="ticket-099", related_tickets=[], trace=trace)


def run(doc, readers=READERS):
    raw = json.dumps(doc, separators=(",", ":"), allow_nan=False).encode()
    return ep.project(raw, sha256(raw).hexdigest(), readers)


class EventProjection(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = {case["id"]: case["trace"] for case in dx.load_cases()}

    def setUp(self):
        self.trace = deepcopy(self.cases["synthetic-complete"])
        self.doc = document(self.trace)

    def hold(self, result):
        self.assertEqual(result["production_gate"], "HOLD")
        self.assertEqual(result["transport"], "NOT_RUN")
        for key in ("grants_execution_authority", "execution_allowed", "validator_acceptance",
                    "auto_import", "merge", "retry", "acceptance_granted", "dispatched"):
            self.assertIs(result[key], False)

    def unknown(self, out):
        self.hold(out)
        self.assertEqual(out["status"], "UNKNOWN")
        self.assertEqual(out["events"], [])
        self.assertNotIn("view_digest", out)

    def test_exact_projection_and_immutable_input(self):
        before = deepcopy(self.doc)
        out = run(self.doc)
        self.hold(out)
        self.assertEqual(out["status"], "PROJECTED")
        self.assertEqual(len(out["events"]), 8)
        self.assertEqual(len({e["evidence_ref"] for e in out["events"]}), 8)
        self.assertIsNone(out["first_gap"])
        self.assertEqual(out["missing_bindings"], [])
        self.assertEqual(out["context"]["binding"], self.trace["binding"])
        self.assertEqual(out["context"]["profile_state"], self.trace["profile_state"])
        self.assertEqual(out, run(self.doc))
        self.assertEqual(self.doc, before)

    def test_preserves_fractional_input_with_no_rounding(self):
        first = self.trace["stages"][0]
        first["event_at"] = "2027-01-01T13:00:00.000000000000000001Z"
        first["observed_at"] = "2027-01-01T13:00:00.000000000000000002Z"
        event = run(self.doc)["events"][0]
        for field in ("observed_at", "event_at"):
            self.assertEqual(event[field], first[field])
        self.assertIsNone(event["at_us"])
        self.assertIsNone(event["bus_observed_at"])
        first["observed_at"] = "2027-01-01T13:00:00.000000000000000003Z"
        self.assertNotEqual(run(self.doc)["events"][0]["evidence_ref"], event["evidence_ref"])

    def test_exact_optional_coarse_fields(self):
        first = self.trace["stages"][0]
        first["event_at"] = "2027-01-01T13:00:00.000000000Z"
        first["observed_at"] = "2027-01-01T13:00:00Z"
        event = run(self.doc)["events"][0]
        self.assertEqual(event["at_us"], 1798808400000000)
        self.assertEqual(event["bus_observed_at"], first["observed_at"])
        first["event_at"] = "2027-01-01T13:00:00.000001Z"
        first["observed_at"] = "2027-01-01T13:00:00.100001Z"
        self.assertEqual(run(self.doc)["events"][0]["at_us"], 1798808400000001)

    def test_cutoff_and_reimport(self):
        initial = run(self.doc)
        first = deepcopy(self.trace["stages"][0])
        later = dict(first, observed_at="2027-01-01T13:00:08Z")
        self.trace["stages"] = [later, first, *self.trace["stages"]]
        self.assertEqual(initial["events"], run(self.doc)["events"])
        self.trace["as_of"] = "2027-01-01T13:00:00.100000000Z"
        self.unknown(run(self.doc))
        self.trace["as_of"] = "2027-01-01T13:00:00.100000001Z"
        result = run(self.doc)
        self.assertEqual(result["events"], initial["events"][:1])
        self.assertEqual(result["first_gap"]["stage"], "queue")

    def test_duplicate_identity_is_not_an_additional_event(self):
        self.trace["stages"][1]["event_id"] = self.trace["stages"][0]["event_id"]
        self.unknown(run(self.doc))

    def test_context_and_evidence_hashes_are_bound_separately(self):
        original = run(self.doc)
        self.doc["related_tickets"] = [dict(repository="example/queue", ticket="PLF-010")]
        changed = run(self.doc)
        self.assertNotEqual(changed["context_sha256"], original["context_sha256"])
        self.assertNotEqual(changed["view_digest"], original["view_digest"])
        self.trace["sources"][0]["description"] = "not-for-output"
        altered = run(self.doc)
        self.assertEqual(altered["context_sha256"], changed["context_sha256"])
        self.assertNotEqual(altered["view_digest"], changed["view_digest"])
        self.assertNotIn("not-for-output", json.dumps(altered))

    def test_wrong_input_pin_or_duplicate_key(self):
        raw = json.dumps(self.doc).encode()
        self.unknown(ep.project(raw + b" ", sha256(raw).hexdigest(), READERS))
        raw = b'{"ticket":"ticket-111",' + raw[1:]
        self.unknown(ep.project(raw, sha256(raw).hexdigest(), READERS))

    def test_unscoped_or_unsafe_request(self):
        for extra in (dict(ticket=""), dict(ticket="x/y"), dict(merge=True),
                      dict(related_tickets=[dict(ticket="PLF-001", repository="../x")]),
                      dict(related_tickets=[dict(ticket="PLF-001", repository="org/a")] * 2)):
            with self.subTest(extra=extra):
                self.unknown(run(dict(self.doc, **extra)))
        for extra in (dict(attempt_id=None), dict(attempt_id="https://invalid.example"),
                      dict(execution_allowed=True), dict(acceptance_granted=True)):
            with self.subTest(extra=extra):
                self.unknown(run(document(dict(self.trace, **extra))))

    def test_deterministic_findings_survive_projection(self):
        for name in ("missing-runner", "missing-validator", "not-run-checks",
                     "tested-tree-conflict", "foreign-repository", "stale-evidence"):
            with self.subTest(case=name):
                trace = self.cases[name]
                expected = dx.diagnose(trace)["first_gap"]
                result = run(document(trace))
                self.hold(result)
                self.assertEqual(result["first_gap"], {k: expected[k] for k in ("stage", "state", "reason")})
                if expected["state"] == "CONFLICT":
                    self.assertNotIn(expected["stage"], [e["stage"] for e in result["events"]])

    def test_missing_bindings_cannot_be_filled_from_a_later_commit(self):
        self.trace["binding"]["tested_tree"] = None
        for row in self.trace["stages"]:
            row.get("binding", {}).pop("tested_tree", None)
        out = run(self.doc)
        self.assertIn("tested_tree", out["missing_bindings"])
        self.assertIsNone(out["context"]["binding"]["tested_tree"])
        self.assertEqual(out["first_gap"]["reason"], "binding-unavailable")

    def test_broken_readers_cannot_disclose_partial_output(self):
        def missing(*args, **kwargs):
            raise OSError("private reader failure")
        for field in ("classify", "metadata", "view"):
            with self.subTest(reader=field):
                out = run(self.doc, replace(READERS, **{field: missing}))
                self.unknown(out)
                self.assertNotIn("private reader failure", json.dumps(out))

    def test_urtlog_must_not_overstate_evidence(self):
        def success(*args, **kwargs):
            return dict(classify(*args, **kwargs), counts_as_success=True)
        self.unknown(run(self.doc, replace(READERS, classify=success)))
        for patch in (dict(acceptance_granted=True), dict(scope="other"),
                      dict(observed_revision="a" * 40), dict(observed_at="2027-01-01T13:00:00Z")):
            def drift(*args, **kwargs):
                return dict(metadata(*args, **kwargs), **patch)
            with self.subTest(patch=patch):
                self.unknown(run(self.doc, replace(READERS, metadata=drift)))

    def test_even_a_rehashed_view_must_match_each_record(self):
        def corrupt(*args, **kwargs):
            result = view(*args, **kwargs)
            del result["view_digest"]
            result["entries"][0]["observed_revision"] = "a" * 40
            return dict(result, view_digest="sha256:" + digest(result))
        self.unknown(run(self.doc, replace(READERS, view=corrupt)))

    def test_view_grants_and_tampered_digests_are_rejected(self):
        for patch in (dict(execution_allowed=True), dict(acceptance_granted=True),
                      dict(status="READY"), dict(auto_import=True), dict(excluded_scope_count=1)):
            def unsafe(*args, **kwargs):
                result = view(*args, **kwargs)
                del result["view_digest"]
                result.update(patch)
                return dict(result, view_digest="sha256:" + digest(result))
            with self.subTest(patch=patch):
                self.unknown(run(self.doc, replace(READERS, view=unsafe)))
        def wrong(*args, **kwargs):
            return dict(view(*args, **kwargs), view_digest="sha256:" + "a" * 64)
        self.unknown(run(self.doc, replace(READERS, view=wrong)))
