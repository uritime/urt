"""Fixed read-only evaluator for three local examples. No dynamic loading."""
import re
from copy import deepcopy
from ..replay import digest, instant, replay

ROOT = "urn:demo:urt-artifact-graph:scenario:"
OP = "proc://urt-artifact-graph/scenario/"
OPS = ("validate", "urt", "run")
CONTRACT = "https://demo.invalid/contracts.json#/$defs/"
PREFIX = "urn:demo:urt-artifact-graph:"
HEX = r"[0-9a-f]{64}"
LOGICAL = re.escape(ROOT) + r"(?:pf801|ct458):s[0-9]{2}"
FROZEN = LOGICAL + r":v:[1-9][0-9]*:sha256:" + HEX
NAMES = {
    "before-publication": "s01", "published-before-import": "s02",
    "exact-pair": "s03", "counterfactual-base": "s04", "after-merge": "s05"
}
SUBJECTS = {("semcod/planfile", 801): "pf801", ("cotutorial/cotutorial", 458): "ct458"}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def one(items, reason):
    require(len(items) == 1, reason)
    return items[0]


def unique(ids, reason):
    require(len(ids) == len(set(ids)), reason)


def urn_from_v1(repo, number, name):
    """Explicit, case-sensitive historical aliases scoped by repository and PR."""
    project = SUBJECTS.get((repo, number))
    require(project and name in NAMES, "unknown-or-unscoped-alias")
    return ROOT + project + ":" + NAMES[name]


def revision(logical, version, query, event_at, observed_at):
    # These three fields alone define the canonical scenario content.
    content = dict(scenario_urn=logical, version=version, query=deepcopy(query))
    sha = digest(content)
    return dict(id=f"{logical}:v:{version}:sha256:{sha}", sha256=sha, content=content,
                urt=dict(event_at=event_at, observed_at=observed_at, source="synthetic-catalog"))


def migrate(old):
    """Original results are not trusted. Recompute from the public facts."""
    out = []
    for row in old:
        q = row["query"]
        s = q["subject"]
        logical = urn_from_v1(s["repository"], s["pr"], row["scenario"])
        require("id" not in row, "mixed-identities")
        v = revision(logical, 1, q, "2027-01-02T00:00:00.000000001Z",
                     "2027-01-02T00:00:00.100000001Z")
        out.append(dict(id=logical, slug=row["scenario"], versions=[v]))
    unique([r["id"] for r in out], "duplicate-scenario")
    return out


def select(rows, ref, cutoff):
    at = instant(cutoff)
    require(re.fullmatch(LOGICAL, ref) or re.fullmatch(FROZEN, ref), "invalid-urn")
    unique([r["id"] for r in rows], "duplicate-scenario")
    logical = ref.split(":v:")[0]
    row = one([r for r in rows if r["id"] == logical], "unknown-scenario")
    versions = row["versions"]
    unique([v["id"] for v in versions], "duplicate-state")
    unique([v["content"]["version"] for v in versions], "duplicate-version")
    known = []
    for v in versions:
        c, t = v["content"], v["urt"]
        number = c["version"]
        require(type(number) is int and number > 0 and c["scenario_urn"] == logical,
                "invalid-version-binding")
        require(re.fullmatch(HEX, v["sha256"]) and
                v["id"] == f"{logical}:v:{number}:sha256:" + v["sha256"], "invalid-state-binding")
        start, seen = instant(t["event_at"]), instant(t["observed_at"])
        require(start <= seen, "inverted-catalog-clock")
        if seen <= at and (ref == logical or ref == v["id"]):
            known.append(v)
    require(known, "no-visible-version")
    latest = max(instant(v["urt"]["event_at"]) for v in known)
    return one([v for v in known if instant(v["urt"]["event_at"]) == latest], "ambiguous-version")


def validate(v, args, log):
    expected = args["expected_sha256"]
    require(re.fullmatch(HEX, expected), "invalid-expected-sha")
    actual = digest(v["content"])
    return dict(status="MATCH" if actual == expected == v["sha256"] else "MISMATCH",
                actual_sha256=actual, expected_sha256=expected)


def urt(v, args, log):
    history = replay(log, v["content"]["query"]).get("visible_history", [])
    return dict(status="KNOWN", urt=deepcopy(v["urt"]), evidence_history=history,
                evidence_as_of=v["content"]["query"]["as_of"])


def run(v, args, log):
    # Historical query, never a workflow invocation.
    return dict(status="EVALUATED-OFFLINE", result=replay(log, v["content"]["query"]))


HANDLERS = {OP + "validate": validate, OP + "urt": urt, OP + "run": run}


def route(registry, uri, blobs):
    require(uri in HANDLERS, "unknown-operation")
    routes, artifacts = registry["operations"], registry["implementations"]
    unique([r["uri"] for r in routes], "ambiguous-operation")
    r = one([r for r in routes if r["uri"] == uri], "unregistered-operation")
    action = uri.rsplit("/", 1)[1]
    require(r["handler"] == action and r["policy"] == "fixture-only"
            and r["input_contract"] == CONTRACT + action + "Input"
            and r["output_contract"] == CONTRACT + action + "Output", "contract-or-policy")
    for field in ("artifact_urn", "state_urn"):
        unique([a[field] for a in artifacts], "ambiguous-artifact")
    unique([(a["repository"], a["revision"], a["path"]) for a in artifacts], "ambiguous-path")
    a = one([a for a in artifacts if a["state_urn"] == r["implementation_urn"]], "unresolved-implementation")
    require(a["artifact_urn"] == PREFIX+"implementation:python"
            and a["language"] == "python" and a["profile"] == "python-native-v1"
            and a["visibility"] == "fixture-only"
            and a["path"] == "implementations/scenario.py"
            and a["repository"] == "demo/urt-artifact-graph"
            and a["revision"] == "fixture-3.0.0", "locator-or-profile")
    # blobs contains digests read using fixed literal paths by demo.py.
    require(a["sha256"] == blobs["python"] and a["state_urn"] ==
            a["artifact_urn"] + ":v:2:sha256:" + blobs["python"], "artifact-sha")
    matches = [op for op in a["contracts"] if op["uri"] == uri]
    require(matches == [dict(uri=uri, input_contract=r["input_contract"],
                             output_contract=r["output_contract"])], "artifact-contract")
    runtimes = registry["runtime_manifests"]
    unique([m["id"] for m in runtimes], "ambiguous-runtime")
    runtime = one([m for m in runtimes if m["id"] == a["runtime_manifest_urn"]], "unknown-runtime")
    require(runtime["id"] == PREFIX+"runtime:python:sha256:"+digest(runtime["content"])
            and runtime["content"] == dict(language="python", minimum="3.11", dependencies="stdlib"),
            "runtime-mismatch")
    return HANDLERS[uri]


def evaluate(registry, rows, request, log, blobs):
    out = dict(execution_allowed=False, production_gate="HOLD", acceptance_granted=False,
               dispatched=False, retry=False)
    try:
        require(set(request) == {"uri","input"}, "bad-request")
        uri, args = request["uri"], request["input"]
        handler = route(registry, uri, blobs)
        fields = {"scenario_urn","urt"}
        if handler is validate:
            fields.add("expected_sha256")
        require(set(args) == fields and set(args["urt"]) == {"as_of"}, "input-schema")
        ref = args["scenario_urn"]
        require(handler is urt or re.fullmatch(FROZEN, ref), "immutable-state-required")
        v = select(rows, ref, args["urt"]["as_of"])
        if handler is not validate:
            require(v["sha256"] == digest(v["content"]), "content-sha-mismatch")
        response = handler(v, args, log)
        return dict(out, state_urn=v["id"], scenario_urn=v["content"]["scenario_urn"], **response)
    except ValueError as exc:
        # Never echo arbitrary data from invalid dates or JSON.
        msg = str(exc)
        reason = msg if re.fullmatch("[a-z-]{3,48}", msg) else "invalid-input"
    except (TypeError, KeyError, IndexError, AttributeError, OverflowError):
        reason = "invalid-input"
    return dict(out, status="UNKNOWN", reason=reason)
