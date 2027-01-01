# Owner profiles for GitHub pull requests

A consumer can keep its PR policy and observations outside the Graph package. Version 1 accepts a self-contained, byte-pinned JSON bundle. It does not fetch files, resolve an alias, read branch protection, sign a declaration or register a service. The owner distributes the expected SHA-256 through a separately trusted channel. Anyone can recompute a hash after changing a file. A hash alone cannot identify its publisher.

The scope is the existing eight-stage GitHub PR model. Bookings, device readings and payments need their own resource and execution records. They can reuse URT time without inventing a pull request.

The [cross-package precision tests](PRECISION-BOUNDARY.md) additionally use `uritime-urt 0.3.0`. The installed Graph CLI runs without the core library.

## Create a demonstration policy

Run in a new empty directory after installing the Graph wheel. All identifiers, revisions, checks and review data in this example are synthetic. Replace them with measured values in a real adapter. The last line prints the value to pin when preparing the policy.

```python
from hashlib import sha256
import json
from pathlib import Path
from urt_artifact_graph import profile_bundle as owner
from urt_artifact_graph.replay import observation

def write(name, data):
    raw = json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    with Path(name).open("xb") as stream:
        stream.write(raw)
    return raw

declaration = dict(
    kind="owner-declared-policy", profile_id="review", version=1,
    source_urn="urn:example:widgets:review-policy", revision="8"*40,
    repository="example/widgets", scope="scope://github.com/example/widgets",
    required_checks=["lint", "tests (3.12)"],
    policy=dict(id="quality", version=2, max_age_seconds=3600, sha256="d"*64),
)
doc = owner.build_bundle([declaration])
raw = write("owner.json", doc)
pin = sha256(raw).hexdigest()
row = doc["catalog"][0]
state, content = row["id"], row["content"]
subject = dict(repository="example/widgets", pr=23, base="a"*40, head="b"*40)
context = dict(correlation="pr:23:attempt:1", required_checks=content["required_checks"],
               required_checks_source=content["required_checks_source"])
query = dict(subject=subject, allowed_scopes=[content["scope"]], context=context,
             policy_sha256="d"*64, max_age_seconds=3600, as_of="2027-01-01T10:00:02Z")
review = dict(state="APPROVED", commit_id=subject["head"], submitted_at="2027-01-01T10:00:00Z",
              url="https://github.com/example/widgets/pull/23#pullrequestreview-111",
              observed_checks=["lint=PASS", "tests (3.12)=PASS"], superseded_checks=[])
event = observation("report", dict(subject=subject, context=context, data=review),
                    "2027-01-01T10:00:01Z")
write("comparison.json", dict(log=[event], query=query, profile_state=state))

# No runner or delivery receipts have been provided to this separate trace.
readings = dict(schema="urt-artifact-graph.diagnostic-trace/v1", id="widgets",
                subject=subject, as_of=query["as_of"], source_class="synthetic",
                binding=dict(tested_tree=None, policy_sha256="d"*64, environment_sha256=None),
                stages=[], sources=[])
trace = owner.bind_trace(readings, state, profile_bundle=raw, profile_sha256=pin)
write("trace.json", trace)
print(pin)
```

## Consume an approved pin

Set `PROFILE_SHA256` to the independently supplied hex digest. For this demonstration, use the value printed during preparation. Each invocation uses the same file and exact state. Keep the approved pin independent of the file at consumption time.

```sh
urt-profile --compare comparison.json --profile-bundle owner.json --profile-sha256 "$PROFILE_SHA256"
urt-diagnose --trace trace.json --profile-bundle owner.json --profile-sha256 "$PROFILE_SHA256"
urt-advise --trace trace.json --profile-bundle owner.json --profile-sha256 "$PROFILE_SHA256" --no-model
```

The comparison reports READY for the synthetic report alone. The empty trace yields UNKNOWN at the ticket stage. The advisor reproduces that diagnosis and records NOT_RUN. All three keep production on HOLD. A successful diagnostic process can still report gaps. Inspect `status`, `findings` and `first_gap`. An invalid bundle returns exit code 2. Only explicit comparison or trace inputs accept the file and pin pair. Running `urt-profile --matrix` exercises the original 22 public review fixtures.

For Python, use the same `profile_bundle=raw, profile_sha256=pin` keywords in `profiles.compare_profile(log, query, state, ...)`, `diagnostics.diagnose(trace, ...)` and `advisory.advise(trace, use_model=False, ...)`. An owner state without its pin cannot use a bundled historical policy. A mismatched policy prevents model invocation. The project profile and the separate model question profile have distinct identities.

## Data contract

- `build_bundle(declarations)` accepts 1–256 owner declarations and builds `catalog`, `lock` and `evidence` in `urt-artifact-graph.owner-profile-bundle/v1`. Files are UTF-8 JSON, at most 2,000,000 bytes. Keep trace inputs under the advisor's 131,072-byte limit including the state envelope. Duplicate JSON keys, extra bundle fields, duplicate versions and inconsistent pins fail validation.
- Each source contains the fields shown above. `revision` identifies the Git revision of the declaration source. `policy.sha256` is the measured digest of the policy artifact used by that consumer. The bundle preserves the owner's declared digest without fetching that artifact. The consumer must independently measure the active policy and supply it in `trace.binding.policy_sha256` and `query.policy_sha256`. The pinned evidence includes the exact checks, repository, scope, revision and age. It has provenance `owner-declared-policy`. It cannot claim `captured-public-review`.
- A logical URN contains the repository and profile ID. The exact state adds the positive integer version and canonical Graph content digest. Use a new version for a policy change. Retain prior pins and states. Changes to file formatting require a new file pin even if the state digest is unchanged. No global publication history is inferred from one file.
- The consumer maps its own PR records to a trace. Preserve the exact base, head, attempt ID, tested tree, environment, event time, observation time, result and source references. `bind_trace` copies observations and fills only the declared state, scope and age. It refuses to overwrite a conflicting header. Supply null for unknown bindings and leave absent events absent. It never substitutes the merge tree or turns a merge into an installation receipt.
- Check names form an exact, case-sensitive set. For comparison, pass the declaration's `required_checks_source` and the independently observed review context. Replaying a review requires a URL for that PR and a positive review ID. A READY result indicates consistency with the supplied report. It grants no validation, merge, retry or execution authority.
- `max_age_seconds` is a positive integer fixed by the profile. Both event and observation must be fresh. A duplicate import preserves the earliest observation. The replay engine selects candidates using an integer-hour bound. Graph applies the exact seconds bound before releasing a result. A policy or timestamp that cannot be represented in the existing projection suppresses the projection request. A cutoff that changes visible history when reduced to seconds also forces UNKNOWN/HOLD.

## Time and identity

Graph replay accepts UTC timestamps with up to 18 fractional digits. URT v1 in `uritime-urt 0.3.0` accepts up to six. `owner.urt_instant(value)` checks that boundary on a Graph timestamp. It preserves the input string and returns `EXACT` with the unchanged URT input, or `UNSUPPORTED_PRECISION` with a null URT input for 7–18 digits, including trailing zeros. Invalid Graph timestamps are rejected. There is no rounding, time conversion, automatic import or new dependency on the URT runtime.

Use the URT library to normalize a supported descriptor and create its reference. The Graph digest covers sorted JSON in its own contract. URT references use RFC 8785. Preserve both identities and the separate resource ID. A migration requires an explicit mapping and historical replay tests.
