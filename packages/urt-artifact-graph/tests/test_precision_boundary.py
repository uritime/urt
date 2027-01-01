"""Cross-package precision boundary contract between uritime_urt and urt-artifact-graph."""
from datetime import datetime, timezone
from fractions import Fraction
import unittest

from uritime_urt.errors import URTError
from uritime_urt.timeutil import format_instant, parse_instant
from urt_artifact_graph.profile_bundle import urt_instant
from urt_artifact_graph.replay import instant as graph_instant

EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def _datetime_epoch_fraction(value: datetime) -> Fraction:
    delta = value - EPOCH
    whole = delta.days * 86400 + delta.seconds
    return Fraction(whole) + Fraction(delta.microseconds, 1_000_000)


class CrossPackagePrecisionBoundary(unittest.TestCase):
    def test_zero_to_six_digits_match_exactly_across_packages(self) -> None:
        samples = [
            "2027-01-01T12:34:56Z",
            "2027-01-01T12:34:56.1Z",
            "2027-01-01T12:34:56.12Z",
            "2027-01-01T12:34:56.123Z",
            "2027-01-01T12:34:56.1234Z",
            "2027-01-01T12:34:56.12345Z",
            "2027-01-01T12:34:56.123456Z",
            "2027-01-01T12:34:56.000001Z",
        ]
        for value in samples:
            with self.subTest(value=value):
                boundary = urt_instant(value)
                self.assertEqual(boundary["status"], "EXACT")
                self.assertEqual(boundary["urt_input"], value)

                g_val = graph_instant(value)
                u_dt = parse_instant(boundary["urt_input"])
                self.assertIsInstance(g_val, Fraction)
                self.assertEqual(g_val, _datetime_epoch_fraction(u_dt))
                self.assertEqual(graph_instant(format_instant(u_dt)), g_val)

    def test_seven_to_eighteen_digits_stay_in_graph_and_urt_refuses_without_truncating(self) -> None:
        for digits in (7, 8, 9, 12, 18):
            for suffix in ("0" * digits, "0" * (digits - 1) + "1"):
                value = f"2027-01-01T12:34:56.{suffix}Z"
                with self.subTest(digits=digits, value=value):
                    g_val = graph_instant(value)
                    self.assertIsInstance(g_val, Fraction)
                    boundary = urt_instant(value)
                    self.assertEqual(boundary["source"], value)
                    self.assertEqual(boundary["fractional_digits"], digits)
                    self.assertEqual(boundary["status"], "UNSUPPORTED_PRECISION")
                    self.assertIsNone(boundary["urt_input"])
                    with self.assertRaises(URTError) as caught:
                        parse_instant(value)
                    self.assertEqual(caught.exception.code, "invalid_instant")

    def test_nineteen_digits_rejected_by_both_packages(self) -> None:
        value = "2027-01-01T12:34:56.1234567890123456789Z"
        with self.assertRaises(ValueError):
            graph_instant(value)
        with self.assertRaises(ValueError):
            urt_instant(value)
        with self.assertRaises(URTError) as caught:
            parse_instant(value)
        self.assertEqual(caught.exception.code, "invalid_instant")


if __name__ == "__main__":
    unittest.main()
