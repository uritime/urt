"""Controlled multi-version TZif loading, bounded horizon diff, and cutover planning.

This module deliberately avoids ``zoneinfo.reset_tzpath`` and any host tzdb
fallback.  Every TZif release is loaded from explicit local bytes with SHA-256
verification, and cutover planning inspects Materializer / DeliveryLedger state
strictly read-only without importing Autodo or submitting goals.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import re
import sqlite3
import stat
import struct
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping
from zoneinfo import ZoneInfo

from .canonical import MAX_JSON_BYTES, canonical_bytes, digest, read_json, reference_uri
from .errors import URTError
from .occurrences import Occurrence
from .recurrence import _validate_tzid, expand_schedule, normalize_schedule
from .timeutil import ensure_utc, format_instant, parse_instant, parse_local


_UTC = timezone.utc
_IANA_RE = re.compile(r"[0-9]{4}[a-z]+\Z")
_SHA256_RE = re.compile(r"[0-9a-f]{64}\Z")
_MAX_ZONE_BYTES = 4 * 1024 * 1024
_POSIX_EPOCH = datetime(1970, 1, 1, tzinfo=_UTC)


def _fail(code: str, message: str) -> None:
    raise URTError(code, message)


def _validate_iana(value: Any) -> str:
    if not isinstance(value, str) or not 5 <= len(value) <= 32 or not _IANA_RE.fullmatch(value):
        _fail("invalid_tzdb_source", "TZif source requires iana matching ^[0-9]{4}[a-z]+$ with length 5..32")
    return value


def _validate_sha256(value: Any) -> str:
    if not isinstance(value, str) or not _SHA256_RE.fullmatch(value):
        _fail("invalid_tzdb_source", "TZif entry requires a 64-char lowercase hex sha256")
    return value


def _validate_size_bytes(value: Any) -> int:
    if type(value) is not int or not 44 <= value <= _MAX_ZONE_BYTES:
        _fail("invalid_tzdb_source", f"TZif entry size_bytes must be an integer in 44..{_MAX_ZONE_BYTES}")
    return value


def _verify_tzif_bytes(tzid: str, raw: bytes, expected_sha256: str, expected_size: int) -> ZoneInfo:
    if len(raw) != expected_size:
        _fail("tzdb_hash_mismatch", f"TZif byte size mismatch for {tzid!r}: expected {expected_size}, got {len(raw)}")
    actual_sha = hashlib.sha256(raw).hexdigest()
    if actual_sha != expected_sha256:
        _fail("tzdb_hash_mismatch", f"TZif SHA-256 mismatch for {tzid!r}: expected {expected_sha256}, got {actual_sha}")
    if len(raw) < 44 or raw[:4] != b"TZif":
        _fail("invalid_tzdb_source", f"Zone payload for {tzid!r} does not start with TZif header")
    try:
        return ZoneInfo.from_file(io.BytesIO(raw), key=tzid)
    except (OSError, ValueError) as exc:
        raise URTError("invalid_tzdb_source", f"Zone payload for {tzid!r} could not be parsed as TZif: {exc}") from exc


@dataclass(frozen=True)
class _ZoneEntry:
    tzid: str
    sha256: str
    size_bytes: int
    data: bytes


class TzifSource:
    """Isolated in-memory catalog of explicitly verified local TZif zone bytes."""

    def __init__(self, iana: str, entries: Mapping[str, _ZoneEntry], *, label: str = "explicit") -> None:
        self._iana = _validate_iana(iana)
        if not entries:
            _fail("invalid_tzdb_source", "TZif source must declare at least one zone")
        validated: dict[str, _ZoneEntry] = {}
        for tzid, entry in sorted(entries.items()):
            key = _validate_tzid(tzid)
            if not isinstance(entry, _ZoneEntry) or entry.tzid != key:
                _fail("invalid_tzdb_source", f"Invalid zone entry for {tzid!r}")
            _verify_tzif_bytes(key, entry.data, entry.sha256, entry.size_bytes)
            validated[key] = entry
        self._entries = validated
        self._label = label

    @property
    def iana(self) -> str:
        return self._iana

    @property
    def label(self) -> str:
        return self._label

    def tzids(self) -> list[str]:
        return sorted(self._entries)

    def has_zone(self, tzid: str) -> bool:
        key = _validate_tzid(tzid)
        return key in self._entries

    def _entry(self, tzid: str) -> _ZoneEntry:
        key = _validate_tzid(tzid)
        entry = self._entries.get(key)
        if entry is None:
            _fail("timezone_unavailable", f"IANA zone {key!r} is absent from explicit TZif source {self._iana!r}")
        _verify_tzif_bytes(key, entry.data, entry.sha256, entry.size_bytes)
        return entry

    def zone_metadata(self, tzid: str) -> dict[str, str]:
        entry = self._entry(tzid)
        return {"iana": self._iana, "sha256": entry.sha256}

    def zone_info_bytes(self, tzid: str) -> dict[str, Any]:
        entry = self._entry(tzid)
        return {"iana": self._iana, "sha256": entry.sha256, "size_bytes": entry.size_bytes}

    def zone_bytes(self, tzid: str) -> bytes:
        return bytes(self._entry(tzid).data)

    def load_zone(self, tzid: str) -> ZoneInfo:
        entry = self._entry(tzid)
        return ZoneInfo.from_file(io.BytesIO(entry.data), key=entry.tzid)


def _check_no_symlink_components(path: Path, *, stop_at: Path | None = None, code: str) -> None:
    target = path if path.is_absolute() else Path(os.path.abspath(path))
    if target.is_symlink():
        _fail(code, f"Symlinks are forbidden for {path}")
    current = target
    boundary = stop_at.resolve() if stop_at is not None else None
    while True:
        if current.is_symlink():
            _fail(code, f"Symlink path component forbidden: {current}")
        if boundary is not None and current == boundary:
            break
        if current == current.parent:
            break
        current = current.parent


def _read_regular_file(path: Path, *, max_bytes: int, missing_code: str, invalid_code: str, stop_at: Path | None = None) -> bytes:
    if path.is_symlink():
        _fail(invalid_code, f"Symlinked file is forbidden: {path}")
    if stop_at is not None:
        _check_no_symlink_components(path, stop_at=stop_at, code=invalid_code)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except FileNotFoundError as exc:
        raise URTError(missing_code, f"Required file does not exist: {path}") from exc
    except OSError as exc:
        raise URTError(invalid_code, f"Cannot open file without symlink traversal: {path}") from exc
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            _fail(invalid_code, f"Expected a regular file: {path}")
        if info.st_size > max_bytes:
            _fail(invalid_code, f"File exceeds {max_bytes}-byte safety bound: {path}")
        chunks: list[bytes] = []
        total = 0
        while True:
            block = os.read(fd, 65536)
            if not block:
                break
            total += len(block)
            if total > max_bytes:
                _fail(invalid_code, f"File exceeded {max_bytes}-byte bound while reading")
            chunks.append(block)
        return b"".join(chunks)
    finally:
        os.close(fd)


def _parse_tzif_bundle(payload: Mapping[str, Any], *, label: str) -> TzifSource:
    allowed = {"schema", "iana", "zones", "tzdata", "description"}
    if not isinstance(payload, Mapping) or not {"schema", "iana", "zones"} <= set(payload) or set(payload) - allowed:
        _fail("invalid_tzdb_source", "Expected a closed urt.tzif-bundle/v1 object")
    if payload.get("schema") != "urt.tzif-bundle/v1":
        _fail("invalid_tzdb_source", "TZif bundle schema must be urt.tzif-bundle/v1")
    iana = _validate_iana(payload["iana"])
    zones = payload["zones"]
    if not isinstance(zones, Mapping) or not zones or len(zones) > 1024:
        _fail("invalid_tzdb_source", "TZif bundle zones must map 1..1024 zone IDs")
    entries: dict[str, _ZoneEntry] = {}
    for tzid, spec in zones.items():
        key = _validate_tzid(tzid)
        if not isinstance(spec, Mapping) or set(spec) != {"sha256", "size_bytes", "tzif_base64"}:
            _fail("invalid_tzdb_source", f"TZif bundle entry {key!r} must contain sha256, size_bytes, and tzif_base64")
        sha256 = _validate_sha256(spec["sha256"])
        size_bytes = _validate_size_bytes(spec["size_bytes"])
        b64 = spec["tzif_base64"]
        if not isinstance(b64, str) or not b64 or len(b64) > _MAX_ZONE_BYTES * 2:
            _fail("invalid_tzdb_source", f"Invalid base64 payload length for {key!r}")
        try:
            raw = base64.b64decode(b64.encode("ascii"), validate=True)
        except (ValueError, UnicodeEncodeError) as exc:
            raise URTError("invalid_tzdb_source", f"Invalid base64 TZif bytes for {key!r}") from exc
        _verify_tzif_bytes(key, raw, sha256, size_bytes)
        entries[key] = _ZoneEntry(tzid=key, sha256=sha256, size_bytes=size_bytes, data=raw)
    return TzifSource(iana, entries, label=label)


def _load_tzif_directory(directory: Path) -> TzifSource:
    if directory.is_symlink():
        _fail("invalid_tzdb_source", f"Symlinked TZif directory is forbidden: {directory}")
    resolved_dir = directory.resolve()
    manifest_path = directory / "tzif-manifest.json"
    raw_manifest = _read_regular_file(
        manifest_path, max_bytes=MAX_JSON_BYTES,
        missing_code="tzdb_source_missing", invalid_code="invalid_tzdb_source", stop_at=directory,
    )
    payload = read_json(raw_manifest)
    allowed = {"schema", "iana", "zones", "description"}
    if not isinstance(payload, dict) or not {"schema", "iana", "zones"} <= set(payload) or set(payload) - allowed:
        _fail("invalid_tzdb_source", "Expected a closed urt.tzif-directory/v1 manifest")
    if payload.get("schema") != "urt.tzif-directory/v1":
        _fail("invalid_tzdb_source", "Directory manifest schema must be urt.tzif-directory/v1")
    iana = _validate_iana(payload["iana"])
    zones = payload["zones"]
    if not isinstance(zones, dict) or not zones or len(zones) > 1024:
        _fail("invalid_tzdb_source", "TZif directory manifest must declare 1..1024 zones")
    entries: dict[str, _ZoneEntry] = {}
    for tzid, spec in zones.items():
        key = _validate_tzid(tzid)
        if not isinstance(spec, dict) or set(spec) != {"path", "sha256", "size_bytes"}:
            _fail("invalid_tzdb_source", f"Directory zone entry {key!r} must contain path, sha256, size_bytes")
        rel = spec["path"]
        if (not isinstance(rel, str) or not rel or rel.startswith("/") or "\\" in rel
                or any(part in ("", ".", "..") for part in rel.split("/"))):
            _fail("invalid_tzdb_source", f"Unsafe relative TZif file path for {key!r}")
        sha256 = _validate_sha256(spec["sha256"])
        size_bytes = _validate_size_bytes(spec["size_bytes"])
        zone_file = directory / rel
        if not zone_file.resolve().is_relative_to(resolved_dir):
            _fail("invalid_tzdb_source", f"TZif path escapes source directory for {key!r}")
        raw = _read_regular_file(
            zone_file, max_bytes=_MAX_ZONE_BYTES,
            missing_code="tzdb_source_missing", invalid_code="invalid_tzdb_source", stop_at=directory,
        )
        _verify_tzif_bytes(key, raw, sha256, size_bytes)
        entries[key] = _ZoneEntry(tzid=key, sha256=sha256, size_bytes=size_bytes, data=raw)
    return TzifSource(iana, entries, label=str(directory.name or "directory"))


def load_tzif_source(source: TzifSource | Mapping[str, Any] | str | Path) -> TzifSource:
    """Load and SHA-256 verify an explicit local TZif bundle or manifest directory."""
    if isinstance(source, TzifSource):
        return source
    if isinstance(source, Mapping):
        return _parse_tzif_bundle(source, label="mapping")
    if isinstance(source, (str, Path)):
        path = Path(source)
        if path.is_symlink():
            _fail("invalid_tzdb_source", f"Symlinked TZif source path is forbidden: {path}")
        if not path.exists():
            _fail("tzdb_source_missing", f"TZif source path does not exist: {path}")
        if path.is_dir():
            return _load_tzif_directory(path)
        if path.is_file():
            raw = _read_regular_file(
                path, max_bytes=MAX_JSON_BYTES,
                missing_code="tzdb_source_missing", invalid_code="invalid_tzdb_source",
            )
            payload = read_json(raw)
            return _parse_tzif_bundle(payload, label=path.name)
        _fail("invalid_tzdb_source", f"TZif source must be a regular bundle file or directory: {path}")
    _fail("invalid_tzdb_source", "Expected a TzifSource, bundle mapping, or path")


def build_tzif_v2_bytes(*, types: list[tuple[int, bool, str]], transitions: list[tuple[int, int]], posix_tz: str) -> bytes:
    """Build deterministic RFC 8536 TZif v2 bytes for controlled synthetic tests."""
    if not types or len(types) > 255:
        _fail("invalid_tzdb_source", "TZif builder requires 1..255 local time types")
    if not isinstance(posix_tz, str) or not posix_tz or not posix_tz.isascii() or "\n" in posix_tz:
        _fail("invalid_tzdb_source", "TZif footer POSIX TZ string must be nonempty single-line ASCII")

    abbr_offsets: dict[str, int] = {}
    abbr_chunks: list[bytes] = []
    abbr_len = 0
    packed_types: list[bytes] = []
    for utoff, is_dst, abbr in types:
        if type(utoff) is not int or not -86399 <= utoff <= 86399:
            _fail("invalid_tzdb_source", "TZif UTC offset must be integer seconds in -86399..86399")
        if type(is_dst) is not bool or not isinstance(abbr, str) or not abbr or not abbr.isascii() or "\x00" in abbr:
            _fail("invalid_tzdb_source", "TZif local type requires bool is_dst and nonempty ASCII abbreviation")
        if abbr not in abbr_offsets:
            abbr_offsets[abbr] = abbr_len
            encoded = abbr.encode("ascii") + b"\x00"
            abbr_chunks.append(encoded)
            abbr_len += len(encoded)
        if abbr_offsets[abbr] > 255:
            _fail("invalid_tzdb_source", "TZif abbreviation table exceeded 255 bytes")
        packed_types.append(struct.pack(">iBB", utoff, 1 if is_dst else 0, abbr_offsets[abbr]))
    abbr_blob = b"".join(abbr_chunks)

    prev_ts: int | None = None
    trans_times: list[bytes] = []
    trans_indices: list[int] = []
    for epoch_s, type_idx in transitions:
        if type(epoch_s) is not int or type(type_idx) is not int or not 0 <= type_idx < len(types):
            _fail("invalid_tzdb_source", "Invalid TZif transition entry")
        if prev_ts is not None and epoch_s <= prev_ts:
            _fail("invalid_tzdb_source", "TZif transitions must be strictly increasing")
        prev_ts = epoch_s
        trans_times.append(struct.pack(">q", epoch_s))
        trans_indices.append(type_idx)

    # Minimal valid RFC 8536 v1 section: single baseline local type, zero transitions.
    first_abbr = types[0][2].encode("ascii") + b"\x00"
    v1_header = struct.pack(">4sc15x6I", b"TZif", b"2", 1, 1, 0, 0, 1, len(first_abbr))
    v1_body = struct.pack(">iBB", types[0][0], 1 if types[0][1] else 0, 0) + first_abbr + b"\x00\x00"

    n_types = len(types)
    n_trans = len(transitions)
    v2_header = struct.pack(">4sc15x6I", b"TZif", b"2", n_types, n_types, 0, n_trans, n_types, len(abbr_blob))
    v2_body = (
        b"".join(trans_times)
        + bytes(trans_indices)
        + b"".join(packed_types)
        + abbr_blob
        + (b"\x00" * n_types)
        + (b"\x00" * n_types)
    )
    footer = b"\n" + posix_tz.encode("ascii") + b"\n"
    blob = v1_header + v1_body + v2_header + v2_body + footer
    ZoneInfo.from_file(io.BytesIO(blob), key="Synthetic/Check")
    return blob


def inspect_local_wall_time(nominal: str | datetime, zone: ZoneInfo) -> dict[str, Any]:
    """Classify local wall time in zone as normal, gap, or fold using UTC round-trip."""
    if isinstance(nominal, str):
        local_dt = parse_local(nominal)
    elif isinstance(nominal, datetime) and nominal.tzinfo is None:
        local_dt = nominal
    else:
        raise URTError("invalid_schedule", "nominal must be a naive local YYYY-MM-DDTHH:MM:SS timestamp")

    raw_offsets: list[int] = []
    valid_branches: list[tuple[datetime, int, int, str]] = []
    for fold in (0, 1):
        aware = local_dt.replace(tzinfo=zone, fold=fold)
        offset_td = aware.utcoffset()
        if offset_td is not None:
            raw_offsets.append(int(offset_td.total_seconds()))
        try:
            utc_dt = aware.astimezone(_UTC)
            roundtrip = utc_dt.astimezone(zone).replace(tzinfo=None)
        except (OverflowError, ValueError) as exc:
            raise URTError("invalid_schedule", "Local time overflows supported UTC bounds") from exc
        if roundtrip == local_dt:
            dst_td = aware.dst() or timedelta(0)
            valid_branches.append((
                utc_dt,
                int(offset_td.total_seconds()) if offset_td is not None else 0,
                int(dst_td.total_seconds()),
                aware.tzname() or "",
            ))

    if not valid_branches:
        return {
            "status": "gap",
            "resolved_due": None,
            "utc_offset_seconds": None,
            "dst_seconds": None,
            "tzname": None,
            "branch_offsets_seconds": raw_offsets,
        }

    ordered = sorted(valid_branches, key=lambda item: item[0])
    distinct_instants = {item[0] for item in ordered}
    chosen_utc, chosen_off, chosen_dst, chosen_abbr = ordered[0]
    if len(distinct_instants) > 1:
        return {
            "status": "fold",
            "resolved_due": format_instant(chosen_utc),
            "utc_offset_seconds": chosen_off,
            "dst_seconds": chosen_dst,
            "tzname": chosen_abbr,
            "branch_offsets_seconds": [item[1] for item in ordered],
        }
    return {
        "status": "normal",
        "resolved_due": format_instant(chosen_utc),
        "utc_offset_seconds": chosen_off,
        "dst_seconds": chosen_dst,
        "tzname": chosen_abbr,
        "branch_offsets_seconds": [chosen_off],
    }


def _occurrence_id(reference: str, due_iso: str) -> str:
    return "urt:v1:occurrence:" + digest({"schema": "urt.occurrence/v1", "reference": reference, "due": due_iso, "end": None})


def _delta_seconds(old_due: datetime, new_due: datetime) -> int | float:
    raw = (new_due - old_due).total_seconds()
    rounded = int(round(raw))
    return rounded if raw == rounded else raw


def _shifted_cause(old_local: dict[str, Any], new_local: dict[str, Any]) -> str:
    old_dst = old_local["dst_seconds"] or 0
    new_dst = new_local["dst_seconds"] or 0
    old_std = (old_local["utc_offset_seconds"] or 0) - old_dst
    new_std = (new_local["utc_offset_seconds"] or 0) - new_dst
    dst_changed = old_dst != new_dst
    std_changed = old_std != new_std
    if "fold" in (old_local["status"], new_local["status"]) and not dst_changed and not std_changed:
        return "fold_resolution_changed"
    if dst_changed and std_changed:
        return "offset_and_dst_changed"
    if dst_changed:
        return "dst_transition_changed"
    if std_changed:
        return "standard_offset_changed"
    return "offset_changed"


def _added_cause(
    *,
    old_local: dict[str, Any],
    new_due: datetime,
    after: datetime,
    before: datetime,
    old_exdates: set[datetime],
    new_exdates: set[datetime],
    old_until: datetime | None,
) -> str:
    if old_local["status"] == "gap":
        return "dst_gap_resolved"
    resolved_old = old_local["resolved_due"]
    if resolved_old is not None:
        old_due = parse_instant(resolved_old)
        if old_due in old_exdates and new_due not in new_exdates:
            return "exdate_no_longer_matches_shifted_utc"
        if old_due < after or old_due >= before:
            return "shifted_into_horizon"
        if old_until is not None and old_due > old_until:
            return "until_boundary_changed"
    return "count_window_shifted"


def _removed_cause(
    *,
    new_local: dict[str, Any],
    old_due: datetime,
    after: datetime,
    before: datetime,
    new_exdates: set[datetime],
    new_until: datetime | None,
) -> str:
    if new_local["status"] == "gap":
        return "dst_gap_created"
    resolved_new = new_local["resolved_due"]
    if resolved_new is not None:
        new_due = parse_instant(resolved_new)
        if new_due in new_exdates:
            return "exdate_matches_shifted_utc"
        if new_due < after or new_due >= before:
            return "shifted_out_of_horizon"
        if new_until is not None and new_due > new_until:
            return "until_boundary_changed"
    return "count_window_shifted"


def _extract_until(rrule: str) -> datetime | None:
    for part in rrule.split(";"):
        if part.startswith("UNTIL="):
            raw = part[6:]
            return datetime(
                int(raw[:4]), int(raw[4:6]), int(raw[6:8]),
                int(raw[9:11]), int(raw[11:13]), int(raw[13:15]), tzinfo=_UTC,
            )
    return None


def migrate_schedule_descriptor(
    document: Mapping[str, Any],
    *,
    old_source: TzifSource | Mapping[str, Any] | str | Path,
    new_source: TzifSource | Mapping[str, Any] | str | Path,
) -> dict[str, Any]:
    """Validate old schedule under old_source and re-pin it to new_source without side effects."""
    if not isinstance(document, Mapping) or document.get("kind") != "schedule":
        _fail("invalid_schedule", "TZdb migration applies exclusively to kind='schedule' descriptors")
    old_src = load_tzif_source(old_source)
    new_src = load_tzif_source(new_source)
    old_descriptor = normalize_schedule(dict(document), tzif_source=old_src)
    tzid = old_descriptor["tzid"]
    new_meta = new_src.zone_metadata(tzid)
    migrated_candidate = {**deepcopy(old_descriptor), "tzdb": new_meta}
    new_descriptor = normalize_schedule(migrated_candidate, tzif_source=new_src)
    return {
        "tzid": tzid,
        "old_descriptor": old_descriptor,
        "old_reference": reference_uri(old_descriptor),
        "new_descriptor": new_descriptor,
        "new_reference": reference_uri(new_descriptor),
        "old_tzif": old_src.zone_info_bytes(tzid),
        "new_tzif": new_src.zone_info_bytes(tzid),
    }


def _positive_int(value: Any, name: str, maximum: int) -> int:
    if type(value) is not int or not 1 <= value <= maximum:
        _fail("invalid_budget", f"{name} must be an integer in 1..{maximum}")
    return value


def diff_schedule_tzdb(
    document: Mapping[str, Any],
    *,
    old_source: TzifSource | Mapping[str, Any] | str | Path,
    new_source: TzifSource | Mapping[str, Any] | str | Path,
    after: datetime,
    before: datetime,
    limit: int = 100,
    max_scan: int = 100000,
) -> dict[str, Any]:
    """Produce a complete, read-only, deterministic horizon diff between two TZif versions."""
    _positive_int(limit, "limit", 10000)
    _positive_int(max_scan, "max_scan", 1000000)
    after = ensure_utc(after)
    before = ensure_utc(before)
    if after >= before:
        _fail("invalid_horizon", "after must be strictly before before")

    old_src = load_tzif_source(old_source)
    new_src = load_tzif_source(new_source)
    migrated = migrate_schedule_descriptor(document, old_source=old_src, new_source=new_src)
    tzid = migrated["tzid"]
    old_desc = migrated["old_descriptor"]
    new_desc = migrated["new_descriptor"]
    old_ref = migrated["old_reference"]
    new_ref = migrated["new_reference"]

    old_rows = expand_schedule(old_desc, after=after, before=before, limit=limit, max_scan=max_scan, tzif_source=old_src)
    new_rows = expand_schedule(new_desc, after=after, before=before, limit=limit, max_scan=max_scan, tzif_source=new_src)

    old_zone = old_src.load_zone(tzid)
    new_zone = new_src.load_zone(tzid)

    old_by_nominal: dict[str, dict[str, Any]] = {}
    for due, nominal, ordinal in old_rows:
        due_iso = format_instant(due)
        occ_id = _occurrence_id(old_ref, due_iso)
        Occurrence(reference=old_ref, occurrence_id=occ_id, due=due, end=None, nominal=nominal, ordinal=ordinal)
        old_by_nominal[nominal] = {"due": due, "due_iso": due_iso, "ordinal": ordinal, "occurrence_id": occ_id}

    new_by_nominal: dict[str, dict[str, Any]] = {}
    for due, nominal, ordinal in new_rows:
        due_iso = format_instant(due)
        occ_id = _occurrence_id(new_ref, due_iso)
        Occurrence(reference=new_ref, occurrence_id=occ_id, due=due, end=None, nominal=nominal, ordinal=ordinal)
        new_by_nominal[nominal] = {"due": due, "due_iso": due_iso, "ordinal": ordinal, "occurrence_id": occ_id}

    old_exdates = {parse_instant(item) for item in old_desc.get("exdates", [])}
    new_exdates = {parse_instant(item) for item in new_desc.get("exdates", [])}
    old_until = _extract_until(old_desc["rrule"])
    new_until = _extract_until(new_desc["rrule"])

    unchanged: list[dict[str, Any]] = []
    shifted: list[dict[str, Any]] = []
    added: list[dict[str, Any]] = []
    removed: list[dict[str, Any]] = []

    for nominal in sorted(set(old_by_nominal) | set(new_by_nominal)):
        old_local = inspect_local_wall_time(nominal, old_zone)
        new_local = inspect_local_wall_time(nominal, new_zone)
        in_old = old_by_nominal.get(nominal)
        in_new = new_by_nominal.get(nominal)
        if in_old is not None and in_new is not None:
            if in_old["due"] == in_new["due"]:
                unchanged.append({
                    "nominal": nominal,
                    "due": in_old["due_iso"],
                    "old_occurrence_id": in_old["occurrence_id"],
                    "new_occurrence_id": in_new["occurrence_id"],
                    "old_ordinal": in_old["ordinal"],
                    "new_ordinal": in_new["ordinal"],
                    "old_local": old_local,
                    "new_local": new_local,
                })
            else:
                shifted.append({
                    "nominal": nominal,
                    "old_due": in_old["due_iso"],
                    "new_due": in_new["due_iso"],
                    "delta_seconds": _delta_seconds(in_old["due"], in_new["due"]),
                    "cause": _shifted_cause(old_local, new_local),
                    "old_occurrence_id": in_old["occurrence_id"],
                    "new_occurrence_id": in_new["occurrence_id"],
                    "old_ordinal": in_old["ordinal"],
                    "new_ordinal": in_new["ordinal"],
                    "old_local": old_local,
                    "new_local": new_local,
                })
        elif in_new is not None:
            added.append({
                "nominal": nominal,
                "new_due": in_new["due_iso"],
                "new_occurrence_id": in_new["occurrence_id"],
                "new_ordinal": in_new["ordinal"],
                "cause": _added_cause(
                    old_local=old_local,
                    new_due=in_new["due"],
                    after=after,
                    before=before,
                    old_exdates=old_exdates,
                    new_exdates=new_exdates,
                    old_until=old_until,
                ),
                "old_local": old_local,
                "new_local": new_local,
            })
        elif in_old is not None:
            removed.append({
                "nominal": nominal,
                "old_due": in_old["due_iso"],
                "old_occurrence_id": in_old["occurrence_id"],
                "old_ordinal": in_old["ordinal"],
                "cause": _removed_cause(
                    new_local=new_local,
                    old_due=in_old["due"],
                    after=after,
                    before=before,
                    new_exdates=new_exdates,
                    new_until=new_until,
                ),
                "old_local": old_local,
                "new_local": new_local,
            })

    core = {
        "schema": "urt.tzdb-diff/v1",
        "complete": True,
        "state_mutated": False,
        "goals_submitted": 0,
        "tzid": tzid,
        "horizon": {
            "after": format_instant(after),
            "before": format_instant(before),
            "limit": limit,
            "max_scan": max_scan,
        },
        "old_source": migrated["old_tzif"],
        "new_source": migrated["new_tzif"],
        "old_reference": old_ref,
        "new_reference": new_ref,
        "old_descriptor": old_desc,
        "new_descriptor": new_desc,
        "counts": {
            "old": len(old_rows),
            "new": len(new_rows),
            "unchanged": len(unchanged),
            "shifted": len(shifted),
            "added": len(added),
            "removed": len(removed),
        },
        "unchanged": unchanged,
        "shifted": shifted,
        "added": added,
        "removed": removed,
    }
    return {**core, "diff_digest": digest(core)}


def _us_to_instant(value: int) -> datetime:
    try:
        return _POSIX_EPOCH + timedelta(microseconds=value)
    except OverflowError as exc:
        raise URTError("materializer_time", "Stored microsecond cursor overflows datetime") from exc


def _instant_to_us(value: datetime) -> int:
    delta = ensure_utc(value) - _POSIX_EPOCH
    return (delta.days * 86400 + delta.seconds) * 1000000 + delta.microseconds


@contextmanager
def _ro_sqlite(path: str | Path, *, missing_code: str, path_code: str, io_code: str):
    raw_path = Path(path).expanduser()
    if raw_path.is_symlink():
        _fail(path_code, f"Symlinked SQLite file is forbidden: {raw_path}")
    resolved = raw_path.absolute()
    if resolved.is_symlink():
        _fail(path_code, f"Symlinked SQLite file is forbidden: {resolved}")
    if not resolved.exists():
        _fail(missing_code, f"Required state database does not exist: {raw_path}")
    if not resolved.is_file():
        _fail(path_code, f"State path is not a regular file: {raw_path}")
    db = None
    try:
        db = sqlite3.connect(resolved.as_uri() + "?mode=ro", uri=True, timeout=10, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        yield db, resolved
    except sqlite3.Error as exc:
        raise URTError(io_code, str(exc)) from exc
    finally:
        if db is not None:
            db.close()


def _inspect_materializer_ro(path: str | Path, expected_old_descriptor: dict[str, Any]) -> dict[str, Any]:
    from .materializer import _COLUMNS, _KIND, _VERSION

    with _ro_sqlite(
        path, missing_code="materializer_missing", path_code="materializer_path", io_code="materializer_io"
    ) as (db, resolved):
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "meta" not in tables or not {"key", "value"} <= {row[1] for row in db.execute("PRAGMA table_info(meta)")}:
            _fail("materializer_schema", "Unrecognized materializer metadata layout")
        meta = dict(db.execute("SELECT key,value FROM meta"))
        if meta.get("kind") != _KIND or meta.get("schema_version") != _VERSION:
            _fail("materializer_schema", "Unsupported materializer schema kind/version")
        for table, expected_cols in _COLUMNS.items():
            if table not in tables:
                _fail("materializer_schema", f"Missing materializer table {table}")
            actual_cols = [(row[1], row[2].upper(), row[3], row[5]) for row in db.execute(f"PRAGMA table_info({table})")]
            if actual_cols != expected_cols:
                _fail("materializer_schema", f"Unsupported materializer table layout {table}")
        jobs = db.execute("SELECT * FROM jobs LIMIT 2").fetchall()
        if len(jobs) != 1:
            _fail("materializer_corrupt", "Materializer state must contain exactly one job row")
        job = dict(jobs[0])
        stored_config = read_json(job["config"])
        if not isinstance(stored_config, dict) or canonical_bytes(stored_config).decode() != job["config"]:
            _fail("materializer_corrupt", "Stored materializer configuration is not canonical")
        if digest(stored_config) != job["config_digest"]:
            _fail("materializer_corrupt", "Stored materializer config_digest mismatch")
        if stored_config.get("descriptor") != expected_old_descriptor:
            _fail("materializer_conflict", "Materializer descriptor does not match the source schedule under migration")

        active_batch = None
        if job["active_batch_id"] is not None:
            row = db.execute("SELECT * FROM batches WHERE id=?", (job["active_batch_id"],)).fetchone()
            if (
                row is None or row["job_id"] != job["id"] or row["status"] != "pending"
                or row["after_us"] != job["cursor_us"] or row["sequence"] != job["sequence"]
            ):
                _fail("materializer_corrupt", "Active batch does not match committed cursor")
            active_batch = {
                "id": row["id"],
                "sequence": row["sequence"],
                "after": format_instant(_us_to_instant(row["after_us"])),
                "before": format_instant(_us_to_instant(row["before_us"])),
                "after_us": row["after_us"],
                "before_us": row["before_us"],
                "status": row["status"],
                "planned": len(read_json(row["planned_ids"])),
            }
        non_completed = db.execute("SELECT COUNT(*) FROM batches WHERE status!='completed'").fetchone()[0]
        return {
            "path_resolved": resolved,
            "job": job,
            "config": stored_config,
            "cursor": _us_to_instant(job["cursor_us"]),
            "cursor_us": job["cursor_us"],
            "active_batch": active_batch,
            "non_completed_batches": non_completed,
            "lease_owner": job["lease_owner"],
        }


def _inspect_ledger_ro(
    path: str | Path, old_binding: dict[str, Any], old_descriptor: dict[str, Any]
) -> dict[str, Any]:
    from .autodo import _LEDGER_COLUMNS, _LEDGER_KIND, _LEDGER_VERSION

    with _ro_sqlite(
        path, missing_code="ledger_missing", path_code="invalid_delivery_ledger", io_code="ledger_io"
    ) as (db, resolved):
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "meta" not in tables:
            _fail("ledger_schema", "Unrecognized delivery ledger metadata")
        meta = dict(db.execute("SELECT key,value FROM meta"))
        if meta.get("kind") != _LEDGER_KIND or meta.get("schema_version") != _LEDGER_VERSION:
            _fail("ledger_schema", "Unsupported delivery ledger kind/version")
        for table, expected_cols in _LEDGER_COLUMNS.items():
            if table not in tables:
                _fail("ledger_schema", f"Missing delivery ledger table {table}")
            actual_cols = [
                (row[1], row[2].upper(), row[3], row[5], row[4])
                for row in db.execute(f"PRAGMA table_info({table})")
            ]
            if actual_cols != expected_cols:
                _fail("ledger_schema", f"Unsupported delivery ledger table layout {table}")
        saved = db.execute("SELECT * FROM bindings WHERE id=?", (old_binding["id"],)).fetchone()
        if saved is not None:
            if (
                saved["digest"] != digest(old_binding)
                or saved["payload"] != canonical_bytes(old_binding).decode()
                or saved["descriptor"] != canonical_bytes(old_descriptor).decode()
            ):
                _fail("binding_conflict", "Delivery ledger binding differs from the supplied old_binding/old_descriptor")
        rows = db.execute(
            "SELECT goal_id,occurrence_id,due,end,status,attempts,decision FROM deliveries WHERE binding_id=? ORDER BY due,goal_id",
            (old_binding["id"],),
        ).fetchall()
        return {
            "path_resolved": resolved,
            "binding_recorded": saved is not None,
            "target_id": saved["target_id"] if saved is not None else None,
            "deliveries": [dict(row) for row in rows],
        }


def _normalize_binding_for_descriptor(binding: Mapping[str, Any], normalized_doc: dict[str, Any]) -> dict[str, Any]:
    """Validate and JCS-normalize an Autodo binding against an already-normalized descriptor.

    Unlike autodo.normalize_binding, this does not re-run model.normalize against
    the installed tzdata wheel, so bindings pinned to alternate TzifSource
    releases validate cleanly without mutating global TZPATH.
    """
    from .autodo import _BINDING_KEYS, _REFERENCE, _bounded_json, _positive_budget, _validate_template
    from .timeutil import format_duration, parse_duration

    raw_binding = dict(binding)
    _bounded_json(raw_binding)
    if (
        set(raw_binding) - _BINDING_KEYS
        or not {"schema", "id", "reference", "goal_template", "misfire"} <= set(raw_binding)
        or raw_binding.get("schema") != "urt.autodo-binding/v1"
    ):
        _fail("invalid_binding", "Expected a closed urt.autodo-binding/v1 object")
    binding_id = raw_binding["id"]
    if not isinstance(binding_id, str) or not 1 <= len(binding_id) <= 200 or any(ord(c) < 32 for c in binding_id):
        _fail("invalid_binding", "Binding id must contain 1..200 non-control characters")
    ref = raw_binding["reference"]
    if not isinstance(ref, str) or not _REFERENCE.fullmatch(ref):
        _fail("invalid_binding", "reference must be a canonical URT content reference")
    if reference_uri(normalized_doc) != ref:
        _fail("reference_mismatch", "Binding reference does not match the normalized descriptor")
    _validate_template(raw_binding["goal_template"])
    misfire = raw_binding["misfire"]
    if (
        not isinstance(misfire, dict)
        or set(misfire) != {"policy", "grace", "max_catch_up"}
        or not isinstance(misfire["policy"], str)
        or misfire["policy"] not in {"skip", "catch_up", "coalesce"}
    ):
        _fail("invalid_misfire", "misfire requires policy, grace and max_catch_up")
    grace = parse_duration(misfire["grace"])
    _positive_budget(misfire["max_catch_up"], "max_catch_up")
    if normalized_doc["kind"] == "interval":
        if "window" in raw_binding:
            _fail("invalid_window", "An interval supplies its own end; window must be absent")
    elif "window" not in raw_binding or parse_duration(raw_binding["window"]) <= 0:
        _fail("invalid_window", "A positive elapsed whole-second window is required")
    result = deepcopy(raw_binding)
    result["misfire"]["grace"] = format_duration(grace)
    if "window" in result:
        result["window"] = format_duration(parse_duration(result["window"]))
    for field in ("depends_on", "allowed_operations"):
        if field in result["goal_template"]:
            result["goal_template"][field] = sorted(set(result["goal_template"][field]))
    return json.loads(_bounded_json(result))


def _validate_distinct_id(new_id: Any, old_id: str, *, missing_msg: str, conflict_code: str, label: str) -> str:
    if new_id is None:
        _fail("invalid_cutover_options", missing_msg)
    if (
        not isinstance(new_id, str)
        or not 1 <= len(new_id) <= 200
        or new_id != new_id.strip()
        or any(ord(c) < 32 or ord(c) == 127 for c in new_id)
    ):
        _fail("invalid_cutover_options", f"{label} must be nonempty bounded text without control characters")
    if new_id == old_id:
        _fail(conflict_code, f"{label} must differ from {old_id!r} to preserve immutable history")
    return new_id


def plan_tzdb_cutover(
    document: Mapping[str, Any],
    *,
    old_source: TzifSource | Mapping[str, Any] | str | Path,
    new_source: TzifSource | Mapping[str, Any] | str | Path,
    cutover_at: datetime,
    preview_before: datetime,
    limit: int = 100,
    max_scan: int = 100000,
    old_binding: Mapping[str, Any] | None = None,
    new_binding_id: str | None = None,
    materializer_state: str | Path | None = None,
    new_materializer_id: str | None = None,
    ledger_path: str | Path | None = None,
    on_pending: str = "reject",
) -> dict[str, Any]:
    """Plan a future tzdb migration read-only; never mutates history or submits goals."""
    if on_pending not in {"reject", "defer_after_active"}:
        _fail("invalid_cutover_options", "on_pending must be 'reject' or 'defer_after_active'")

    cutover = ensure_utc(cutover_at)
    horizon_end = ensure_utc(preview_before)
    cutover_us = _instant_to_us(cutover)
    diff = diff_schedule_tzdb(
        document,
        old_source=old_source,
        new_source=new_source,
        after=cutover,
        before=horizon_end,
        limit=limit,
        max_scan=max_scan,
    )

    normalized_old_binding: dict[str, Any] | None = None
    if old_binding is not None:
        normalized_old_binding = _normalize_binding_for_descriptor(old_binding, diff["old_descriptor"])

    mat_info: dict[str, Any] | None = None
    effective_ledger_path: str | Path | None = ledger_path
    if materializer_state is not None:
        mat_info = _inspect_materializer_ro(materializer_state, diff["old_descriptor"])
        stored_binding = mat_info["config"]["binding"]
        if normalized_old_binding is None:
            normalized_old_binding = _normalize_binding_for_descriptor(stored_binding, diff["old_descriptor"])
        elif normalized_old_binding != stored_binding:
            _fail("binding_conflict", "Supplied old_binding differs from Materializer configuration binding")

        job_ledger = mat_info["job"]["ledger_path"]
        if effective_ledger_path is not None and job_ledger is not None:
            if str(Path(effective_ledger_path).expanduser().resolve()) != job_ledger:
                _fail("materializer_ledger_conflict", "Supplied ledger_path differs from Materializer ledger_path")
        elif effective_ledger_path is None and job_ledger is not None:
            effective_ledger_path = job_ledger

        if cutover < mat_info["cursor"]:
            _fail(
                "cutover_before_cursor",
                f"cutover_at ({format_instant(cutover)}) precedes committed Materializer cursor ({format_instant(mat_info['cursor'])})",
            )

        has_pending_mat = (
            mat_info["active_batch"] is not None
            or mat_info["non_completed_batches"] > 0
            or mat_info["lease_owner"] is not None
        )
        if has_pending_mat:
            if on_pending == "reject":
                _fail(
                    "cutover_pending_batch",
                    "Materializer has an active/pending batch or lease; resolve it before cutover or pass on_pending='defer_after_active'",
                )
            active = mat_info["active_batch"]
            if active is not None and active["before_us"] > cutover_us:
                _fail(
                    "cutover_horizon_overlap",
                    f"Deferred cutover_at ({format_instant(cutover)}) must be at or after active batch boundary ({active['before']})",
                )
            if mat_info["lease_owner"] is not None and active is None:
                _fail("cutover_pending_batch", "Materializer holds an active lease without a completable batch boundary")

    ledger_summary: dict[str, Any] | None = None
    has_pending_ledger = False
    if effective_ledger_path is not None:
        if normalized_old_binding is None:
            _fail("invalid_cutover_options", "Inspecting ledger_path requires old_binding or materializer_state")
        ledger_info = _inspect_ledger_ro(effective_ledger_path, normalized_old_binding, diff["old_descriptor"])
        acknowledged = 0
        not_submitted = 0
        pending_due_strs: list[str] = []
        unconfirmed_goal_ids: list[str] = []
        for row in ledger_info["deliveries"]:
            status = row["status"]
            attempts = row["attempts"]
            row_due = parse_instant(row["due"])
            if status == "unconfirmed" or (status != "acknowledged" and attempts > 0):
                unconfirmed_goal_ids.append(row["goal_id"])
            elif status == "pending":
                has_pending_ledger = True
                pending_due_strs.append(row["due"])
                if on_pending == "defer_after_active" and row_due >= cutover:
                    _fail(
                        "cutover_horizon_overlap",
                        f"Pending delivery {row['goal_id']} at {row['due']} falls at or after cutover_at",
                    )
            elif status == "acknowledged":
                acknowledged += 1
                if row_due >= cutover:
                    _fail(
                        "cutover_horizon_overlap",
                        f"Historical acknowledged delivery {row['goal_id']} at {row['due']} overlaps cutover_at",
                    )
            elif status == "not_submitted":
                not_submitted += 1
            else:
                _fail("ledger_integrity", f"Unexpected delivery status {status!r}")
        if unconfirmed_goal_ids:
            _fail(
                "cutover_unconfirmed_delivery",
                f"Unconfirmed deliveries block tzdb cutover until recovered: {unconfirmed_goal_ids[0]}",
            )
        if has_pending_ledger and on_pending == "reject":
            _fail(
                "cutover_pending_batch",
                "Delivery ledger has unattempted pending rows; resolve before cutover or use defer_after_active",
            )
        ledger_summary = {
            "binding_recorded": ledger_info["binding_recorded"],
            "acknowledged_preserved": acknowledged,
            "not_submitted_preserved": not_submitted,
            "pending_count": len(pending_due_strs),
            "unconfirmed_count": len(unconfirmed_goal_ids),
        }

    new_binding: dict[str, Any] | None = None
    if normalized_old_binding is not None:
        valid_new_binding_id = _validate_distinct_id(
            new_binding_id,
            normalized_old_binding["id"],
            missing_msg="new_binding_id is required when planning a cutover for an existing binding or materializer",
            conflict_code="binding_id_conflict",
            label="new_binding_id",
        )
        candidate_binding = {
            **deepcopy(normalized_old_binding),
            "id": valid_new_binding_id,
            "reference": diff["new_reference"],
        }
        new_binding = _normalize_binding_for_descriptor(candidate_binding, diff["new_descriptor"])

    new_materializer_config: dict[str, Any] | None = None
    old_materializer_status: dict[str, Any] | None = None
    if mat_info is not None:
        old_cfg = mat_info["config"]
        valid_new_mat_id = _validate_distinct_id(
            new_materializer_id,
            old_cfg["id"],
            missing_msg="new_materializer_id is required when planning a cutover for a Materializer state",
            conflict_code="materializer_id_conflict",
            label="new_materializer_id",
        )
        # Validate normalized new config against pinned new_source before packaging;
        # callers execute the migrated Materializer revision using the new TZif source.
        candidate_cfg = {
            **deepcopy(old_cfg),
            "id": valid_new_mat_id,
            "descriptor": deepcopy(diff["new_descriptor"]),
            "binding": deepcopy(new_binding),
            "start": format_instant(cutover),
        }
        from .materializer import _bounded

        _bounded(candidate_cfg)
        new_materializer_config = candidate_cfg
        old_materializer_status = {
            "id": old_cfg["id"],
            "cursor": format_instant(mat_info["cursor"]),
            "completed_batches": mat_info["job"]["sequence"],
            "active_batch": mat_info["active_batch"],
            "lease_owner": mat_info["lease_owner"],
        }

    pending_resolution: dict[str, Any] = {
        "policy": on_pending,
        "deferred_after_active": bool(
            on_pending == "defer_after_active"
            and ((mat_info is not None and mat_info["active_batch"] is not None) or has_pending_ledger)
        ),
    }
    if mat_info is not None and mat_info["active_batch"] is not None:
        pending_resolution["active_batch_before"] = mat_info["active_batch"]["before"]

    core = {
        "schema": "urt.tzdb-cutover-plan/v1",
        "cutover_at": format_instant(cutover),
        "preview_before": format_instant(horizon_end),
        "state_mutated": False,
        "goals_submitted": 0,
        "autodo_imported": False,
        "old_reference": diff["old_reference"],
        "new_reference": diff["new_reference"],
        "old_descriptor": diff["old_descriptor"],
        "new_descriptor": diff["new_descriptor"],
        "old_source": diff["old_source"],
        "new_source": diff["new_source"],
        "old_binding_id": normalized_old_binding["id"] if normalized_old_binding is not None else None,
        "new_binding": new_binding,
        "old_materializer_status": old_materializer_status,
        "new_materializer_config": new_materializer_config,
        "ledger_summary": ledger_summary,
        "pending_resolution": pending_resolution,
        "rollback_contract": {
            "strategy": "forward_revision",
            "retains_old_tzif_source": True,
            "rewrites_historical_occurrences_or_receipts": False,
            "target_reference_on_rollback": diff["old_reference"],
            "target_descriptor_on_rollback": diff["old_descriptor"],
        },
        "diff": diff,
    }
    return {**core, "plan_digest": digest(core)}
