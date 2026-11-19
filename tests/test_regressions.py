"""Regression probes for independently reproduced core failures.

All databases are temporary.  Assertions concern observable rejection and data
preservation, rather than the particular SQL or file-reservation implementation.
"""

from __future__ import annotations

import hashlib
import os
from contextlib import closing
import sqlite3
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from uritime_urt import bind_resource, to_uri
from uritime_urt.autodo import DeliveryLedger
from uritime_urt.canonical import read_json
from uritime_urt.errors import URTError
from uritime_urt.registry import Registry
from uritime_urt.timeutil import format_instant, parse_instant


_INSTANT = {"urt": "1", "kind": "instant", "at": "2026-11-18T09:00:00Z"}


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class SQLiteConnectionRegressionTests(unittest.TestCase):
    def test_paths_with_sqlite_uri_delimiters_round_trip(self):
        with TemporaryDirectory(prefix="urt-sqlite-path-") as directory:
            registry_path = Path(directory) / "registry#%.sqlite"
            registry = Registry(registry_path)
            reference = registry.put(_INSTANT)
            self.assertEqual(Registry(registry_path, create=False).get(reference), _INSTANT)

    def test_missing_databases_report_store_io_errors_without_recreating_files(self):
        with TemporaryDirectory(prefix="urt-sqlite-missing-") as directory:
            root = Path(directory)
            registry = Registry(root / "registry.sqlite")
            reference = registry.put(_INSTANT)
            ledger = DeliveryLedger(root / "ledger.sqlite")
            for path, read, code in (
                (registry.path, lambda: registry.get(reference), "registry_io"),
                (ledger.path, ledger.deliveries, "ledger_io"),
            ):
                with self.subTest(code=code):
                    path.unlink()
                    with self.assertRaises(URTError) as raised:
                        read()
                    self.assertEqual(raised.exception.code, code)
                    self.assertFalse(path.exists())


class RegistryRegressionTests(unittest.TestCase):
    def test_live_handle_refuses_writes_after_an_external_version_change(self):
        for operation in ("reference", "anchor"):
            with self.subTest(operation=operation), TemporaryDirectory(prefix="urt-version-drift-") as directory:
                path = Path(directory) / "registry.sqlite"
                registry = Registry(path)
                registry.put(_INSTANT)
                registry.put_anchor("urn:test:existing-event", "2026-11-18T08:00:00Z", evidence="existing record")
                with closing(sqlite3.connect(path)) as db, db:
                    db.execute("UPDATE urt_meta SET value='999' WHERE key='schema_version'")
                before = _sha256(path)

                with self.assertRaises(URTError) as raised:
                    if operation == "reference":
                        registry.put({**_INSTANT, "at": "2026-11-18T10:00:00Z"})
                    else:
                        registry.put_anchor("urn:test:new-event", "2026-11-18T10:00:00Z")
                self.assertEqual(raised.exception.code, "registry_version")
                self.assertEqual(_sha256(path), before, "Version refusal must leave existing database bytes intact")
                with closing(sqlite3.connect(path)) as db, db:
                    self.assertEqual(db.execute("SELECT value FROM urt_meta WHERE key='schema_version'").fetchone()[0], "999")
                    self.assertEqual(db.execute("SELECT COUNT(*) FROM references_store").fetchone()[0], 1)
                    self.assertEqual(db.execute("SELECT COUNT(*) FROM anchors_store").fetchone()[0], 1)

    def test_foreign_database_appearing_during_creation_is_not_initialized(self):
        with TemporaryDirectory(prefix="urt-creation-race-") as directory:
            path = Path(directory) / "registry.sqlite"
            original_exists, original_open = Path.exists, os.open
            state = {"injected": False}

            def inject_foreign_database():
                state["injected"] = True
                with closing(sqlite3.connect(path)) as db, db:
                    db.execute("CREATE TABLE foreign_data(payload TEXT NOT NULL)")
                    db.execute("INSERT INTO foreign_data VALUES('preserve this foreign record')")
                state["sha256"] = _sha256(path)

            def racing_exists(candidate):
                if candidate == path and not state["injected"]:
                    # Another creator wins immediately after a negative check.
                    inject_foreign_database()
                    return False
                return original_exists(candidate)

            def racing_open(candidate, flags, *args, **kwargs):
                # Also cover an implementation that reserves with O_EXCL before
                # doing any Path.exists check.  Inject only once, at the boundary.
                if (not state["injected"] and not isinstance(candidate, int)
                        and Path(candidate) == path and flags & os.O_CREAT):
                    inject_foreign_database()
                return original_open(candidate, flags, *args, **kwargs)

            with patch.object(Path, "exists", racing_exists), patch.object(os, "open", racing_open):
                with self.assertRaises(URTError) as raised:
                    Registry(path)
            self.assertTrue(state["injected"], "The controlled creator race must actually occur")
            self.assertIn(raised.exception.code, {"registry_version", "registry_corrupt", "registry_exists", "registry_path"})
            self.assertEqual(_sha256(path), state["sha256"], "An unknown database must not receive URT DDL")
            with closing(sqlite3.connect(path)) as db, db:
                self.assertEqual(db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall(),
                                 [("foreign_data",)])
                self.assertEqual(db.execute("SELECT payload FROM foreign_data").fetchone()[0],
                                 "preserve this foreign record")

    def test_declared_v1_with_malformed_tables_is_rejected_before_use(self):
        with TemporaryDirectory(prefix="urt-malformed-schema-") as directory:
            path = Path(directory) / "registry.sqlite"
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("CREATE TABLE urt_meta(key TEXT PRIMARY KEY,value TEXT NOT NULL)")
                db.execute("INSERT INTO urt_meta VALUES('schema_version','1')")
                db.execute("CREATE TABLE references_store(wrong TEXT)")
                db.execute("CREATE TABLE anchors_store(wrong TEXT)")
            before = _sha256(path)
            for create in (True, False):
                with self.subTest(create=create):
                    with self.assertRaises(URTError) as raised:
                        Registry(path, create=create)
                    self.assertIn(raised.exception.code, {"registry_corrupt", "registry_version"})
                    self.assertEqual(_sha256(path), before)


class TypedBoundaryRegressionTests(unittest.TestCase):
    def test_oversized_json_integer_has_a_typed_error(self):
        # Python can reject this in json.loads before canonicalization.  Other
        # interpreter settings may reach the JCS safe-integer check instead.
        for payload in ("1" * 5000, '{"value":' + "1" * 5000 + "}"):
            with self.subTest(shape="object" if payload.startswith("{") else "scalar"):
                with self.assertRaises(URTError) as raised:
                    read_json(payload)
                self.assertIn(raised.exception.code, {"invalid_json", "invalid_canonical_json"})

    def test_zone_suffix_conversion_overflow_has_a_typed_error(self):
        values = ("9999-12-31T23:59:59Z[Asia/Tokyo]",
                  "0001-01-01T00:00:00Z[America/New_York]")
        for value in values:
            with self.subTest(value=value):
                with self.assertRaises(URTError) as raised:
                    parse_instant(value)
                self.assertIn(raised.exception.code, {"invalid_instant", "time_overflow"})

    def test_extreme_utc_instants_remain_valid_without_overflowing_projection(self):
        for value in ("9999-12-31T23:59:59Z", "0001-01-01T00:00:00Z"):
            with self.subTest(value=value):
                self.assertEqual(format_instant(parse_instant(value)), value)


class PublicResourceLinkRegressionTests(unittest.TestCase):
    def test_public_bind_resource_import_and_normalized_reference(self):
        resource = "https://example.invalid/orders/42"
        document = {**_INSTANT, "at": "2026-11-18T10:00:00+01:00"}
        self.assertEqual(bind_resource(resource, document),
                         {"schema": "urt.resource-time/v1", "resource": resource,
                          "when": to_uri(_INSTANT), "relation": "observed_at"})

    def test_malformed_resource_link_relation_has_a_typed_error(self):
        for relation in (None, ["observed_at"], {"relation": "observed_at"}, "unsupported"):
            with self.subTest(relation=repr(relation)):
                with self.assertRaises(URTError) as raised:
                    bind_resource("urn:test:resource", _INSTANT, relation=relation)
                self.assertEqual(raised.exception.code, "invalid_temporal_link")


if __name__ == "__main__":
    unittest.main()
