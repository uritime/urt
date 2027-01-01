"""Eight-stage evidence diagnostics. No scheduling, acceptance or execution API."""
from __future__ import annotations

import argparse
from collections import Counter
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import re

from . import profiles, profile_bundle as owner
from .demo import fixed, strict_load
from .replay import digest, instant

HERE = Path(__file__).resolve().parent
STAGES = ("ticket", "queue", "decision", "runner", "checks", "validator", "merge", "receipt")
REASON_CATEGORIES = ("evidence-gap", "not-run", "conflict", "recorded-failure",
                     "recorded-block", "temporal", "identity-drift", "unknown-effect")
GATE = dict(production_gate="HOLD", execution_allowed=False, acceptance_granted=False,
            dispatched=False, merge=False, retry=False, authorization=False,
            validator_acceptance=False)
TRACE_SCHEMA = "urt-artifact-graph.diagnostic-trace/v1"
RECORD_STATES = {"COMPLETED", "UNKNOWN", "NOT_RUN", "FAILED", "BLOCKED"}
SOURCE_CLASSES = {"synthetic", "public-metadata", "owner-reported", "local-evidence"}
BINDINGS = {"tested_tree": 40, "policy_sha256": 64, "environment_sha256": 64}
REQUIRED_BINDINGS = {
    "ticket": (), "queue": (), "decision": ("policy_sha256",),
    "runner": tuple(BINDINGS), "checks": tuple(BINDINGS),
    "validator": tuple(BINDINGS), "merge": (), "receipt": tuple(BINDINGS),
}
STANDARD_DURATIONS = (
    ("queue-wait", "queue", "queued_at", "queue", "dequeued_at", "Queue admission to removal."),
    ("wait-onedev", "runner", "onedev_queued_at", "runner", "onedev_started_at", "OneDev admission to start."),
    ("evidence-arrival", "checks", "finished_at", "checks", "observed_at", "Check completion to evidence observation."),
    ("validator-start", "checks", "observed_at", "validator", "started_at", "Observed checks to validator start."),
    ("review-to-merge", "validator", "finished_at", "merge", "event_at", "Validator completion to merge."),
    ("receipt-delay", "merge", "event_at", "receipt", "event_at", "Merge to receipt; no deployment implication."),
)
TIME_FIELDS = {"event_at", "observed_at", "started_at", "finished_at", "queued_at",
               "dequeued_at", "onedev_queued_at", "onedev_started_at"}
MAX_BYTES = 2_000_000


class DiagnosticError(ValueError):
    """Fixed contract error; no arbitrary exception or prompt text is exposed."""


def require(ok, reason="invalid-trace"):
    if not ok:
        raise DiagnosticError(reason)


def valid_sha(value, length):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{%d}" % length, value) is not None


def valid_subject(subject):
    return (isinstance(subject, dict) and set(subject) == {"repository", "pr", "base", "head"}
            and isinstance(subject["repository"], str)
            and re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", subject["repository"])
            and type(subject["pr"]) is int and subject["pr"] > 0
            and valid_sha(subject["base"], 40) and valid_sha(subject["head"], 40))


def _stamp(value):
    require(isinstance(value, str) and len(value) <= 64, "invalid-stage-evidence")
    try:
        return instant(value)
    except (ValueError, TypeError, OverflowError):
        raise DiagnosticError("invalid-stage-evidence") from None


def _category(state, reason):
    if state == "CONFIRMED":
        return "none"
    if reason == "unknown-effect":
        return "unknown-effect"
    if reason in {"not-observed-by-cutoff", "stale-evidence", "invalid-chronology", "stage-order-conflict"}:
        return "temporal"
    if reason.startswith("component-") or reason == "installed-revision-mismatch":
        return "identity-drift"
    return {"UNKNOWN": "evidence-gap", "NOT_RUN": "not-run", "CONFLICT": "conflict",
            "FAILED": "recorded-failure", "BLOCKED": "recorded-block"}[state]


def _result(stage, state, reason, row=None, sources=None):
    visible = row or {}
    refs = list(visible.get("evidence_refs", []))
    return dict(stage=stage, state=state, reason=reason, reason_category=_category(state, reason),
                event_id=visible.get("event_id"), event_at=visible.get("event_at"),
                observed_at=visible.get("observed_at"), evidence_refs=refs,
                evidence_kinds=sorted({sources[r]["kind"] for r in refs if sources and r in sources}),
                establishes="record consistency only; no independent acceptance")


def _shape(trace):
    require(isinstance(trace, dict) and trace.get("schema") == TRACE_SCHEMA)
    require(isinstance(trace.get("id"), str)
            and re.fullmatch(r"[a-z0-9][a-z0-9._:-]{0,127}", trace["id"]))
    require(trace.get("source_class") in SOURCE_CLASSES and valid_subject(trace.get("subject")))
    now = _stamp(trace.get("as_of"))
    require(type(trace.get("max_age_seconds")) is int and 0 < trace["max_age_seconds"] <= 315_576_000)
    bindings = trace.get("binding")
    require(isinstance(bindings, dict) and set(bindings) == set(BINDINGS))
    require(all(v is None or valid_sha(v, BINDINGS[k]) for k, v in bindings.items()))
    attempt = trace.get("attempt_id")
    require(attempt is None or isinstance(attempt, str) and 0 < len(attempt) <= 128)
    rows = trace.get("stages")
    require(isinstance(rows, list) and len(rows) <= 512)
    for row in rows:
        require(isinstance(row, dict) and row.get("stage") in STAGES, "invalid-stage-evidence")
    entries = trace.get("sources")
    require(isinstance(entries, list) and len(entries) <= 256, "unresolved-source-reference")
    sources = {}
    for source in entries:
        require(isinstance(source, dict) and isinstance(source.get("id"), str)
                and isinstance(source.get("kind"), str), "unresolved-source-reference")
        require(source["id"] not in sources, "ambiguous-source-identity")
        sources[source["id"]] = source
    requests = trace.get("duration_requests", [])
    require(isinstance(requests, list) and len(requests) <= 32)
    return now, sources


def _component(details):
    if "component" not in details:
        return None
    component = details["component"]
    if not isinstance(component, dict) or set(component) != {"expected", "observed"}:
        return "component-evidence-incomplete"
    expected, observed = component["expected"], component["observed"]
    fields = {"identity", "revision", "version"}
    if not all(isinstance(item, dict) and set(item) == fields
               and all(isinstance(item[k], str) and item[k] for k in fields)
               and valid_sha(item["revision"], 40) for item in (expected, observed)):
        return "component-evidence-incomplete"
    if expected["identity"] != observed["identity"]:
        return "component-identity-drift"
    if expected["version"] != observed["version"]:
        return "component-version-drift"
    if expected["revision"] != observed["revision"]:
        return "installed-revision-mismatch" if details.get("component_scope") == "installed" else "component-revision-drift"
    return None


def _stage(trace, stage, now, sources, required_checks):
    candidates = [r for r in trace["stages"] if r["stage"] == stage]
    if not candidates:
        return _result(stage, "UNKNOWN", "missing-stage-evidence"), None
    visible = []
    for row in candidates:
        if not isinstance(row.get("observed_at"), str):
            return _result(stage, "UNKNOWN", "missing-observation-time"), None
        if _stamp(row["observed_at"]) <= now:
            visible.append(row)
    if not visible:
        return _result(stage, "UNKNOWN", "not-observed-by-cutoff"), None
    # Reimporting identical evidence preserves its earliest observation and its age.
    distinct = {}
    for row in visible:
        content = {k: v for k, v in row.items() if k != "observed_at"}
        key = digest(content)
        if key not in distinct or _stamp(row["observed_at"]) < _stamp(distinct[key]["observed_at"]):
            distinct[key] = row
    if len(distinct) != 1:
        return _result(stage, "CONFLICT", "competing-stage-evidence"), None
    row, = distinct.values()
    refs = row.get("evidence_refs")
    if (not isinstance(refs, list) or not refs or not all(isinstance(r, str) for r in refs)
            or len(refs) != len(set(refs)) or any(r not in sources for r in refs)):
        return _result(stage, "UNKNOWN", "unresolved-source-reference"), None
    out = lambda state, reason: (_result(stage, state, reason, row, sources), row)
    if not isinstance(row.get("event_id"), str) or not row["event_id"] or row.get("state") not in RECORD_STATES:
        return out("CONFLICT", "invalid-stage-evidence")
    if not valid_subject(row.get("subject")) or row["subject"] != trace["subject"]:
        return out("CONFLICT", "subject-mismatch")
    if row.get("attempt_id") != trace.get("attempt_id"):
        return out("CONFLICT", "attempt-mismatch")
    observed = _stamp(row["observed_at"])
    for ref in refs:
        source = sources[ref]
        if source["kind"] in {"github-pr-metadata", "owner-reported"} and source.get("observed_at"):
            if _stamp(source["observed_at"]) > observed:
                return out("CONFLICT", "invalid-chronology")
    event = _stamp(row["event_at"]) if row.get("event_at") is not None else None
    if event is not None and event > observed:
        return out("CONFLICT", "invalid-chronology")
    if now - observed > trace["max_age_seconds"] or event is not None and now - event > trace["max_age_seconds"]:
        return out("UNKNOWN", "stale-evidence")
    if row["state"] == "NOT_RUN":
        return out("NOT_RUN", "explicit-not-run")
    if row["state"] == "UNKNOWN":
        return out("UNKNOWN", "reported-unknown")
    if event is None:
        return out("UNKNOWN", "missing-event-time")
    details = row.get("details", {})
    if not isinstance(details, dict):
        return out("CONFLICT", "invalid-stage-evidence")
    if details.get("effect") == "unknown":
        return out("UNKNOWN", "unknown-effect")
    supplied = row.get("binding", {})
    if not isinstance(supplied, dict) or any(k not in BINDINGS for k in supplied):
        return out("CONFLICT", "invalid-stage-evidence")
    for key in REQUIRED_BINDINGS[stage]:
        if trace["binding"][key] is None or supplied.get(key) is None:
            return out("UNKNOWN", "binding-unavailable")
    for key, value in supplied.items():
        if not valid_sha(value, BINDINGS[key]):
            return out("CONFLICT", "invalid-stage-evidence")
        if trace["binding"][key] is not None and value != trace["binding"][key]:
            return out("CONFLICT", {"tested_tree": "tested-tree-conflict", "policy_sha256": "policy-drift",
                                    "environment_sha256": "environment-drift"}[key])
    if stage in {"runner", "checks", "validator", "receipt"} and not trace.get("attempt_id"):
        return out("UNKNOWN", "missing-attempt-identity")
    drift = _component(details)
    if drift:
        return out("UNKNOWN" if drift == "component-evidence-incomplete" else "CONFLICT", drift)
    if stage == "queue":
        ticket_state, route, pending = (details.get(k) for k in ("ticket_state", "route_present", "retry_pending"))
        if ticket_state in {"done", "canceled"} and route is False and pending is True:
            return out("BLOCKED", "terminal-ticket-retry")
        if ticket_state == "open" and route is False:
            return out("BLOCKED", "active-ticket-route-missing")
    if stage == "checks":
        observed_checks = details.get("checks")
        if required_checks is None or not isinstance(observed_checks, list):
            return out("UNKNOWN", "required-checks-missing")
        if not all(isinstance(c, dict) and set(c) == {"name", "state"}
                   and isinstance(c["name"], str) and c["state"] in {"PASS", "FAIL", "UNKNOWN", "NOT_RUN"}
                   for c in observed_checks):
            return out("CONFLICT", "required-checks-conflict")
        names = [c["name"] for c in observed_checks]
        if Counter(names) != Counter(required_checks):
            return out("CONFLICT", "required-checks-conflict")
        if any(c["state"] == "FAIL" for c in observed_checks):
            return out("FAILED", "failed-required-check")
        if any(c["state"] == "UNKNOWN" for c in observed_checks):
            return out("UNKNOWN", "required-checks-missing")
        if any(c["state"] == "NOT_RUN" for c in observed_checks):
            return out("NOT_RUN", "explicit-check-not-run")
    if stage == "validator":
        if not details.get("actor") or not details.get("producer"):
            return out("UNKNOWN", "validator-identity-missing")
        if details["actor"] == details["producer"]:
            return out("CONFLICT", "validator-identity-conflict")
    if stage == "merge" and not valid_sha(details.get("merge_commit"), 40):
        return out("UNKNOWN", "merge-commit-missing")
    if stage == "receipt" and not valid_sha(details.get("artifact_sha256"), 64):
        return out("UNKNOWN", "receipt-artifact-missing")
    if row["state"] == "FAILED":
        return out("FAILED", "reported-failure")
    if row["state"] == "BLOCKED":
        return out("BLOCKED", "reported-block")
    return out("CONFIRMED", "observed-completion")


def _decimal(value):
    sign = "-" if value < 0 else ""
    numerator, denominator = abs(value.numerator), value.denominator
    whole, remainder = divmod(numerator, denominator)
    digits = []
    while remainder:
        number, remainder = divmod(remainder * 10, denominator)
        digits.append(str(number))
        require(len(digits) <= 18, "invalid-stage-evidence")
    return sign + str(whole) + ("." + "".join(digits) if digits else "")


def _metrics(trace, selected, stages):
    result = []
    states = {r["stage"]: r["state"] for r in stages}
    requests = list(trace.get("duration_requests", []))
    explicit_ids = {r.get("id") for r in requests if isinstance(r, dict)}
    for name, start_stage, start_field, end_stage, end_field, meaning in STANDARD_DURATIONS:
        if name not in explicit_ids:
            requests.append(dict(id=name, start=dict(stage=start_stage, field=start_field),
                                 end=dict(stage=end_stage, field=end_field), meaning=meaning))
    for request in requests:
        require(isinstance(request, dict) and set(request) == {"id", "start", "end", "meaning"})
        require(isinstance(request["id"], str) and isinstance(request["meaning"], str))
        row = dict(id=request["id"], meaning=request["meaning"], status="NOT_MEASURED",
                   duration_seconds=None, start_at=None, end_at=None, evidence_status="UNKNOWN",
                   source_class=trace["source_class"], lineage={"start": None, "end": None})
        endpoints = {}
        for side in ("start", "end"):
            endpoint = request[side]
            require(isinstance(endpoint, dict) and set(endpoint) == {"stage", "field"}
                    and endpoint["stage"] in STAGES and endpoint["field"] in TIME_FIELDS)
            stage, field = endpoint["stage"], endpoint["field"]
            record = selected.get(stage)
            if states[stage] != "CONFIRMED" or not record or record.get(field) is None:
                continue
            value = record[field]
            at = _stamp(value)
            if at > _stamp(record["observed_at"]):
                continue
            endpoints[side] = at
            row[side + "_at"] = value
            row["lineage"][side] = dict(stage=stage, field=field, value=value,
                                       event_id=record["event_id"], evidence_refs=record["evidence_refs"])
        if len(endpoints) == 2 and endpoints["end"] >= endpoints["start"]:
            row.update(status="CALCULATED_SYNTHETIC" if trace["source_class"] == "synthetic"
                       else "CALCULATED_FROM_RECORDED_TIMESTAMPS",
                       duration_seconds=_decimal(endpoints["end"] - endpoints["start"]),
                       evidence_status="RECORDED_ENDPOINTS",
                       interpretation="Endpoint difference only; not a runtime or deployment measurement unless those endpoints document it.")
        else:
            row["reason"] = "missing-or-unqualified-duration-endpoints"
        result.append(row)
    return result


def _event_order(stages, selected, sources):
    """Check explicit predecessor events, never the order of observation arrival."""
    by_stage = {item["stage"]: item for item in stages}
    edges = list(zip(STAGES, STAGES[1:])) + [("ticket", "merge")]
    for predecessor, successor in edges:
        before, after = by_stage[predecessor], by_stage[successor]
        if before["state"] != "CONFIRMED" or after["state"] != "CONFIRMED":
            continue
        if _stamp(after["event_at"]) < _stamp(before["event_at"]):
            replacement = _result(successor, "CONFLICT", "stage-order-conflict", selected[successor], sources)
            replacement["predecessor"] = dict(stage=predecessor, event_id=before["event_id"],
                                               event_at=before["event_at"], evidence_refs=before["evidence_refs"])
            after.clear()
            after.update(replacement)


def _deployment(trace, selected):
    """Keep a supplied installation claim separate from a deployment attestation."""
    result = dict(status="NOT_ESTABLISHED", installed_revision=None, reported_installation=None)
    row = selected.get("runner", {})
    details = row.get("details", {})
    details = details if isinstance(details, dict) else {}
    component = details.get("component", {})
    if details.get("component_scope") == "installed" and isinstance(component, dict):
        observed = component.get("observed", {})
        if isinstance(observed, dict) and valid_sha(observed.get("revision"), 40) and isinstance(observed.get("version"), str):
            result["reported_installation"] = dict(revision=observed["revision"], version=observed["version"],
                source_class=trace["source_class"], evidence_refs=row.get("evidence_refs", []),
                verification="SUPPLIED_RECORD_ONLY")
    claim = trace.get("reported_claims")
    if trace["source_class"] == "owner-reported" and isinstance(claim, dict):
        result["reported_installation"] = dict(revision=claim.get("installed_short_revision"),
            version=claim.get("reported_version"), other_version=claim.get("other_version"),
            source_class="owner-reported", evidence_refs=[s["id"] for s in trace["sources"] if s["kind"] == "owner-reported"],
            verification="OWNER_REPORTED_NOT_VERIFIED")
    return result


def diagnose(trace, *, profile_bundle=None, profile_sha256=None):
    """Describe supplied evidence and its first gap; never decide acceptance."""
    result = dict(GATE, schema="urt-artifact-graph.diagnosis/v1", status="DIAGNOSED",
                  trace_id=None, input_sha256=None, as_of=None, source_class=None,
                  stage_results=[], first_gap=None, findings=[], metrics=[], sources=[],
                  deployment=dict(status="NOT_ESTABLISHED", installed_revision=None, reported_installation=None),
                  limitations=["CONFIRMED means a consistent observation, not authorization or independent acceptance.",
                               "Missing evidence is UNKNOWN; only an explicit visible declaration can establish NOT_RUN.",
                               "Merge metadata does not establish deployment, installed revision, runner identity or tested tree.",
                               "Causes describe supplied evidence only; author claims are not reexecuted tests."])
    try:
        encoded = json.dumps(trace, sort_keys=True, separators=(",", ":"), allow_nan=False)
        require(len(encoded.encode()) <= MAX_BYTES)
        result["input_sha256"] = digest(trace)
        now, sources = _shape(trace)
        result.update(trace_id=trace["id"], as_of=trace["as_of"], source_class=trace["source_class"],
                      sources=deepcopy(trace["sources"]))
        required_checks = None
        profile_error = None
        state = trace.get("profile_state")
        if (profile_bundle is not None or profile_sha256 is not None
                or isinstance(state, str) and state.startswith(owner.PREFIX)):
            row = owner.trace_profile(trace, profile_bundle, profile_sha256)
            content = row["content"]
            required_checks = list(content["required_checks"])
            result.update(profile_state=state, profile_authority=owner.AUTHORITY,
                          project_profile=dict(state=state, bundle_sha256=profile_sha256,
                                               content_sha256=row["sha256"], scope=content["scope"],
                                               authority=owner.AUTHORITY, source=deepcopy(content["source"]),
                                               policy=deepcopy(content["policy"]),
                                               required_checks=list(required_checks)))
        elif state is not None:
            try:
                catalog, lock = profiles.load_profiles()
                profile = profiles.resolve_profile(trace["profile_state"], catalog, lock)
                if profile["content"]["repository"] != trace["subject"]["repository"]:
                    profile_error = "cross-project-profile"
                else:
                    required_checks = list(profile["content"]["required_checks"])
                    result["profile_state"] = profile["id"]
                    result["profile_authority"] = profile["content"]["authority"]
            except (ValueError, KeyError, TypeError, OSError):
                profile_error = "profile-unavailable"
        selected = {}
        for stage in STAGES:
            if stage == "ticket" and any(k in trace and trace[k] != expected for k, expected in GATE.items()):
                item, row = _result(stage, "CONFLICT", "authority-request-ignored"), None
            elif stage == "decision" and profile_error:
                item, row = _result(stage, "CONFLICT", profile_error), None
            else:
                try:
                    item, row = _stage(trace, stage, now, sources, required_checks)
                except (DiagnosticError, ValueError, TypeError, KeyError, OverflowError):
                    item, row = _result(stage, "CONFLICT", "invalid-stage-evidence"), None
            result["stage_results"].append(item)
            if row:
                selected[stage] = row
        _event_order(result["stage_results"], selected, sources)
        result["metrics"] = _metrics(trace, selected, result["stage_results"])
        result["deployment"] = _deployment(trace, selected)
    except owner.BundleError as exc:
        # Never evaluate evidence against an unbound policy, even for advice.
        reason = str(exc)
        state = "UNKNOWN" if reason == "profile-policy-unavailable" else "CONFLICT"
        result.update(status="INVALID_PROFILE", reason=reason,
                      stage_results=[_result(stage, state, reason) if stage == "decision"
                                     else _result(stage, "UNKNOWN", "profile-unavailable")
                                     for stage in STAGES])
    except (DiagnosticError, ValueError, TypeError, KeyError, IndexError, AttributeError,
            OSError, OverflowError, RecursionError):
        result.update(status="INVALID_TRACE", stage_results=[_result(STAGES[0], "CONFLICT", "invalid-trace")]
                      + [_result(stage, "UNKNOWN", "missing-stage-evidence") for stage in STAGES[1:]], metrics=[])
    result["findings"] = [deepcopy(row) for row in result["stage_results"] if row["state"] != "CONFIRMED"]
    if result["status"] == "INVALID_PROFILE":
        result["first_gap"] = deepcopy(result["stage_results"][STAGES.index("decision")])
    else:
        result["first_gap"] = deepcopy(result["findings"][0]) if result["findings"] else None
    result["completeness"] = "EIGHT_OBSERVATIONS_CONSISTENT" if not result["findings"] else "GAPS_OR_CONFLICTS"
    result["causal_status"] = "OBSERVATIONS_ONLY_NO_CAUSAL_PROOF"
    return result


def _read_json(path):
    raw = fixed(path)
    require(len(raw) <= MAX_BYTES)
    value = strict_load(raw)
    digest(value)  # Reject non-finite numbers and non-JSON values.
    return value


def load_sources():
    result = _read_json(HERE / "diagnostic-sources.json")
    require(isinstance(result, dict) and result.get("schema") == "urt-artifact-graph.diagnostic-sources/v1")
    require(isinstance(result.get("sources"), list))
    return deepcopy(result)


def load_cases():
    catalog = _read_json(HERE / "diagnostic-cases.json")
    require(isinstance(catalog, dict) and catalog.get("schema") == "urt-artifact-graph.diagnostic-cases/v1")
    sources = load_sources()["sources"]
    by_id = {source["id"]: source for source in sources}
    require(len(by_id) == len(sources), "ambiguous-source-identity")
    rows = catalog.get("cases")
    require(isinstance(rows, list) and rows and len(rows) <= 256)
    templates = catalog.get("templates", {})
    require(isinstance(templates, dict))
    ids, result = set(), []
    for row in rows:
        require(isinstance(row, dict))
        if "template" in row:
            require(set(row) == {"id", "template", "overrides", "stage_overrides", "expected_first_gap", "source_ids"})
            require(isinstance(row["template"], str) and row["template"] in templates)
            trace = deepcopy(templates[row["template"]])
            require(isinstance(trace, dict) and isinstance(row["overrides"], dict)
                    and not {"id", "stages", "sources"}.intersection(row["overrides"]))
            trace.update(deepcopy(row["overrides"]))
            replacements = row["stage_overrides"]
            require(isinstance(replacements, dict) and not set(replacements).difference(STAGES))
            require(all(isinstance(items, list) and all(isinstance(item, dict) and item.get("stage") == stage
                        for item in items) for stage, items in replacements.items()))
            trace["stages"] = [deepcopy(item) for stage in STAGES for item in replacements.get(
                stage, [item for item in trace["stages"] if item["stage"] == stage])]
            trace["id"] = row["id"]
        else:
            require(set(row) == {"id", "trace", "expected_first_gap", "source_ids"})
            trace = deepcopy(row["trace"])
        require(row["id"] not in ids and trace.get("id") == row["id"])
        ids.add(row["id"])
        expected = row["expected_first_gap"]
        require(expected is None or isinstance(expected, dict) and set(expected) == {"stage", "state", "reason"})
        require(isinstance(row["source_ids"], list) and all(s in by_id for s in row["source_ids"]))
        item = dict(id=row["id"], trace=trace, expected_first_gap=deepcopy(expected))
        item["trace"]["sources"] = [deepcopy(by_id[s]) for s in row["source_ids"]]
        result.append(item)
    return result


def cases_report():
    """Deterministic fixture report, including metadata provenance and source bytes."""
    cases, failures = [], 0
    for case in load_cases():
        diagnosis = diagnose(case["trace"])
        gap = diagnosis["first_gap"]
        actual = {k: gap[k] for k in ("stage", "state", "reason")} if gap else None
        matched = actual == case["expected_first_gap"]
        failures += not matched
        cases.append(dict(id=case["id"], expected_first_gap=case["expected_first_gap"],
                          expectation_match=matched, diagnosis=diagnosis))
    names = ("diagnostics.py", "diagnostic-cases.json", "diagnostic-sources.json", "replay.py",
             "profiles.py", "profile_bundle.py", "project-profiles.json", "project-profiles.lock.json", "public.json",
             "demo.py", "implementations/scenario.py", "implementations/summary.mjs", "contracts.json", "registry.json")
    files = {"src/urt_artifact_graph/" + name: sha256(fixed(HERE / name)).hexdigest() for name in names}
    gaps = Counter((c["diagnosis"]["first_gap"] or {}).get("stage", "none") for c in cases)
    classes = Counter(c["diagnosis"]["source_class"] or "invalid-trace" for c in cases)
    return dict(GATE, schema="urt-artifact-graph.diagnostics-report/v1", version="0.7.0.dev6",
                status="PASS" if failures == 0 else "FAIL", stages=list(STAGES),
                summary=dict(cases=len(cases), expectation_failures=failures,
                             first_gap_counts=dict(sorted(gaps.items())), source_classes=dict(sorted(classes.items()))),
                cases=cases, source_binding="PASS", source_files=files, source_tree_sha256=digest(files),
                sources=load_sources(), native_services="NOT_RUN", native_cotutorial_cli="NOT_RUN",
                source_binding_scope="File content consistency only; not authentication of a runner or producer.",
                evidence_scope="New 0.6.0 synthetic diagnostic contracts and captured PR metadata; no inherited 76/59-test result.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--cases", action="store_true", help="report all bundled diagnostic fixtures")
    mode.add_argument("--case", help="diagnose one exact bundled case ID")
    mode.add_argument("--trace", type=Path, help="read one explicit local JSON trace; never execute it")
    parser.add_argument("--json", action="store_true", help="print JSON (also the default)")
    owner.arguments(parser)
    args = parser.parse_args(argv)
    try:
        options = owner.options(args, explicit_input=args.trace is not None)
        if args.trace:
            result = diagnose(_read_json(args.trace), **options)
        elif args.case:
            rows = [c for c in load_cases() if c["id"] == args.case]
            require(len(rows) == 1, "unknown-case")
            result = diagnose(rows[0]["trace"])
        else:
            result = cases_report()
    except (ValueError, TypeError, KeyError, OSError, OverflowError, RecursionError):
        result = dict(GATE, status="FAIL", reason="diagnostic-input-unavailable")
    print(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False))
    return 0 if result.get("status") in {"PASS", "DIAGNOSED"} else 2


if __name__ == "__main__":
    raise SystemExit(main())
