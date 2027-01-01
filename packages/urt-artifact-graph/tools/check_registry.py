"""Verify an explicit local export using independently installed Registry readers."""

import argparse
import json
from pathlib import Path

from urt_artifact_graph.registry_adapter import read_identity


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", required=True, type=Path)
    parser.add_argument("--pin-sha256", required=True)
    parser.add_argument("--as-of", required=True)
    args = parser.parse_args()
    # The operator supplies these modules on a trusted import path. Never add
    # the export directory or any module reference from a binding to sys.path.
    try:
        from wellmanifest_registry import load_projection
        from pinned_bindings import discover_pinned_bindings
    except ImportError:
        from urt_artifact_graph.profiles import GATE

        report = dict(GATE, status="UNKNOWN", reason="runtime-unavailable", registration="UNKNOWN")
    else:
        report = read_identity(args.directory, pin_sha256=args.pin_sha256, as_of=args.as_of,
                               load_projection=load_projection, discover=discover_pinned_bindings)
    print(json.dumps(report, sort_keys=True))
    return 0 if report["status"] == "METADATA_VERIFIED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
