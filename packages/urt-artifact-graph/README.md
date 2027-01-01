# URT Artifact Graph 0.5.0

A deterministic impact planner and read-only URT history replay, with an optional local language adapter. Python 3.11 or newer; no third-party runtime dependencies. The full laboratory includes CoTutorial recipes, pinned upstream modules and a reproducible offline qualification runner.

## Installed package

```sh
urt-replay
urt-replay --examples
urt-profile --matrix
urt-assist --offline-demo
python3 -B -m urt_artifact_graph.fixture
```

The offline assistant example exercises the boundary with a fixed synthetic selection. It does not contact a model or measure model quality.

For an already configured local Ollama server and caller-owned D1 tag:

```sh
urt-assist --model d1:2b \
  --text 'Show the historical state of the scenario' \
  --scenario-urn urn:demo:urt-artifact-graph:scenario:pf801:s02 \
  --as-of 2027-01-02T00:00:01Z
```

The server must run with cloud features disabled (`OLLAMA_NO_CLOUD=1`). The adapter accepts literal loopback endpoints, checks exact model identity, and rejects declared remote/cloud model metadata. A loopback connection and a digest reported by a server are not proof of where inference ran. No model is downloaded and no fallback provider is selected.

The model may select `urt`, `validate`, `run` or `abstain`. Here `run` means evaluating an existing historical scenario offline. URN, as-of time and expected SHA-256 are separate caller inputs; the existing deterministic evaluator validates them. Invalid output, a missing model or an incomplete response produces HOLD without retry. A timed-out request may have reached the server; attempted and confirmed response states remain distinct.

`urt-assist --benchmark /path/to/assistant_cases.json` measures real model responses on an explicitly supplied labeled corpus. The full ZIP includes 24 PL/EN/DE cases. The benchmark reports completion, exact model metadata, false accepts and timings; an incomplete run never reports full accuracy. The source distribution places the corpus beside the exported tests; it is not installed as wheel package data.

## Versioned project profiles

The new profile boundary compares the caller-selected immutable profile state with captured review context for CoTutorial and semcod/planfile. Required checks, project scope and source of requirements are versioned and pinned. Missing, changed or ambiguous profiles produce HOLD. These are local proposal profiles derived from declared public review metadata; they are not current branch protection rules or execution authorization.

The comparison reuses the existing replay. The 22-case matrix contains 11 scenarios per project, with three READY metadata views and eight UNKNOWN/HOLD results each. Production remains HOLD for every case. Full-precision event and observation times remain authoritative; a projection that would change the selected history by truncating seconds is withheld.

The full laboratory checks two distinct pinned URI grammars: POA processUri and test-poa coverage URIs. Candidate URIs remain unregistered and migration is disabled. Optional schema checks use an installed Draft 2020-12 validator and are excluded from runtime dependencies.

## Artifact and history semantics

A logical URN identifies a resource; a versioned URN binds its content. A URL locates its source. Event and observation time remain independent. The planner identifies affected tests and explains reuse or a hold. Unknown effects remain in the history. No retries occur. Demo namespaces and procedure URIs are local examples. The evaluator does not dispatch procedures.

Replay retains the previously captured public metadata for [Planfile #801](https://github.com/semcod/planfile/pull/801#pullrequestreview-6580342207) and [CoTutorial #458](https://github.com/cotutorial/cotutorial/pull/458#pullrequestreview-6582471405). Arrival times and changed-base cases are synthetic. READY describes metadata only. Tested production trees, runner identity and independent acceptance remain unverified.

## Full laboratory and exported sources

In the full ZIP, follow `START.md` and run `python3 -BS tools/qualify_offline.py`. `reports/qualification.json` distinguishes current local PASS from model inference, isolated Docker and native CoTutorial CLI that were not run. Reports from earlier releases are historical evidence. The separately reported 95-test Docker variant has a different archive hash and has not been reproduced from its unavailable original sources. The CoTutorial smoke check uses an unmodified pinned upstream Markdown parser; it does not replace the native CLI or Rust kernel.

In the exported public source tree run:

```sh
PYTHONPATH=src python3 -BS -m unittest discover -s tests
```

The wheel and public source export exclude private qualification inputs, vendored laboratory modules and reports. All result paths retain `production_gate=HOLD`; model output never grants execution or acceptance.
