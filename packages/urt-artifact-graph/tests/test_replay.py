"""All changes are to fresh in-memory copies of public data."""
import json
from base64 import urlsafe_b64decode
import unittest
from copy import deepcopy
from urt_artifact_graph.replay import (context_key, digest, legacy_examples, history, instant, load_facts,
                    observation, query, replay, scope, shift)


class ReplayTest(unittest.TestCase):
    def setUp(self):
        self.facts = load_facts()
        self.a, self.b = self.facts
        self.t = self.a["review"]["submitted_at"]
        self.log = history(self.facts)
        self.q = query(self.a, shift(self.t, 1), 1)

    def hold(self, reason):
        r = replay(self.log, self.q)
        self.assertEqual((r["metadata"], r["reason"]), ("UNKNOWN/HOLD", reason))
        self.assertIsNone(r["projection_request"])
        self.assert_no_grant(r)
        return r

    def assert_no_grant(self, r):
        self.assertEqual(r["production_gate"], "HOLD")
        for key in ("acceptance_granted", "execution_allowed", "retry"):
            self.assertIs(r[key], False)
        for key in ("tested_tree", "runner", "environment_manifest", "runtime_instance",
                    "independent_acceptance"):
            self.assertIsNone(r[key])

    def test_published_subset(self):
        # Local consistency pin, not a signature or runner digest.
        self.assertEqual(digest(self.facts), "5338f2e025095eafc174bf13341188d632ecc9c5faf97ef3e5632dcd103d8b83")
        for f, rid, n in zip(self.facts, [6580342207, 6582471405], [8, 3]):
            self.assertEqual(f["review"]["id"], rid)
            self.assertEqual(f["review"]["commit_id"], f["subject"]["head"])
            self.assertEqual(len(f["context"]["required_checks"]), n)
            self.assertNotEqual(f["subject"]["head"], f["merge"]["sha"])
            self.assertLess(instant(f["review"]["submitted_at"]), instant(f["merge"]["merged_at"]))

    def test_matrix_no_grant(self):
        rows = list(legacy_examples(self.facts))
        self.assertEqual(len(rows), 10)
        for f, group, n in zip(self.facts, (rows[:5], rows[5:]), (8, 3)):
            for i, row in enumerate(group):
                r = row["result"]
                self.assert_no_grant(r)
                self.assertEqual(r["metadata"], "READY" if i in (2, 4) else "UNKNOWN/HOLD")
                self.assertEqual(r.get("reported_checks"), n if i in (2, 4) else None)
                self.assertEqual(r["merge"], f["merge"] if i == 4 else None)
                if i < 4:
                    self.assertNotIn(f["merge"]["sha"], json.dumps(r))
                if i < 2:
                    self.assertNotIn(f["review"]["url"], json.dumps(r))
            self.assertEqual(group[2]["result"]["state"], group[4]["result"]["state"])

    def test_late_import(self):
        self.log[0]["observed_at"] = shift(self.t, 70)
        self.assertEqual(self.hold("no-visible-exact-report")["visible_history"], [])
        self.q["as_of"] = shift(self.t, 71)
        r = replay(self.log, self.q)
        self.assertEqual(r["metadata"], "READY")
        self.assertEqual(r["merge"], self.a["merge"])
        self.assertEqual(r["visible_history"][0]["kind"], "merge")

    def test_same_second_precision_and_duplicate(self):
        t = self.t[:-1]
        duplicate = dict(self.log[0], observed_at=t + ".125000002Z")
        self.log.insert(0, duplicate)
        for fraction, count in (("125000000", 0), ("125000001", 1), ("125000002", 2)):
            self.q["as_of"] = t + "." + fraction + "Z"
            result = replay(self.log, self.q)
            self.assertEqual(len(result["visible_history"]), count)
        self.assertEqual([x["observed_at"] for x in result["visible_history"]],
                         [t + ".125000001Z", t + ".125000002Z"])
        self.assertEqual(len(result["projection_request"]["records"]), 1)
        self.assertEqual(result["projection_request"]["as_of"], self.t)
        self.assertEqual(result["metadata"], "READY")

    def test_precision_over_18_digits_refused(self):
        self.q["as_of"] = self.t[:-1] + ".1234567890123456789Z"
        self.hold("invalid-or-missing-input")

    def test_same_instant_different_reports_ambiguous(self):
        p = deepcopy(self.log[0]["payload"])
        p["data"]["decision"] = "counterfactual"
        self.log.append(observation("report", p, self.log[0]["observed_at"]))
        r = self.hold("ambiguous-reports")
        self.assertEqual(len({x["state"] for x in r["visible_history"]}), 2)
        self.log.reverse()
        self.assertEqual(replay(self.log, self.q), r)

    def test_no_future_conflict_leak(self):
        p = deepcopy(self.log[0]["payload"])
        p["data"]["observed_checks"] = []
        self.log.append(observation("report", p, self.t[:-1] + ".125000002Z"))
        self.q["as_of"] = self.t[:-1] + ".125000001Z"
        self.assertEqual(replay(self.log, self.q)["metadata"], "READY")
        self.q["as_of"] = self.t[:-1] + ".125000002Z"
        self.hold("ambiguous-reports")

    def test_required_filters(self):
        for k, why in [("as_of", "missing-cutoff"), ("allowed_scopes", "scope-filter-required"),
                       ("max_age_hours", "missing-or-invalid-age")]:
            with self.subTest(field=k):
                original = self.q.pop(k)
                self.hold(why)
                self.q[k] = original
        for age in [0, -1, None, True, float("nan")]:
            self.q["max_age_hours"] = age
            self.hold("missing-or-invalid-age")

    def test_scope_and_head_isolation(self):
        self.q["allowed_scopes"].append(scope(self.b["subject"]))
        self.hold("scope-filter-required")
        self.q["allowed_scopes"].pop()
        self.q["subject"]["head"] = self.a["merge"]["sha"]
        self.hold("no-visible-exact-report")

    def test_same_head_changed_base(self):
        self.q["subject"]["base"] = "b" * 40
        self.q["as_of"] = shift(self.t, 60)
        r = self.hold("no-visible-exact-report")
        self.assertIsNone(r["merge"])

    def test_context_names_origin_correlation(self):
        c = self.q["context"]
        self.assertNotEqual(context_key(c), context_key(self.b["context"]))
        c["required_checks"].reverse()
        self.assertEqual(replay(self.log, self.q)["metadata"], "READY")
        for k in ("required_checks", "required_checks_source", "correlation"):
            old = c[k]
            c[k] = self.b["context"][k]
            self.hold("different-check-context")
            c[k] = old
        c["required_checks"][0] = "same-count-different-check"
        self.hold("different-check-context")

    def test_missing_failed_duplicate_checks(self):
        for replacement in [[], ["ci-loop=FAIL"], ["ci-loop=PASS"]]:
            p = deepcopy(self.log[0]["payload"])
            p["data"]["observed_checks"] = p["data"]["observed_checks"][:-1] + replacement
            self.log[0] = observation("report", p, self.log[0]["observed_at"])
            self.hold("incomplete-or-conflicting-checks")

    def test_late_arrival_never_renews_age(self):
        self.log[0]["observed_at"] = shift(self.t, 3600)
        self.q["as_of"] = self.log[0]["observed_at"]
        self.assertEqual(replay(self.log, self.q)["metadata"], "READY")
        self.q["as_of"] = self.q["as_of"][:-1] + ".000000001Z"
        self.hold("stale-report")

    def test_projection_is_declared_only(self):
        r = replay(self.log, self.q)
        self.assert_no_grant(r)
        args = r["projection_request"]
        self.assertEqual(args["allowed_scopes"], ["scope://github.com/semcod/planfile"])
        self.assertEqual(args["max_age_hours"], 1)
        rec, = args["records"]
        self.assertEqual(rec["qualification_state"], "declared")
        self.assertEqual(rec["observed_revision"], self.a["subject"]["head"])
        self.assertEqual(rec["observed_at"], self.t)
        self.assertEqual(rec["evidence_digest"], "sha256:" + digest(self.log[0]["payload"]))

    def test_malformed_and_clock(self):
        self.log[0]["observed_at"] = shift(self.t, -1)
        self.hold("invalid-chronology")
        self.log[0]["payload"]["data"]["decision"] = "changed"
        self.hold("inconsistent-history")

    def test_log_links_and_ni(self):
        self.q["as_of"] = shift(self.t, 60)
        report, merge = [x["log_fields"] for x in replay(self.log, self.q)["visible_history"]]
        self.assertEqual(report["mode"], "LOG")
        self.assertEqual(report["URN_IN"], merge["URN_IN"])
        self.assertNotEqual(report["URN_OUT"], merge["URN_OUT"])
        self.assertEqual(report["URT"]["at"], self.t)
        self.assertNotIn("=", report["ni"])
        self.assertTrue(report["ni"].startswith("ni:///sha-256;"))
        checksum = urlsafe_b64decode(report["ni"].split(";")[1] + "=").hex()
        self.assertEqual(checksum, digest(self.log[0]["payload"]))
        self.assertTrue(report["URN_OUT"].endswith(checksum))

    def test_competing_merges(self):
        self.q["as_of"] = shift(self.t, 60)
        p = deepcopy(self.log[1]["payload"])
        p["data"]["sha"] = "c" * 40
        self.log.append(observation("merge", p, self.log[1]["observed_at"]))
        self.assertIsNone(self.hold("ambiguous-merge")["merge"])

    def test_replay_pure_order_independent(self):
        before = deepcopy((self.log, self.q))
        r = replay(self.log, self.q)
        self.assertEqual(r, replay(self.log[::-1], self.q))
        self.assertEqual(before, (self.log, self.q))
        r["projection_request"]["allowed_scopes"].clear()
        self.assertEqual(before, (self.log, self.q))


if __name__ == "__main__":
    unittest.main()
