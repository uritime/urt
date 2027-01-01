"""Check a retained Integration Kit report against an independently supplied digest."""

import argparse
import json
from pathlib import Path

from urt_artifact_graph.qualification_readback import read_qualification


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", required=True, type=Path)
    parser.add_argument("--qualification-sha256", required=True)
    args = parser.parse_args()
    report = read_qualification(args.directory, qualification_sha256=args.qualification_sha256)
    print(json.dumps(report, sort_keys=True))
    return 0 if report["status"] == "CONSISTENT" else 1


if __name__ == "__main__":
    raise SystemExit(main())
