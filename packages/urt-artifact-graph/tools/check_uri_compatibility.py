"""Run the URI comparison with pinned, separately supplied local dependencies."""

from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys

from urt_artifact_graph.demo import strict_load
from urt_artifact_graph.replay import digest
from urt_artifact_graph.uri_compatibility import Readers, compare_profiles, unavailable

# Revisions name the reviewed sources. The corresponding bytes are verified
# even when the caller uses a source export without a Git directory.
PINS = {
    "poa": ("3b6d650e70c99cf09e88d82b1327a0e1eb482010",
            "9222fbe9aded60df6d3c0b39b7a4a89b8ad627f122349e909fdfba44047669ab"),
    "test-poa": ("a44de1ab3858c6be49c9ffd697eedf1530bc0f0d",
                 "260e616aaaea14769cb9991c2053182eaf925fd6a01a572b5ff3c2c1a8dd3ce4"),
    "registry": ("a5cfec736f2a488af89913850cb56588621a62d5",
                 "abfc99fe56bb0c57f0dcc92ba2b98190530259f18061517c8c8c4fa37bac0bdd"),
    "uriprocess": ("26e9cedc4b7e133cab4661dab26e0b2aefd0142c",
                   "de3a35a9c8fa59cde7b3f8200a32e8bfd912b918aa92b61fa44e932fe0762ec9"),
}


def read(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError("expected-regular-file")
    with path.open("rb") as stream:
        raw = stream.read(1_048_577)
    if len(raw) > 1_048_576:
        raise ValueError("input-too-large")
    return raw


def validate_field(path, standard, fields):
    from jsonschema import Draft202012Validator
    raw = read(path)
    if sha256(raw).hexdigest() != PINS[standard][1]:
        raise ValueError("schema-pin")
    field = strict_load(raw)
    for key in fields:
        field = field[key]
    # Both pinned fields are standalone string constraints without references.
    Draft202012Validator.check_schema(field)
    return Draft202012Validator(field).is_valid


def check_modules(standard, package, names):
    files = {}
    for name in names:
        key = package if name == "__init__" else f"{package}.{name}"
        file = Path(sys.modules[key].__file__)
        if file.name != name + ".py":
            raise ValueError("reader-path")
        files[file.name] = sha256(read(file)).hexdigest()
    if digest(files) != PINS[standard][1]:
        raise ValueError("reader-pin")


def readers(poa, test_poa):
    # Only use trusted imports. Neither the schema nor its directory supplies
    # a search path, an entry point or executable code.
    from wellmanifest_registry import cross_repo
    from operations import registry_resolver
    check_modules("registry", "wellmanifest_registry",
                  ("__init__", "parser", "adapters", "runtime", "cross_repo"))
    check_modules("uriprocess", "operations",
                  ("registry_resolver", "urn_binding", "uri_contract", "urp_io"))
    return Readers(
        validate_field(poa, "poa", ("$defs", "processUri")),
        validate_field(test_poa, "test-poa",
                       ("properties", "coverage", "properties", "matrix", "items", "properties", "uri")),
        cross_repo.resolve_dockuri_manifests_via_registry,
        registry_resolver.resolve_registry_manifests,
        cross_repo.compare_resolver_outputs,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--poa", required=True, type=Path)
    parser.add_argument("--test-poa", required=True, type=Path)
    args = parser.parse_args()
    try:
        local = readers(args.poa, args.test_poa)
    except ImportError:
        report = unavailable("optional-reader-missing")
    except (OSError, KeyError, ValueError, TypeError, AttributeError):
        report = unavailable("reader-or-schema-pin-mismatch")
    else:
        report = compare_profiles(local)
        report["source_pins"] = {key: dict(revision=rev, sha256=value)
                                 for key, (rev, value) in PINS.items()}
    print(json.dumps(report, sort_keys=True, allow_nan=False))
    return 2 if report["status"] == "UNKNOWN" else 0


if __name__ == "__main__":
    raise SystemExit(main())
