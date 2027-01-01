"""Immutable, offline PR policy declarations supplied by a consumer."""
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import re

from .demo import strict_load
from .replay import context_key, digest, instant

SCHEMA = "urt-artifact-graph.owner-profile-bundle/v1"
AUTHORITY = "owner-declared-policy"
PREFIX = "urn:urt-artifact-graph:owner-profile:"
MAX_BYTES = 2_000_000


class BundleError(ValueError):
    """Stable failure code. Do not copy policy contents or paths into diagnostics."""


def _check(test, reason="invalid-profile-bundle"):
    if not test:
        raise BundleError(reason)


def _matches(pattern, text):
    return isinstance(text, str) and re.fullmatch(pattern, text) is not None


def _declaration(source):
    _check(isinstance(source, dict) and set(source) == {
        "kind", "source_urn", "revision", "profile_id", "version", "repository",
        "scope", "required_checks", "policy",
    })
    _check(source["kind"] == AUTHORITY, "invalid-owner-provenance")
    _check(_matches(r"urn:[a-z0-9][a-z0-9-]{0,31}:[A-Za-z0-9._:-]{1,256}", source["source_urn"])
           and _matches(r"[0-9a-f]{40}", source["revision"]), "invalid-owner-source")
    repo = source["repository"]
    _check(_matches(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_.-]{1,100}", repo)
           and repo.split("/")[1] not in {".", ".."}
           and source["scope"] == "scope://github.com/" + repo, "invalid-owner-scope")
    for value in (source, source["policy"]):
        _check(isinstance(value, dict) and type(value.get("version")) is int
               and 1 <= value["version"] <= 2**31 - 1, "invalid-owner-version")
    policy = source["policy"]
    _check(set(policy) == {"id", "version", "max_age_seconds", "sha256"}
           and _matches(r"[a-z0-9][a-z0-9._-]{0,127}", policy["id"])
           and _matches(r"[0-9a-f]{64}", policy["sha256"])
           and type(policy["max_age_seconds"]) is int
           and 1 <= policy["max_age_seconds"] <= 315_576_000, "invalid-owner-policy")
    name = source["profile_id"]
    _check(_matches(r"[a-z0-9][a-z0-9-]{0,63}", name), "invalid-owner-profile-id")
    checks = source["required_checks"]
    _check(isinstance(checks, list) and 1 <= len(checks) <= 256
           and all(isinstance(s, str) and s == s.strip() and s.isprintable()
                   and 0 < len(s) <= 256 for s in checks) and len(set(checks)) == len(checks),
           "invalid-owner-checks")
    source_hash = digest(source)
    origin = "urn:urt-artifact-graph:owner-declaration:sha256:" + source_hash
    context_key(dict(required_checks=checks, required_checks_source=origin, correlation="shape"))
    logical = PREFIX + repo.replace("/", ":") + ":" + name
    content = dict(logical_urn=logical, profile_id=name, version=source["version"],
                   repository=repo, scope=source["scope"], policy=deepcopy(policy),
                   authority=AUTHORITY, required_checks=list(checks), required_checks_source=origin,
                   source=dict(kind=AUTHORITY, urn=source["source_urn"],
                               revision=source["revision"], sha256=source_hash))
    value = digest(content)
    state = logical + ":v:" + str(content["version"]) + ":sha256:" + value
    return dict(id=state, sha256=value, content=content)


def build_bundle(declarations):
    """Produce a JSON document. The owner pins its exact bytes separately."""
    _check(isinstance(declarations, list) and 1 <= len(declarations) <= 256)
    profiles, pins, seen = [], [], set()
    for source in declarations:
        row = _declaration(source)
        c = row["content"]
        key = (c["logical_urn"].lower(), c["version"])
        _check(key not in seen, "ambiguous-owner-revision")
        seen.add(key)
        profiles.append(row)
        pins.append(dict(state_urn=row["id"], content_sha256=row["sha256"],
                         source_sha256=c["source"]["sha256"]))
    return dict(schema=SCHEMA, catalog=profiles, lock=pins, evidence=deepcopy(declarations))


def load_bundle(raw, expected_sha256):
    """Reconstruct every relation from evidence before exposing any profile."""
    _check(isinstance(raw, bytes) and 0 < len(raw) <= MAX_BYTES
           and _matches(r"[0-9a-f]{64}", expected_sha256), "profile-bundle-pin-required")
    _check(sha256(raw).hexdigest() == expected_sha256, "profile-bundle-pin-mismatch")
    try:
        doc = strict_load(raw.decode("utf-8"))
        _check(isinstance(doc, dict) and doc.get("schema") == SCHEMA, "profile-bundle-schema")
        expected = build_bundle(doc.get("evidence"))
        # Ordinary Python equality would allow true to substitute for 1 in the lock or catalog.
        _check(digest(doc) == digest(expected), "profile-bundle-content-mismatch")
        return {row["id"]: row for row in expected["catalog"]}
    except BundleError:
        raise
    except (ValueError, KeyError, TypeError, RecursionError, OverflowError):
        raise BundleError("invalid-profile-bundle") from None


def resolve(state, profile_bundle, profile_sha256):
    rows = load_bundle(profile_bundle, profile_sha256)
    _check(isinstance(state, str) and state in rows, "unknown-owner-profile-state")
    return rows[state]


def trace_profile(trace, profile_bundle, profile_sha256):
    row = resolve(trace.get("profile_state"), profile_bundle, profile_sha256)
    c = row["content"]
    _check(trace["subject"]["repository"] == c["repository"], "cross-project-profile")
    _check(trace.get("scope") == c["scope"], "profile-scope-mismatch")
    _check(trace["binding"]["policy_sha256"] is not None, "profile-policy-unavailable")
    _check(trace["binding"]["policy_sha256"] == c["policy"]["sha256"], "profile-policy-mismatch")
    _check(type(trace.get("max_age_seconds")) is int
           and trace["max_age_seconds"] == c["policy"]["max_age_seconds"], "profile-age-mismatch")
    return row


def bind_trace(readings, state, *, profile_bundle, profile_sha256):
    """Add only owner policy metadata to an existing PR trace. Preserve gaps and receipts."""
    _check(isinstance(readings, dict) and isinstance(readings.get("subject"), dict)
           and isinstance(readings.get("binding"), dict), "invalid-owner-readings")
    trace = deepcopy(readings)
    content = resolve(state, profile_bundle, profile_sha256)["content"]
    _check(trace["subject"].get("repository") == content["repository"], "cross-project-profile")
    for field, value in (("scope", content["scope"]), ("profile_state", state),
                         ("max_age_seconds", content["policy"]["max_age_seconds"])):
        _check(field not in trace or type(trace[field]) is type(value) and trace[field] == value,
               "profile-input-conflict")
        trace[field] = value
    return trace


def urt_instant(value):
    """Check URT v1 input precision without creating a descriptor or changing Graph identity."""
    instant(value)
    fraction = value[:-1].partition(".")[2]
    compatible = len(fraction) <= 6
    return dict(source=value, fractional_digits=len(fraction),
                status="EXACT" if compatible else "UNSUPPORTED_PRECISION",
                urt_input=value if compatible else None)


def read_file(path):
    _check(path.is_file() and not path.is_symlink() and not path.parent.is_symlink()
           and 0 < path.stat().st_size <= MAX_BYTES, "invalid-local-profile-input")
    with path.open("rb") as stream:
        raw = stream.read(MAX_BYTES + 1)
    _check(0 < len(raw) <= MAX_BYTES, "invalid-local-profile-input")
    return raw


def arguments(parser):
    parser.add_argument("--profile-bundle", type=Path, help="Local owner PR policy bundle")
    parser.add_argument("--profile-sha256", help="Expected SHA-256 of exact bundle bytes")


def options(args, *, explicit_input):
    if args.profile_bundle is None and args.profile_sha256 is None:
        return {}
    _check(explicit_input and args.profile_bundle is not None and args.profile_sha256 is not None,
           "profile-bundle-pin-required")
    return dict(profile_bundle=read_file(args.profile_bundle), profile_sha256=args.profile_sha256)
