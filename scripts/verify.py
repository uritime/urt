#!/usr/bin/env python3
"""Run the URT test suite or compare installed core files with a pinned wheel offline."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
from email.parser import BytesHeaderParser
import hashlib
import io
import json
import os
from pathlib import Path
import platform
import re
import stat
import sys
import time
import tomllib
import unittest
from urllib.parse import urlsplit
import zipfile
import zlib

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = "uritime_urt"
SHA256 = re.compile(r"[0-9a-f]{64}")
DISTRIBUTION = re.compile(r"uritime[-_.]+urt(?:-.*)?\.(?:dist|egg)-info", re.I)


def _regular(path: Path) -> Path:
    if path.is_symlink() or not path.is_file():
        raise ValueError("expected regular file")
    return path


def _directory(path: Path) -> Path:
    if ".." in path.parts:
        raise ValueError("parent traversal")
    path = path.absolute()
    for parent in (*reversed(path.parents), path):
        if parent.is_symlink() or not parent.is_dir():
            raise ValueError("expected directory")
    return path


def _payload(directory: Path, *, bytecode: bool = True) -> dict[str, str]:
    """Inventory a stable tree, including data files. Never follow a link."""
    directory = _directory(directory)
    pending = [directory]
    files = {}
    while pending:
        for path in pending.pop().iterdir():
            if path.is_symlink():
                raise ValueError("unexpected link")
            if path.is_dir():
                pending.append(path)
                continue
            with _regular(path).open("rb") as stream:
                if (bytecode and path.parent.name == "__pycache__" and path.suffix == ".pyc"
                        and len(path.name.split(".")) >= 3):
                    continue
                files[path.relative_to(directory).as_posix()] = hashlib.file_digest(stream, "sha256").hexdigest()
    return files


def _wheel_files(raw: bytes, dist: str, version: str) -> tuple[dict, dict]:
    """The core wheel contains just the package and its static distribution files."""
    package, metadata = {}, {}
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        for member in archive.infolist():
            name = member.orig_filename
            top, _, relative = name.partition("/")
            if (top not in (PACKAGE, dist) or "\\" in name or "\x00" in name
                    or any(part in ("", ".", "..") for part in relative.split("/"))
                    or stat.S_IFMT(member.external_attr >> 16) not in (0, stat.S_IFREG)):
                raise ValueError("unexpected wheel member")
            files = package if top == PACKAGE else metadata
            if relative in files:
                raise ValueError("duplicate wheel member")
            files[relative] = hashlib.sha256(archive.read(member)).hexdigest()
        if "__init__.py" not in package or not {"METADATA", "WHEEL", "RECORD"} <= metadata.keys():
            raise ValueError("incomplete core wheel")
        headers = BytesHeaderParser().parsebytes(archive.read(dist + "/METADATA"))
        if headers.get_all("Name") != ["uritime-urt"] or headers.get_all("Version") != [version]:
            raise ValueError("unexpected distribution identity")
    del metadata["RECORD"]  # pip regenerates RECORD at installation.
    return package, metadata


def _unique_pairs(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate field")
    return result


def _invalid_constant(_):
    raise ValueError("invalid JSON number")


def _archive_digest(path: Path) -> str:
    """Check PEP 610 archive evidence locally. Never resolve the recorded URL."""
    record = json.loads(_regular(path).read_text(encoding="utf-8"),
                        object_pairs_hook=_unique_pairs, parse_constant=_invalid_constant)
    if not isinstance(record, dict) or {"dir_info", "vcs_info"} & record.keys():
        raise ValueError("expected archive installation")
    url = record.get("url")
    if not isinstance(url, str) or not url or any(c.isspace() or ord(c) < 32 for c in url):
        raise ValueError("missing origin")
    origin = urlsplit(url)
    if (not origin.scheme or not origin.path.startswith("/")
            or (origin.scheme != "file" and not origin.hostname)):
        raise ValueError("invalid origin")
    info = record.get("archive_info")
    if not isinstance(info, dict):
        raise ValueError("missing archive evidence")
    hashes = info.get("hashes")
    legacy = info.get("hash")
    if "hashes" in info:
        if (not isinstance(hashes, dict) or not isinstance(hashes.get("sha256"), str)
                or any(k.lower() != k or not isinstance(v, str) for k, v in hashes.items())):
            raise ValueError("missing SHA-256")
        digest = hashes["sha256"]
    elif isinstance(legacy, str):
        digest = legacy.removeprefix("sha256=")
    else:
        raise ValueError("missing digest")
    if not SHA256.fullmatch(digest) or ("hash" in info and legacy != "sha256=" + digest):
        raise ValueError("invalid or conflicting archive evidence")
    return digest


def _compare(read, expected):
    try:
        actual = read()
    except (OSError, ValueError, RecursionError):
        return "UNKNOWN"
    return "MATCH" if actual == expected else "MISMATCH"


def check_installed(site: Path, pin: str, *, root: Path = ROOT) -> dict:
    """Compare a stable, explicitly supplied installation with an independently pinned wheel."""
    checks = dict.fromkeys(("wheel_pin", "source", "installed", "metadata", "installer_archive"), "UNKNOWN")

    def report():
        status = "MISMATCH" if "MISMATCH" in checks.values() else (
            "UNKNOWN" if "UNKNOWN" in checks.values() else "MATCH")
        return {"schema": "urt.installed-core/v1", "status": status, **checks}

    if not SHA256.fullmatch(pin):
        return report()
    try:
        version = tomllib.loads(_regular(root / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
        if not isinstance(version, str) or not re.fullmatch(r"[a-zA-Z0-9._+]+", version):
            return report()
        dist = f"{PACKAGE}-{version}.dist-info"
        wheel = _directory(root / "wheelhouse") / f"{PACKAGE}-{version}-py3-none-any.whl"
        raw = _regular(wheel).read_bytes()
        if hashlib.sha256(raw).hexdigest() != pin:
            checks["wheel_pin"] = "MISMATCH"
            return report()
        checks["wheel_pin"] = "MATCH"
        package, metadata = _wheel_files(raw, dist, version)
        checks["source"] = _compare(lambda: _payload(root / "src" / PACKAGE), package)
        site = _directory(site)
        checks["installed"] = _compare(lambda: _payload(site / PACKAGE), package)
        if [p.name for p in site.iterdir() if DISTRIBUTION.fullmatch(p.name)] != [dist]:
            return report()
        info = _directory(site / dist)
        checks["installer_archive"] = _compare(lambda: _archive_digest(info / "direct_url.json"), pin)
        installed = _payload(info, bytecode=False)
        if "METADATA" not in installed:
            return report()
        for generated in ("RECORD", "INSTALLER", "REQUESTED", "direct_url.json"):
            installed.pop(generated, None)
        checks["metadata"] = "MATCH" if installed == metadata else "MISMATCH"
    except (OSError, ValueError, TypeError, KeyError, zipfile.BadZipFile, RuntimeError, EOFError, zlib.error):
        return report()
    return report()


class _CheckParser(argparse.ArgumentParser):
    def error(self, message):
        # argparse normally echoes untrusted values, including private paths.
        super().error("invalid options, see --help")


def main():
    # Preserve the test runner's normal argument diagnostics outside the offline check.
    checking = any(arg.startswith(("--check", "--wheel")) for arg in sys.argv[1:])
    parser_type = _CheckParser if checking else argparse.ArgumentParser
    parser = parser_type(description=__doc__, allow_abbrev=False)
    parser.add_argument("--autodo-source", type=Path,
                        help="Explicit reviewed local Autodo checkout; no inference is started")
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--check-installed", action="append", metavar="SITE_PACKAGES",
                        help="Compare installed core files and installer evidence offline, without writing a report")
    parser.add_argument("--wheel-sha256", action="append", metavar="HEX",
                        help="Independent lowercase SHA-256 pin for the repository core wheel")
    args = parser.parse_args()
    if args.check_installed or args.wheel_sha256:
        if (len(args.check_installed or []) != 1 or len(args.wheel_sha256 or []) != 1
                or not args.check_installed[0] or args.output_dir or args.autodo_source):
            parser.error("supply exactly one installation and pin, without test options")
        report = check_installed(Path(args.check_installed[0]), args.wheel_sha256[0])
        print(json.dumps(report, sort_keys=True))
        return 0 if report["status"] == "MATCH" else 1
    args.output_dir = args.output_dir or ROOT / "evidence"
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
