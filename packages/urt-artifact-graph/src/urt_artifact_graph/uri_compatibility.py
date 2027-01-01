"""Compare the three historical operations with two URI grammars and two readers.

The caller supplies trusted local validators and readers. No handler is invoked.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from typing import Callable

from . import demo
from .profiles import GATE
from .replay import digest

APP = "urt-artifact-graph"
REPOSITORY = "uritime/urt"
MODULE = "packages/urt-artifact-graph/src/urt_artifact_graph/implementations/scenario.py"
AUTHORITY = "catalog_only_no_execution_grant"
FORMS = ("legacy", "poa", "test-poa")
GUARDS = dict(GATE, registered=False, live_resolution="NOT_RUN", migration_enabled=False,
              auto_import=False, end_to_end_verified=False)
SCHEMA = "urt-artifact-graph.uri-comparison/v1"


@dataclass(frozen=True)
class Readers:
    poa: Callable
    test_poa: Callable
    registry: Callable
    uriprocess: Callable
    compare: Callable


def _inputs():
    if demo.sources() != demo.PINS:
        raise ValueError("fixture-pin-mismatch")
    operations = demo.strict_load(demo.fixed(demo.HERE / "registry.json"))["operations"]
    contracts = demo.strict_load(demo.fixed(demo.HERE / "contracts.json"))["$defs"]
    return operations, contracts


def _manifest(operation, contracts, uri):
    name = operation["handler"]
    row = dict(id=name, name=name, uri=uri, effects=["pure"],
               runtimeRef=f"{MODULE}:{name}",
               inputSchema=contracts[name + "Input"], outputSchema=contracts[name + "Output"])
    return dict(schema="wellmanifest.dockuri/manifest/v1", app=APP,
                repository=REPOSITORY, authority=AUTHORITY,
                grants_execution_authority=False, operations=[row])


def _catalog_only(report):
    return (report["authority"] == AUTHORITY
            and report["grants_execution_authority"] is False
            and report["auto_import"] is False
            and report["end_to_end_verified"] is False
            and report["production_gate"] == "HOLD")


def _same_binding(entry, operation, expected):
    name, uri = expected["id"], expected["uri"]
    urns = operation["urns"]
    return (
        entry["status"] == "RESOLVED"
        and entry["logical_name"] == operation["id"] == operation["name"] == name
        and entry["entry_id"] == operation["qualified_name"] == f"{APP}:{name}"
        and operation["app"] == APP
        and entry["repository"] == operation["repository"] == REPOSITORY
        and entry["entry_uri"] == entry["process_urn"] == operation["uri"] == uri
        and entry["runtime_ref"] == operation["runtimeRef"] == expected["runtimeRef"]
        and entry["effects"] == operation["effects"] == ["pure"]
        and entry["logic_urn"] == urns["logic_urn"] == f"urn:wellmanifest:logic:{APP}:{name}:v1"
        and entry["schema_urn"] == urns["input_schema_urn"] == f"urn:wellmanifest:schema:{APP}:{name}:input:v1"
        and entry["output_schema_urn"] == urns["output_schema_urn"] == f"urn:wellmanifest:schema:{APP}:{name}:output:v1"
    )


def compare_manifest(readers, manifest):
    """Check individual results too. Parity alone can include a rejected operation."""
    (expected,) = manifest["operations"]
    name, uri = expected["id"], expected["uri"]
    reg = readers.registry([deepcopy(manifest)], required_operations=[name],
                           allow_partial_gaps=False, strict_effects=True)
    urp = readers.uriprocess([deepcopy(manifest)], required_logical_names=[name])
    pair = readers.compare(deepcopy(reg), deepcopy(urp))
    valid = (
        reg["schema"] == "wellmanifest.registry/cross-repo-resolution/v1alpha1"
        and reg["status"] == "COMPLETE" and _catalog_only(reg)
        and reg["conflicts"] == [] and reg["namespace_mode"] == "bare"
        and reg["applied_aliases"] == {} and reg["unused_aliases"] == []
        and type(reg["adapted_manifest_count"]) is int and reg["adapted_manifest_count"] == 1
        and digest(reg["counts"]) == digest(dict(resolved=1, gaps=0, conflicts=0, invalid=0, deduped_bindings=0))
        and urp["schema"] == "wellmanifest.uriprocess/registry-resolution/v1"
        and urp["status"] == "PASS" and urp["valid"] is True
        and urp["authority"] is urp["auto_import"] is urp["execution_allowed"] is False
        and urp["acceptance_granted"] is False and urp["production_gate"] == "HOLD"
        and type(urp["manifest_count"]) is type(urp["operation_count"]) is int
        and urp["manifest_count"] == urp["operation_count"] == 1 and urp["resolved_aliases"] == {}
        and urp["findings"] in ((), []) and urp["logical_name_collisions"] == {}
        and urp["unresolved_logical_names"] == urp["gaps"] == []
        and pair["schema"] == "wellmanifest.registry/resolver-parity-report/v1alpha1"
        and pair["status"] == "PARITY_PASS" and _catalog_only(pair)
        and pair["matched_uris"] == [uri]
        and all(pair[key] == [] for key in ("registry_only_uris", "uriprocess_only_uris",
                                            "urn_mismatches", "effect_mismatches",
                                            "collision_policy_diff", "disambiguated_collisions",
                                            "authority_findings"))
        and pair["gap_parity"] == dict(matched=[], registry_only=[], uriprocess_only=[])
        and len(reg["results"]) == len(urp["operations"]) == 1
        and urp["by_uri"] == {uri: urp["operations"][0]}
        and urp["by_logical_name"] == {name: urp["operations"][0]}
        and urp["by_qualified_name"] == {f"{APP}:{name}": urp["operations"][0]}
        and _same_binding(reg["results"][0], urp["operations"][0], expected)
    )
    if not valid:
        raise ValueError("resolver-disagreement")
    return dict(manifest_sha256=digest(manifest), registry_sha256=digest(reg),
                uriprocess_sha256=digest(urp), comparison_sha256=digest(pair))


def unavailable(reason):
    return dict(schema=SCHEMA, status="UNKNOWN", reason=reason, rows=[], **GUARDS)


def compare_profiles(readers: Readers):
    """Report only a complete comparison of the fixed, local fixture at these pins."""
    try:
        operations, contracts = _inputs()
        rows = []
        for operation in operations:
            name = operation["handler"]
            uris = (operation["uri"], f"proc://{APP}/scenario/query/{name}",
                    f"proc://{APP}/query/scenario/{name}/v1")
            for form, uri in zip(FORMS, uris, strict=True):
                poa = readers.poa(uri)
                test_poa = readers.test_poa(uri)
                if type(poa) is not bool or type(test_poa) is not bool:
                    raise ValueError("schema-result")
                evidence = compare_manifest(readers, _manifest(operation, contracts, uri))
                rows.append(dict(operation=name, form=form, uri=uri, original=uris[0],
                                 poa=poa, test_poa=test_poa, evidence=evidence))
    except Exception:
        # A partial comparison cannot certify the remaining operations. Do not
        # echo exception text from optional third-party readers.
        return unavailable("incomplete-comparison")
    common = [row["uri"] for row in rows if row["poa"] and row["test_poa"]]
    return dict(schema=SCHEMA, status="COMMON_FORMS" if common else "INCOMPATIBLE",
                registry_sha256=demo.PINS["registry"], common_uris=common, rows=rows,
                **GUARDS)
