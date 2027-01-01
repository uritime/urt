# Projecting a pull request observation

Use this source probe to compare a pinned local trace with URTLog and URI Bus. It calls URTLog's classifier and metadata bridge, then builds an in-memory URI Bus view. No journal entry, subscription, network call, approval, retry or deployment occurs. A generated `urtlog://event/…` reference identifies this projection. It does not assert that a live store contains the event.

## Run the example offline

Provide trusted local Python sources for [URTLog](https://github.com/uritime/urtlog/tree/3e4f11ba38341eb6ac3466de12d3537b55e708d6) and [URI Bus](https://github.com/uritime/uribus/tree/3cf02e9e964bce6a049826583c7bf1e00064b2bb). The probe checks the source hashes for both projection modules and their ticket and reference contracts. It also checks the SHA-256 of the companion recipe. Set `URTLOG` and `URIBUS` to those checkouts and start in this package directory. Choose an empty output directory outside the sources.

```sh
export PYTHONPATH="$PWD/src:$URTLOG/src:$URIBUS/src"
python3 -BSP tools/check_event_projection.py --example > "$OUT/pr-evidence.json"
```

The synthetic example has eight visible observations. The command exits with 0 for a structurally valid projection, including one with gaps. It exits with 2 for an unavailable projection. Read `first_gap`, `missing_bindings` and `stages` before drawing conclusions. A projection always retains production HOLD.

Run the optional [CoTutorial recipe](pr-evidence.cotutorial.md) with an installed CoTutorial CLI. Copy only this exact, reviewed recipe to the output directory using its original filename. Do not copy code or commands from a pull request.

```sh
(cd "$OUT" && cotutorial verify pr-evidence.cotutorial.md --json)
```

The tutorial inspects the report. Graph performs the verification of inputs, digests and reader results. A tutorial reference in the report identifies the analysis procedure. It carries no assertion that the historical producer ran the recipe.

## Read an existing trace

Wrap one `urt-artifact-graph.diagnostic-trace/v1` document in an object with exactly four fields.

| Field | Value |
|---|---|
| `schema` | `urt-artifact-graph.event-request/v1` |
| `ticket` | A Planfile ID or the repository's governed ticket, such as `PLF-44629` or `ticket-048` |
| `related_tickets` | An array of unique objects with `repository` and `ticket`. A related issue is never the owner of the PR observation. |
| `trace` | The original diagnostic trace, including an explicit attempt identifier for correlation, subject, bindings, times, evidence references and sources |

Obtain the expected SHA-256 of the exact request bytes independently. Supply a redacted regular UTF-8 file of at most 2,000,000 bytes. Keep it outside the repository. No input field selects an execution path.

```sh
python3 -BSP tools/check_event_projection.py \
  --input "$REQUEST" --sha256 "$EXPECTED_SHA256" > "$OUT/pr-evidence.json"
```

The library interface is `event_projection.project(raw, expected_sha256, readers)`. Inject trusted functions for `urtlog.ticket_evidence.classify_evidence`, `urtlog.evidence_metadata_bridge.project_classified_evidence_to_metadata` and `uribus.evidence_view.build_evidence_metadata_view`. The two optional packages are unnecessary for the rest of Graph.

## Evidence and time boundaries

1. The existing diagnostic engine chooses the visible record for each stage at the cutoff. It retains the earliest observation of a reimport. A missing or conflicting record cannot become a positive event. Incomplete bindings are listed separately from the diagnostic stage sequence.
2. The context digest binds the repository, PR, base, head, ticket, correlation ID, tested tree, environment, policy, selected profile and recipe. Each observation binds its own exact timestamps, event ID hash, row and source hashes. A replay digest is distinct from a URT time reference.
3. Event time and observation time remain separate. Graph preserves up to 18 fractional digits. URTLog gets integer `at_us` only when exact. The metadata view can carry only a whole-second `observed_at`. A fractional observation stays in Graph, with `bus_observed_at` set to null and a missing-capability marker at the bridge. The bus never recomputes freshness on a rounded timestamp.
4. The record is classified as an observation. Neither a green check nor a merge counts as completed work. Graph verifies every returned reference, digest, scope and authority field. The independent Validator and the actual delivery system remain responsible for their own receipts.

## Historical limit

For [Planfile #814](https://github.com/semcod/planfile/pull/814) the local readback supplied a check completion and a later owner merge. The observation time was recorded separately. The check lacked the tested tree and environment digest. Its OneDev profile digest cannot fill the project policy field. PLF-007 and PLF-17344 are related queue entries. The later service measurement belongs to a different build. The historical review of 103 PR bodies supplied aggregate counts only. No individual events can be derived from those totals.
