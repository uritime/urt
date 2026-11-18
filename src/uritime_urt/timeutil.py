"""Explicit instant, civil-time and elapsed-duration parsing for the URT profile."""
from __future__ import annotations

import re
from datetime import datetime, timezone

from .errors import URTError

UTC = timezone.utc
MAX_DURATION_SECONDS = 315_576_000
_STAMP = re.compile(
    r"(?P<base>[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]{1,6})?)(?P<offset>Z|[+-][0-9]{2}:[0-9]{2})"
    r"(?:\[(?P<critical>!)?(?P<zone>[A-Za-z0-9_+./-]+)\])?\Z"
)
_LOCAL = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\Z")
_DURATION = re.compile(r"(?P<sign>-)?PT(?:(?P<h>[0-9]+)H)?(?:(?P<m>[0-9]+)M)?(?:(?P<s>[0-9]+)S)?\Z")


def parse_instant(text: str) -> datetime:
    if not isinstance(text, str) or len(text) > 200:
        raise URTError("invalid_instant", "Expected a bounded RFC3339 timestamp string")
    match = _STAMP.fullmatch(text)
    if not match:
        raise URTError("invalid_instant", "Expected YYYY-MM-DDTHH:MM:SS[.ffffff]Z or numeric offset; optional IANA zone suffix")
    offset = match["offset"]
    if offset == "-00:00":
        raise URTError("unknown_offset", "URT v1 rejects -00:00; resolve the intended instant explicitly")
    if offset != "Z" and (int(offset[1:3]) > 23 or int(offset[4:6]) > 59):
        raise URTError("invalid_instant", "Invalid numeric UTC offset")
    try:
        value = datetime.fromisoformat(match["base"] + ("+00:00" if offset == "Z" else offset))
        result = value.astimezone(UTC)
    except (ValueError, OverflowError) as exc:
        raise URTError("invalid_instant", "Invalid civil date/time or unsupported leap second") from exc
    if match["zone"]:
        from .recurrence import load_zone
        zone = load_zone(match["zone"])
        try:
            observed = result.astimezone(zone)
        except (ValueError, OverflowError) as exc:
            raise URTError("time_overflow", "Zone rendering exceeds the supported datetime range") from exc
        # RFC9557 Z expresses the UTC instant without asserting the local offset.
        # A numeric offset does assert the local reading, including +00:00.
        if offset != "Z" and (observed.utcoffset() != value.utcoffset() or
                              observed.replace(tzinfo=None) != value.replace(tzinfo=None)):
            raise URTError("offset_zone_mismatch", "Numeric offset/local reading conflicts with pinned IANA zone data")
    return result


def ensure_utc(value: datetime) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise URTError("naive_datetime", "Explicit timezone-aware datetime required")
    try:
        return value.astimezone(UTC)
    except (ValueError, OverflowError) as exc:
        raise URTError("invalid_instant", "UTC conversion overflow") from exc


def format_instant(value: datetime) -> str:
    value = ensure_utc(value)
    # strftime %Y is not guaranteed to pad years <1000 on all platforms.
    result = f"{value.year:04d}-{value.month:02d}-{value.day:02d}T{value.hour:02d}:{value.minute:02d}:{value.second:02d}"
    if value.microsecond:
        result += "." + f"{value.microsecond:06d}".rstrip("0")
    return result + "Z"


def parse_local(text: str) -> datetime:
    if not isinstance(text, str) or not _LOCAL.fullmatch(text):
        raise URTError("invalid_local_time", "Expected local YYYY-MM-DDTHH:MM:SS without offset or fractional seconds")
    try:
        return datetime.fromisoformat(text)
    except ValueError as exc:
        raise URTError("invalid_local_time", "Invalid civil date/time") from exc


def parse_duration(text: str, allow_negative: bool = False) -> int:
    if not isinstance(text, str) or len(text) > 80:
        raise URTError("invalid_duration", "Expected elapsed PT hours/minutes/whole seconds")
    match = _DURATION.fullmatch(text)
    if not match or not any(match[k] is not None for k in ("h", "m", "s")):
        raise URTError("invalid_duration", "Use PT10M, PT1H or PT600S; calendar months/days and fractions are outside this profile")
    if match["sign"] and not allow_negative:
        raise URTError("invalid_duration", "Negative duration not allowed here")
    seconds = sum(int(match[k] or "0") * factor for k, factor in (("h", 3600), ("m", 60), ("s", 1)))
    if seconds > MAX_DURATION_SECONDS:
        raise URTError("duration_limit", f"Duration exceeds {MAX_DURATION_SECONDS} seconds")
    return -seconds if match["sign"] else seconds


def format_duration(seconds: int) -> str:
    if type(seconds) is not int or abs(seconds) > MAX_DURATION_SECONDS:
        raise URTError("invalid_duration", "Bounded integer seconds required")
    return ("-" if seconds < 0 else "") + f"PT{abs(seconds)}S"

