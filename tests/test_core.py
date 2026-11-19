import base64
from contextlib import closing
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from uritime_urt.canonical import canonical_bytes, digest, read_json
from uritime_urt.errors import URTError
from uritime_urt.model import normalize, make_schedule
from uritime_urt.occurrences import expand, contains
from uritime_urt.references import to_uri, parse_uri
from uritime_urt.registry import Registry
from uritime_urt.relations import relate
from uritime_urt.timeutil import parse_instant as t, format_instant, parse_duration


def instant(at="2026-11-18T12:00:00Z"):
    return {"urt": "1", "kind": "instant", "at": at}


class TimeTests(unittest.TestCase):
    def test_offsets_normalize_same_instant(self):
        self.assertEqual(normalize(instant("2026-11-18T13:00:00+01:00")), instant())
        self.assertEqual(to_uri(instant("2026-11-18T13:00:00+01:00")), to_uri(instant()))

    def test_9557_z_does_not_assert_local_offset(self):
        self.assertEqual(t("2026-07-08T12:00:00Z[Europe/Warsaw]"), t("2026-07-08T12:00:00Z"))
        self.assertEqual(t("2026-07-08T14:00:00+02:00[!Europe/Warsaw]"), t("2026-07-08T12:00:00Z"))
        with self.assertRaisesRegex(URTError, "offset_zone_mismatch"):
            t("2026-07-08T12:00:00+00:00[Europe/Warsaw]")

    def test_unknown_suffix_offset_precision_and_leap_second_refused(self):
        for value in ["2026-11-18T12:00:00", "2026-11-18T12:00:00-00:00",
                      "2016-12-31T23:59:60Z", "2026-11-18T12:00:00.1234567Z",
                      "2026-11-18T12:00:00+01:60", "2026-11-18T12:00:00Z[u-ca=hebrew]"]:
            with self.subTest(value=value), self.assertRaises(URTError): t(value)

    def test_microseconds_and_ancient_year_canonical(self):
        self.assertEqual(format_instant(t("0001-01-01T00:00:00.100000Z")), "0001-01-01T00:00:00.1Z")

    def test_elapsed_duration_does_not_accept_civil_day(self):
        self.assertEqual(parse_duration("PT1H30M"), 5400)
        self.assertEqual(parse_duration("-PT10M", allow_negative=True), -600)
        for value in ("P1D", "P1M", "PT", "PT0.5S", "-PT1S"):
            with self.subTest(value=value), self.assertRaises(URTError): parse_duration(value)

    def test_closed_model_refuses_execution_fields_and_bool_count(self):
        with self.assertRaises(URTError): normalize({**instant(), "execute": "shell"})
        with self.assertRaises(URTError): normalize({"urt":"1","kind":"rate","start":instant()["at"],"every":"PT1S","count":True})


class ReferenceTests(unittest.TestCase):
    def test_inline_and_registry_roundtrip(self):
        doc = instant()
        self.assertEqual(parse_uri(to_uri(doc, inline=True)), doc)
        with self.assertRaisesRegex(URTError, "unresolved_reference"): parse_uri(to_uri(doc))
        with tempfile.TemporaryDirectory() as d:
            registry = Registry(Path(d)/"registry.db")
            uri = registry.put(doc)
            self.assertEqual(uri, registry.put(doc))
            self.assertEqual(parse_uri(uri, registry=registry), doc)

    def test_complex_inline_and_jcs(self):
        doc = {"urt":"1","kind":"rate","start":instant()["at"],"every":"PT60S","count":3}
        self.assertEqual(parse_uri(to_uri(doc, inline=True)), normalize(doc))
        self.assertEqual(canonical_bytes({"z":100.0,"a":"żółć"}), '{"a":"żółć","z":100}'.encode())
        self.assertEqual(digest({"v":1.0}), digest({"v":1}))

    def test_duplicate_keys_and_nonfinite_refused_before_hash(self):
        for raw in ['{"urt":"1","urt":"2"}', '{"x":NaN}', '{"x":9007199254740992}', '{"x":"\\ud800"}']:
            with self.subTest(raw=raw), self.assertRaises(URTError): read_json(raw)

    def test_no_remote_resolution_or_uri_query_execution(self):
        for value in ["https://example.com/task", "urt:v1:instant:2026-11-18T12:00:00Z?execute=1", "urt:v1:json:AA=="]:
            with self.subTest(value=value), self.assertRaises(URTError): parse_uri(value)

    def test_registry_mismatch_and_anchor_immutability(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"r.db"; r=Registry(path); uri=r.put(instant())
            r.put_anchor("urn:uuid:00d8bc11-82fd-4dc7-b0d7-c33fd101d25a", instant()["at"], evidence="fixture-event")
            with self.assertRaisesRegex(URTError,"anchor_conflict"):
                r.put_anchor("urn:uuid:00d8bc11-82fd-4dc7-b0d7-c33fd101d25a", "2026-11-18T12:01:00Z", evidence="fixture-event")
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("UPDATE references_store SET body=? WHERE uri=?", (json.dumps(instant("2026-11-18T13:00:00Z")),uri))
            with self.assertRaisesRegex(URTError,"reference_mismatch"):r.get(uri)

    def test_unknown_db_is_not_mutated(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"future.db"
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("CREATE TABLE urt_meta(key TEXT PRIMARY KEY,value TEXT)")
                db.execute("INSERT INTO urt_meta VALUES('schema_version','999')")
            before=path.read_bytes()
            with self.assertRaisesRegex(URTError,"registry_version"): Registry(path)
            self.assertEqual(path.read_bytes(),before)
            self.assertFalse(Path(str(path)+"-wal").exists())


class ResolutionTests(unittest.TestCase):
    def test_instant_and_interval_boundaries(self):
        doc={"urt":"1","kind":"interval","start":"2026-11-18T12:00:00Z","end":"2026-11-18T13:00:00Z"}
        self.assertTrue(contains(doc,t(doc['start'])))
        self.assertFalse(contains(doc,t(doc['end'])))
        self.assertEqual(len(expand(doc,after=t(doc['start']),before=t(doc['end']))),1)
        self.assertEqual(expand(doc,after=t("2026-11-18T12:30:00Z"),before=t(doc['end'])),[])

    def test_relative_requires_fixed_anchor(self):
        doc={"urt":"1","kind":"relative","anchor":"urn:uuid:00d8bc11-82fd-4dc7-b0d7-c33fd101d25a","offset":"PT10M"}
        with self.assertRaisesRegex(URTError,"unresolved_anchor"):
            expand(doc,after=t("2026-11-18T12:00:00Z"),before=t("2026-11-18T13:00:00Z"))
        rows=expand(doc,after=t("2026-11-18T12:00:00Z"),before=t("2026-11-18T13:00:00Z"),anchors={doc['anchor']:"2026-11-18T12:00:00Z"})
        self.assertEqual(format_instant(rows[0].due),"2026-11-18T12:10:00Z")

    def test_rate_phase_count_exdate_and_stable_identity(self):
        doc={"urt":"1","kind":"rate","start":"2026-11-18T12:00:00Z","every":"PT10M","count":3,"exdates":["2026-11-18T12:10:00Z"]}
        rows=expand(doc,after=t("2026-11-18T11:00:00Z"),before=t("2026-11-18T13:00:00Z"))
        later=expand(doc,after=t("2026-11-18T12:15:00Z"),before=t("2026-11-18T13:00:00Z"))
        self.assertEqual([x.ordinal for x in rows],[0,2]);self.assertEqual(rows[1].occurrence_id,later[0].occurrence_id)

    def test_rate_far_seek_bounded_and_limit_fails(self):
        doc={"urt":"1","kind":"rate","start":"1970-01-01T00:00:00Z","every":"PT1S"}
        self.assertEqual(len(expand(doc,after=t("2026-11-18T12:00:00Z"),before=t("2026-11-18T12:00:02Z"),max_scan=3)),2)
        with self.assertRaisesRegex(URTError,"occurrence_limit"):
            expand(doc,after=t("2026-11-18T12:00:00Z"),before=t("2026-11-18T12:00:02Z"),limit=1)

    def test_naive_query_and_empty_interval_refused(self):
        with self.assertRaisesRegex(URTError,"naive_datetime"):
            expand(instant(),after=datetime(2026,11,18),before=datetime(2026,11,19,tzinfo=timezone.utc))
        with self.assertRaisesRegex(URTError,"invalid_interval"):
            normalize({"urt":"1","kind":"interval","start":instant()["at"],"end":instant()["at"]})

    def test_all_thirteen_interval_relations(self):
        def interval(a,b):return {"urt":"1","kind":"interval","start":f"2026-11-18T{a:02d}:00:00Z","end":f"2026-11-18T{b:02d}:00:00Z"}
        right=interval(10,14)
        cases={(7,9):"before",(7,10):"meets",(15,17):"after",(14,17):"met_by",(10,14):"equals",
               (10,12):"starts",(10,16):"started_by",(12,14):"finishes",(8,14):"finished_by",
               (8,16):"contains",(11,13):"during",(8,12):"overlaps",(12,16):"overlapped_by"}
        for pair,expected in cases.items():
            with self.subTest(pair=pair):self.assertEqual(relate(interval(*pair),right),expected)


if __name__=="__main__": unittest.main()
