"""Verify read-only PR evidence locally with the installed URTLog and URI Bus readers."""

import argparse
from hashlib import sha256
import json
from pathlib import Path

from urt_artifact_graph import diagnostics as dx
from urt_artifact_graph import event_projection as ep
from urt_artifact_graph.demo import fixed


def checked_readers():
    # The operator supplies trusted imports. Verify the projection contracts
    # before passing them any input. A PR body cannot select modules or hooks.
    from urtlog import ticket_evidence, evidence_metadata_bridge
    from uribus import evidence_view, reference_contract
    pins = {
        ticket_evidence: "e9fc9b64ce0713836e95972276769c301c49439cf647209f69a0fa2bda70d06e",
        evidence_metadata_bridge: "6bfb1592fbe189350e64c13fd1fd520e72291a834df4c6739a0a9dc1b222607d",
        evidence_view: "4d456d8fcd29a3f50b907050f62cda800a938ebed98ff4f5bc9f63dce7459503",
        reference_contract: "059461f4c2b14b457246a40f8dbef1591233ec733f344c3603d9925af34eaa1e",
    }
    for module, expected in pins.items():
        if sha256(fixed(Path(module.__file__))).hexdigest() != expected:
            raise ValueError("reader-pin")
    return ep.Readers(ticket_evidence.classify_evidence,
                      evidence_metadata_bridge.project_classified_evidence_to_metadata,
                      evidence_view.build_evidence_metadata_view)


def fixture():
    trace, = [c["trace"] for c in dx.load_cases() if c["id"] == "synthetic-complete"]
    return json.dumps(dict(schema=ep.REQUEST, ticket="ticket-000", related_tickets=[],
                           trace=trace), sort_keys=True, separators=(",", ":")).encode()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--example", action="store_true")
    source.add_argument("--input", type=Path)
    parser.add_argument("--sha256", help="Independently supplied digest for the exact input file")
    args = parser.parse_args()
    if (args.input is not None) != (args.sha256 is not None):
        parser.error("--input and --sha256 must be supplied together")
    try:
        recipe = Path(__file__).resolve().parents[1] / "pr-evidence.cotutorial.md"
        if sha256(fixed(recipe)).hexdigest() != ep.TUTORIAL_SHA:
            raise ValueError("tutorial-pin")
        if args.example:
            raw = fixture()
            expected = sha256(raw).hexdigest()
        else:
            if not args.input.is_file() or args.input.is_symlink():
                raise ValueError("input-file")
            with args.input.open("rb") as stream:
                raw = stream.read(dx.MAX_BYTES + 1)
            expected = args.sha256
        result = ep.project(raw, expected, checked_readers())
    except ImportError:
        result = ep.unavailable("optional-runtime-missing")
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        result = ep.unavailable("input-or-dependency-unavailable")
    print(json.dumps(result, sort_keys=True, allow_nan=False))
    return 0 if result["status"] == "PROJECTED" else 2


if __name__ == "__main__":
    raise SystemExit(main())
