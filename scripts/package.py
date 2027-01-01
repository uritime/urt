#!/usr/bin/env python3
"""Build the reviewable source + offline wheels bundle with a file manifest."""
from __future__ import annotations

import argparse
import hashlib
import json
import tomllib
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERSION = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
TOP = {"README.md", "LICENSE", "THIRD-PARTY-NOTICES.md", "CHANGELOG.md", "Makefile", "pyproject.toml", ".gitignore"}
DIRECTORIES = {"src", "tests", "examples", "docs", "evidence", "evidence-history", "scripts", "wheelhouse"}


def wheel_mismatches(wheel: Path, package: Path) -> list[str]:
    """List package files whose bytes differ between a wheel and its source directory."""
    with zipfile.ZipFile(wheel) as archive:
        built = {name.removeprefix(f"{package.name}/"): archive.read(name) for name in archive.namelist()
                 if name.startswith(f"{package.name}/") and not name.endswith("/")}
    source = {path.relative_to(package).as_posix(): path.read_bytes() for path in package.rglob("*")
              if path.is_file() and "__pycache__" not in path.parts}
    return sorted(name for name in built.keys() | source.keys() if built.get(name) != source.get(name))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT.parent / f"uritime-urt-{VERSION}.zip")
    args = parser.parse_args()
    files = []
    for path in ROOT.rglob("*"):
        relative = path.relative_to(ROOT)
        if not path.is_file() or path.is_symlink():
            continue
        if any(part == "__pycache__" or part.endswith(".egg-info") for part in relative.parts):
            continue
        if path.suffix in {".pyc", ".pyo", ".db", ".sqlite", ".sqlite3"} or path.name.endswith(("-wal", "-shm", "-journal")):
            continue
        if (len(relative.parts) == 1 and relative.name in TOP) or (len(relative.parts) > 1 and relative.parts[0] in DIRECTORIES):
            files.append(path)
    files.sort(key=lambda path: path.relative_to(ROOT).as_posix())
    required = [ROOT / "README.md", ROOT / "docs/SPEC.md", ROOT / "evidence/VALIDATION.md"]
    if any(not path.is_file() for path in required) or len(list((ROOT / "wheelhouse").glob("*.whl"))) != 3:
        raise SystemExit("Missing reviewed docs/evidence or the three offline runtime wheels")
    wheel = ROOT / "wheelhouse" / f"uritime_urt-{VERSION}-py3-none-any.whl"
    if not wheel.is_file():
        raise SystemExit(f"Missing the wheel of this version: {wheel.name}")
    if mismatches := wheel_mismatches(wheel, ROOT / "src" / "uritime_urt"):
        raise SystemExit(f"{wheel.name} does not match src/uritime_urt: {', '.join(mismatches)}")
    manifest = ROOT / "MANIFEST.sha256"
    manifest.write_text("".join(f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.relative_to(ROOT).as_posix()}\n" for path in files), encoding="utf-8")
    files.append(manifest)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(args.output, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for path in files:
            info = zipfile.ZipInfo(f"uritime-urt-{VERSION}/" + path.relative_to(ROOT).as_posix(), date_time=(2026, 11, 18, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o100644 << 16
            archive.writestr(info, path.read_bytes())
    result = {"archive": str(args.output.resolve()), "files": len(files), "bytes": args.output.stat().st_size,
              "sha256": hashlib.sha256(args.output.read_bytes()).hexdigest()}
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
