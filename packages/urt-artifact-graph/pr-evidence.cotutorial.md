# Reading pull request evidence

This tutorial only reads a precomputed Graph report in the current directory. Each check inspects a field in that report. A passing probe confirms the presence of the reported field. It cannot verify the producer, run the pull request, accept a change or prove deployment.

Use the generator and pins described in [EVIDENCE.md](EVIDENCE.md). Run the verifier in a clean directory containing only this exact recipe and the generated `pr-evidence.json`. The revision-specific reference is the SHA-256 of this Markdown file. The logical name is `urn:uritime:urt:artifact-graph:cotutorial:pr-evidence:v1`. The verifier operation is `proc://cotutorial/tutorial/verify/v1`.

```json
{
  "schema": "cotutorial.tutorial/v1",
  "id": "urt-artifact-graph-pr-evidence-v1",
  "title": "Read-only review of pull request evidence",
  "summary": "Check metadata and the hold on execution and acceptance.",
  "steps": [
    {
      "id": "report",
      "title": "Read the projected report",
      "actor": "machine",
      "kind": "read",
      "depends_on": [],
      "probe": {
        "type": "file_contains",
        "path": "pr-evidence.json",
        "text": "\"schema\"\\s*:\\s*\"urt-artifact-graph\\.event-projection/v1\"",
        "regex": true
      }
    },
    {
      "id": "binding",
      "title": "Read the input digest",
      "actor": "machine",
      "kind": "read",
      "depends_on": [
        "report"
      ],
      "probe": {
        "type": "file_contains",
        "path": "pr-evidence.json",
        "text": "\"input_sha256\"\\s*:\\s*\"[a-f0-9]{64}\"",
        "regex": true
      }
    },
    {
      "id": "recipe",
      "title": "Read the CoTutorial definition pin",
      "actor": "machine",
      "kind": "read",
      "depends_on": [
        "binding"
      ],
      "probe": {
        "type": "file_contains",
        "path": "pr-evidence.json",
        "text": "\"tutorial_sha256\"\\s*:\\s*\"[a-f0-9]{64}\"",
        "regex": true
      }
    },
    {
      "id": "log",
      "title": "Read the classified URTLog evidence digest",
      "actor": "machine",
      "kind": "read",
      "depends_on": [
        "recipe"
      ],
      "probe": {
        "type": "file_contains",
        "path": "pr-evidence.json",
        "text": "\"log_sha256\"\\s*:\\s*\"[a-f0-9]{64}\"",
        "regex": true
      }
    },
    {
      "id": "bus",
      "title": "Read the URI Bus view digest",
      "actor": "machine",
      "kind": "read",
      "depends_on": [
        "log"
      ],
      "probe": {
        "type": "file_contains",
        "path": "pr-evidence.json",
        "text": "\"view_digest\"\\s*:\\s*\"sha256:[a-f0-9]{64}\"",
        "regex": true
      }
    },
    {
      "id": "execution",
      "title": "Confirm execution is disabled",
      "actor": "machine",
      "kind": "read",
      "depends_on": [
        "bus"
      ],
      "probe": {
        "type": "file_contains",
        "path": "pr-evidence.json",
        "text": "\"execution_allowed\"\\s*:\\s*false",
        "regex": true
      }
    },
    {
      "id": "acceptance",
      "title": "Confirm acceptance is disabled",
      "actor": "machine",
      "kind": "read",
      "depends_on": [
        "execution"
      ],
      "probe": {
        "type": "file_contains",
        "path": "pr-evidence.json",
        "text": "\"acceptance_granted\"\\s*:\\s*false",
        "regex": true
      }
    },
    {
      "id": "gate",
      "title": "Confirm the production hold",
      "actor": "machine",
      "kind": "read",
      "depends_on": [
        "acceptance"
      ],
      "probe": {
        "type": "file_contains",
        "path": "pr-evidence.json",
        "text": "\"production_gate\"\\s*:\\s*\"HOLD\"",
        "regex": true
      }
    }
  ]
}
```
