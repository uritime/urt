"""Resolver replies are synthetic. The source probe runs the actual standards."""

from copy import deepcopy
from dataclasses import replace
import unittest
from unittest.mock import patch

from urt_artifact_graph import uri_compatibility as uri


def catalog():
    return dict(authority=uri.AUTHORITY, grants_execution_authority=False,
                end_to_end_verified=False, production_gate="HOLD", auto_import=False)


def registry(manifests, *, required_operations, strict_effects, allow_partial_gaps):
    (doc,) = manifests
    (op,) = doc["operations"]
    name, app = op["id"], doc["app"]
    if (required_operations != [name] or allow_partial_gaps or not strict_effects
            or doc["grants_execution_authority"] or op["effects"] != ["pure"]):
        raise ValueError("unexpected-request")
    entry = dict(status="RESOLVED", logical_name=name, entry_id=f"{app}:{name}",
                 repository=doc["repository"], effects=op["effects"],
                 entry_uri=op["uri"], process_urn=op["uri"], runtime_ref=op["runtimeRef"],
                 logic_urn=f"urn:wellmanifest:logic:{app}:{name}:v1",
                 schema_urn=f"urn:wellmanifest:schema:{app}:{name}:input:v1",
                 output_schema_urn=f"urn:wellmanifest:schema:{app}:{name}:output:v1")
    return dict(schema="wellmanifest.registry/cross-repo-resolution/v1alpha1",
                status="COMPLETE", namespace_mode="bare", applied_aliases={}, unused_aliases=[],
                results=[entry], conflicts=[], adapted_manifest_count=1,
                counts=dict(resolved=1, invalid=0, gaps=0, conflicts=0, deduped_bindings=0),
                **catalog())


def uriprocess(manifests, *, required_logical_names):
    (name,) = required_logical_names
    source = registry(manifests, required_operations=[name],
                      strict_effects=True, allow_partial_gaps=False)["results"][0]
    row = dict(id=name, name=name, app=manifests[0]["app"], qualified_name=source["entry_id"],
               repository=source["repository"], uri=source["entry_uri"],
               runtimeRef=source["runtime_ref"], effects=source["effects"],
               urns=dict(logic_urn=source["logic_urn"], input_schema_urn=source["schema_urn"],
                         output_schema_urn=source["output_schema_urn"]))
    return dict(schema="wellmanifest.uriprocess/registry-resolution/v1", status="PASS",
                valid=True, authority=False, auto_import=False, execution_allowed=False,
                acceptance_granted=False, production_gate="HOLD", findings=(), gaps=[],
                unresolved_logical_names=[], logical_name_collisions={}, resolved_aliases={},
                operations=[row], by_uri={row["uri"]: row}, by_logical_name={name: row},
                by_qualified_name={row["qualified_name"]: row}, operation_count=1, manifest_count=1)


def compare(reg, urp):
    return dict(schema="wellmanifest.registry/resolver-parity-report/v1alpha1",
                status="PARITY_PASS", matched_uris=[reg["results"][0]["entry_uri"]],
                registry_only_uris=[], uriprocess_only_uris=[], urn_mismatches=[],
                effect_mismatches=[], authority_findings=[], collision_policy_diff=[],
                disambiguated_collisions=[],
                gap_parity=dict(matched=[], registry_only=[], uriprocess_only=[]), **catalog())


READERS = uri.Readers(lambda s: "/scenario/query/" in s, lambda s: s.endswith("/v1"),
                      registry, uriprocess, compare)


def change(method, update):
    def altered(*args, **kwargs):
        value = method(*args, **kwargs)
        update(value)
        return value
    return altered


class UriCompatibility(unittest.TestCase):
    def check_hold(self, result):
        self.assertEqual(result["production_gate"], "HOLD")
        for flag in ("auto_import", "registered", "end_to_end_verified", "migration_enabled",
                     "execution_allowed", "dispatched", "acceptance_granted", "retry"):
            self.assertIs(result[flag], False)
        self.assertEqual(result["live_resolution"], "NOT_RUN")

    def unknown(self, **readers):
        result = uri.compare_profiles(replace(READERS, **readers))
        self.check_hold(result)
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(result["rows"], [])
        self.assertNotIn("common_uris", result)

    def test_exact_three_way_mapping(self):
        before = uri.demo.sources()
        result = uri.compare_profiles(READERS)
        self.check_hold(result)
        self.assertEqual(result["status"], "INCOMPATIBLE")
        self.assertEqual(result["common_uris"], [])
        self.assertEqual(len(result["rows"]), 9)
        for name in ("validate", "urt", "run"):
            rows = [r for r in result["rows"] if r["operation"] == name]
            old = "proc://urt-artifact-graph/scenario/" + name
            self.assertEqual({r["original"] for r in rows}, {old})
            self.assertEqual([r["uri"] for r in rows], [
                old, f"proc://urt-artifact-graph/scenario/query/{name}",
                f"proc://urt-artifact-graph/query/scenario/{name}/v1"])
            self.assertEqual([(r["poa"], r["test_poa"]) for r in rows],
                             [(False, False), (True, False), (False, True)])
        self.assertEqual(len({r["evidence"]["manifest_sha256"] for r in result["rows"]}), 9)
        self.assertEqual(uri.demo.sources(), before)
        self.assertEqual(result, uri.compare_profiles(READERS))

    def test_even_common_syntax_grants_no_permission(self):
        result = uri.compare_profiles(replace(READERS, poa=lambda s: True))
        self.check_hold(result)
        self.assertEqual(result["status"], "COMMON_FORMS")
        self.assertEqual(len(result["common_uris"]), 3)

    def test_reader_failure_drops_partial_rows(self):
        def late_failure(s):
            if s.endswith("/run/v1"):
                raise RuntimeError("private diagnostic detail")
            return True
        self.unknown(poa=late_failure)
        self.assertNotIn("private diagnostic detail", str(uri.compare_profiles(
            replace(READERS, poa=late_failure))))

    def test_missing_or_untyped_schema_result(self):
        for other in (None, 1, 0, "PASS", [], {}):
            with self.subTest(value=other):
                self.unknown(test_poa=lambda s: other)

    def test_drifted_fixture(self):
        with patch.object(uri.demo, "sources", return_value={}):
            self.unknown()

    def test_resolver_rejected_despite_parity(self):
        # The comparator can still match the entries of a failed resolution.
        self.unknown(uriprocess=change(uriprocess, lambda x: x.update(
            status="FAIL", valid=False, findings=("invalid_runtime_ref",))))

    def test_incomplete_or_ambiguous_results(self):
        for field, value in (("results", []), ("conflicts", ["x"]), ("status", "CONFLICT"),
                             ("namespace_mode", "qualified"), ("adapted_manifest_count", True)):
            with self.subTest(field=field):
                self.unknown(registry=change(registry, lambda x: x.update({field: value})))
        self.unknown(registry=change(registry, lambda x: x["results"].extend(deepcopy(x["results"]))))
        for field, value in (("by_uri", {}), ("by_logical_name", {}), ("by_qualified_name", {}),
                             ("operation_count", True), ("gaps", ["run"]), ("findings", ["gap"]),
                             ("operations", []), ("logical_name_collisions", {"run": []})):
            with self.subTest(field=field):
                self.unknown(uriprocess=change(uriprocess, lambda x: x.update({field: value})))

    def test_wrong_binding_even_if_comparator_is_positive(self):
        for field in ("entry_id", "entry_uri", "logical_name", "runtime_ref", "repository",
                      "process_urn", "schema_urn", "output_schema_urn", "logic_urn", "effects"):
            with self.subTest(field=field):
                self.unknown(registry=change(registry, lambda x: x["results"][0].update({field: "other"})))
        self.unknown(uriprocess=change(uriprocess, lambda x: x["operations"][0]["urns"].update(
            logic_urn="urn:other")))

    def test_collisions_and_invalid_parity_reports(self):
        for field, value in (("matched_uris", []), ("authority_findings", ["changed"]),
                             ("gap_parity", {}), ("effect_mismatches", ["changed"]),
                             ("urn_mismatches", ["x"]), ("status", "PARITY_DIFF")):
            with self.subTest(field=field):
                self.unknown(compare=change(compare, lambda x: x.update({field: value})))

    def test_each_gate_is_independent(self):
        for method in (registry, uriprocess, compare):
            for field in ("authority", "auto_import", "production_gate"):
                with self.subTest(method=method.__name__, field=field):
                    self.unknown(**{method.__name__: change(method, lambda x: x.update({field: True}))})
        for field in ("execution_allowed", "acceptance_granted"):
            self.unknown(uriprocess=change(uriprocess, lambda x: x.update({field: True})))

    def test_only_historical_contracts_are_supplied(self):
        seen = []

        def observe(manifests, **kwargs):
            result = registry(manifests, **kwargs)
            row = manifests[0]["operations"][0]
            seen.append(deepcopy(row))
            # The next reader must see its own unchanged input.
            row["effects"] = ["write"]
            return result
        self.check_hold(uri.compare_profiles(replace(READERS, registry=observe)))
        _, contracts = uri._inputs()
        self.assertEqual(len(seen), 9)
        for op in seen:
            self.assertEqual(op["inputSchema"], contracts[op["id"] + "Input"])
            self.assertEqual(op["outputSchema"], contracts[op["id"] + "Output"])
            self.assertEqual(op["runtimeRef"], uri.MODULE + ":" + op["name"])
