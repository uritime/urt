"""Check a recorded Integration Kit report. Read only; nothing is rerun, repaired or accepted."""
from hashlib import sha256
import math
from pathlib import Path
import re

from .assistant import GATE
from .demo import HERE, strict_load
from .replay import digest

SCHEMA = "urt-artifact-graph.qualification-readback/v1"
CONTRACT_SHA256 = "a8b205836cb34fba319545fee328038ef32ccfb063f37f3af6f0bc76ac71250e"
RECORD_GATES = {"production_gate": "HOLD", "execution_allowed": False, "acceptance_granted": False}
SUITES = ("core", "graph", "registry-flow", "temporal", "tutorials")
PASSED = {"PASS", "PASS_WITH_SKIPS"}
SEMANTIC = {"event_projection": ("pr-evidence.json", "pr-evidence.json"),
            "registry_flow": ("registry-flow.json", "logs/registry-flow-example.log")}
EVIDENCE = {".qualification-started.json", "preflight.json", "pr-evidence.json", "registry-flow.json",
            "logs/pip-check.log", "logs/registry-flow-example.log",
            *(f"suites/{name}.json" for name in SUITES), *(f"logs/{name}.log" for name in SUITES)}
MAX_BYTES = 4_000_000
SCOPE = ("Recorded bytes, claims and their consistency. The original run keeps its own revision, "
         "environment and time. This is not issuer authentication or independent acceptance.")


class _Rejected(ValueError):
    """A stable code without report contents or local paths."""


def load_contract():
    raw = (HERE / "integration-kit-v1.json").read_bytes()
    if sha256(raw).hexdigest() != CONTRACT_SHA256:
        raise ValueError("qualification-contract-changed")
    return strict_load(raw.decode("utf-8"))


def _same(left, right):
    # Python treats True and 1 as equal. A canonical digest does not.
    return digest(left) == digest(right)


def _count(value):
    return type(value) is int and value >= 0


class _Record:
    """Read every member once, so that each comparison uses the same bytes."""

    def __init__(self, directory):
        self.root, self.cache, self.errors = Path(directory), {}, []

    def expect(self, test, code):
        if not test and code not in self.errors:
            self.errors.append(code)

    def raw(self, name):
        if name not in self.cache:
            path = self.root
            for part in name.split("/"):
                path = path / part
                if path.is_symlink():
                    raise _Rejected("linked-file:" + name)
            if not path.is_file():
                raise _Rejected("missing-file:" + name)
            if path.stat().st_size > MAX_BYTES:
                raise _Rejected("oversized-file:" + name)
            self.cache[name] = path.read_bytes()
        return self.cache[name]

    def sha(self, name):
        return sha256(self.raw(name)).hexdigest()

    def json(self, name):
        try:
            value = strict_load(self.raw(name).decode("utf-8"))
            if not isinstance(value, dict):
                raise _Rejected("invalid-json:" + name)
            digest(value)
            self.gates(value, name)
        except _Rejected:
            raise
        except (ValueError, RecursionError):
            raise _Rejected("invalid-json:" + name) from None
        return value

    def gates(self, value, name):
        """A nested gate must not contradict the top-level HOLD."""
        rows = value.values() if isinstance(value, dict) else value
        if isinstance(value, dict):
            for key, wanted in RECORD_GATES.items():
                self.expect(key not in value or _same(value[key], wanted), "gate-conflict:" + name)
        for row in rows:
            if isinstance(row, (dict, list)):
                self.gates(row, name)


def _process(record, row, log, label, *, semantic=False):
    state, code, seconds = row["process_status"], row["returncode"], row["seconds"]
    valid = {"PASS": type(code) is int and code == 0, "FAIL": type(code) is int and code != 0,
             "NOT_RUN": code is None, "UNKNOWN": code is None}
    record.expect(valid.get(state, False) and row["status"] in valid, "inconsistent-process:" + label)
    record.expect(semantic or row["status"] == state, "inconsistent-process:" + label)
    record.expect(row["log"] == log.rpartition("/")[2] and row["log_sha256"] == record.sha(log),
                  "process-log-changed:" + label)
    record.expect(type(seconds) in (int, float) and math.isfinite(seconds) and seconds >= 0,
                  "invalid-process-duration:" + label)


def _missing_suite(name, state):
    """The Kit writes this receipt itself when a suite process leaves none."""
    return dict(schema="urt-integration-kit.unittest-result/v1", suite=name,
                receipt_origin="qualification-harness",
                status=state if state in {"NOT_RUN", "UNKNOWN"} else "FAIL",
                tests_run=0, passed=0, success_ids=[], skipped=[], failures=[],
                errors=[{"reason": "Suite process did not produce its receipt"}],
                expected_failures=[], unexpected_successes=[], subtests_passed=0, subtests_failed=0,
                production_gate="HOLD")


def _suite(record, row):
    name = row["suite"]
    original = {key: value for key, value in row.items() if key != "process"}
    record.expect(_same(record.json(f"suites/{name}.json"), original), "suite-receipt-differs:" + name)
    record.expect(row["schema"] == "urt-integration-kit.unittest-result/v1"
                  and row["production_gate"] == "HOLD", "invalid-suite-receipt:" + name)
    counts = ("tests_run", "passed", "subtests_passed", "subtests_failed")
    lists = ("success_ids", "skipped", "failures", "errors", "expected_failures", "unexpected_successes")
    if not all(_count(row[key]) for key in counts) or not all(isinstance(row[key], list) for key in lists):
        raise _Rejected("invalid-suite-counts:" + name)
    record.expect(row["passed"] == len(row["success_ids"]) and row["passed"] <= row["tests_run"],
                  "inconsistent-suite-counts:" + name)
    if row.get("receipt_origin") == "qualification-harness":
        record.expect(_same(original, _missing_suite(name, row["process"]["process_status"])),
                      "inconsistent-suite-result:" + name)
    else:
        clean = row["passed"] > 0 and not (row["failures"] or row["errors"]
                                           or row["unexpected_successes"] or row["subtests_failed"])
        wanted = ("PASS_WITH_SKIPS" if row["skipped"] else "PASS") if clean else "FAIL"
        record.expect(row["status"] == wanted, "inconsistent-suite-result:" + name)
    _process(record, row["process"], f"logs/{name}.log", name)


def _preflight(record, report, contract):
    record.expect(_same(record.json("preflight.json"), report), "preflight-receipt-differs")
    record.expect(report["schema"] == "urt-integration-kit.preflight/v1"
                  and all(_same(report[key], value) for key, value in RECORD_GATES.items()),
                  "invalid-preflight-receipt")
    record.expect(_same(report["inputs"], contract["inputs"]), "supplied-inputs-differ")
    installed, rows = report["installed"], report["installed"]["distributions"]
    record.expect(len(rows) == len(contract["distributions"])
                  and {row["name"]: row["expected_version"] for row in rows} == contract["distributions"],
                  "installed-distribution-set")
    for row in rows:
        wanted = ("MISSING" if row["installed_version"] is None else
                  "PASS" if row["installed_version"] == row["expected_version"] and not row["mismatches"]
                  else "FAIL")
        record.expect(row["status"] == wanted and _count(row["matched_files"]),
                      "inconsistent-installed-identity")
    identity = "PASS" if rows and all(row["status"] == "PASS" for row in rows) else "FAIL"
    record.expect(installed["status"] == identity and _same(
        installed["payload_files_verified"], sum(row["matched_files"] for row in rows)),
        "inconsistent-installed-identity")
    bundle = report["bundle"]
    record.expect(bundle["status"] in {"PASS", "FAIL", "NOT_RUN"} and (
        bundle["status"] != "PASS" or not bundle["mismatches"] and _count(bundle["listed_files"])
        and bundle["listed_files"] > 0), "inconsistent-bundle-result")
    passed = report["inputs"]["status"] == identity == "PASS" and bundle["status"] in {"PASS", "NOT_RUN"}
    record.expect(report["status"] == ("PASS" if passed else "FAIL"), "inconsistent-preflight-result")


def _semantic(record, report):
    """A zero exit code does not replace the contract of the produced document."""
    for key, (name, log) in SEMANTIC.items():
        row = report[key]
        _process(record, row, log, key, semantic=True)
        try:
            payload = record.json(name)
        except _Rejected:
            payload = None
        if key == "event_projection":
            valid = payload is not None and payload.get("status") == "PROJECTED" and all(
                _same(payload.get(gate), wanted) for gate, wanted in RECORD_GATES.items())
            wanted = dict(projection_status=payload.get("status") if payload else None,
                          projection_contract_valid=valid)
        else:
            valid = payload is not None and (
                payload.get("format") == "urt-integration-kit.project-reuse-report.v1"
                and payload.get("result") == "LOCAL_COMPILATION_COMPLETED"
                and payload.get("production_status") == "HOLD"
                and payload.get("wellmanifest_status") == "INCOMPLETE" and payload.get("synthetic") is True
                and all(payload.get(gate) is False for gate in
                        ("execution_allowed", "dispatch", "merge", "acceptance_granted")))
            wanted = dict(report_result=payload.get("result") if payload else None,
                          report_contract_valid=valid, report_sha256=record.sha(name))
        state = row["process_status"]
        wanted.update(json_valid=payload is not None,
                      status="FAIL" if state == "PASS" and not valid else state)
        record.expect(all(_same(row.get(field), value) for field, value in wanted.items()),
                      "inconsistent-result:" + key)


def _passed(row):
    return row["status"] in PASSED and row["process"]["status"] == row["process"]["process_status"] == "PASS"


def _suite_result(row, passing="PASS"):
    if _passed(row):
        return passing
    return "NOT_RUN" if "NOT_RUN" in (row["status"], row["process"]["process_status"]) else "FAIL"


def _step(row):
    return row["status"] if row["status"] in {"PASS", "NOT_RUN"} else "FAIL"


def _expected_checks(report, contract):
    """Two checks stay NOT_RUN and the temporal loop stays PARTIAL, as in the original Kit."""
    suites = {row["suite"]: row for row in report["suites"]}
    inputs, installed = report["preflight"]["inputs"], report["preflight"]["installed"]
    core, temporal = suites["core"], suites["temporal"]
    passed = report["status"] == "LOCAL_QUALIFICATION_PASSED"
    return {
        "01-inventory": (inputs["status"], dict(source_files=inputs["source_files_verified"],
                                                wheels=inputs["wheel_files_verified"])),
        "02-identity": (installed["status"], dict(installed_payload_files=installed["payload_files_verified"])),
        "03-dependencies": (_step(report["pip_check"]), dict(
            lock_sha256=contract["requirements_lock_sha256"],
            process_status=report["pip_check"]["process_status"])),
        "04-environment": (report["preflight"]["status"], report["preflight"]["environment"]),
        "05-cache": ("NOT_RUN", dict(reason="Production reuse policy, fresh integration inputs and "
                                            "independent acceptance not qualified")),
        "06-evidence": (_step(report["event_projection"]), dict(
            scope="Pinned real URTLog/URI Bus functions; synthetic in-memory observations; no transport",
            process_status=report["event_projection"]["process_status"])),
        "07-replay": (_suite_result(core), dict(
            scope="Core unittest-defined cases; optional Autodo cases are listed separately",
            passed=core["passed"], process_status=core["process"]["process_status"])),
        "08-qualification": ("PASS" if passed else "FAIL", dict(
            scope="Local supplied components only", operational_qualification="NOT_RUN")),
        "09-publication": ("NOT_RUN", dict(
            reason="No release, repository write, live registration or production installation")),
        "10-temporal-loop": (_suite_result(temporal, "PARTIAL"), dict(
            suite=temporal["status"], process_status=temporal["process"]["process_status"],
            scope="Real components with synthetic SQLite target", validator_fairness="NOT_RUN",
            distributed_runtime="NOT_RUN")),
    }


def _checks(record, report, contract):
    expected = _expected_checks(report, contract)
    found = {path.name for path in (record.root / "checks").glob("*.json")}
    record.expect(found == {name + ".json" for name in expected}, "check-record-set")
    for name, (result, details) in expected.items():
        wanted = dict(RECORD_GATES, schema="urt-integration-kit.check/v1", check_id=name,
                      inspection_status="RECORDED", result=result, details=details,
                      qualification_sha256=record.sha("qualification.json"))
        record.expect(_same(record.json(f"checks/{name}.json"), wanted), "inconsistent-check:" + name)
    for path, value in contract["harness_files"].items():
        if path.startswith("tutorials/"):
            name = path.partition("/")[2]
            record.expect(record.sha(name) == value, "recipe-changed:" + name)
    return {name: result for name, (result, _) in expected.items()}


def _report(record, contract):
    report = record.json("qualification.json")
    record.expect(report["schema"] == "urt-integration-kit.qualification/v1"
                  and report["kit_version"] == contract["kit_version"]
                  and report["wellmanifest_conformance"] == "INCOMPLETE"
                  and _same(report["actual_production_effects"], 0)
                  and all(_same(report[key], value) for key, value in RECORD_GATES.items()),
                  "invalid-qualification-receipt")
    evidence = report["evidence_files"]
    if len(evidence) != len(EVIDENCE) or {row["path"] for row in evidence} != EVIDENCE:
        raise _Rejected("evidence-file-set")
    for row in evidence:
        record.expect(_same(row["bytes"], len(record.raw(row["path"])))
                      and row["sha256"] == record.sha(row["path"]), "evidence-file-changed:" + row["path"])
    marker = record.json(".qualification-started.json")
    record.expect(isinstance(marker.get("started_at"), str) and type(marker.get("pid")) is int,
                  "invalid-start-marker")
    suites = report["suites"]
    if len(suites) != len(SUITES) or {row["suite"] for row in suites} != set(SUITES):
        raise _Rejected("suite-set")
    for row in suites:
        _suite(record, row)
    totals = dict(passed_test_methods=sum(row["passed"] for row in suites),
                  skip_records=sum(len(row["skipped"]) for row in suites),
                  subtests_passed=sum(row["subtests_passed"] for row in suites))
    record.expect(_same(report["totals"], totals), "inconsistent-totals")
    _preflight(record, report["preflight"], contract)
    _process(record, report["pip_check"], "logs/pip-check.log", "pip_check")
    _semantic(record, report)
    okay = (report["preflight"]["status"] == "PASS" and all(_passed(row) for row in suites)
            and all(report[key]["status"] == "PASS" for key in ("pip_check", *SEMANTIC)))
    record.expect(report["status"] == ("LOCAL_QUALIFICATION_PASSED" if okay else "FAIL"),
                  "inconsistent-qualification-result")
    record.expect(len(report["harness_files"]) == len(contract["harness_files"])
                  and {row["path"]: row["sha256"] for row in report["harness_files"]}
                  == contract["harness_files"], "harness-files-differ")
    checks = _checks(record, report, contract)
    return dict(kit_version=report["kit_version"], recorded_status=report["status"],
                environment_label=report["environment_label"], started_at=marker["started_at"],
                created_at=report["created_at"], sources=[
                    {key: row[key] for key in ("repository", "revision")}
                    for row in report["preflight"]["inputs"]["sources"]],
                totals=totals, checks=checks)


def read_qualification(directory, *, qualification_sha256):
    """Return the recorded results only if the pinned report and all its evidence agree."""
    if not isinstance(qualification_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", qualification_sha256):
        raise ValueError("qualification-pin-required")
    contract, record, recorded = load_contract(), _Record(directory), None
    try:
        if record.sha("qualification.json") != qualification_sha256:
            raise _Rejected("qualification-pin-mismatch")
        recorded = _report(record, contract)
    except _Rejected as error:
        record.errors.append(str(error))
    except OSError:
        record.errors.append("unreadable-report")
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError, OverflowError):
        record.errors.append("invalid-report-structure")
    return dict(GATE, schema=SCHEMA, status="REJECTED" if record.errors else "CONSISTENT",
                errors=sorted(set(record.errors)), qualification_sha256=qualification_sha256,
                contract_sha256=CONTRACT_SHA256, recorded=None if record.errors else recorded, scope=SCOPE)
