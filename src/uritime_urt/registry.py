"""Explicit local content registry and immutable observed-time anchors.

URI parsing does not create this registry automatically. Existing unsupported
databases are inspected read-only before any DDL or mutating pragma.
"""
from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from .canonical import canonical_bytes, read_json, reference_uri
from .errors import URTError
from .model import absolute_identifier, normalize
from .timeutil import format_instant, parse_instant

SCHEMA_VERSION = "1"
_COLUMNS = {
    "urt_meta": [("key", "TEXT", 0, 1), ("value", "TEXT", 1, 0)],
    "references_store": [("uri", "TEXT", 0, 1), ("body", "TEXT", 1, 0)],
    "anchors_store": [("uri", "TEXT", 0, 1), ("instant", "TEXT", 1, 0), ("evidence", "TEXT", 0, 0)],
}


class Registry:
    def __init__(self, path: str | Path, *, create: bool = True):
        self.path = Path(path).expanduser().absolute()
        self.readonly = not create
        if self.path.is_symlink():
            raise URTError("registry_path", "Explicit nonsymlink registry file required")
        if self.path.exists():
            self._inspect()
        elif not create:
            raise URTError("registry_missing", str(self.path))
        else:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            # Reserve the filename atomically. A competing creator is inspected;
            # its database must never receive our initialization DDL.
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            except FileExistsError:
                self._inspect()
                return
            else:
                os.close(fd)
            with self._connection(write=True) as db:
                db.execute("BEGIN IMMEDIATE")
                if db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone():
                    self._guard(db)
                    return
                db.execute("CREATE TABLE urt_meta(key TEXT PRIMARY KEY,value TEXT NOT NULL)")
                db.execute("INSERT INTO urt_meta VALUES('schema_version',?)", (SCHEMA_VERSION,))
                db.execute("CREATE TABLE references_store(uri TEXT PRIMARY KEY,body TEXT NOT NULL)")
                db.execute("CREATE TABLE anchors_store(uri TEXT PRIMARY KEY,instant TEXT NOT NULL,evidence TEXT)")
                db.commit()

    def _inspect(self):
        with self._connection():
            pass  # Read-only connection validates its own consistent snapshot.

    @staticmethod
    def _guard(db):
        names = {x[0] for x in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "urt_meta" not in names:
            raise URTError("registry_version", "Not a recognized URT registry; left unchanged")
        # Check the version before v1 column details, so a future format is never
        # accidentally interpreted or migrated using the current table contract.
        meta_columns = {row[1] for row in db.execute("PRAGMA table_info(urt_meta)")}
        if not {"key", "value"} <= meta_columns:
            raise URTError("registry_corrupt", "Registry metadata columns are missing")
        version = db.execute("SELECT value FROM urt_meta WHERE key='schema_version'").fetchone()
        if version is None or version[0] != SCHEMA_VERSION:
            raise URTError("registry_version", "Unsupported registry version; no migration was performed")
        for table, expected in _COLUMNS.items():
            if table not in names:
                raise URTError("registry_corrupt", f"Required registry table is missing: {table}")
            actual = [(row[1], row[2].upper(), row[3], row[5])
                      for row in db.execute(f"PRAGMA table_info({table})")]
            if actual != expected:
                raise URTError("registry_corrupt", f"Unexpected registry table layout: {table}")

    @contextmanager
    def _connection(self, *, write: bool = False):
        if write and self.readonly:
            raise URTError("readonly_registry", "Registry was opened read-only")
        if self.path.is_symlink():
            raise URTError("registry_path", "Explicit nonsymlink registry file required")
        db = None
        try:
            if write:
                db = sqlite3.connect(self.path, timeout=10, isolation_level=None)
                db.execute("PRAGMA synchronous=FULL")
            else:
                db = sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True, timeout=10)
            db.row_factory = sqlite3.Row
            if not write:
                db.execute("BEGIN")
                self._guard(db)
            yield db
        except sqlite3.Error as exc:
            raise URTError("registry_io", str(exc)) from exc
        finally:
            if db is not None:
                db.close()

    def put(self, document: dict) -> str:
        doc = normalize(document)
        uri, body = reference_uri(doc), canonical_bytes(doc).decode("utf-8")
        with self._connection(write=True) as db:
            db.execute("BEGIN IMMEDIATE")
            self._guard(db)
            row = db.execute("SELECT body FROM references_store WHERE uri=?", (uri,)).fetchone()
            if row is not None and row[0] != body:
                raise URTError("registry_conflict", "Reference already has different bytes")
            db.execute("INSERT OR IGNORE INTO references_store VALUES(?,?)", (uri, body))
            db.commit()
        return uri

    def get(self, uri: str) -> dict:
        with self._connection() as db:
            row = db.execute("SELECT body FROM references_store WHERE uri=?", (uri,)).fetchone()
        if row is None:
            raise URTError("unresolved_reference", uri)
        doc = normalize(read_json(row[0]))
        if reference_uri(doc) != uri:
            raise URTError("reference_mismatch", "Stored reference body failed its content identity")
        return doc

    def put_anchor(self, uri: str, instant: str, *, evidence: str | None = None) -> dict:
        uri, instant = absolute_identifier(uri), format_instant(parse_instant(instant))
        if evidence is not None and (not isinstance(evidence, str) or not evidence.strip() or len(evidence) > 4096):
            raise URTError("invalid_anchor_evidence", "Evidence must be a nonempty string up to 4096 characters")
        with self._connection(write=True) as db:
            db.execute("BEGIN IMMEDIATE")
            self._guard(db)
            row = db.execute("SELECT instant,evidence FROM anchors_store WHERE uri=?", (uri,)).fetchone()
            if row is not None and (row[0] != instant or row[1] != evidence):
                raise URTError("anchor_conflict", "Observed anchor is immutable; use a new event identifier")
            db.execute("INSERT OR IGNORE INTO anchors_store VALUES(?,?,?)", (uri, instant, evidence))
            db.commit()
        return {"uri": uri, "instant": instant, "evidence": evidence}

    def anchor(self, uri: str) -> str:
        with self._connection() as db:
            row = db.execute("SELECT instant FROM anchors_store WHERE uri=?", (uri,)).fetchone()
        if row is None:
            raise URTError("unresolved_anchor", uri)
        return format_instant(parse_instant(row[0]))

    def anchors_for(self, document: dict) -> dict[str, str]:
        doc = normalize(document)
        if doc["kind"] != "relative":
            return {}
        return {doc["anchor"]: self.anchor(doc["anchor"])}

