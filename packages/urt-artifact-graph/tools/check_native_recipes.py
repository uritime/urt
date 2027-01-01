"""Run the bundled read-only recipes with an installed CoTutorial CLI against a checked report."""

import argparse
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

from urt_artifact_graph.qualification_readback import read_qualification
from urt_artifact_graph.recipes import check_native, load_recipes


def call(command, cwd, timeout=60):
    try:
        done = subprocess.run(command, cwd=cwd, capture_output=True, text=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return -1, ""
    return done.returncode, done.stdout


def native(directory, cli):
    """Work on copies. CoTutorial never receives the retained report directory."""
    with tempfile.TemporaryDirectory(prefix="urt recipes ") as temporary:
        root = Path(temporary)
        (root / "checks").mkdir()
        rows = []
        for name, raw in sorted(load_recipes().items()):
            check = name.replace(".cotutorial.md", ".json")
            (root / name).write_bytes(raw)
            (root / "checks" / check).write_bytes((directory / "checks" / check).read_bytes())
            code, output = call([cli, "verify", name, "--json"], root) if cli else (None, "")
            rows.append(dict(check_native(raw, returncode=code, output=output), recipe=name))
        version = call([cli, "--version"], root)[1].strip()[:200] if cli else None
    return dict(cli_version=version or None, recipes=rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", required=True, type=Path)
    parser.add_argument("--qualification-sha256", required=True)
    parser.add_argument("--cotutorial", default="cotutorial", help="installed CLI name or path")
    args = parser.parse_args()
    report = read_qualification(args.directory, qualification_sha256=args.qualification_sha256)
    statuses = set()
    if report["status"] == "CONSISTENT":
        report["native"] = native(args.directory, shutil.which(args.cotutorial))
        statuses = {row["status"] for row in report["native"]["recipes"]}
    report["native_status"] = next((state for state in ("FAIL", "NOT_RUN", "PASS") if state in statuses), "NOT_RUN")
    print(json.dumps(report, sort_keys=True))
    return 0 if report["native_status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
