"""Version-pinned project context proposals; all evidence decisions reuse replay."""
import argparse
from collections import Counter
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import re

from . import demo, profile_bundle as owner
from .demo import fixed, strict_load
from .replay import context_key, digest, history, instant, observation, query, replay, scope, seconds, shift

HERE = Path(__file__).resolve().parent
CATALOG_SCHEMA = "urt-artifact-graph.project-profiles/v1-proposal"
LOCK_SCHEMA = "urt-artifact-graph.project-profile-lock/v1-proposal"
AUTHORITY = "declared-public-review-context"
LOCK_SHA256 = "94819d3f8c78910986d88324cf18e48010619f19ddce4e3435d349bcad58f731"
HEX = r"[0-9a-f]{64}"
REPOSITORY = r"[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+"
PREFIX = "urn:demo:urt-artifact-graph:project-profile:"
GATE = dict(production_gate="HOLD", execution_allowed=False, acceptance_granted=False,
            dispatched=False, dispatch=False, retry=False, authorization=False,
            independent_acceptance=None)


class ProfileError(ValueError):
    """Fixed local validation code; no incoming values are echoed in an error."""


def require(value, reason):
    if not value:
        raise ProfileError(reason)


def valid_sha(value):
    return isinstance(value, str) and re.fullmatch(HEX, value) is not None


def _released_lock():
    raw = fixed(HERE / "project-profiles.lock.json")
    require(sha256(raw).hexdigest() == LOCK_SHA256, "profile-lock-file-changed")
    return strict_load(raw)


def _validate_catalog(catalog, lock):
    require(isinstance(catalog, dict) and set(catalog) == {"schema", "profiles"}
            and catalog["schema"] == CATALOG_SCHEMA, "profile-catalog-schema")
    require(isinstance(lock, dict) and set(lock) == {"schema", "authority", "public_facts_sha256", "source_page", "profiles"}
            and lock["schema"] == LOCK_SCHEMA and lock["authority"] == "local-content-pin-not-acceptance",
            "profile-lock-schema")
    require(valid_sha(lock["public_facts_sha256"]), "profile-source-pin")
    require(isinstance(lock["source_page"], dict) and valid_sha(lock["source_page"].get("sha256")),
            "profile-page-pin")
    rows, pins = catalog["profiles"], lock["profiles"]
    require(isinstance(rows, list) and isinstance(pins, list) and 1 <= len(rows) <= 256,
            "profile-catalog-shape")
    require(len(pins) == len(rows), "profile-lock-coverage")
    ids, revisions, logical_ids, profile_ids = set(), set(), {}, {}
    by_state = {}
    # Released logical revisions remain immutable even if a caller supplies a new lock.
    released = _released_lock()["profiles"]
    known_versions = {(p["logical_urn"], p["version"]): p["content_sha256"] for p in released}
    known_ids = {(p["profile_id"], p["version"]): p["content_sha256"] for p in released}
    logical_ids.update((pin["logical_urn"], pin["profile_id"]) for pin in released)
    profile_ids.update((pin["profile_id"], pin["logical_urn"]) for pin in released)
    public_raw = fixed(HERE / "public.json")
    require(sha256(public_raw).hexdigest() == lock["public_facts_sha256"], "public-facts-file-changed")
    facts = strict_load(public_raw)
    require(isinstance(facts, list), "public-facts-shape")
    facts_by_digest = {digest(fact): fact for fact in facts}
    require(len(facts_by_digest) == len(facts), "ambiguous-public-facts")
    for row in rows:
        require(isinstance(row, dict) and set(row) == {"id", "sha256", "content"}, "profile-row-schema")
        c = row["content"]
        require(isinstance(c, dict) and set(c) == {"profile_id", "logical_urn", "version", "repository", "scope",
                "authority", "required_checks", "required_checks_source", "policy", "source"}, "profile-content-schema")
        profile_id, logical, version, repository = c["profile_id"], c["logical_urn"], c["version"], c["repository"]
        require(isinstance(profile_id, str) and re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", profile_id), "profile-id")
        require(isinstance(repository, str) and re.fullmatch(REPOSITORY, repository), "profile-repository")
        require(isinstance(logical, str) and re.fullmatch(re.escape(PREFIX) + r"[a-zA-Z0-9_.-]+:[a-zA-Z0-9_.-]+", logical)
                and c["scope"] == "scope://github.com/" + repository,
                "profile-scope-binding")
        require(type(version) is int and version > 0, "profile-version")
        require(c["authority"] == AUTHORITY, "profile-authority")
        require(logical not in logical_ids or logical_ids[logical] == profile_id, "ambiguous-profile-identity")
        require(profile_id not in profile_ids or profile_ids[profile_id] == logical, "ambiguous-profile-identity")
        logical_ids[logical], profile_ids[profile_id] = profile_id, logical
        # Reuse the existing check-context validation. The placeholder is not a PR correlation.
        context_key(dict(required_checks=c["required_checks"], required_checks_source=c["required_checks_source"],
                         correlation="profile-shape-check"))
        policy = c["policy"]
        require(isinstance(policy, dict) and set(policy) == {"id", "version", "max_age_hours"}
                and policy["id"] == "public-review-metadata", "profile-policy-schema")
        require(type(policy["version"]) is int and policy["version"] > 0
                and type(policy["max_age_hours"]) is int and policy["max_age_hours"] > 0, "profile-policy-version")
        source = c["source"]
        require(isinstance(source, dict) and set(source) == {"kind", "url", "review_id", "submitted_at", "subject",
                "public_facts_sha256", "fact_sha256", "context_sha256"}
                and source["kind"] == "captured-public-review", "profile-source-schema")
        require(source["public_facts_sha256"] == lock["public_facts_sha256"]
                and valid_sha(source["fact_sha256"]) and valid_sha(source["context_sha256"]), "profile-source-pin")
        require(type(source["review_id"]) is int and source["review_id"] > 0, "profile-review-id")
        instant(source["submitted_at"])
        # Validate the source subject through the same replay implementation used for callers.
        source_query = dict(subject=source["subject"], context=dict(correlation="source-shape-check",
                            required_checks=c["required_checks"], required_checks_source=c["required_checks_source"]),
                            allowed_scopes=[c["scope"]], as_of=source["submitted_at"],
                            max_age_hours=policy["max_age_hours"])
        require(replay([], source_query).get("reason") == "no-visible-exact-report", "profile-source-subject")
        require(source["subject"]["repository"] == repository and
                source["url"] == f'https://github.com/{repository}/pull/{source["subject"]["pr"]}'
                f'#pullrequestreview-{source["review_id"]}', "profile-source-binding")
        require(source["fact_sha256"] in facts_by_digest, "profile-source-fact-unknown")
        fact = facts_by_digest[source["fact_sha256"]]
        require(source["subject"] == fact["subject"] and source["url"] == fact["review"]["url"]
                and source["review_id"] == fact["review"]["id"]
                and source["submitted_at"] == fact["review"]["submitted_at"]
                and source["context_sha256"] == digest(fact["context"]), "profile-source-fact-mismatch")
        require(c["required_checks"] == fact["context"]["required_checks"]
                and c["required_checks_source"] == fact["context"]["required_checks_source"],
                "profile-declared-context-source-mismatch")
        calculated = digest(c)
        require(known_versions.get((logical, version), calculated) == calculated
                and known_ids.get((profile_id, version), calculated) == calculated,
                "published-profile-version-drift")
        require(row["sha256"] == calculated and row["id"] == f"{logical}:v:{version}:sha256:{calculated}",
                "profile-content-digest")
        require(row["id"] not in ids and (logical, version) not in revisions, "ambiguous-profile-version")
        ids.add(row["id"])
        revisions.add((logical, version))
        by_state[row["id"]] = row
    pinned_ids, pinned_versions = set(), set()
    for pin in pins:
        require(isinstance(pin, dict) and set(pin) == {"profile_id", "logical_urn", "version", "state_urn", "content_sha256"},
                "profile-pin-schema")
        state = pin["state_urn"]
        require(isinstance(state, str) and state not in pinned_ids
                and (pin["logical_urn"], pin["version"]) not in pinned_versions, "ambiguous-profile-pin")
        pinned_ids.add(state)
        pinned_versions.add((pin["logical_urn"], pin["version"]))
        require(state in by_state, "profile-lock-mismatch")
        row, c = by_state[state], by_state[state]["content"]
        expected = dict(profile_id=c["profile_id"], logical_urn=c["logical_urn"], version=c["version"],
                        state_urn=row["id"], content_sha256=row["sha256"])
        require(type(pin["version"]) is int and pin == expected, "profile-lock-mismatch")
    return by_state


def load_profiles():
    """Read the release-pinned files, not a mutable remote registry or ruleset."""
    lock = _released_lock()
    catalog = strict_load(fixed(HERE / "project-profiles.json"))
    require(sha256(fixed(HERE / "public.json")).hexdigest() == lock["public_facts_sha256"], "public-facts-file-changed")
    _validate_catalog(catalog, lock)
    return catalog, lock


def resolve_profile(profile_state, catalog, lock):
    """Resolve an exact immutable state. Never select by alias, order or latest."""
    require(isinstance(profile_state, str) and ":v:" in profile_state and ":sha256:" in profile_state,
            "pinned-profile-state-required")
    rows = _validate_catalog(catalog, lock)
    require(profile_state in rows, "unknown-pinned-profile-state")
    return deepcopy(rows[profile_state])


def _profile_summary(row):
    c = row["content"]
    return dict(profile_id=c["profile_id"], logical_urn=c["logical_urn"], version=c["version"],
                state_urn=row["id"], content_sha256=row["sha256"], repository=c["repository"],
                scope=c["scope"], authority=c["authority"])


def _comparison(actual, expected):
    """Descriptive differences only. This function never makes a replay decision."""
    actual_key, expected_key = context_key(actual), context_key(expected)
    a, e = set(actual["required_checks"]), set(expected["required_checks"])
    return dict(match=actual_key == expected_key, actual_context_sha256=actual_key,
                expected_context_sha256=expected_key, missing_checks=sorted(e - a),
                unexpected_checks=sorted(a - e), source_match=actual["required_checks_source"] == expected["required_checks_source"],
                correlation_match=actual["correlation"] == expected["correlation"])


def _evidence_comparison(log, q, source_replay, expected):
    visible = source_replay.get("visible_history", [])
    displayed = {(x["state"], x["event_at"], x["observed_at"]) for x in visible if x["kind"] == "report"}
    states = {x[0] for x in displayed}
    if len(states) != 1:
        return None
    # Select only a record already admitted to replay's visible history.
    selected = []
    for rec in log:
        identity = (rec.get("state"), rec.get("event_at"), rec.get("observed_at"))
        if not all(isinstance(value, str) for value in identity) or identity not in displayed:
            continue
        if rec["kind"] == "report" and rec["payload"]["subject"] == q["subject"]:
            selected.append(rec)
    if not selected:
        return None
    p = selected[0]["payload"]
    comparison = _comparison(p["context"], expected)
    wanted = Counter(x + "=PASS" for x in expected["required_checks"])
    reported = Counter(p["data"]["observed_checks"])
    comparison["missing_reported_results"] = sorted((wanted - reported).elements())
    comparison["unexpected_reported_results"] = sorted((reported - wanted).elements())
    comparison["authority"] = AUTHORITY
    return comparison


def _owner_request(q, policy):
    require(set(q) <= {"subject", "context", "as_of", "allowed_scopes", "policy_sha256",
                       "max_age_seconds"}, "profile-query-schema")
    require(q.get("policy_sha256") == policy["sha256"], "profile-policy-mismatch")
    age = q.get("max_age_seconds")
    require(type(age) is int and age == policy["max_age_seconds"], "profile-age-mismatch")
    # Replay has an integer-hour input. Use it for candidate selection only.
    # Check the precise limit on the selected state before exposing any result.
    query = dict(q)
    del query["max_age_seconds"], query["policy_sha256"]
    query["max_age_hours"] = (age + 3599) // 3600
    return query


def _owner_replay(log, q, policy):
    result = replay(log, q)
    if result["metadata"] != "READY":
        return result
    sub = q["subject"]
    cutoff = instant(q["as_of"])
    require(all(digest(row["payload"]["subject"]) == digest(sub) for row in log
                if instant(row["observed_at"]) <= cutoff
                and row["payload"]["subject"] == sub), "profile-review-subject-mismatch")
    url = f'https://github.com/{sub["repository"]}/pull/{sub["pr"]}#pullrequestreview-'
    require(isinstance(result.get("review_url"), str)
            and re.fullmatch(re.escape(url) + r"[1-9][0-9]*", result["review_url"]),
            "profile-review-subject-mismatch")
    history = [item for item in result["visible_history"] if item["state"] == result["state"]]
    require(bool(history), "profile-missing-report")
    age = policy["max_age_seconds"]
    if any(cutoff - instant(row[key]) > age for row in history for key in ("event_at", "observed_at")):
        return dict(GATE, metadata="UNKNOWN/HOLD", reason="stale-report",
                    visible_history=result["visible_history"], projection_request=None)
    # The demo projection has whole hours for age and seconds for time.
    times = [q["as_of"]] + [item[key] for item in result["visible_history"]
                            for key in ("event_at", "observed_at")]
    if age % 3600 or any(value != seconds(value) for value in times):
        result["projection_request"] = None
    return result


def compare_profile(log, q, profile_state, *, catalog=None, lock=None,
                    profile_bundle=None, profile_sha256=None):
    """Compare a pinned profile, then delegate the evidence decision to replay."""
    out = dict(GATE, metadata="UNKNOWN/HOLD", profile_status="UNKNOWN/HOLD", actions=[],
               profile=None, request_comparison=None, evidence_comparison=None,
               source_replay=None, projection_request=None, projection_status="HOLD")
    try:
        require(demo.sources() == demo.PINS, "core-source-pin-mismatch")
        require((catalog is None) == (lock is None), "profile-catalog-lock-pair-required")
        external = profile_bundle is not None or profile_sha256 is not None
        if external:
            require(catalog is None, "profile-source-conflict")
            row = owner.resolve(profile_state, profile_bundle, profile_sha256)
            out["profile_bundle_sha256"] = profile_sha256
            require(isinstance(log, list) and isinstance(q, dict), "profile-query-schema")
            q = _owner_request(q, row["content"]["policy"])
        else:
            if catalog is None:
                catalog, lock = load_profiles()
            row = resolve_profile(profile_state, catalog, lock)
        c = row["content"]
        out["profile"] = _profile_summary(row)
        require(isinstance(q, dict) and set(q) <= {"subject", "context", "allowed_scopes", "as_of", "max_age_hours"},
                "profile-query-schema")
        require(isinstance(q.get("subject"), dict), "invalid-subject")
        require(q["subject"].get("repository") == c["repository"], "cross-project-profile")
        require(q.get("allowed_scopes") == [c["scope"]], "profile-scope-mismatch")
        if not external:
            require(type(q.get("max_age_hours")) is int and q["max_age_hours"] == c["policy"]["max_age_hours"],
                    "profile-policy-mismatch")
        else:
            out["profile"].update(source=deepcopy(c["source"]), policy=deepcopy(c["policy"]))
        expected = dict(correlation=q["context"]["correlation"], required_checks=deepcopy(c["required_checks"]),
                        required_checks_source=c["required_checks_source"])
        out["request_comparison"] = _comparison(q["context"], expected)
        require(out["request_comparison"]["match"], "profile-check-context-mismatch")
        out["profile_status"] = "MATCH"
        def evaluate(request):
            return _owner_replay(log, request, c["policy"]) if external else replay(log, request)

        result = evaluate(q)
        out["source_replay"] = result
        out["evidence_comparison"] = _evidence_comparison(log, q, result, expected)
        if external and out["evidence_comparison"] is not None:
            out["evidence_comparison"]["authority"] = owner.AUTHORITY
        out["metadata"], out["reason"] = result["metadata"], result["reason"]
        if result["metadata"] == "READY":
            # Reuse replay for the precision check; do not clone its temporal rules.
            reduced_query = deepcopy(q)
            reduced_query["as_of"] = seconds(q["as_of"])
            reduced = evaluate(reduced_query)
            original_choice = (result.get("metadata"), result.get("state"), result.get("merge"), result.get("visible_history"))
            reduced_choice = (reduced.get("metadata"), reduced.get("state"), reduced.get("merge"), reduced.get("visible_history"))
            if original_choice != reduced_choice:
                if external:
                    result["projection_request"] = None
                return dict(out, metadata="UNKNOWN/HOLD", reason="projection-precision-loss",
                            projection_timing=dict(source_as_of=q["as_of"], projected_as_of=reduced_query["as_of"],
                                                   source_metadata=result["metadata"], projected_metadata=reduced["metadata"]))
            if result["projection_request"] is None:
                out["projection_reason"] = "policy-or-observation-precision-loss"
                return out
            out["projection_request"] = deepcopy(result["projection_request"])
            out["projection_status"] = "DECLARED_ARGUMENTS_ONLY"
        return out
    except (ProfileError, owner.BundleError) as exc:
        reason = str(exc)
    except (KeyError, ValueError, TypeError, IndexError, AttributeError, OSError, OverflowError, RecursionError):
        reason = "invalid-profile-or-query"
    return dict(out, metadata="UNKNOWN/HOLD", reason=reason, projection_request=None, projection_status="HOLD")


def matrix():
    """22 fresh fixtures; two projects, 3 READY and 8 HOLD per project."""
    catalog, lock = load_profiles()
    facts = strict_load(fixed(HERE / "public.json"))
    source_log = history(facts)
    rows = []
    for profile in catalog["profiles"]:  # Declared pilot order: CoTutorial, then Planfile.
        repository = profile["content"]["repository"]
        f = next(x for x in facts if x["subject"]["repository"] == repository)
        other = next(x for x in facts if x["subject"]["repository"] != repository)
        t = f["review"]["submitted_at"]
        baseline = query(f, shift(t, 1), 1)
        cases = []
        def case(name, request=None, log=None):
            cases.append((name, deepcopy(baseline if request is None else request),
                          deepcopy(source_log if log is None else log)))
        case("exact-pair")
        case("after-merge", query(f, shift(f["merge"]["merged_at"], 1), 1))
        repeated = deepcopy(source_log)
        original = next(x for x in repeated if x["kind"] == "report" and x["payload"]["subject"] == f["subject"])
        repeated.append(observation("report", original["payload"], shift(t, 1)))
        case("reimport-identical", query(f, shift(t, 2), 1), repeated)
        case("before-publication", query(f, shift(t, -1), 1))
        case("published-before-import", query(f, t[:-1] + ".125000000Z", 1))
        changed = deepcopy(baseline)
        changed["subject"]["base"] = digest(["counterfactual", f["subject"]])[:40]
        case("changed-base", changed)
        foreign = deepcopy(baseline)
        foreign["context"] = deepcopy(other["context"])
        case("foreign-check-context", foreign)
        missing_cutoff = deepcopy(baseline)
        missing_cutoff.pop("as_of")
        case("missing-cutoff", missing_cutoff)
        case("stale", query(f, shift(t, 3601), 1))
        missing = deepcopy(source_log)
        index = next(i for i, x in enumerate(missing) if x["kind"] == "report" and x["payload"]["subject"] == f["subject"])
        payload = deepcopy(missing[index]["payload"])
        payload["data"]["observed_checks"].pop()
        missing[index] = observation("report", payload, missing[index]["observed_at"])
        case("missing-check", log=missing)
        conflicting = deepcopy(source_log)
        payload = deepcopy(original["payload"])
        payload["data"]["decision"] = "SIMULATED-CONFLICT"
        conflicting.append(observation("report", payload, original["observed_at"]))
        case("conflicting-reports", log=conflicting)
        for name, request, log in cases:
            rows.append(dict(repository=repository, scenario=name, profile_state=profile["id"],
                             evidence_scope="public-review-metadata-with-synthetic-import-and-variants",
                             query=request, result=compare_profile(log, request, profile["id"], catalog=catalog, lock=lock)))
    return rows


def matrix_report():
    rows = matrix()
    projects = []
    for repository in dict.fromkeys(row["repository"] for row in rows):
        group = [row for row in rows if row["repository"] == repository]
        ready = sum(row["result"]["metadata"] == "READY" for row in group)
        projects.append(dict(repository=repository, cases=len(group), ready=ready, hold=len(group) - ready))
    ready = sum(project["ready"] for project in projects)
    return dict(GATE, schema="urt-artifact-graph.profile-comparison-report/v1-proposal",
                evidence_scope="local-profile-proposal-and-public-review-fixtures",
                summary=dict(cases=len(rows), ready=ready, hold=len(rows) - ready, projects=projects),
                profiles_registered=False, validator_acceptance=False, results=rows)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--matrix", action="store_true", help="compare the bundled 22 fixtures")
    parser.add_argument("--json", action="store_true", help="print the matrix report as JSON")
    parser.add_argument("--compare", type=Path, help="Local JSON with log, query and profile_state")
    owner.arguments(parser)
    args = parser.parse_args(argv)
    try:
        options = owner.options(args, explicit_input=args.compare is not None)
        if args.compare is not None:
            require(not args.matrix, "ambiguous-profile-input")
            data = strict_load(owner.read_file(args.compare))
            digest(data)
            require(isinstance(data, dict) and set(data) == {"log", "query", "profile_state"},
                    "invalid-comparison")
            result = compare_profile(data["log"], data["query"], data["profile_state"], **options)
            print(json.dumps(result, indent=2, allow_nan=False))
            return 0 if result["metadata"] == "READY" else 2
        result = matrix_report()
    except (ProfileError, ValueError, KeyError, TypeError, OSError, RecursionError, OverflowError):
        print(json.dumps(dict(GATE, metadata="UNKNOWN/HOLD", reason="profile-bundle-unavailable")))
        return 2
    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False))
    else:
        for row in result["results"]:
            r = row["result"]
            print(row["repository"], row["scenario"], r["metadata"], r["reason"], "production=HOLD")
        print("cases={cases} READY={ready} HOLD={hold}".format(**result["summary"]))
        print("Declared public review context only. No registration, acceptance or dispatch.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
