"""Read-only projection of an independently pinned diagnostic trace."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
import re
from typing import Callable

from . import diagnostics as dx
from .demo import strict_load
from .replay import digest, instant, scope

REQUEST = "urt-artifact-graph.event-request/v1"
REPORT = "urt-artifact-graph.event-projection/v1"
TUTORIAL = "urn:uritime:urt:artifact-graph:cotutorial:pr-evidence:v1"
TUTORIAL_SHA = "fb717343bfccd72a0be40829a8a266dbb8ff19d9c4c4aef7b1b427ef0ba94290"
VERIFY = "proc://cotutorial/tutorial/verify/v1"
AUTHORITY = "observation_only_no_execution_grant"
LOG = "urtlog.ticket-evidence/v1"
VIEW = "uritime.uribus.evidence-metadata-view/v1"
GATE = dict(dx.GATE, authority=AUTHORITY, grants_execution_authority=False,
            transport="NOT_RUN", auto_import=False)
TICKET = re.compile(r"(?:PLF-[0-9]{3,12}|ticket-[0-9]{3,12})")


@dataclass(frozen=True)
class Readers:
    classify: Callable
    metadata: Callable
    view: Callable


def unavailable(reason):
    return dict(schema=REPORT, status="UNKNOWN", reason=reason, events=[], **GATE)


def _require(test):
    if not test:
        raise ValueError("invalid-event-evidence")


def _request(raw, expected):
    _require(type(raw) is bytes and 0 < len(raw) <= dx.MAX_BYTES)
    _require(sha256(raw).hexdigest() == expected)
    doc = strict_load(raw.decode("utf-8"))
    _require(set(doc) == {"schema", "ticket", "related_tickets", "trace"})
    _require(doc["schema"] == REQUEST and TICKET.fullmatch(doc["ticket"]))
    related = doc["related_tickets"]
    _require(type(related) is list and len(related) <= 32)
    for link in related:
        _require(set(link) == {"repository", "ticket"} and TICKET.fullmatch(link["ticket"]))
        _require(re.fullmatch(r"[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+", link["repository"]))
    _require(len({(v["repository"], v["ticket"]) for v in related}) == len(related))
    trace = doc["trace"]
    _require(dx.valid_subject(trace["subject"]))
    _require(all(part not in {".", ".."} for item in [trace["subject"], *related]
                 for part in item["repository"].split("/")))
    _require(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,127}", trace["attempt_id"]))
    diagnostic = dx.diagnose(trace)
    _require(diagnostic["status"] == "DIAGNOSED" and diagnostic["input_sha256"] == digest(trace))
    _require(all(k not in trace or digest(trace[k]) == digest(v) for k, v in GATE.items()))
    _require(all(diagnostic[k] == v for k, v in dx.GATE.items()))
    return doc, diagnostic


def _event(item, trace, context):
    # Reuse the diagnostic engine's visible selection, including its earliest
    # observation on reimport. Never choose a different, more convenient row.
    if not item["event_id"] or not item["event_at"] or not item["observed_at"]:
        return None
    if item["state"] == "CONFLICT":
        return None
    rows = [r for r in trace["stages"] if all(r.get(k) == item[k] for k in
            ("stage", "event_id", "event_at", "observed_at"))]
    _require(rows and all(r == rows[0] for r in rows))
    row = rows[0]
    _require(row["subject"] == trace["subject"] and row["attempt_id"] == trace["attempt_id"])
    _require(instant(item["event_at"]) <= instant(item["observed_at"]) <= instant(trace["as_of"]))
    supplied = row.get("binding", {})
    _require(all(trace["binding"][k] == value for k, value in supplied.items()))
    sources = {s["id"]: s for s in trace["sources"]}
    evidence = dict(context_sha256=context, stage=item["stage"], event_at=item["event_at"],
                    observed_at=item["observed_at"], source_event_sha256=digest(item["event_id"]),
                    row_sha256=digest(row), source_sha256=[digest(sources[k]) for k in item["evidence_refs"]])
    return evidence


def _project_one(readers, event, context, source):
    # A check or merge observation cannot be counted as successful ticket delivery.
    key = "sha256:" + digest(event)
    fact = dict(event_id=key, task_id=context["ticket"], status="observed")
    us = instant(event["event_at"]) * 1_000_000
    if us.denominator == 1:
        fact["at_us"] = int(us)
    log = readers.classify(deepcopy(fact), ticket_id=context["ticket"])
    ref = "urtlog://event/" + key
    expected_log = dict(fact, schema=LOG, evidence_ref=ref, ticket_id=context["ticket"],
                        candidate_key=None, terminal=False, attributed=True,
                        counts_as_success=False, reason="not_terminal")
    log_sha = digest(log)
    _require(log_sha == digest(expected_log))
    observed = event["observed_at"]
    gaps = ["independent_acceptance"]
    if instant(observed).denominator != 1:
        observed = None
        gaps.append("fractional_observation")
    else:
        observed = observed[:19] + "Z"
    head = context["subject"]["head"]
    record = readers.metadata(deepcopy(log), source_identity=source, scope=context["scope"],
                              observed_revision=head, qualification_state="unknown_or_not_run",
                              observed_at=observed, missing_capabilities=list(gaps))
    expected = dict(source_identity=source, schema_version=LOG, uri_namespace=ref,
                    scope=context["scope"], observed_revision=head,
                    evidence_digest="sha256:" + log_sha, qualification_state="unknown_or_not_run",
                    missing_capabilities=sorted([*gaps, "terminal_success_status"]),
                    authority=AUTHORITY, grants_execution_authority=False, acceptance_granted=False)
    if observed is not None:
        expected["observed_at"] = observed
    _require(digest(record) == digest(expected))
    return dict(event, evidence_ref=ref, log_sha256=log_sha,
                at_us=fact.get("at_us"), bus_observed_at=observed), record


def _view(readers, records, allowed):
    # The Bus clock is second-only. Keep freshness unknown there. The exact
    # decision, including late arrivals and expiry, belongs to Graph.
    view = readers.view(deepcopy(records), allowed_scopes=[allowed])
    body = {k: v for k, v in view.items() if k != "view_digest"}
    _require(view["view_digest"] == "sha256:" + digest(body))
    _require(view["schema"] == VIEW and view["authority"] == AUTHORITY)
    _require(view["production_gate"] == view["status"] == "HOLD" and view["valid"] is True)
    _require(all(view[k] is False for k in ("execution_allowed", "grants_execution_authority",
                                            "auto_import", "acceptance_granted")))
    _require(type(view["entry_count"]) is int and type(view["excluded_scope_count"]) is int)
    _require(view["entry_count"] == len(view["entries"]) == len(records))
    _require(view["counts_by_state"]["unknown_or_not_run"] == len(records))
    _require(view["counts_by_freshness"]["unknown"] == len(records))
    _require(view["excluded_scope_count"] == 0 and view["findings"] == view["ambiguous_mappings"] == [])
    expected = []
    for record in records:
        entry = {k: v for k, v in record.items() if k not in
                 ("observed_at", "authority", "grants_execution_authority", "acceptance_granted")}
        expected.append(dict(entry, freshness="unknown"))
    _require(sorted(digest(v) for v in view["entries"]) == sorted(digest(v) for v in expected))
    return view["view_digest"]


def project(raw: bytes, expected_sha256: str, readers: Readers):
    """Project metadata only. The caller supplies the input pin and trusted readers."""
    try:
        doc, diagnostic = _request(raw, expected_sha256)
        trace = doc["trace"]
        context = dict(subject=trace["subject"], scope=scope(trace["subject"]), ticket=doc["ticket"],
                       related_tickets=doc["related_tickets"], correlation_id=trace["attempt_id"],
                       binding=trace["binding"], profile_state=diagnostic.get("profile_state"),
                       source_class=trace["source_class"], profile_input_sha256=digest(trace.get("profile_state")),
                       tutorial_urn=TUTORIAL, tutorial_uri=VERIFY, tutorial_sha256=TUTORIAL_SHA)
        context_sha = digest(context)
        source = "urn:uritime:urt:artifact-graph:pr:sha256:" + context_sha
        events, records, stages = [], [], []
        seen = set()
        for item in diagnostic["stage_results"]:
            stage = {key: item[key] for key in ("stage", "state", "reason")}
            stages.append(stage)
            event = _event(item, trace, context_sha)
            if event is None:
                continue
            _require(event["source_event_sha256"] not in seen)
            seen.add(event["source_event_sha256"])
            projected, record = _project_one(readers, event, context, source)
            events.append(projected)
            records.append(record)
        if not records:
            return unavailable("no-visible-events")
        view_digest = _view(readers, records, context["scope"])
        missing = [k for k in dx.BINDINGS if trace["binding"][k] is None]
        if context["profile_state"] is None:
            missing.append("profile_state")
        return dict(schema=REPORT, status="PROJECTED", input_sha256=expected_sha256,
                    source_class=trace["source_class"], context=context, context_sha256=context_sha,
                    as_of=trace["as_of"], max_age_seconds=trace["max_age_seconds"],
                    stages=stages, first_gap=next((x for x in stages if x["state"] != "CONFIRMED"), None),
                    missing_bindings=missing, events=events, view_digest=view_digest,
                    bus_freshness="unknown", **GATE)
    except Exception:
        # Never export partial projections or exception text from readers.
        return unavailable("invalid-input-or-projection")
