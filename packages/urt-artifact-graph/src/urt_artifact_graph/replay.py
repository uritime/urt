"""Offline demo. No native bus, model, network, CI adapter or action API."""
from base64 import urlsafe_b64encode
import json
import re
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from fractions import Fraction
from hashlib import sha256
from pathlib import Path


def digest(obj):
    data = json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return sha256(data.encode("utf-8")).hexdigest()


def instant(value):
    """Integer seconds and an exact decimal fraction, never a float."""
    m = re.fullmatch(r"([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2})(?:\.([0-9]{1,18}))?Z", value)
    if not m:
        raise ValueError("UTC timestamp required")
    dt = datetime.strptime(m[1], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
    delta = dt - datetime(1970, 1, 1, tzinfo=timezone.utc)
    frac = m[2] or "0"
    return delta.days * 86400 + delta.seconds + Fraction(int(frac), 10 ** len(frac))


def seconds(value):
    instant(value)
    return value[:19] + "Z"


def shift(value, delta):
    """Fixture helper for whole-second public timestamps."""
    instant(value)
    return (datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
            + timedelta(seconds=delta)).strftime("%Y-%m-%dT%H:%M:%SZ")


def scope(subject):
    return "scope://github.com/" + subject["repository"]


def logical(subject):
    return "urn:demo:pr:{}:{}".format(subject["repository"].replace("/", ":"), subject["pr"])


def observation(kind, payload, observed_at):
    stamp = {"report": "submitted_at", "merge": "merged_at"}[kind]
    event_at = payload["data"][stamp]
    state = logical(payload["subject"]) + ":" + kind + ":sha256:" + digest(payload)
    return dict(kind=kind, state=state, payload=deepcopy(payload), event_at=event_at,
                observed_at=observed_at, observation_source="simulated-import")


def log_fields(rec):
    """Illustrative read-only field correspondence, not an UrtEventRecord."""
    p = rec["payload"]
    checksum = bytes.fromhex(digest(p))
    ni = "ni:///sha-256;" + urlsafe_b64encode(checksum).decode("ascii").rstrip("=")
    return dict(mode="LOG", URT={"at": rec["event_at"]}, URI="urn:demo:observe:" + rec["kind"],
                URN_IN=logical(p["subject"]) + ":subject:sha256:" + digest(p["subject"]),
                URN_OUT=rec["state"], ni=ni, url=p["data"]["url"])


def history(facts):
    """Public event times. Synthetic import times are deliberately separate."""
    log = []
    for f in facts:
        report = dict(subject=f["subject"], context=f["context"], data=f["review"])
        merge = dict(subject=f["subject"], data=f["merge"])
        log.append(observation("report", report, f["review"]["submitted_at"][:-1] + ".125000001Z"))
        log.append(observation("merge", merge, f["merge"]["merged_at"][:-1] + ".250000001Z"))
    return log


def query(f, as_of, age_hours):
    return deepcopy(dict(subject=f["subject"], context=f["context"],
                         allowed_scopes=[scope(f["subject"])], as_of=as_of,
                         max_age_hours=age_hours))


def context_key(c):
    checks = c["required_checks"]
    if (not isinstance(checks, list) or not checks or len(checks) != len(set(checks))
            or not all(isinstance(x, str) and x.strip() for x in checks)
            or not all(isinstance(c[k], str) and c[k].strip()
                       for k in ("required_checks_source", "correlation"))):
        raise ValueError("invalid context")
    return digest(dict(c, required_checks=sorted(checks)))


def projection_request(q, chosen):
    """Arguments only, constructed after full-precision selection. No call."""
    sub = q["subject"]
    record = dict(scope=scope(sub), source_identity=logical(sub),
                  schema_version="demo.public-review/v1",
                  uri_namespace="urn:demo:public-review",
                  observed_revision=sub["head"], qualification_state="declared",
                  observed_at=seconds(chosen["observed_at"]),
                  evidence_digest="sha256:" + digest(chosen["payload"]),
                  authority="observation_only_no_execution_grant")
    return dict(records=[record], allowed_scopes=list(q["allowed_scopes"]),
                as_of=seconds(q["as_of"]), max_age_hours=q["max_age_hours"])


def replay(log, q):
    out = dict(metadata="UNKNOWN/HOLD", production_gate="HOLD", acceptance_granted=False,
               execution_allowed=False, retry=False, tested_tree=None, runner=None,
               environment_manifest=None, runtime_instance=None, independent_acceptance=None,
               merge=None, projection_request=None)
    try:
        return resolve(log, q, out)
    except (KeyError, ValueError, TypeError, OverflowError):
        return dict(out, reason="invalid-or-missing-input")


def resolve(log, q, out):
    if not q.get("as_of"):
        return dict(out, reason="missing-cutoff")
    cutoff = instant(q["as_of"])
    age = q.get("max_age_hours")
    if type(age) is not int or age <= 0:
        return dict(out, reason="missing-or-invalid-age")
    sub = q["subject"]
    if (set(sub) != {"repository", "pr", "base", "head"} or type(sub["pr"]) is not int
            or sub["pr"] < 1 or not re.fullmatch(r"[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+", sub["repository"])
            or not all(re.fullmatch("[0-9a-f]{40}", sub[k]) for k in ("base", "head"))):
        return dict(out, reason="invalid-subject")
    if q.get("allowed_scopes") != [scope(sub)]:
        return dict(out, reason="scope-filter-required")
    wanted = context_key(q["context"])
    reports, merges, visible = {}, {}, []
    for rec in log:
        observed = instant(rec["observed_at"])
        if observed > cutoff:
            continue
        p = rec["payload"]
        if p["subject"] != sub:
            continue
        kind = rec["kind"]
        expected = observation(kind, p, rec["observed_at"])
        if expected != rec:
            return dict(out, reason="inconsistent-history")
        event = instant(rec["event_at"])
        if event > observed:
            return dict(out, reason="invalid-chronology")
        item = {k: rec[k] for k in ("kind", "state", "event_at", "observed_at")}
        item["log_fields"] = log_fields(rec)
        visible.append(item)
        table = reports if kind == "report" else merges
        # A re-import never renews an old report. Preserve each arrival in visible.
        key = rec["state"]
        if key not in table or (observed, rec["observed_at"]) < (
                instant(table[key]["observed_at"]), table[key]["observed_at"]):
            table[key] = rec

    out["visible_history"] = sorted(visible, key=lambda x: (
        instant(x["observed_at"]), instant(x["event_at"]), x["state"], x["observed_at"]))
    if len(merges) > 1:
        return dict(out, reason="ambiguous-merge")
    if merges:
        out["merge"] = deepcopy(next(iter(merges.values()))["payload"]["data"])
    if not reports:
        return dict(out, reason="no-visible-exact-report")
    # Never choose a competing state by arrival time or lexical digest.
    if len(reports) > 1:
        return dict(out, reason="ambiguous-reports")
    chosen, = reports.values()
    p = chosen["payload"]
    report = p["data"]
    if context_key(p["context"]) != wanted:
        return dict(out, reason="different-check-context")
    if report["commit_id"] != sub["head"] or report["state"] != "APPROVED":
        return dict(out, reason="review-mismatch")
    required = p["context"]["required_checks"]
    if (sorted(report["observed_checks"]) != sorted(x + "=PASS" for x in required)
            or report["superseded_checks"] != []):
        return dict(out, reason="incomplete-or-conflicting-checks")
    if any(cutoff - instant(chosen[k]) > age * 3600 for k in ("event_at", "observed_at")):
        return dict(out, reason="stale-report")
    return dict(out, metadata="READY", reason="published-report-only",
                reported_checks=len(required), correlation=p["context"]["correlation"],
                review_url=report["url"], state=chosen["state"],
                projection_request=projection_request(q, chosen))


def legacy_examples(facts):
    log = history(facts)
    for f in facts:
        t = f["review"]["submitted_at"]
        after = shift(t, 1)
        other = query(f, after, 1)
        other["subject"]["base"] = digest(["counterfactual", f["subject"]])[:40]
        for name, q in [
            ("before-publication", query(f, shift(t, -1), 1)),
            ("published-before-import", query(f, t[:-1] + ".125000000Z", 1)),
            ("exact-pair", query(f, after, 1)),
            ("counterfactual-base", other),
            ("after-merge", query(f, shift(f["merge"]["merged_at"], 1), 1)),
        ]:
            yield dict(scenario=name, query=q, result=replay(log, q))


def load_facts():
    return json.loads(Path(__file__).with_name("public.json").read_text(encoding="utf-8"))
