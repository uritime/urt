# Integration Kit reports

The CoTutorial recipes of the Integration Kit only read a retained report. They do not run tests, build a registry or publish anything. This page describes the semantic check that the recipes need first.

| Role | Where it lives |
|---|---|
| Producer | Integration Kit 0.1.0, `tools/run.py`. It runs the suites and writes the report. |
| Report | `qualification.json`, `checks/`, `suites/`, `logs/` and the other evidence files |
| Semantic check | `urt_artifact_graph.qualification_readback` in this package |
| Recipe | `urt_artifact_graph/tutorials/integration-kit-v1/`. All ten recipes keep their original bytes. |

## Check a report

Supply the digest of `qualification.json` from a source other than the report directory:

```sh
PYTHONPATH=src python3 tools/check_qualification_readback.py \
  --directory REPORT --qualification-sha256 SHA256
```

`CONSISTENT` means that the pinned report, its evidence files, suite receipts, check records and recipe copies agree. The output keeps the original results, revisions and times. A `FAIL`, `NOT_RUN` or `PARTIAL` result in a consistent report stays as recorded.

`REJECTED` lists stable codes and returns no recorded results. Examples are `qualification-pin-mismatch`, `evidence-file-changed:NAME` and `gate-conflict:NAME`.

## Recipes

`urt_artifact_graph.recipes.load_recipes()` returns the bundled recipes by file name. It checks each file against `recipes.lock.json` and the Kit contract, and accepts only local read probes. The recipes keep their original identifiers, such as `urt-integration-kit-01-inventory`.

A recipe reads `checks/NAME.json` in the current directory. Use an installed CoTutorial CLI for the native check of all ten:

```sh
PYTHONPATH=src python3 tools/check_native_recipes.py \
  --directory REPORT --qualification-sha256 SHA256
```

The tool first runs the semantic check above. It then copies the check records and the bundled recipes to a temporary directory and calls `cotutorial verify` there, so the report stays unchanged. Without the CLI the native result is `NOT_RUN`. A zero exit code is not enough: the output must contain the same recipe, plan, eight steps and eight passed probes.

A passing probe only shows that the record is present, also when the record says `FAIL`, `NOT_RUN` or `PARTIAL`. The recorded results are printed next to the native results.

## Contract

`integration-kit-v1.json` holds the values that the original checker reads from the Kit directory: the input sources, the locked distributions and the digests of the harness files and recipes. The Kit itself is not needed. The Kit manifest has the digest `40fd50f957d9a16b496e7a7cf6675961a70d267be5e59e0883a2e705eddad01e`.

A later Kit needs its own contract file. Do not change this one, because old reports depend on it. A later Kit should call this module instead of keeping a second copy of the rules.

## Limits

- The result covers recorded bytes and their consistency. It does not identify the issuer.
- `05-cache` and `09-publication` stay `NOT_RUN`. `10-temporal-loop` is at most `PARTIAL`, because the real Validator was not part of it.
- `03-dependencies` records `pip check`. The Registry to URI2Flow compilation has its own report and suite.
- A report for revision `34db6645` says nothing about later sources.
- The existing [PR evidence recipe](pr-evidence.cotutorial.md) keeps its path, URN and digest.
- Production stays on `HOLD`.
