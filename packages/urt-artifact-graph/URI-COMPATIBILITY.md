# Can the three fixture operations share a process URI?

**Keep the current addresses.** At the four revisions below, none of the nine tested forms satisfies both field schemas. Both local readers resolve the nine in-memory probes. Resolving a probe does not register it or qualify a live endpoint.

| Operation | Current fixture | POA candidate | Test-POA candidate |
|---|---|---|---|
| validate | `scenario/validate` | `scenario/query/validate` | `query/scenario/validate/v1` |
| urt | `scenario/urt` | `scenario/query/urt` | `query/scenario/urt/v1` |
| run | `scenario/run` | `scenario/query/run` | `query/scenario/run/v1` |
| POA `processUri` | rejected | accepted | rejected |
| Test-POA `coverage.matrix[].uri` | rejected | rejected | accepted |

All cells in the first three rows use the prefix `proc://urt-artifact-graph/`. The fixture evaluates local data. In this experiment even `run` is a pure query. A command with external effects requires its own contract.

The [POA field](https://github.com/wellmanifest/poa/blob/3b6d650e70c99cf09e88d82b1327a0e1eb482010/standard/poa-process.schema.v1.json) ends in a mode and an operation. The [Test-POA field](https://github.com/wellmanifest/test-poa/blob/a44de1ab3858c6be49c9ffd697eedf1530bc0f0d/standard/test-poa.schema.v1.json) puts the mode before the domain and requires a version suffix. A string such as `query/scenario/query/v1` can match both patterns while losing the operation name. The table compares addresses for the same operation. It makes no claim that the regular expressions are disjoint.

## Reproduce the comparison offline

Use Python 3.11 or newer with `jsonschema` and trusted source exports of [Registry](https://github.com/wellmanifest/registry/tree/a5cfec736f2a488af89913850cb56588621a62d5) and [URIProcess](https://github.com/wellmanifest/uriprocess/tree/26e9cedc4b7e133cab4661dab26e0b2aefd0142c). Set `WM_ROOT` to the directory containing the four checkouts at the linked revisions. Run from this package directory. The Python import paths must already be trusted. The probe checks the two field schemas and the bytes of the reader modules to detect version drift. It never imports handlers named in a manifest.

```sh
PYTHONPATH="$PWD/src:$WM_ROOT/registry/src:$WM_ROOT/uriprocess" \
  python3 -BP tools/check_uri_compatibility.py \
    --poa "$WM_ROOT/poa/standard/poa-process.schema.v1.json" \
    --test-poa "$WM_ROOT/test-poa/standard/test-poa.schema.v1.json"
```

Each one-operation DockURI probe pairs the packaged handler reference with the pinned fixture input and output definitions. The probe supplies no endpoint. It compares both resolutions and their official parity report, including repository, logical ID, effects, runtime reference and the three URNs. A positive parity report alone can accompany a failed URIProcess result. Both readers must independently accept the exact entry.

Exit code 0 means the comparison ran. `INCOMPATIBLE` describes the current result. Missing readers, drift, unsafe results or partial evidence produce `UNKNOWN` and exit code 2. A future `COMMON_FORMS` would only identify candidates for review. Production remains on HOLD in every case.

## Conditions for a change

Keep the old URI in replay and preserve its original digest. Record any future mapping by operation, schema version and exact digest. The standards owners need to agree on a single interpretation of mode, domain, operation and version. Recheck both schema fields and readers at the same revisions, verify a registered endpoint independently, and obtain independent acceptance before migration.
