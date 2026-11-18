"""Connection lifecycle shared by URT's local SQLite stores."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Literal

from .errors import URTError


@contextmanager
def sqlite_connection(
    path: Path, *, mode: Literal["ro", "rw", "rwc"], error_code: str
) -> Iterator[sqlite3.Connection]:
    """Open a read snapshot or prepare a durable connection for explicit writes."""
    db = None
    try:
        db = sqlite3.connect(f"{path.as_uri()}?mode={mode}", uri=True,
                             timeout=10, isolation_level=None)
        db.row_factory = sqlite3.Row
        if mode == "ro":
            db.execute("BEGIN")
        else:
            db.execute("PRAGMA synchronous=FULL")
        yield db
    except sqlite3.Error as exc:
        raise URTError(error_code, str(exc)) from exc
    finally:
        if db is not None:
            db.close()
