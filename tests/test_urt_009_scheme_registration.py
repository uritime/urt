import io
import json
import socket
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from uritime_urt import (
    build_rfc7595_registration_draft,
    build_scheme_compatibility_plan,
    evaluate_uri_scheme_name,
    verify_dual_implementation_conformance,
)
from uritime_urt.canonical import reference_uri
from uritime_urt.cli import main as cli_main
from uritime_urt.references import parse_uri, to_uri
from uritime_urt.registration import render_rfc7595_markdown

ROOT = Path(__file__).resolve().parents[1]


class _ForbiddenSocket:
    def __call__(self, *args, **kwargs):
        raise AssertionError("Registration evaluation/draft operations must never open sockets")


class URT009SchemeRegistrationTests(unittest.TestCase):
    def test_ac01_ac04_ac06_ac07_name_evaluation_and_no_standard_claim(self):
        orig_socket = socket.socket
        socket.socket = _ForbiddenSocket()
        try:
            ev = evaluate_uri_scheme_name()
            compat = build_scheme_compatibility_plan()
            draft = build_rfc7595_registration_draft()
            md = render_rfc7595_markdown(draft)
        finally:
            socket.socket = orig_socket

        self.assertEqual(ev["schema"], "urt.scheme-name-evaluation/v1")
        self.assertEqual(ev["evaluated_on"], "2026-11-19")
        self.assertFalse(ev["iana_uri_scheme_registered"])
        self.assertFalse(ev["iana_urn_namespace_registered"])
        self.assertFalse(ev["ietf_standard"])
        self.assertGreaterEqual(len(ev["consulted_sources"]), 3)

        self.assertEqual(draft["schema"], "urt.rfc7595-draft/v1")
        self.assertEqual(draft["lifecycle_stage"], "local_repository_draft")
        self.assertFalse(draft["iana_registered"])
        self.assertFalse(draft["ietf_standard"])
        self.assertFalse(draft["external_submission"]["submitted"])
        self.assertIsNone(draft["external_submission"]["iana_ticket_id"])
        self.assertIsNone(draft["external_submission"]["submission_url"])

        sec = draft["template_rfc7595"]["security_considerations"]
        self.assertIn("never proves issuer", sec["sha256_scope"].lower())
        self.assertIn("zero network", sec["parser_network_effects"].lower())
        self.assertIn("execution_authorized=false", sec["trust_and_execution_boundary"].lower())
        self.assertIn("RFC 7595", md)
        self.assertIn("iana_ticket_id=None", md)

        self.assertTrue(compat["immutable_v1_preservation"])
        self.assertFalse(compat["in_place_id_rewrite_allowed"])

    def test_ac02_dual_python_and_node_conformance_parity(self):
        report = verify_dual_implementation_conformance(repo_root=ROOT)
        self.assertEqual(report["schema"], "urt.interoperability-report/v1")
        self.assertTrue(report["parity_verified"])
        self.assertEqual(report["case_mismatches"], [])
        self.assertEqual(len(report["implementations"]), 2)
        py_impl, node_impl = report["implementations"]
        self.assertGreater(py_impl["total_cases"], 20)
        self.assertEqual(py_impl["passed_cases"], py_impl["total_cases"])
        self.assertEqual(node_impl["passed_cases"], node_impl["total_cases"])
        self.assertEqual(py_impl["failed_cases"], 0)
        self.assertEqual(node_impl["failed_cases"], 0)
        self.assertNotIn("/h" + "ome/", json.dumps(report))

    def test_ac05_existing_urt_v1_identifiers_remain_unchanged(self):
        doc = {"urt": "1", "kind": "instant", "at": "2026-11-19T00:00:00Z"}
        inline = to_uri(doc, inline=True)
        self.assertEqual(inline, "urt:v1:instant:2026-11-19T00:00:00Z")
        self.assertEqual(parse_uri(inline), doc)
        self.assertTrue(reference_uri(doc).startswith("urt:v1:sha256:"))

    def test_cli_registration_subcommands_smoke(self):
        for argv, schema_expected in (
            (["registration", "evaluate"], "urt.scheme-name-evaluation/v1"),
            (["registration", "interoperability"], "urt.interoperability-report/v1"),
            (["registration", "draft"], "urt.rfc7595-draft/v1"),
        ):
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli_main(argv)
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(buf.getvalue())["schema"], schema_expected)


if __name__ == "__main__":
    unittest.main()
