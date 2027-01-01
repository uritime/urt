"""A synthetic Kit report with valid relations, then one broken relation per test."""
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile
import unittest

from urt_artifact_graph import qualification_readback as reader

GATES = reader.RECORD_GATES


def encoded(value):
    return json.dumps(value, indent=2).encode()


class Recorded(unittest.TestCase):
    """The files are synthetic. Only the contract values come from the original Kit."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="retained report ")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "moved here"
        self.contract = reader.load_contract()
        self.recipes = {path: b"" for path in self.contract["harness_files"] if path.startswith("tutorials/")}
        # The reader compares recipe bytes with the contract, so synthetic recipes need their own pins.
        for path in self.recipes:
            self.recipes[path] = ("synthetic " + path).encode()
            self.contract["harness_files"][path] = sha256(self.recipes[path]).hexdigest()
        original = reader.load_contract
        reader.load_contract = lambda: deepcopy(self.contract)
        self.addCleanup(setattr, reader, "load_contract", original)
        self.suites = {name: self.suite(name) for name in reader.SUITES}
        self.states = dict(pip_check="PASS", event_projection="PASS", registry_flow="PASS")
        self.event = dict(GATES, status="PROJECTED")
        self.flow = dict(format="urt-integration-kit.project-reuse-report.v1", result="LOCAL_COMPILATION_COMPLETED",
                         production_status="HOLD", wellmanifest_status="INCOMPLETE", synthetic=True,
                         execution_allowed=False, dispatch=False, merge=False, acceptance_granted=False)
        self.write()

    def suite(self, name, *, status="PASS", process="PASS"):
        done = status != "FAIL"
        return dict(schema="urt-integration-kit.unittest-result/v1", suite=name, status=status, tests_run=1,
                    passed=int(done), success_ids=["one"] if done else [], skipped=[], failures=[],
                    errors=[] if done else [{"reason": "synthetic"}], expected_failures=[],
                    unexpected_successes=[], subtests_passed=0, subtests_failed=0, production_gate="HOLD",
                    process=process)

    def put(self, name, raw):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
        return sha256(raw).hexdigest()

    def process(self, state, log, status=None):
        digest = self.put(log, b"synthetic log\n") if log.startswith("logs/") else sha256(
            (self.root / log).read_bytes()).hexdigest()
        code = {"PASS": 0, "FAIL": 1}.get(state)
        return dict(status=status or state, process_status=state, returncode=code, seconds=0.5,
                    log=log.rpartition("/")[2], log_sha256=digest)

    def write(self):
        """Produce every relation from the current synthetic inputs."""
        contract = deepcopy(self.contract)
        rows = [dict(name=name, expected_version=version, installed_version=version, mismatches=[],
                     matched_files=2, status="PASS") for name, version in contract["distributions"].items()]
        preflight = dict(GATES, schema="urt-integration-kit.preflight/v1", status="PASS",
                         environment={"python": "3.12.13"}, inputs=contract["inputs"],
                         bundle=dict(status="NOT_RUN", reason="synthetic"),
                         installed=dict(status="PASS", payload_files_verified=2 * len(rows), distributions=rows))
        self.put("preflight.json", encoded(preflight))
        self.put(".qualification-started.json", encoded(dict(started_at="2027-01-01T10:00:00+00:00", pid=7)))
        suites = []
        for name, row in self.suites.items():
            receipt = {key: value for key, value in row.items() if key != "process"}
            self.put(f"suites/{name}.json", encoded(receipt))
            suites.append(dict(receipt, process=self.process(row["process"], f"logs/{name}.log")))
        self.put("pr-evidence.json", encoded(self.event))
        flow = self.put("registry-flow.json", encoded(self.flow))
        event_state, flow_state = self.states["event_projection"], self.states["registry_flow"]
        event = dict(self.process(event_state, "pr-evidence.json"), projection_status=self.event["status"],
                     json_valid=True, projection_contract_valid=True)
        reuse = dict(self.process(flow_state, "logs/registry-flow-example.log"), json_valid=True,
                     report_result=self.flow["result"], report_contract_valid=True, report_sha256=flow)
        pip = self.process(self.states["pip_check"], "logs/pip-check.log")
        okay = set(self.states.values()) == {"PASS"} and all(
            row["status"] in reader.PASSED and row["process"] == "PASS" for row in self.suites.values())
        self.report = dict(
            GATES, schema="urt-integration-kit.qualification/v1", kit_version="0.1.0",
            created_at="2027-01-01T10:01:00+00:00", environment_label="host", preflight=preflight, suites=suites,
            pip_check=pip, event_projection=event, registry_flow=reuse,
            totals=dict(passed_test_methods=sum(row["passed"] for row in suites),
                        skip_records=sum(len(row["skipped"]) for row in suites), subtests_passed=0),
            harness_files=[dict(path=path, sha256=value) for path, value in contract["harness_files"].items()],
            evidence_files=[dict(path=path, bytes=(self.root / path).stat().st_size,
                                 sha256=sha256((self.root / path).read_bytes()).hexdigest())
                            for path in sorted(reader.EVIDENCE)],
            wellmanifest_conformance="INCOMPLETE", actual_production_effects=0,
            status="LOCAL_QUALIFICATION_PASSED" if okay else "FAIL")
        self.seal()
        for path, raw in self.recipes.items():
            self.put(path.partition("/")[2], raw)

    def seal(self):
        self.pin = self.put("qualification.json", encoded(self.report))
        for name, (result, details) in reader._expected_checks(self.report, self.contract).items():
            self.put(f"checks/{name}.json", encoded(dict(
                GATES, schema="urt-integration-kit.check/v1", check_id=name, inspection_status="RECORDED",
                result=result, details=details, qualification_sha256=self.pin)))

    def read(self):
        value = reader.read_qualification(self.root, qualification_sha256=self.pin)
        for key, wanted in GATES.items():
            self.assertIs(type(value[key]), type(wanted))
            self.assertEqual(value[key], wanted)
        return value

    def rejected(self, *codes):
        value = self.read()
        self.assertEqual(value["status"], "REJECTED")
        self.assertIsNone(value["recorded"])
        for code in codes:
            self.assertIn(code, value["errors"])
        self.assertNotIn(str(self.root), json.dumps(value))

    def test_bundled_contract_matches_its_pin_and_names_ten_recipes(self):
        raw = (reader.HERE / "integration-kit-v1.json").read_bytes()
        self.assertEqual(sha256(raw).hexdigest(), reader.CONTRACT_SHA256)
        self.assertEqual(len(self.recipes), 10)

    def test_moved_report_keeps_results_time_and_revision(self):
        value = self.read()
        self.assertEqual((value["status"], value["errors"]), ("CONSISTENT", []))
        recorded = value["recorded"]
        self.assertEqual(recorded["checks"]["05-cache"], "NOT_RUN")
        self.assertEqual(recorded["checks"]["09-publication"], "NOT_RUN")
        self.assertEqual(recorded["checks"]["10-temporal-loop"], "PARTIAL")
        self.assertEqual(recorded["created_at"], "2027-01-01T10:01:00+00:00")
        self.assertEqual(recorded["sources"][0]["revision"], "34db66457d2e4fa8e967329de203bdb435ecc1b4")

    def test_result_does_not_depend_on_the_working_directory(self):
        before, here = self.read(), os.getcwd()
        self.addCleanup(os.chdir, here)
        os.chdir(self.root.parent)
        self.assertEqual(before, self.read())

    def test_pin_is_required_and_exact(self):
        for pin in (None, "", "A" * 64, 7):
            with self.subTest(pin=pin), self.assertRaisesRegex(ValueError, "qualification-pin-required"):
                reader.read_qualification(self.root, qualification_sha256=pin)
        self.pin = "0" * 64
        self.rejected("qualification-pin-mismatch")

    def test_failed_and_missing_runs_stay_negative(self):
        self.suites["core"] = self.suite("core", status="FAIL", process="FAIL")
        missing = reader._missing_suite("temporal", "NOT_RUN")
        self.suites["temporal"] = dict(missing, process="NOT_RUN")
        self.states["pip_check"] = "UNKNOWN"
        self.write()
        value = self.read()
        self.assertEqual(value["status"], "CONSISTENT", value["errors"])
        recorded = value["recorded"]
        self.assertEqual(recorded["recorded_status"], "FAIL")
        wanted = {"03-dependencies": "FAIL", "07-replay": "FAIL", "08-qualification": "FAIL",
                  "10-temporal-loop": "NOT_RUN"}
        self.assertEqual({key: recorded["checks"][key] for key in wanted}, wanted)

    def test_each_evidence_file_is_bound(self):
        for name in sorted(reader.EVIDENCE):
            with self.subTest(name=name):
                path = self.root / name
                raw = path.read_bytes()
                path.write_bytes(raw + b"\n")
                self.rejected("evidence-file-changed:" + name)
                path.unlink()
                self.rejected("missing-file:" + name)
                path.write_bytes(raw)
        self.assertEqual(self.read()["status"], "CONSISTENT")

    def test_changed_check_recipe_and_unexpected_check_are_rejected(self):
        path = self.root / "checks/05-cache.json"
        raw = path.read_bytes()
        path.write_bytes(raw.replace(b'"NOT_RUN"', b'"PASS"'))
        self.rejected("inconsistent-check:05-cache")
        path.write_bytes(raw)
        (self.root / "checks/11-extra.json").write_bytes(raw)
        self.rejected("check-record-set")
        (self.root / "checks/11-extra.json").unlink()
        (self.root / "01-inventory.cotutorial.md").write_bytes(b"changed")
        self.rejected("recipe-changed:01-inventory.cotutorial.md")

    def test_resealed_claims_still_need_consistent_results(self):
        cases = (
            (lambda r: r.update(status="FAIL"), "inconsistent-qualification-result"),
            (lambda r: r["totals"].update(passed_test_methods=500), "inconsistent-totals"),
            (lambda r: r.update(wellmanifest_conformance="PASS"), "invalid-qualification-receipt"),
            (lambda r: r.update(actual_production_effects=False), "invalid-qualification-receipt"),
            (lambda r: r["suites"][0].update(passed=True), "invalid-suite-counts:core"),
            (lambda r: r["suites"][0].update(tests_run=2), "suite-receipt-differs:core"),
            (lambda r: r["suites"][0]["process"].update(returncode=False), "inconsistent-process:core"),
            (lambda r: r["pip_check"].update(seconds=-1), "invalid-process-duration:pip_check"),
            (lambda r: r["event_projection"].update(projection_contract_valid=1),
             "inconsistent-result:event_projection"),
            (lambda r: r["harness_files"].pop(), "harness-files-differ"),
            (lambda r: r["evidence_files"].pop(), "evidence-file-set"),
            (lambda r: r["preflight"]["inputs"]["sources"][0].update(revision="0" * 40), "supplied-inputs-differ"),
            (lambda r: r["preflight"]["installed"]["distributions"].pop(), "installed-distribution-set"),
            (lambda r: r["preflight"]["environment"].update(execution_allowed=True),
             "gate-conflict:qualification.json"),
            (lambda r: r["registry_flow"].update(acceptance_granted=0), "gate-conflict:qualification.json"),
            (lambda r: r.pop("suites"), "invalid-report-structure"),
        )
        for change, code in cases:
            with self.subTest(code=code):
                self.write()
                change(self.report)
                if "suites" in self.report:
                    self.seal()
                else:
                    self.pin = self.put("qualification.json", encoded(self.report))
                self.rejected(code)

    def test_successful_process_does_not_replace_its_document(self):
        for field, document, value, code in (
                ("event", self.event, dict(status="WITHHELD"), "inconsistent-result:event_projection"),
                ("flow", self.flow, dict(synthetic=False), "inconsistent-result:registry_flow")):
            with self.subTest(field=field):
                setattr(self, field, dict(document, **value))
                self.write()
                self.rejected(code)
                setattr(self, field, document)

    def test_ambiguous_json_is_rejected(self):
        for raw in (b'{"schema": 1, "schema": 2}', b"[]", b"{", b'{"seconds": NaN}', b"\xff",
                    b'{"a":' * 5000 + b"1" + b"}" * 5000):
            with self.subTest(raw=raw[:30]):
                self.pin = self.put("qualification.json", raw)
                self.rejected("invalid-json:qualification.json")

    def test_links_and_oversized_files_are_rejected(self):
        outside = self.root.parent / "outside.json"
        path = self.root / "pr-evidence.json"
        path.rename(outside)
        path.symlink_to(outside)
        self.rejected("linked-file:pr-evidence.json")
        path.unlink()
        path.write_bytes(b" " * (reader.MAX_BYTES + 1))
        self.rejected("oversized-file:pr-evidence.json")

    def test_unrelated_files_are_not_evidence(self):
        before = self.read()
        self.put("cotutorial-native.json", b'{"status": "PASS"}')
        self.assertEqual(before, self.read())


if __name__ == "__main__":
    unittest.main()
