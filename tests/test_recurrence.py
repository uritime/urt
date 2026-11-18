"""Semantic recurrence regression tests; no LLM, wall clock, or network."""

from __future__ import annotations

import copy
import hashlib
import json
import unittest
from datetime import datetime, timedelta, timezone
from importlib import resources
from pathlib import Path

from uritime_urt.errors import URTError
from uritime_urt.recurrence import expand_schedule, load_zone, normalize_schedule, zone_metadata
from uritime_urt.timeutil import format_instant, parse_instant


UTC = timezone.utc
VECTORS = Path(__file__).parent / "vectors" / "recurrence.json"


def descriptor(start="2026-01-01T09:00:00", rule="FREQ=DAILY", zone="UTC", exdates=()):
    result = {"urt": "1", "kind": "schedule", "dtstart": start, "tzid": zone,
              "tzdb": zone_metadata(zone), "rrule": rule}
    if exdates:
        result["exdates"] = list(exdates)
    return result


def expand(document, after="2026-01-01T00:00:00Z", before="2026-01-04T00:00:00Z", **kwargs):
    return expand_schedule(document, after=parse_instant(after), before=parse_instant(before),
                           limit=kwargs.pop("limit", 100), max_scan=kwargs.pop("max_scan", 10000), **kwargs)


class RecurrenceTests(unittest.TestCase):
    def assert_code(self, code, function, *args, **kwargs):
        with self.assertRaises(URTError) as raised:
            function(*args, **kwargs)
        self.assertEqual(raised.exception.code, code)

    def test_primary_dst_and_calendar_vectors(self):
        payload = json.loads(VECTORS.read_text())
        for zone, checksum in payload["zones"].items():
            with self.subTest(zone=zone):
                self.assertEqual(zone_metadata(zone), {"iana": payload["iana"], "sha256": checksum})
        for case in payload["cases"]:
            with self.subTest(case=case["name"]):
                document = descriptor(case["dtstart"], case["rrule"], case["tzid"], case.get("exdates", []))
                rows = expand(document, case["after"], case["before"])
                self.assertEqual([format_instant(row[0]) for row in rows], case["expected"])
                if "ordinals" in case:
                    self.assertEqual([row[2] for row in rows], case["ordinals"])
                elif "COUNT=" in case["rrule"]:
                    self.assertEqual([row[2] for row in rows], list(range(len(rows))))
                else:
                    self.assertTrue(all(row[2] is None for row in rows))

    def test_zone_metadata_is_from_actual_wheel_bytes(self):
        import tzdata

        raw = resources.files("tzdata.zoneinfo").joinpath("Europe", "Warsaw").read_bytes()
        self.assertEqual(zone_metadata("Europe/Warsaw"),
                         {"iana": tzdata.IANA_VERSION, "sha256": hashlib.sha256(raw).hexdigest()})
        self.assertEqual(load_zone("Europe/Warsaw").key, "Europe/Warsaw")

    def test_zone_metadata_result_cannot_poison_cached_metadata(self):
        metadata = zone_metadata("UTC")
        metadata["iana"] = "1900a"
        self.assertNotEqual(zone_metadata("UTC")["iana"], "1900a")

    def test_timezone_change_requires_explicit_migration(self):
        for changed in ({"iana": "1900a", "sha256": zone_metadata("UTC")["sha256"]},
                        {"iana": zone_metadata("UTC")["iana"], "sha256": "0" * 64},
                        {**zone_metadata("UTC"), "extra": "ignored?"}):
            document = descriptor()
            document["tzdb"] = changed
            self.assert_code("tzdb_mismatch", normalize_schedule, document)

    def test_unavailable_and_unsafe_zone_keys_are_rejected(self):
        for zone in ("../UTC", "/UTC", "Europe//Warsaw", "Europe/../UTC", "Europe\\Warsaw", "Missing/Nowhere", "", None):
            with self.subTest(zone=zone):
                self.assert_code("timezone_unavailable", load_zone, zone)

    def test_normalization_is_deterministic_and_does_not_mutate_input(self):
        original = descriptor("2026-03-23T09:00:00", "count=0004;byday=WE,MO,MO;freq=weekly;interval=02", "Europe/Warsaw")
        snapshot = copy.deepcopy(original)
        normalized = normalize_schedule(original)
        self.assertEqual(original, snapshot)
        self.assertEqual(normalized["rrule"], "FREQ=WEEKLY;INTERVAL=2;BYDAY=MO,WE;WKST=MO;COUNT=4")
        self.assertEqual(normalize_schedule(normalized), normalized)

    def test_implicit_selectors_have_the_same_normal_form(self):
        self.assertEqual(normalize_schedule(descriptor(rule="FREQ=WEEKLY")),
                         normalize_schedule(descriptor(rule="WKST=MO;FREQ=WEEKLY;INTERVAL=1;BYDAY=TH")))
        self.assertEqual(normalize_schedule(descriptor(rule="FREQ=MONTHLY")),
                         normalize_schedule(descriptor(rule="BYMONTHDAY=+01;FREQ=MONTHLY;INTERVAL=1")))

    def test_rrule_restricted_profile_rejections(self):
        invalid = ["", "FREQ=YEARLY", "FREQ=HOURLY", "FREQ=DAILY;FREQ=DAILY", "FREQ=DAILY;",
                   "FREQ=DAILY;COUNT=2;UNTIL=20260103T090000Z", "FREQ=DAILY;INTERVAL=0",
                   "FREQ=DAILY;INTERVAL=10001", "FREQ=DAILY;COUNT=100001", "FREQ=DAILY;COUNT=0",
                   "FREQ=DAILY;COUNT=True", "FREQ=DAILY;COUNT=-1", "FREQ=DAILY;BYDAY=TH",
                   "FREQ=MONTHLY;BYDAY=TH", "FREQ=WEEKLY;BYDAY=1TH", "FREQ=WEEKLY;BYDAY=TH,",
                   "FREQ=WEEKLY;BYMONTHDAY=1", "FREQ=DAILY;BYMONTHDAY=1", "FREQ=MONTHLY;BYMONTHDAY=0",
                   "FREQ=MONTHLY;BYMONTHDAY=32", "FREQ=MONTHLY;BYMONTHDAY=-32", "FREQ=WEEKLY;WKST=SU",
                   "FREQ=DAILY;BYHOUR=9", "FREQ=DAILY;RDATE=20260102T090000Z", "FREQ=DAILY;BYSETPOS=1",
                   "FREQ=DAILY; UNTIL=20260102T090000Z", "FREQ=DAILY;UNTIL=2026-01-02T09:00:00Z",
                   "FREQ=DAILY;UNTIL=20260102T090000", "FREQ=DAILY;UNTIL=20260230T090000Z",
                   "FREQ=DAILY;UNTIL=20260102T090060Z", "FREQ=DAILY;X-WHATEVER=1"]
        for rule in invalid:
            with self.subTest(rule=rule):
                self.assert_code("invalid_rrule", normalize_schedule, descriptor(rule=rule))

    def test_dtstart_must_match_the_rule(self):
        self.assert_code("invalid_schedule", normalize_schedule, descriptor(rule="FREQ=WEEKLY;BYDAY=MO"))
        self.assert_code("invalid_schedule", normalize_schedule, descriptor(rule="FREQ=MONTHLY;BYMONTHDAY=-1"))

    def test_dtstart_cannot_be_a_gap(self):
        self.assert_code("invalid_schedule", normalize_schedule,
                         descriptor("2026-03-29T02:30:00", zone="Europe/Warsaw"))

    def test_ambiguous_dtstart_is_the_first_occurrence(self):
        rows = expand(descriptor("2026-10-25T02:30:00", "FREQ=DAILY;COUNT=1", "Europe/Warsaw"),
                      "2026-10-25T00:00:00Z", "2026-10-25T03:00:00Z")
        self.assertEqual(rows, [(parse_instant("2026-10-25T00:30:00Z"), "2026-10-25T02:30:00", 0)])

    def test_query_between_fold_branches_does_not_create_a_second_occurrence(self):
        rows = expand(descriptor("2026-10-24T02:30:00", zone="Europe/Warsaw"),
                      "2026-10-25T00:45:00Z", "2026-10-25T01:45:00Z", max_scan=12)
        self.assertEqual(rows, [])

    def test_fold_query_includes_first_branch_at_exact_lower_boundary(self):
        rows = expand(descriptor("2026-10-24T02:30:00", zone="Europe/Warsaw"),
                      "2026-10-25T00:30:00Z", "2026-10-25T00:30:01Z", max_scan=12)
        self.assertEqual([format_instant(row[0]) for row in rows], ["2026-10-25T00:30:00Z"])

    def test_weekly_candidates_before_dtstart_do_not_count(self):
        rows = expand(descriptor("2026-03-25T09:00:00", "FREQ=WEEKLY;BYDAY=MO,WE;COUNT=3"),
                      "2026-03-23T00:00:00Z", "2026-04-03T00:00:00Z")
        self.assertEqual([format_instant(row[0]) for row in rows],
                         ["2026-03-25T09:00:00Z", "2026-03-30T09:00:00Z", "2026-04-01T09:00:00Z"])
        self.assertEqual([row[2] for row in rows], [0, 1, 2])

    def test_monthly_candidates_before_dtstart_do_not_count(self):
        rows = expand(descriptor("2026-01-15T09:00:00", "FREQ=MONTHLY;BYMONTHDAY=1,15;COUNT=3"),
                      "2026-01-01T00:00:00Z", "2026-03-01T00:00:00Z")
        self.assertEqual([format_instant(row[0]) for row in rows],
                         ["2026-01-15T09:00:00Z", "2026-02-01T09:00:00Z", "2026-02-15T09:00:00Z"])

    def test_count_is_not_restarted_at_query_start(self):
        document = descriptor(rule="FREQ=DAILY;COUNT=3")
        rows = expand(document, "2026-01-03T00:00:00Z", "2026-01-10T00:00:00Z")
        self.assertEqual([row[2] for row in rows], [2])
        self.assertEqual(expand(document, "2026-02-01T00:00:00Z", "2026-02-10T00:00:00Z"), [])

    def test_all_excluded_count_is_a_valid_empty_set(self):
        document = descriptor(rule="FREQ=DAILY;COUNT=2", exdates=["2026-01-01T09:00:00Z", "2026-01-02T09:00:00Z"])
        self.assertEqual(expand(document), [])

    def test_exdates_normalize_offsets_and_duplicates(self):
        document = descriptor(exdates=["2026-01-02T10:00:00+01:00", "2026-01-02T09:00:00Z", "2026-01-01T09:00:00Z"])
        self.assertEqual(normalize_schedule(document)["exdates"], ["2026-01-01T09:00:00Z", "2026-01-02T09:00:00Z"])
        self.assertEqual([format_instant(row[0]) for row in expand(document)], ["2026-01-03T09:00:00Z"])

    def test_exdates_are_sorted_by_instant_including_microseconds(self):
        document = descriptor(exdates=["2026-01-01T09:00:00.5Z", "2026-01-01T09:00:00Z", "2026-01-01T09:00:00.05Z"])
        self.assertEqual(normalize_schedule(document)["exdates"],
                         ["2026-01-01T09:00:00Z", "2026-01-01T09:00:00.05Z", "2026-01-01T09:00:00.5Z"])

    def test_query_interval_is_half_open(self):
        rows = expand(descriptor(), "2026-01-01T09:00:00Z", "2026-01-02T09:00:00Z")
        self.assertEqual([format_instant(row[0]) for row in rows], ["2026-01-01T09:00:00Z"])
        self.assertEqual(expand(descriptor(), "2026-01-01T09:00:00Z", "2026-01-01T09:00:00Z"), [])

    def test_microsecond_query_boundary_does_not_round_to_a_candidate(self):
        self.assertEqual(expand(descriptor(), "2026-01-01T09:00:00.000001Z", "2026-01-01T09:00:01Z"), [])

    def test_until_before_dtstart_is_rejected_by_the_urt_profile(self):
        self.assert_code("invalid_schedule", normalize_schedule,
                         descriptor(rule="FREQ=DAILY;UNTIL=20251231T235959Z"))

    def test_until_equal_to_resolved_dtstart_includes_that_occurrence(self):
        rows = expand(descriptor("2026-01-01T09:00:00", "FREQ=DAILY;UNTIL=20260101T080000Z", "Europe/Warsaw"))
        self.assertEqual([format_instant(row[0]) for row in rows], ["2026-01-01T08:00:00Z"])

    def test_query_after_until_does_not_scan_old_history(self):
        self.assertEqual(expand(descriptor("0001-01-01T09:00:00", "FREQ=DAILY;UNTIL=00010103T090000Z"),
                                "9998-01-01T00:00:00Z", "9998-02-01T00:00:00Z", max_scan=1), [])

    def test_far_anchor_daily_query_is_bounded(self):
        rows = expand(descriptor("0001-01-01T09:00:00"), "9998-01-01T00:00:00Z", "9998-01-02T00:00:00Z", max_scan=8)
        self.assertEqual(rows, [(parse_instant("9998-01-01T09:00:00Z"), "9998-01-01T09:00:00", None)])

    def test_far_anchor_monthly_query_is_bounded(self):
        rows = expand(descriptor("0001-01-31T09:00:00", "FREQ=MONTHLY"),
                      "9998-03-01T00:00:00Z", "9998-04-01T00:00:00Z", max_scan=8)
        self.assertEqual([format_instant(row[0]) for row in rows], ["9998-03-31T09:00:00Z"])

    def test_far_anchor_weekly_interval_phase_is_retained(self):
        start = datetime(1, 1, 1, 9, tzinfo=UTC)  # Monday; fixed WKST=MO.
        expected = start + timedelta(days=14 * 200000)
        after = expected - timedelta(hours=9)
        rows = expand_schedule(descriptor("0001-01-01T09:00:00", "FREQ=WEEKLY;INTERVAL=2;BYDAY=MO"),
                               after=after, before=after + timedelta(days=1), limit=1, max_scan=8)
        self.assertEqual([row[0] for row in rows], [expected])

    def test_count_history_is_bounded_instead_of_silently_reset(self):
        self.assert_code("scan_limit", expand, descriptor("0001-01-01T09:00:00", "FREQ=DAILY;COUNT=100000"),
                         "9998-01-01T00:00:00Z", "9998-01-02T00:00:00Z", max_scan=10)

    def test_invalid_months_and_empty_buckets_consume_scan_budget(self):
        self.assert_code("scan_limit", expand, descriptor("2026-01-31T09:00:00", "FREQ=MONTHLY;COUNT=3"),
                         "2026-01-01T00:00:00Z", "2026-07-01T00:00:00Z", max_scan=4)

    def test_excluded_candidates_consume_scan_budget(self):
        document = descriptor(exdates=["2026-01-01T09:00:00Z", "2026-01-02T09:00:00Z", "2026-01-03T09:00:00Z"])
        self.assert_code("scan_limit", expand, document, max_scan=4)

    def test_result_limit_overflow_raises_without_a_partial_result(self):
        self.assert_code("occurrence_limit", expand, descriptor(), limit=2)
        self.assertEqual(len(expand(descriptor(), limit=3)), 3)

    def test_invalid_query_and_budget_inputs(self):
        document = descriptor()
        for kwargs in ({"limit": 0}, {"limit": True}, {"max_scan": 0}, {"max_scan": True}):
            with self.subTest(kwargs=kwargs):
                self.assert_code("invalid_schedule", expand, document, **kwargs)
        self.assert_code("invalid_schedule", expand, document, "2026-01-04T00:00:00Z", "2026-01-01T00:00:00Z")
        self.assert_code("invalid_schedule", expand_schedule, document,
                         after=datetime(2026, 1, 1), before=datetime(2026, 1, 2, tzinfo=UTC), limit=10, max_scan=10)

    def test_largest_supported_calendar_year_is_bounded(self):
        rows = expand_schedule(descriptor("9999-12-31T09:00:00", "FREQ=DAILY;COUNT=2"),
                               after=datetime(9999, 12, 31, tzinfo=UTC),
                               before=datetime.max.replace(tzinfo=UTC), limit=2, max_scan=10)
        self.assertEqual([format_instant(row[0]) for row in rows], ["9999-12-31T09:00:00Z"])

    def test_repeated_queries_and_chunking_preserve_occurrence_payloads(self):
        document = descriptor("2026-03-28T02:30:00", "FREQ=DAILY;COUNT=3", "Europe/Warsaw")
        whole = expand(document, "2026-03-28T00:00:00Z", "2026-04-01T00:00:00Z")
        first = expand(document, "2026-03-28T00:00:00Z", "2026-03-30T00:30:00Z")
        second = expand(document, "2026-03-30T00:30:00Z", "2026-04-01T00:00:00Z")
        self.assertEqual(whole, first + second)
        self.assertEqual(whole, expand(document, "2026-03-28T00:00:00Z", "2026-04-01T00:00:00Z"))


if __name__ == "__main__":
    unittest.main()
