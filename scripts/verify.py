#!/usr/bin/env python3
"""Run URT tests and record whether the optional real Store scope was selected."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import sys
import time
import tomllib
import unittest

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--autodo-source", type=Path,
                        help="Explicit reviewed local Autodo checkout; no inference is started")
    parser.add_argument("--output-dir", type=Path, default=ROOT / "evidence")
    args = parser.parse_args()
    if args.autodo_source:
        source = args.autodo_source.resolve()
        if not (source / "src/subactor_autonomy/store.py").is_file():
            parser.error("--autodo-source is not an Autodo source project")
        os.environ["AUTODO_SOURCE"] = str(source)
    source = os.environ.get("AUTODO_SOURCE")
    sys.path.insert(0, str(ROOT / "src"))
    args.output_dir.mkdir(parents=True, exist_ok=True)
    suite = unittest.defaultTestLoader.discover(str(ROOT / "tests"))
    started = time.monotonic()
    with (args.output_dir / "tests.txt").open("w", encoding="utf-8") as stream:
        result = unittest.TextTestRunner(stream=stream, verbosity=2).run(suite)
    report = {
        "schema": "urt.validation/v2",
        "version": tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"],
        "created_at": datetime.now(timezone.utc).isoformat(),
        "python": platform.python_version(), "tests_run": result.testsRun,
        "passed": result.testsRun - len(result.failures) - len(result.errors) - len(result.skipped),
        "failures": len(result.failures), "errors": len(result.errors), "skipped": len(result.skipped),
        "skip_reasons": [{"test": str(test), "reason": reason} for test, reason in result.skipped],
        "duration_seconds": round(time.monotonic() - started, 3), "successful": result.wasSuccessful(),
        "real_autodo_store": bool(source), "model_inference": False, "external_effects": False,
        "source_sha256": {p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                          for p in sorted((ROOT / "src").rglob("*.py"))},
        "autodo_store_sha256": (hashlib.sha256((Path(source) / "src/subactor_autonomy/store.py").read_bytes()).hexdigest()
                                if source else None),
    }
    (args.output_dir / "validation.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                                                     encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
