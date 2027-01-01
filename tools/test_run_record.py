#!/usr/bin/env python3
"""Run the existing core and Graph unittest suites, or verify a local record.

Run from the repository root with Node, jsonschema and the project dependencies.
This covers the two documented unittest commands. The separate repository-wide
pytest job also runs the pytest functions in tests, tools and models.
Use a fresh ignored output path. Supply the same reviewed Autodo checkout
for both operations to include the optional Store tests.

    python -B tools/test_run_record.py run --output .subactor/recovery/run.json --autodo-source ../autodo
    python -B tools/test_run_record.py check .subactor/recovery/run.json --autodo-source ../autodo

The checksum detects changes to a saved record. Keep the printed digest
separately and pass --expect-sha256 to check for replacement as well.
A local observation never grants independent acceptance.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
from hashlib import sha256
from importlib.metadata import version
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import tomllib

ROOT = Path(__file__).resolve().parents[1]
GRAPH = ROOT / "packages" / "urt-artifact-graph"
SUITES = {"core": ROOT, "graph": GRAPH}
SCHEMA = "uritime.urt/test-run/v1"


def encode(value):
    return (json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n").encode()


def now():
    return datetime.now(timezone.utc).isoformat()


def git(root, *args):
    return subprocess.check_output(
        ["git", "--no-optional-locks", "-C", root, *args], stderr=subprocess.DEVNULL, timeout=30
    )


def source(root, *paths):
    """Bind the checkout and actual bytes, including locally modified inputs."""
    commit = git(root, "rev-parse", "--verify", "HEAD").decode("ascii").strip()
    if not re.fullmatch(r"[a-f0-9]{40}(?:[a-f0-9]{24})?", commit):
        raise ValueError("invalid revision")
    dirty = git(root, "status", "--porcelain=v1", "--untracked-files=normal")
    names = git(root, "ls-files", "-z", "--", *paths).split(b"\0")
    digest = sha256()
    for name in sorted(filter(None, names)):
        path = root / os.fsdecode(name)
        if path.is_symlink() or not path.is_file():
            raise ValueError("unavailable input")
        digest.update(name + b"\0" + sha256(path.read_bytes()).digest())
    if not any(names):
        raise ValueError("empty input set")
    return {"commit": commit, "state": "modified" if dirty else "clean", "inputs_sha256": digest.hexdigest()}


def binding(autodo):
    inputs = {"urt": source(ROOT)}
    if autodo is not None:
        if not (autodo / "src/subactor_autonomy/store.py").is_file():
            raise ValueError("unavailable Store")
        inputs["autodo"] = source(autodo, "src", "pyproject.toml")
    versions = {name: version(name) for name in ("tzdata", "rfc8785", "jsonschema")}
    for name, root in (("uritime-urt", ROOT), ("urt-artifact-graph", GRAPH)):
        project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]
        if project["name"] != name:
            raise ValueError("unexpected project")
        versions[name] = project["version"]
    versions["node"] = subprocess.check_output(
        ["node", "--version"], stderr=subprocess.DEVNULL, timeout=10, text=True
    ).strip()
    if not all(re.fullmatch(r"v?[0-9]+(?:\.[0-9]+)*(?:\.?(?:dev|rc|a|b)[0-9]+)?", v) for v in versions.values()):
        raise ValueError("unrecognized dependency version")
    return {"sources": inputs, "python": platform.python_version(),
            "implementation": platform.python_implementation(), "dependencies": versions}


def collect():
    """Called in a fresh interpreter per suite. Never serialize test messages."""
    from contextlib import redirect_stdout
    import io
    import unittest

    with redirect_stdout(sys.stderr):
        suite = unittest.defaultTestLoader.discover("tests")
        result = unittest.TextTestRunner(stream=io.StringIO()).run(suite)
    failed = len(result.failures) + len(result.errors) + len(result.unexpectedSuccesses)
    skipped = len(result.skipped) + len(result.expectedFailures)
    counts = dict(run=result.testsRun, passed=result.testsRun - failed - skipped, failed=failed, skipped=skipped)
    print(json.dumps(counts))
    return 0 if result.wasSuccessful() else 1


def run_suite(name, autodo):
    root = SUITES[name]
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(map(str, (root / "src", ROOT / "src"))))
    env.pop("AUTODO_SOURCE", None)
    if autodo is not None and name == "core":
        env["AUTODO_SOURCE"] = str(autodo.resolve())
    proc = subprocess.run(
        [sys.executable, "-B", str(Path(__file__).resolve()), "_collect"],
        cwd=root, env=env, capture_output=True, timeout=900,
    )
    if proc.returncode < 0:
        return 128 - proc.returncode, None
    try:
        counts = json.loads(proc.stdout)
    except (ValueError, RecursionError):
        counts = None
    return proc.returncode, counts if complete(counts) else None


def complete(counts):
    return (type(counts) is dict and counts.keys() == {"run", "passed", "failed", "skipped"}
            and all(type(n) is int and n >= 0 for n in counts.values())
            and counts["run"] > 0 and counts["run"] == counts["passed"] + counts["failed"] + counts["skipped"])


def outcome(record):
    if record["exit_code"] in (130, 143):
        return "INTERRUPTED"
    counts = record["suites"]
    if record["exit_code"]:
        return "FAILED"
    if type(counts) is not dict or counts.keys() != SUITES.keys() or not all(complete(c) for c in counts.values()):
        return "INCOMPLETE"
    if any(c["failed"] for c in counts.values()):
        return "FAILED"
    if not record["unchanged"] or any(s["state"] != "clean" for s in record["sources"].values()):
        return "UNBOUND"
    return "INCOMPLETE" if any(c["skipped"] for c in counts.values()) else "PASS"


def run(autodo=None):
    before = binding(autodo)
    suites = {}
    code = 0
    start = now()
    try:
        for name in SUITES:
            rc, suites[name] = run_suite(name, autodo)
            if rc >= 128:
                code = rc
                break
            code = code or rc
    except KeyboardInterrupt:
        code = 130
    except subprocess.TimeoutExpired:
        code = 124
    record = dict(schema=SCHEMA, **before, suites=suites, started_at=start, ended_at=now(),
                  exit_code=code, unchanged=before == binding(autodo), acceptance=False, production="HOLD")
    record["outcome"] = outcome(record)
    record["sha256"] = sha256(encode(record)).hexdigest()
    return record


def check(raw, autodo=None, expected=None):
    try:
        record = json.loads(raw)
        if not isinstance(record, dict) or raw != encode(record):
            return False
    except (ValueError, RecursionError):
        return False
    saved = record.pop("sha256", None)
    if saved != sha256(encode(record)).hexdigest() or (expected is not None and saved != expected):
        return False
    current = binding(autodo)
    fields = {"schema", "suites", "started_at", "ended_at", "exit_code", "unchanged",
              "acceptance", "production", "outcome"}
    if record.keys() != fields | current.keys() or any(record[k] != v for k, v in current.items()):
        return False
    try:
        start, end = (datetime.fromisoformat(record[k]) for k in ("started_at", "ended_at"))
    except (ValueError, TypeError):
        return False
    return (record["schema"] == SCHEMA and record["acceptance"] is False and record["production"] == "HOLD"
            and start.tzinfo == end.tzinfo == timezone.utc and start <= end
            and record["unchanged"] is True and type(record["exit_code"]) is int
            and record["outcome"] == "PASS" and outcome(record) == "PASS")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="action", required=True)
    create = commands.add_parser("run")
    create.add_argument("--output", type=Path, required=True)
    verify = commands.add_parser("check")
    verify.add_argument("record", type=Path)
    verify.add_argument("--expect-sha256")
    for command in (create, verify):
        command.add_argument("--autodo-source", type=Path)
    args = parser.parse_args()
    try:
        if args.action == "check":
            ok = check(args.record.read_bytes(), args.autodo_source, args.expect_sha256)
            print("VERIFIED" if ok else "REJECTED")
            return 0 if ok else 1
        if args.output.exists() or args.output.is_symlink():
            raise FileExistsError
        record = run(args.autodo_source)
        with args.output.open("xb") as stream:
            stream.write(encode(record))
        print(record["outcome"], record["sha256"])
        return record["exit_code"] or (0 if record["outcome"] == "PASS" else 2)
    except (OSError, ValueError, KeyError, TypeError, ImportError, subprocess.SubprocessError):
        print("Cannot establish a complete test record.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(collect() if sys.argv[1:] == ["_collect"] else main())
