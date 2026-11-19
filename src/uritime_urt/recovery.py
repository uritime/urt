"""Explicit schema migrations and reproducible multi-store recovery (`URT-006`).

Coordinates read-only preflight, verified pre-mutation backup manifests, resumable
step-journaled migrations, byte-verified rollback, and URT-003 UUID/generation
proof-gated restore across Registry, DeliveryLedger, and Materializer state
without assuming cross-database SQLite transactions.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from ._sqlite import sqlite_connection
from .autodo import (
    DeliveryLedger,
    StoreSink,
    _LEDGER_COLUMNS,
    _LEDGER_KIND,
    _LEDGER_VERSION,
    _legacy_spec_bytes,
    _spec_digest,
    _store_identity,
    preflight_autodo_store,
)
from .canonical import canonical_bytes, digest, read_json
from .errors import URTError
from .materializer import _COLUMNS as _STATE_COLUMNS, _KIND as _STATE_KIND, _VERSION as _STATE_VERSION, _us
from .registry import _COLUMNS as _REGISTRY_COLUMNS, SCHEMA_VERSION as _REGISTRY_VERSION
from .timeutil import ensure_utc, format_instant

_PREFLIGHT_SCHEMA = "urt.recovery-preflight/v1"
_MANIFEST_SCHEMA = "urt.recovery-manifest/v1"
_MIGRATION_SCHEMA = "urt.recovery-migration/v1"
_JOURNAL_SCHEMA = "urt.recovery-journal/v1"
_RESTORE_SCHEMA = "urt.recovery-restore/v1"
_ROLLBACK_SCHEMA = "urt.recovery-rollback/v1"

_SHA256_RE = re.compile(r"[0-9a-f]{64}\Z")

_REGISTRY_V0_COLUMNS = {
    "urt_meta": [("key", "TEXT", 0, 1), ("value", "TEXT", 1, 0)],
    "references_store": [("uri", "TEXT", 0, 1), ("body", "TEXT", 1, 0)],
    "anchors_store": [("uri", "TEXT", 0, 1), ("instant", "TEXT", 1, 0)],
}

_LEDGER_V1_COLUMNS = {
    "meta": [("key", "TEXT", 0, 1, None), ("value", "TEXT", 1, 0, None)],
    "bindings": [
        ("id", "TEXT", 0, 1, None),
        ("digest", "TEXT", 1, 0, None),
        ("payload", "TEXT", 1, 0, None),
        ("descriptor", "TEXT", 1, 0, None),
        ("context", "TEXT", 1, 0, None),
        ("target_id", "TEXT", 1, 0, None),
    ],
    "deliveries": _LEDGER_COLUMNS["deliveries"],
}

_STATE_V0_COLUMNS = {
    "meta": [("key", "TEXT", 0, 1), ("value", "TEXT", 1, 0)],
    "jobs": [
        ("id", "TEXT", 0, 1),
        ("config", "TEXT", 1, 0),
        ("config_digest", "TEXT", 1, 0),
        ("cursor_us", "INTEGER", 1, 0),
        ("sequence", "INTEGER", 1, 0),
        ("fence", "INTEGER", 1, 0),
        ("lease_owner", "TEXT", 0, 0),
        ("lease_until_us", "INTEGER", 0, 0),
        ("active_batch_id", "TEXT", 0, 0),
    ],
    "batches": _STATE_COLUMNS["batches"],
}


def _ensure_nonsymlink(raw: str | Path, *, allow_missing: bool = True) -> Path:
    path = Path(raw).expanduser()
    if path.is_symlink() or path.parent.is_symlink():
        raise URTError("recovery_path", f"Symlink path components are forbidden: {path}")
    resolved = path.resolve(strict=False)
    if not allow_missing and not resolved.exists():
        raise URTError("recovery_missing", f"Required store file does not exist: {resolved}")
    if resolved.exists() and not resolved.is_file():
        raise URTError("recovery_path", f"Expected regular file path: {resolved}")
    return resolved


def _sha256_file(path: Path) -> tuple[str, int]:
    data = path.read_bytes()
    return hashlib.sha256(data).hexdigest(), len(data)


def _sidecars(path: Path) -> list[str]:
    found: list[str] = []
    for suffix in ("-wal", "-shm", "-journal"):
        cand = Path(str(path) + suffix)
        if cand.exists():
            found.append(suffix)
    return found


def _atomic_write_bytes(dst: Path, data: bytes) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.parent / f".{dst.name}.tmp-{os.getpid()}"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        view = memoryview(data)
        while view:
            written = os.write(fd, view)
            view = view[written:]
        os.fsync(fd)
    except BaseException:
        os.close(fd)
        if tmp.exists():
            tmp.unlink()
        raise
    else:
        os.close(fd)
    os.replace(tmp, dst)


def _atomic_copy_file(src: Path, dst: Path) -> tuple[str, int]:
    raw = src.read_bytes()
    src_hash = hashlib.sha256(raw).hexdigest()
    _atomic_write_bytes(dst, raw)
    dst_hash, dst_len = _sha256_file(dst)
    if dst_hash != src_hash or dst_len != len(raw):
        raise URTError("recovery_io", f"Copy verification failed for {dst}")
    return dst_hash, dst_len


def _atomic_write_json(dst: Path, payload: dict[str, Any]) -> None:
    encoded = (json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8")
    _atomic_write_bytes(dst, encoded)


@contextmanager
def _ro_connect(path: Path):
    db = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=10, isolation_level=None)
    db.row_factory = sqlite3.Row
    try:
        db.execute("BEGIN")
        yield db
    finally:
        db.close()


def _inspect_registry(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"path": str(path), "kind": "registry", "status": "missing"}
    sha, size = _sha256_file(path)
    base: dict[str, Any] = {
        "path": str(path),
        "kind": "registry",
        "sha256": sha,
        "bytes": size,
        "sidecars": _sidecars(path),
    }
    try:
        with _ro_connect(path) as db:
            jmode = db.execute("PRAGMA journal_mode").fetchone()
            base["journal_mode"] = jmode[0] if jmode else None
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
            if "urt_meta" not in tables:
                return {**base, "status": "foreign_database", "reason": "Missing urt_meta table"}
            meta_cols = {r[1] for r in db.execute("PRAGMA table_info(urt_meta)")}
            if not {"key", "value"} <= meta_cols:
                return {**base, "status": "corrupt", "reason": "Registry urt_meta columns invalid"}
            meta = dict(db.execute("SELECT key, value FROM urt_meta"))
            ver = meta.get("schema_version")
            base["schema_version"] = ver
            if ver == _REGISTRY_VERSION:
                expected_cols = _REGISTRY_COLUMNS
                target_status = "up_to_date"
            elif ver == "0":
                expected_cols = _REGISTRY_V0_COLUMNS
                target_status = "migratable"
            else:
                return {**base, "status": "unsupported_version", "reason": f"Unsupported registry schema_version={ver!r}"}
            for table, cols in expected_cols.items():
                if table not in tables:
                    return {**base, "status": "corrupt", "reason": f"Missing table {table}"}
                actual = [(r[1], r[2].upper(), r[3], r[5]) for r in db.execute(f"PRAGMA table_info({table})")]
                if actual != cols:
                    return {**base, "status": "corrupt", "reason": f"Unexpected layout on {table}"}
            ref_count = db.execute("SELECT COUNT(*) FROM references_store").fetchone()[0]
            anch_count = db.execute("SELECT COUNT(*) FROM anchors_store").fetchone()[0]
            return {
                **base,
                "status": target_status,
                "counts": {"references": ref_count, "anchors": anch_count},
                "target_ids": [],
            }
    except sqlite3.Error as exc:
        return {**base, "status": "corrupt", "reason": str(exc)}


def _inspect_ledger(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"path": str(path), "kind": "ledger", "status": "missing"}
    sha, size = _sha256_file(path)
    base: dict[str, Any] = {
        "path": str(path),
        "kind": "ledger",
        "sha256": sha,
        "bytes": size,
        "sidecars": _sidecars(path),
    }
    try:
        with _ro_connect(path) as db:
            jmode = db.execute("PRAGMA journal_mode").fetchone()
            base["journal_mode"] = jmode[0] if jmode else None
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
            if "meta" not in tables:
                return {**base, "status": "foreign_database", "reason": "Missing meta table"}
            meta_cols = {r[1] for r in db.execute("PRAGMA table_info(meta)")}
            if not {"key", "value"} <= meta_cols:
                return {**base, "status": "corrupt", "reason": "Ledger meta columns invalid"}
            meta = dict(db.execute("SELECT key, value FROM meta"))
            if meta.get("kind") != _LEDGER_KIND:
                return {**base, "status": "foreign_database", "reason": f"Unexpected meta.kind={meta.get('kind')!r}"}
            ver = meta.get("schema_version")
            base["schema_version"] = ver
            if ver == _LEDGER_VERSION:
                expected_cols = _LEDGER_COLUMNS
                target_status = "up_to_date"
            elif ver == "1":
                expected_cols = _LEDGER_V1_COLUMNS
                target_status = "migratable"
            else:
                return {**base, "status": "unsupported_version", "reason": f"Unsupported ledger schema_version={ver!r}"}
            for table, cols in expected_cols.items():
                if table not in tables:
                    return {**base, "status": "corrupt", "reason": f"Missing table {table}"}
                actual = [(r[1], r[2].upper(), r[3], r[5], r[4]) for r in db.execute(f"PRAGMA table_info({table})")]
                if actual != cols:
                    return {**base, "status": "corrupt", "reason": f"Unexpected layout on {table}"}

            bindings_summary: list[dict[str, Any]] = []
            target_ids: set[str] = set()
            for row in db.execute("SELECT * FROM bindings ORDER BY id"):
                b_dict = dict(row)
                ctx_dig = b_dict.get("context_digest")
                if ctx_dig is None:
                    ctx_dig = digest(read_json(b_dict["context"]))
                target_ids.add(b_dict["target_id"])
                bindings_summary.append({
                    "id": b_dict["id"],
                    "digest": b_dict["digest"],
                    "context_digest": ctx_dig,
                    "target_id": b_dict["target_id"],
                })

            counts = {"acknowledged": 0, "pending": 0, "unconfirmed": 0, "not_submitted": 0}
            pending_dues: list[str] = []
            for row in db.execute("SELECT status, due FROM deliveries ORDER BY due, goal_id"):
                st = row["status"]
                counts[st] = counts.get(st, 0) + 1
                if st in {"pending", "unconfirmed"}:
                    pending_dues.append(row["due"])

            controls = [
                {"key": r["key"], "value": json.loads(r["value"])}
                for r in db.execute("SELECT key, value FROM meta WHERE key LIKE 'binding_control/v1:%' ORDER BY key")
            ]

            return {
                **base,
                "status": target_status,
                "bindings": bindings_summary,
                "target_ids": sorted(target_ids),
                "delivery_counts": counts,
                "pending_range": {
                    "count": len(pending_dues),
                    "min_due": pending_dues[0] if pending_dues else None,
                    "max_due": pending_dues[-1] if pending_dues else None,
                },
                "controls_count": len(controls),
            }
    except (sqlite3.Error, URTError, ValueError) as exc:
        return {**base, "status": "corrupt", "reason": str(exc)}


def _inspect_state(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"path": str(path), "kind": "state", "status": "missing"}
    sha, size = _sha256_file(path)
    base: dict[str, Any] = {
        "path": str(path),
        "kind": "state",
        "sha256": sha,
        "bytes": size,
        "sidecars": _sidecars(path),
    }
    try:
        with _ro_connect(path) as db:
            jmode = db.execute("PRAGMA journal_mode").fetchone()
            base["journal_mode"] = jmode[0] if jmode else None
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
            if "meta" not in tables:
                return {**base, "status": "foreign_database", "reason": "Missing meta table"}
            meta_cols = {r[1] for r in db.execute("PRAGMA table_info(meta)")}
            if not {"key", "value"} <= meta_cols:
                return {**base, "status": "corrupt", "reason": "State meta columns invalid"}
            meta = dict(db.execute("SELECT key, value FROM meta"))
            if meta.get("kind") != _STATE_KIND:
                return {**base, "status": "foreign_database", "reason": f"Unexpected meta.kind={meta.get('kind')!r}"}
            ver = meta.get("schema_version")
            base["schema_version"] = ver
            if ver == _STATE_VERSION:
                expected_cols = _STATE_COLUMNS
                target_status = "up_to_date"
            elif ver == "0":
                expected_cols = _STATE_V0_COLUMNS
                target_status = "migratable"
            else:
                return {**base, "status": "unsupported_version", "reason": f"Unsupported state schema_version={ver!r}"}
            for table, cols in expected_cols.items():
                if table not in tables:
                    return {**base, "status": "corrupt", "reason": f"Missing table {table}"}
                actual = [(r[1], r[2].upper(), r[3], r[5]) for r in db.execute(f"PRAGMA table_info({table})")]
                if actual != cols:
                    return {**base, "status": "corrupt", "reason": f"Unexpected layout on {table}"}

            jobs = db.execute("SELECT * FROM jobs").fetchall()
            if len(jobs) != 1:
                return {**base, "status": "corrupt", "reason": f"Expected 1 job row, found {len(jobs)}"}
            job = dict(jobs[0])
            cfg = read_json(job["config"])
            if digest(cfg) != job["config_digest"]:
                return {**base, "status": "corrupt", "reason": "Materializer config digest mismatch"}
            batches = db.execute("SELECT status, after_us, before_us FROM batches ORDER BY sequence").fetchall()
            batch_counts: dict[str, int] = {}
            pending_bounds: list[tuple[int, int]] = []
            for b in batches:
                st = b["status"]
                batch_counts[st] = batch_counts.get(st, 0) + 1
                if st != "completed":
                    pending_bounds.append((b["after_us"], b["before_us"]))
            return {
                **base,
                "status": target_status,
                "job": {
                    "id": job["id"],
                    "config_digest": job["config_digest"],
                    "target_id": cfg["target_id"],
                    "cursor_us": job["cursor_us"],
                    "sequence": job["sequence"],
                    "fence": job["fence"],
                    "lease_owner": job["lease_owner"],
                    "lease_until_us": job["lease_until_us"],
                    "active_batch_id": job["active_batch_id"],
                },
                "target_ids": [cfg["target_id"]],
                "batch_counts": batch_counts,
                "pending_batch_range": {
                    "count": len(pending_bounds),
                    "min_after_us": min((x[0] for x in pending_bounds), default=None),
                    "max_before_us": max((x[1] for x in pending_bounds), default=None),
                },
            }
    except (sqlite3.Error, URTError, ValueError) as exc:
        return {**base, "status": "corrupt", "reason": str(exc)}


def _inspect_autodo(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"path": str(path), "kind": "autodo", "status": "missing"}
    sha, size = _sha256_file(path)
    base: dict[str, Any] = {"path": str(path), "kind": "autodo", "sha256": sha, "bytes": size}
    try:
        preflight_autodo_store(path)
    except URTError as exc:
        if exc.code == "autodo_migration_required":
            return {**base, "status": "legacy_v1", "schema_version": "1", "target_ids": ["autodo-sqlite-path/v1:" + path.as_uri()]}
        return {**base, "status": "foreign_database", "reason": exc.message}
    with _ro_connect(path) as db:
        meta = dict(db.execute("SELECT key, value FROM meta"))
        ident = _store_identity({
            "schema": "autodo.store-identity/v1",
            "database_uuid": meta.get("database_uuid"),
            "generation": int(meta["generation"]),
        })
        tid = f"autodo-store/v1:{ident['database_uuid']}:{ident['generation']}"
        return {
            **base,
            "status": "up_to_date",
            "schema_version": meta.get("schema_version"),
            "identity": ident,
            "target_ids": [tid],
        }


def preflight_urt_stores(
    *,
    registry_path: str | Path | None = None,
    ledger_path: str | Path | None = None,
    state_path: str | Path | None = None,
    autodo_db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Read-only inspection of URT stores and optional Autodo Store without mutating bytes or journal modes."""
    if not any(p is not None for p in (registry_path, ledger_path, state_path, autodo_db_path)):
        raise URTError("invalid_recovery_request", "At least one store path must be supplied")

    stores: dict[str, Any] = {}
    if registry_path is not None:
        stores["registry"] = _inspect_registry(_ensure_nonsymlink(registry_path))
    if ledger_path is not None:
        stores["ledger"] = _inspect_ledger(_ensure_nonsymlink(ledger_path))
    if state_path is not None:
        stores["state"] = _inspect_state(_ensure_nonsymlink(state_path))
    if autodo_db_path is not None:
        stores["autodo"] = _inspect_autodo(_ensure_nonsymlink(autodo_db_path))

    observed_targets: set[str] = set()
    for name in ("ledger", "state"):
        entry = stores.get(name)
        if entry and entry.get("target_ids"):
            observed_targets.update(entry["target_ids"])
    autodo_targets = set(stores.get("autodo", {}).get("target_ids", []))
    all_targets = observed_targets | autodo_targets

    if not all_targets:
        alignment = "none"
    elif autodo_targets and observed_targets and observed_targets != autodo_targets:
        alignment = "mismatched"
    elif len(all_targets) > 1:
        alignment = "mismatched"
    else:
        alignment = "aligned"

    return {
        "schema": _PREFLIGHT_SCHEMA,
        "read_only": True,
        "target_alignment": alignment,
        "observed_targets": sorted(all_targets),
        "stores": stores,
    }


def _assert_no_active_lease(preflight: dict[str, Any], now: datetime | None) -> None:
    if now is None:
        return
    state = preflight["stores"].get("state")
    if not state or "job" not in state:
        return
    until = state["job"].get("lease_until_us")
    if until is not None and until > _us(ensure_utc(now)):
        raise URTError("active_writer_lease", "Stop active Materializer writer lease before backup/migration")


def _assert_migratable_or_current(preflight: dict[str, Any]) -> None:
    for name, info in preflight["stores"].items():
        if name == "autodo":
            continue
        if info["status"] not in {"up_to_date", "migratable"}:
            raise URTError(
                "migration_refused",
                f"Store {name} status={info['status']} ({info.get('reason', 'not eligible')}); zero DDL executed",
            )


def backup_urt_stores(
    *,
    backup_dir: str | Path,
    registry_path: str | Path | None = None,
    ledger_path: str | Path | None = None,
    state_path: str | Path | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Create a byte-verified backup manifest of URT stores without overwriting existing backups."""
    bdir = Path(backup_dir).expanduser()
    if bdir.is_symlink() or bdir.parent.is_symlink():
        raise URTError("recovery_path", f"Symlink path forbidden in backup_dir: {bdir}")
    bdir = bdir.resolve()
    if bdir.exists() and any(bdir.iterdir()):
        raise URTError("backup_exists", f"Refusing to overwrite non-empty backup directory: {bdir}")

    pre = preflight_urt_stores(registry_path=registry_path, ledger_path=ledger_path, state_path=state_path)
    _assert_migratable_or_current(pre)
    _assert_no_active_lease(pre, now)

    bdir.mkdir(parents=True, exist_ok=True)
    manifest_stores: dict[str, Any] = {}
    for name in ("registry", "ledger", "state"):
        info = pre["stores"].get(name)
        if not info:
            continue
        src = Path(info["path"])
        rel = f"{name}.sqlite3"
        dst = bdir / rel
        copied_sha, copied_bytes = _atomic_copy_file(src, dst)
        if copied_sha != info["sha256"]:
            raise URTError("backup_integrity_error", f"Source {name} mutated during backup copy")
        summary = {
            k: deepcopy(info[k])
            for k in ("counts", "bindings", "delivery_counts", "pending_range", "controls_count", "job", "batch_counts", "pending_batch_range")
            if k in info
        }
        manifest_stores[name] = {
            "relative_backup": rel,
            "original_path": info["path"],
            "schema_version": info.get("schema_version"),
            "sha256": copied_sha,
            "bytes": copied_bytes,
            "target_ids": list(info.get("target_ids", [])),
            "summary": summary,
        }

    manifest = {
        "schema": _MANIFEST_SCHEMA,
        "created_at": format_instant(ensure_utc(now or datetime.now(timezone.utc))),
        "atomic_cross_db_transaction": False,
        "target_alignment": pre["target_alignment"],
        "observed_targets": pre["observed_targets"],
        "stores": manifest_stores,
    }
    manifest_path = bdir / "manifest.json"
    _atomic_write_json(manifest_path, manifest)
    return {"manifest_path": str(manifest_path), **manifest}


def _load_and_verify_manifest(manifest_path: str | Path, requested: dict[str, Path | None]) -> tuple[Path, dict[str, Any]]:
    mpath = _ensure_nonsymlink(manifest_path, allow_missing=False)
    try:
        manifest = read_json(mpath.read_bytes())
    except URTError as exc:
        raise URTError("invalid_recovery_manifest", f"Invalid manifest JSON: {exc.message}") from exc
    if not isinstance(manifest, dict) or manifest.get("schema") != _MANIFEST_SCHEMA or not isinstance(manifest.get("stores"), dict):
        raise URTError("invalid_recovery_manifest", "Expected closed urt.recovery-manifest/v1 manifest")

    stores_meta = manifest["stores"]
    for name, target in requested.items():
        if target is None:
            continue
        if name not in stores_meta or not isinstance(stores_meta[name], dict):
            raise URTError("invalid_recovery_manifest", f"Manifest missing requested store entry {name!r}")

    for name, entry in stores_meta.items():
        rel = entry.get("relative_backup")
        expected_sha = entry.get("sha256")
        expected_bytes = entry.get("bytes")
        if (
            not isinstance(rel, str)
            or "/" in rel
            or "\\" in rel
            or rel in ("", ".", "..")
            or not isinstance(expected_sha, str)
            or not _SHA256_RE.fullmatch(expected_sha)
            or type(expected_bytes) is not int
            or expected_bytes < 1
        ):
            raise URTError("invalid_recovery_manifest", f"Incomplete manifest record for store {name!r}")
        bfile = _ensure_nonsymlink(mpath.parent / rel, allow_missing=False)
        actual_sha, actual_bytes = _sha256_file(bfile)
        if actual_sha != expected_sha or actual_bytes != expected_bytes:
            raise URTError("backup_digest_mismatch", f"Backup file {rel} failed SHA-256 verification")

    return mpath, manifest


def _migrate_registry_db(path: Path) -> None:
    with sqlite_connection(path, mode="rw", error_code="recovery_io") as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            ver = db.execute("SELECT value FROM urt_meta WHERE key='schema_version'").fetchone()[0]
            if ver == "0":
                db.execute("ALTER TABLE anchors_store ADD COLUMN evidence TEXT")
                db.execute("UPDATE urt_meta SET value=? WHERE key='schema_version'", (_REGISTRY_VERSION,))
            for table, expected in _REGISTRY_COLUMNS.items():
                actual = [(r[1], r[2].upper(), r[3], r[5]) for r in db.execute(f"PRAGMA table_info({table})")]
                if actual != expected:
                    raise URTError("registry_corrupt", f"Post-migration registry table mismatch: {table}")
            db.commit()
        except BaseException:
            db.rollback()
            raise


def _migrate_ledger_db(path: Path) -> None:
    with sqlite_connection(path, mode="rw", error_code="recovery_io") as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            ver = db.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0]
            if ver == "1":
                db.execute(
                    """CREATE TABLE bindings_v2(
                        id TEXT PRIMARY KEY,digest TEXT NOT NULL,payload TEXT NOT NULL,
                        descriptor TEXT NOT NULL,context TEXT NOT NULL,context_digest TEXT NOT NULL,
                        target_id TEXT NOT NULL)"""
                )
                rows = db.execute("SELECT id, digest, payload, descriptor, context, target_id FROM bindings").fetchall()
                for r in rows:
                    ctx_digest = digest(read_json(r["context"]))
                    db.execute(
                        "INSERT INTO bindings_v2 VALUES(?,?,?,?,?,?,?)",
                        (r["id"], r["digest"], r["payload"], r["descriptor"], r["context"], ctx_digest, r["target_id"]),
                    )
                db.execute("DROP TABLE bindings")
                db.execute("ALTER TABLE bindings_v2 RENAME TO bindings")
                db.execute("UPDATE meta SET value=? WHERE key='schema_version'", (_LEDGER_VERSION,))
            DeliveryLedger._guard(db)
            db.commit()
        except BaseException:
            db.rollback()
            raise


def _migrate_state_db(path: Path) -> None:
    with sqlite_connection(path, mode="rw", error_code="recovery_io") as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            ver = db.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0]
            if ver == "0":
                db.execute("ALTER TABLE jobs ADD COLUMN ledger_path TEXT")
                db.execute("ALTER TABLE jobs ADD COLUMN last_error TEXT")
                db.execute("UPDATE meta SET value=? WHERE key='schema_version'", (_STATE_VERSION,))
            for table, expected in _STATE_COLUMNS.items():
                actual = [(r[1], r[2].upper(), r[3], r[5]) for r in db.execute(f"PRAGMA table_info({table})")]
                if actual != expected:
                    raise URTError("materializer_corrupt", f"Post-migration state table mismatch: {table}")
            db.commit()
        except BaseException:
            db.rollback()
            raise


def migrate_urt_stores(
    *,
    work_dir: str | Path,
    registry_path: str | Path | None = None,
    ledger_path: str | Path | None = None,
    state_path: str | Path | None = None,
    now: datetime | None = None,
    fault_hook: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Explicit, resumable multi-store schema migration with pre-DDL backup and step journal."""
    if not any(p is not None for p in (registry_path, ledger_path, state_path)):
        raise URTError("invalid_recovery_request", "At least one store path must be supplied")

    wdir = Path(work_dir).expanduser()
    if wdir.is_symlink() or wdir.parent.is_symlink():
        raise URTError("recovery_path", f"Symlink forbidden in work_dir: {wdir}")
    wdir = wdir.resolve()

    requested = {
        k: _ensure_nonsymlink(v, allow_missing=False) if v is not None else None
        for k, v in (("registry", registry_path), ("ledger", ledger_path), ("state", state_path))
    }

    journal_path = wdir / "migration-journal.json"
    backup_dir = wdir / "backup"
    manifest_path = backup_dir / "manifest.json"

    if journal_path.exists():
        journal = read_json(journal_path.read_bytes())
        if not isinstance(journal, dict) or journal.get("schema") != _JOURNAL_SCHEMA:
            raise URTError("invalid_recovery_manifest", "Unsupported migration-journal.json")
        _, manifest = _load_and_verify_manifest(manifest_path, requested)
        if journal["status"] == "completed":
            pre_now = preflight_urt_stores(
                registry_path=registry_path, ledger_path=ledger_path, state_path=state_path
            )
            _assert_migratable_or_current(pre_now)
            return {
                "schema": _MIGRATION_SCHEMA,
                "status": "completed",
                "already_migrated": True,
                "resumed": False,
                "manifest_path": str(manifest_path),
                "journal_path": str(journal_path),
                "steps_executed": [],
                "preflight_after": pre_now,
            }
        resumed = True
    else:
        resumed = False
        pre = preflight_urt_stores(registry_path=registry_path, ledger_path=ledger_path, state_path=state_path)
        _assert_migratable_or_current(pre)
        _assert_no_active_lease(pre, now)
        backup_info = backup_urt_stores(
            backup_dir=backup_dir,
            registry_path=registry_path,
            ledger_path=ledger_path,
            state_path=state_path,
            now=now,
        )
        steps = {
            name: {
                "path": str(requested[name]),
                "initial_version": pre["stores"][name]["schema_version"],
                "initial_status": pre["stores"][name]["status"],
                "status": "pending",
            }
            for name in ("registry", "ledger", "state")
            if requested[name] is not None
        }
        journal = {
            "schema": _JOURNAL_SCHEMA,
            "status": "in_progress",
            "manifest_path": backup_info["manifest_path"],
            "steps": steps,
        }
        _atomic_write_json(journal_path, journal)

    migrators = {
        "registry": _migrate_registry_db,
        "ledger": _migrate_ledger_db,
        "state": _migrate_state_db,
    }
    executed: list[str] = []
    for name in ("registry", "ledger", "state"):
        step = journal["steps"].get(name)
        if not step or step["status"] == "completed":
            continue
        target_file = Path(step["path"])
        if fault_hook is not None:
            fault_hook(f"before_ddl:{name}")
        migrators[name](target_file)
        if fault_hook is not None:
            fault_hook(f"after_ddl_before_journal:{name}")
        post_sha, post_bytes = _sha256_file(target_file)
        step["status"] = "completed"
        step["post_sha256"] = post_sha
        step["post_bytes"] = post_bytes
        _atomic_write_json(journal_path, journal)
        executed.append(name)

    pre_after = preflight_urt_stores(registry_path=registry_path, ledger_path=ledger_path, state_path=state_path)
    for name in ("registry", "ledger", "state"):
        if name in pre_after["stores"] and pre_after["stores"][name]["status"] != "up_to_date":
            raise URTError("migration_failed", f"Store {name} is {pre_after['stores'][name]['status']} after migration")

    journal["status"] = "completed"
    _atomic_write_json(journal_path, journal)
    return {
        "schema": _MIGRATION_SCHEMA,
        "status": "completed",
        "already_migrated": False,
        "resumed": resumed,
        "manifest_path": str(manifest_path),
        "journal_path": str(journal_path),
        "steps_executed": executed,
        "preflight_after": pre_after,
    }


def rollback_urt_stores(
    *,
    manifest_path: str | Path,
    registry_path: str | Path | None = None,
    ledger_path: str | Path | None = None,
    state_path: str | Path | None = None,
) -> dict[str, Any]:
    """Verify backup manifest hashes and deterministically restore pre-mutation copies without assuming cross-DB transactions."""
    requested = {
        k: _ensure_nonsymlink(v, allow_missing=True) if v is not None else None
        for k, v in (("registry", registry_path), ("ledger", ledger_path), ("state", state_path))
    }
    if not any(v is not None for v in requested.values()):
        raise URTError("invalid_recovery_request", "At least one destination store path must be supplied")

    mpath, manifest = _load_and_verify_manifest(manifest_path, requested)
    restored: dict[str, Any] = {}
    for name, dst in requested.items():
        if dst is None:
            continue
        entry = manifest["stores"][name]
        src = mpath.parent / entry["relative_backup"]
        sha, size = _atomic_copy_file(src, dst)
        restored[name] = {
            "path": str(dst),
            "backup": str(src),
            "sha256": sha,
            "bytes": size,
            "matches_manifest": sha == entry["sha256"] and size == entry["bytes"],
        }

    pre = preflight_urt_stores(registry_path=registry_path, ledger_path=ledger_path, state_path=state_path)
    return {
        "schema": _ROLLBACK_SCHEMA,
        "atomic_cross_db_transaction": False,
        "manifest_path": str(mpath),
        "restored_stores": restored,
        "preflight_after": pre,
    }


def _rebind_restored_ledger(ledger_path: Path, *, sink: StoreSink, expected_old_target_id: str | None) -> dict[str, Any]:
    new_target = sink.target_id
    with sqlite_connection(ledger_path, mode="rw", error_code="ledger_io") as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            DeliveryLedger._guard(db)
            bindings = db.execute("SELECT * FROM bindings ORDER BY id").fetchall()
            verified_total = 0
            upgraded_bindings: list[str] = []
            for b in bindings:
                bid = b["id"]
                cur_target = b["target_id"]
                needs_upgrade = cur_target != new_target
                if needs_upgrade:
                    if not expected_old_target_id or cur_target != expected_old_target_id:
                        raise URTError(
                            "restore_handoff_blocked",
                            f"Binding {bid} target {cur_target} does not match expected old target {expected_old_target_id!r}",
                        )
                rows = db.execute("SELECT * FROM deliveries WHERE binding_id=? ORDER BY goal_id", (bid,)).fetchall()
                receipt_updates: list[tuple[str, str]] = []
                for raw in rows:
                    item = DeliveryLedger._decode(raw)
                    attempts, status = item["attempts"], item["status"]
                    if status != "acknowledged" and attempts == 0:
                        continue
                    frozen = item["goal_spec"]
                    if not isinstance(frozen, dict) or frozen.get("id") != item["goal_id"] or _spec_digest(frozen) != item["spec_digest"]:
                        raise URTError("restore_handoff_blocked", f"Goal {item['goal_id']} frozen spec is incomplete")
                    try:
                        receipt = sink.get_goal(item["goal_id"])
                    except Exception as exc:
                        raise URTError("restore_handoff_blocked", f"Readback failed for goal {item['goal_id']}: {exc}") from exc
                    if (
                        not isinstance(receipt, dict)
                        or receipt.get("id") != item["goal_id"]
                        or not isinstance(receipt.get("spec"), dict)
                        or _legacy_spec_bytes(receipt["spec"]) != _legacy_spec_bytes(frozen)
                    ):
                        raise URTError("restore_handoff_blocked", f"Readback spec mismatch for goal {item['goal_id']}")
                    verified_total += 1
                    if needs_upgrade and status == "acknowledged":
                        prev = item["receipt"]
                        upgraded_receipt = {
                            "id": item["goal_id"],
                            "spec_digest": item["spec_digest"],
                            "spec_digest_profile": "autodo-python-json/v1",
                            "target_id": new_target,
                            "status": receipt.get("status"),
                            "revision": receipt.get("revision"),
                            "reason": receipt.get("reason"),
                            "target_upgrade_schema": "urt.target-restore-rebind/v1",
                            "previous_receipt_target_id": cur_target,
                            "previous_receipt_digest": digest(prev) if isinstance(prev, dict) else None,
                        }
                        receipt_updates.append((canonical_bytes(upgraded_receipt).decode(), item["goal_id"]))
                if needs_upgrade:
                    audit_key = "target_restore_rebind/v1:" + digest(f"{bid}:{cur_target}:{new_target}")
                    audit_val = canonical_bytes({
                        "schema": "urt.target-restore-rebind/v1",
                        "binding_id": bid,
                        "old_target_id": cur_target,
                        "new_target_id": new_target,
                        "verified_existing_goals": verified_total,
                    }).decode()
                    db.execute("UPDATE bindings SET target_id=? WHERE id=? AND target_id=?", (new_target, bid, cur_target))
                    db.executemany("UPDATE deliveries SET receipt=? WHERE goal_id=?", receipt_updates)
                    db.execute("INSERT OR REPLACE INTO meta(key,value) VALUES(?,?)", (audit_key, audit_val))
                    upgraded_bindings.append(bid)
            db.commit()
            return {"verified_existing_goals": verified_total, "upgraded_bindings": upgraded_bindings}
        except BaseException:
            db.rollback()
            raise


def _rebind_restored_state(state_path: Path, *, sink: StoreSink, expected_old_target_id: str | None) -> dict[str, Any]:
    new_target = sink.target_id
    with sqlite_connection(state_path, mode="rw", error_code="materializer_io") as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            row = db.execute("SELECT id, config, config_digest, cursor_us, fence FROM jobs").fetchone()
            cfg = read_json(row["config"])
            cur_target = cfg["target_id"]
            if cur_target == new_target:
                db.commit()
                return {"rebound": False, "target_id": cur_target}
            if not expected_old_target_id or cur_target != expected_old_target_id:
                raise URTError(
                    "restore_handoff_blocked",
                    f"Materializer state target {cur_target} does not match expected old target {expected_old_target_id!r}",
                )
            cfg["target_id"] = new_target
            encoded = canonical_bytes(cfg).decode()
            new_digest = digest(cfg)
            db.execute("UPDATE jobs SET config=?, config_digest=? WHERE id=?", (encoded, new_digest, row["id"]))
            db.execute(
                "INSERT OR REPLACE INTO meta(key,value) VALUES(?,?)",
                (
                    "target_restore_rebind/v1:" + row["id"],
                    canonical_bytes({
                        "schema": "urt.target-restore-rebind/v1",
                        "old_target_id": cur_target,
                        "new_target_id": new_target,
                        "preserved_cursor_us": row["cursor_us"],
                        "preserved_fence": row["fence"],
                    }).decode(),
                ),
            )
            db.commit()
            return {"rebound": True, "old_target_id": cur_target, "new_target_id": new_target}
        except BaseException:
            db.rollback()
            raise


def restore_urt_stores(
    *,
    manifest_path: str | Path,
    registry_path: str | Path | None = None,
    ledger_path: str | Path | None = None,
    state_path: str | Path | None = None,
    sink: StoreSink | None = None,
    expected_old_target_id: str | None = None,
    rebind_on_identity_change: bool = False,
) -> dict[str, Any]:
    """Restore verified backups and gate handoff on URT-003 Store UUID/generation readback proof."""
    rb = rollback_urt_stores(
        manifest_path=manifest_path,
        registry_path=registry_path,
        ledger_path=ledger_path,
        state_path=state_path,
    )
    pre = rb["preflight_after"]
    target_rebind: dict[str, Any] = {"ledger": None, "state": None}

    if sink is not None:
        if not isinstance(sink, StoreSink) or sink._identity is None:
            raise URTError(
                "target_upgrade_requires_identity",
                "Post-restore target verification requires StoreSink with durable UUID/generation identity",
            )
        if ledger_path is not None:
            lpath = _ensure_nonsymlink(ledger_path, allow_missing=False)
            bindings = pre["stores"]["ledger"].get("bindings", [])
            if (
                expected_old_target_id is not None
                and expected_old_target_id.startswith("autodo-sqlite-path/v1:")
                and any(b["target_id"] == expected_old_target_id for b in bindings)
            ):
                ledger_obj = DeliveryLedger(lpath)
                results = []
                for b in bindings:
                    if b["target_id"] == expected_old_target_id:
                        try:
                            results.append(
                                ledger_obj.upgrade_target(
                                    b["id"], expected_old_target=expected_old_target_id, sink=sink
                                )
                            )
                        except URTError as exc:
                            raise URTError("restore_handoff_blocked", exc.message) from exc
                target_rebind["ledger"] = {"mode": "legacy_upgrade_target", "results": results}
            else:
                if any(b["target_id"] != sink.target_id for b in bindings) and not rebind_on_identity_change:
                    raise URTError(
                        "restore_handoff_blocked",
                        "Restored ledger target UUID/generation differs from Store; explicit rebind and readback proof required",
                    )
                target_rebind["ledger"] = _rebind_restored_ledger(
                    lpath, sink=sink, expected_old_target_id=expected_old_target_id
                )

        if state_path is not None:
            spath = _ensure_nonsymlink(state_path, allow_missing=False)
            st_target = pre["stores"]["state"]["job"]["target_id"]
            if st_target != sink.target_id and not rebind_on_identity_change:
                raise URTError(
                    "restore_handoff_blocked",
                    "Restored Materializer target UUID/generation differs from Store; handoff remains blocked",
                )
            target_rebind["state"] = _rebind_restored_state(
                spath, sink=sink, expected_old_target_id=expected_old_target_id
            )

        pre = preflight_urt_stores(registry_path=registry_path, ledger_path=ledger_path, state_path=state_path)

    return {
        "schema": _RESTORE_SCHEMA,
        "atomic_cross_db_transaction": False,
        "manifest_path": rb["manifest_path"],
        "restored_stores": rb["restored_stores"],
        "target_rebind": target_rebind,
        "handoff_allowed": pre["target_alignment"] in {"aligned", "none"} if sink is not None else False,
        "preflight_after": pre,
    }


__all__ = [
    "backup_urt_stores",
    "migrate_urt_stores",
    "preflight_urt_stores",
    "restore_urt_stores",
    "rollback_urt_stores",
]
