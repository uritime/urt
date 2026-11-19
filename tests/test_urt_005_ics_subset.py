import io
import json
import socket
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from uritime_urt import URTError, export_ics, ics_support_matrix, import_ics, make_schedule, parse_ics
from uritime_urt.canonical import reference_uri
from uritime_urt.cli import main as cli_main
from uritime_urt.ics import evaluate_ics_reference_occurrences, verify_ics_vector_suite

ROOT = Path(__file__).resolve().parents[1]
VECTORS_PATH = ROOT / "tests" / "vectors" / "ics_subset.json"


class _ForbiddenSocket:
    def __call__(self, *args, **kwargs):
        raise AssertionError("ICS operations must never open sockets or perform network calls")


class URT005ICSSubsetTests(unittest.TestCase):
    def test_support_matrix_defines_explicit_boundaries_and_errors(self):
        matrix = ics_support_matrix()
        self.assertEqual(matrix["schema"], "urt.ics-support-matrix/v1")
        self.assertFalse(matrix["rfc5545_claim"])
        self.assertTrue(matrix["data_only"])
        self.assertFalse(matrix["network_fetches"])
        self.assertIn("VTIMEZONE", matrix["components"]["rejected"])
        self.assertIn("RECURRENCE-ID RANGE=THISANDFUTURE or RANGE!=absent", matrix["combinations"]["rejected"])
        self.assertIn("max_bytes", matrix["limits"])

    def test_vector_suite_matches_clean_room_reference_oracle(self):
        payload = json.loads(VECTORS_PATH.read_text(encoding="utf-8"))
        original_socket = socket.socket
        socket.socket = _ForbiddenSocket()
        try:
            report = verify_ics_vector_suite(payload["vectors"])
        finally:
            socket.socket = original_socket

        self.assertEqual(report["schema"], "urt.ics-verification-report/v1")
        self.assertEqual(report["mismatch_count"], 0, msg=json.dumps(report["mismatches"], indent=2))
        self.assertEqual(report["passed_cases"], report["total_cases"])

    def test_reference_mismatch_is_reported_not_masked(self):
        payload = json.loads(VECTORS_PATH.read_text(encoding="utf-8"))
        bad_vector = dict(payload["vectors"][0])
        bad_vector["id"] = "tampered_expectation"
        bad_vector["expected_occurrences"] = ["2026-03-01T10:30:00Z"]
        report = verify_ics_vector_suite([bad_vector])
        self.assertEqual(report["mismatch_count"], 1)
        self.assertEqual(report["mismatches"][0]["id"], "tampered_expectation")

    def test_utf8_line_folding_and_unfolding_metadata_roundtrip(self):
        schedule = make_schedule(
            "2026-05-04T09:00:00",
            "Europe/Warsaw",
            "FREQ=WEEKLY;BYDAY=MO;COUNT=2",
        )
        long_summary = "Zażółć gęślą jaźń — harmonogram testowy nr 1234567890 bardzo długi opis linii ICS"
        rendered = export_ics(schedule, uid="unicode-fold@urt.local", summary=long_summary)
        for physical in rendered.split("\r\n"):
            self.assertLessEqual(len(physical.encode("utf-8")), 75)
        parsed = parse_ics(rendered)
        self.assertEqual(parsed["schema"], "urt.ics-parsed/v1")
        imp = import_ics(rendered)
        self.assertTrue(imp["data_only"])
        self.assertFalse(imp["schedule_executed"])
        self.assertEqual(imp["preserved_metadata"]["summary"], long_summary)
        self.assertEqual(imp["reference"], reference_uri(schedule))

    def test_recurrence_id_split_policy_preserves_relation_and_no_double_fire(self):
        ics = (
            "BEGIN:VCALENDAR\r\n"
            "VERSION:2.0\r\n"
            "BEGIN:VEVENT\r\n"
            "UID:shift-check@urt.local\r\n"
            "DTSTART;TZID=Europe/Warsaw:20260601T100000\r\n"
            "RRULE:FREQ=DAILY;COUNT=3\r\n"
            "END:VEVENT\r\n"
            "BEGIN:VEVENT\r\n"
            "UID:shift-check@urt.local\r\n"
            "RECURRENCE-ID;TZID=Europe/Warsaw:20260602T100000\r\n"
            "DTSTART;TZID=Europe/Warsaw:20260602T153000\r\n"
            "DTEND;TZID=Europe/Warsaw:20260602T163000\r\n"
            "END:VEVENT\r\n"
            "END:VCALENDAR\r\n"
        )
        with self.assertRaises(URTError) as exc:
            import_ics(ics)
        self.assertEqual(exc.exception.code, "unexpressible_recurrence_override")

        split = import_ics(ics, recurrence_id_policy="split_v1")
        self.assertEqual(split["descriptor"]["exdates"], ["2026-06-02T08:00:00Z"])
        self.assertEqual(len(split["recurrence_overrides"]), 1)
        ov = split["recurrence_overrides"][0]
        self.assertEqual(ov["relation"], "rescheduled_override_of")
        self.assertEqual(ov["original_occurrence_at"], "2026-06-02T08:00:00Z")
        self.assertEqual(ov["shifted_due_at"], "2026-06-02T13:30:00Z")
        self.assertTrue(ov["cancelled_from_base"])
        self.assertEqual(ov["override_descriptor"]["kind"], "interval")
        self.assertTrue(ov["original_occurrence_id"].startswith("urt:v1:occurrence:"))

    def test_cancelled_override_redefining_duration_or_time_is_rejected(self):
        bad_cancel = (
            "BEGIN:VCALENDAR\r\n"
            "VERSION:2.0\r\n"
            "BEGIN:VEVENT\r\n"
            "UID:u1\r\n"
            "DTSTART:20260601T100000Z\r\n"
            "RRULE:FREQ=DAILY;COUNT=3\r\n"
            "END:VEVENT\r\n"
            "BEGIN:VEVENT\r\n"
            "UID:u1\r\n"
            "RECURRENCE-ID:20260602T100000Z\r\n"
            "DTSTART:20260602T110000Z\r\n"
            "STATUS:CANCELLED\r\n"
            "END:VEVENT\r\n"
            "END:VCALENDAR\r\n"
        )
        with self.assertRaises(URTError) as exc:
            import_ics(bad_cancel)
        self.assertEqual(exc.exception.code, "unexpressible_recurrence_override")

    def test_export_rejects_relative_rate_and_subsecond(self):
        for bad_doc in (
            {"urt": "1", "kind": "relative", "anchor": "a", "offset": "PT5M"},
            {"urt": "1", "kind": "rate", "start": "2026-01-01T00:00:00Z", "every": "PT1H"},
            {"urt": "1", "kind": "instant", "at": "2026-01-01T00:00:00.250Z"},
        ):
            with self.assertRaises(URTError) as exc:
                export_ics(bad_doc)
            self.assertEqual(exc.exception.code, "unsupported_ics_export")

    def test_cli_ics_subcommands_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            doc_path = tmp_path / "desc.json"
            ics_path = tmp_path / "out.ics"
            doc_path.write_text(
                json.dumps(make_schedule("2026-07-01T09:00:00", "Europe/Warsaw", "FREQ=DAILY;COUNT=2")),
                encoding="utf-8",
            )
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli_main(["ics", "matrix"])
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(buf.getvalue())["schema"], "urt.ics-support-matrix/v1")

            self.assertEqual(cli_main(["ics", "export", str(doc_path), "--output", str(ics_path)]), 0)
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli_main(["ics", "import", "--input", str(ics_path)])
            self.assertEqual(rc, 0)
            imported = json.loads(buf.getvalue())
            self.assertEqual(imported["schema"], "urt.ics-import-report/v1")
            self.assertEqual(imported["descriptor"]["tzid"], "Europe/Warsaw")

            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli_main(["ics", "parse", "--input", str(ics_path)])
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(buf.getvalue())["schema"], "urt.ics-parsed/v1")


if __name__ == "__main__":
    unittest.main()
