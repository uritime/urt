# URT Artifact Graph 0.7 development

Read-only diagnostics for missing evidence before a merge, deterministic artifact replay, and optional native advisory decisions. Python 3.11 or newer. The core has no third-party runtime dependencies; real D1 inference uses an explicitly installed, pinned SubLLM contract.

The repository location supplied by the owner is **`uritime/urt`, `packages/urt-artifact-graph`**. The development package has its own version. The [0.6.0 source](https://github.com/uritime/urt/tree/399bacf0e0ccf336a2e371182b22b7c32b16124c/packages/urt-artifact-graph) and [upgrade instructions](UPGRADE-0.6.0.md) remain available for reproducing that release.

[Registry identity checks](REGISTRY.md) consume an explicitly pinned export through Wellmanifest Registry and the existing discovery runtime. They do not register an operation, contact an endpoint or authorize execution.

[Owner profiles](PROJECT-PROFILES.md) let a consumer bring a pinned PR policy to Graph. The guide includes an executable example and the precision boundary between Graph and URT v1.

[Integration Kit reports](TUTORIALS.md) can be checked for changed bytes and contradictory claims without the Kit directory.

[Process URI compatibility](URI-COMPATIBILITY.md) and [PR evidence projection](EVIDENCE.md) document separate read-only integration checks. Their source tools live in this repository. A passing fixture does not establish live registration or production readiness.

## Installed commands

```sh
urt-diagnose --cases --json
urt-advise --offline-demo
urt-advise --benchmark --no-model
urt-profile --matrix
urt-replay --examples
urt-assist --offline-demo
```

The diagnostic report follows eight stages: ticket, queue, decision, runner, checks, Validator, merge and receipt. It identifies the first evidence gap, exact subject/context discrepancies and the limits of each conclusion. No observation means UNKNOWN. Explicit evidence that a step was not run means NOT_RUN. All outputs retain production HOLD.

The case corpus combines separately identified synthetic traces, retrieved public PR metadata and owner-reported deployment observations. Merge metadata is not installation evidence. A measured interval requires both relevant timestamps; an unexplained interval is not attributed to a runner or Validator without evidence.

## Native D1 and advisory boundaries

The D1 path uses the existing **SubLLM `decisions.decide`** contract: `/v1/systemone`, named questions and typed answers. It does not route D1 through Chat API or choose a fallback model. The real runtime must match the pinned SubLLM source contract and have the requested local model. Missing runtime or model remains HOLD/NOT_RUN.

The advisor consumes the same deterministic diagnostic input and uses a versioned question catalog. Its envelope records the input SHA, question profile, model metadata, sources, limitations and URT timestamps. Confidence is advisory; the initial threshold is an explicit policy proposal, not calibrated proof. Model output never grants merge, changes policy or turns a failed check into PASS.

`urt-advise --benchmark --no-model` evaluates the deterministic side on the diagnostic corpus and records the model side as NOT_RUN with null accuracy. A real benchmark is a separate explicit invocation without `--no-model`. Offline examples and mock transport tests are not model-quality measurements.

The legacy `urt-assist` command still accepts separate caller-supplied URN, `as_of` and expected content SHA. Its D1 selection uses the native decision path; generic Chat API tests use an explicitly different model tag. A model selects an operation or abstains; the existing pinned evaluator checks arguments and produces the read-only result.

## Profiles, replay and standards

CoTutorial and Planfile profiles preserve their declared public review context, exact version/state and source. Their 22-case matrix retains six READY metadata results and sixteen UNKNOWN/HOLD results, with production HOLD in every case. The replay core preserves independent event and observation times and full source precision. A lower-precision projection that changes the selected evidence is withheld.

The full laboratory checks pinned POA, Test-POA, Scope and URIProcess schemas. Expected acceptance/rejection vectors can pass while overall Wellmanifest conformance remains INCOMPLETE. Candidate URIs remain unregistered and no migration is assumed. The schemas and proposal documents are not independent acceptance.

## Qualification and repository integration

The following command applies to the separate 0.6.0 laboratory archive. It cannot qualify changed development sources.

```sh
python3 -BS tools/qualify_offline.py --include-standards --include-release
```

The optional flags require already installed `jsonschema`, `pip`, `setuptools` and `wheel`. The laboratory includes an eight-stage integration CoTutorial, the pinned upstream Markdown parser, separate native-run status, source binding and historical reports. Owner-reported native CoTutorial/Autodo results for 0.5.0 are kept distinct from local 0.6.0 evidence.

The offline Graph commands need only the Python standard library. The full suite also checks the [precision boundary](PRECISION-BOUNDARY.md) with `uritime-urt 0.3.0`. From the package directory, use Python 3.11+ with that wheel and its dependencies installed in the active environment.

```sh
PYTHONPATH=src python3 -B -m unittest discover -s tests
```

Inside the monorepo you can use the sibling core sources with the root development dependencies installed. Run this from `packages/urt-artifact-graph`.

```sh
PYTHONPATH=src:../../src python3 -B -m unittest discover -s tests
```

From the monorepo root, keep the existing repository test-discovery configuration. Do not replace root `pyproject.toml`, `pytest.ini`, workflows, Validator rules or the root URT version with files from this package.

The 0.6.0 update bundle in that archive contains only public-export changes under `packages/urt-artifact-graph`, with exact before/after hashes and batches of at most 15 files. It first compares the complete 0.5.0 export. A partial first publication or unexpected local change stops application. The tool does not commit, push or merge.
