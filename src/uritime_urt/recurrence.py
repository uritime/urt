"""Bounded calendar recurrence over an explicitly pinned TZif data source.

This is URT's deliberately restricted RFC 5545 profile, not a general iCalendar
parser.  Calendar buckets are sought arithmetically; finite COUNT rules retain
their original count by scanning from DTSTART under the caller's work budget.
"""

from __future__ import annotations

import calendar
import hashlib
import io
import re
from dataclasses import dataclass
from datetime import date, datetime, timezone
from functools import lru_cache
from importlib import resources
from typing import Any
from zoneinfo import ZoneInfo

from .errors import URTError


_UTC = timezone.utc
_WEEKDAYS = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")
_MAX_ORDINAL = date.max.toordinal()
_MAX_MONTH = 9999 * 12 - 1
_SCHEDULE_KEYS = {"urt", "kind", "dtstart", "tzid", "tzdb", "rrule", "exdates"}
_RULE_KEYS = {"FREQ", "INTERVAL", "BYDAY", "BYMONTHDAY", "WKST", "COUNT", "UNTIL"}


def _error(code: str, message: str) -> URTError:
    return URTError(code, message)


def _validate_tzid(tzid: object) -> str:
    if not isinstance(tzid, str) or not tzid or len(tzid) > 255:
        raise _error("timezone_unavailable", "tzid must be a nonempty IANA zone key")
    parts = tzid.split("/")
    if any(p in ("", ".", "..") or not re.fullmatch(r"[A-Za-z0-9_.+-]+", p) for p in parts):
        raise _error("timezone_unavailable", "tzid must be a relative IANA zone key without traversal")
    return tzid


@lru_cache(maxsize=256)
def _zone_data(tzid: str) -> tuple[ZoneInfo, str, str]:
    """Read the wheel itself, never the host's mutable TZPATH or ZoneInfo cache."""
    try:
        import tzdata

        data = resources.files("tzdata.zoneinfo").joinpath(*tzid.split("/")).read_bytes()
        zone = ZoneInfo.from_file(io.BytesIO(data), key=tzid)
        iana = tzdata.IANA_VERSION
    except (ImportError, OSError, ValueError) as exc:
        raise _error("timezone_unavailable", f"IANA zone {tzid!r} is unavailable in installed tzdata") from exc
    if not isinstance(iana, str) or not re.fullmatch(r"[0-9]{4}[a-z]+", iana):
        raise _error("timezone_unavailable", "tzdata does not expose a valid IANA release")
    return zone, iana, hashlib.sha256(data).hexdigest()


_IANA_RE = re.compile(r"[0-9]{4}[a-z]+\Z")
_SHA256_RE = re.compile(r"[0-9a-f]{64}\Z")


def _validate_tzdb_metadata(metadata: Any) -> dict[str, str]:
    if not isinstance(metadata, dict) or set(metadata) != {"iana", "sha256"}:
        raise _error("invalid_tzdb_source", "tzdb metadata must contain exactly iana and sha256")
    iana = metadata["iana"]
    sha256 = metadata["sha256"]
    if not isinstance(iana, str) or not 5 <= len(iana) <= 32 or not _IANA_RE.fullmatch(iana):
        raise _error("invalid_tzdb_source", "tzdb iana must match ^[0-9]{4}[a-z]+$ with length 5..32")
    if not isinstance(sha256, str) or not _SHA256_RE.fullmatch(sha256):
        raise _error("invalid_tzdb_source", "tzdb sha256 must be 64 lowercase hex characters")
    return {"iana": iana, "sha256": sha256}


def _check_tzif_source(tzif_source: Any) -> Any:
    if not callable(getattr(tzif_source, "zone_metadata", None)) or not callable(getattr(tzif_source, "load_zone", None)):
        raise _error("invalid_tzdb_source", "tzif_source must implement zone_metadata(tzid) and load_zone(tzid)")
    return tzif_source


def load_zone(tzid: str, *, tzif_source: Any = None) -> ZoneInfo:
    """Load an IANA zone directly from the installed wheel or explicit tzif_source."""
    key = _validate_tzid(tzid)
    if tzif_source is None:
        return _zone_data(key)[0]
    zone = _check_tzif_source(tzif_source).load_zone(key)
    if not isinstance(zone, ZoneInfo):
        raise _error("timezone_unavailable", f"Explicit tzif_source did not return a ZoneInfo for {key!r}")
    return zone


def zone_metadata(tzid: str, *, tzif_source: Any = None) -> dict[str, str]:
    """Return release and SHA-256 of the actual TZif bytes used by load_zone."""
    key = _validate_tzid(tzid)
    if tzif_source is None:
        _, iana, sha256 = _zone_data(key)
        return {"iana": iana, "sha256": sha256}
    return _validate_tzdb_metadata(_check_tzif_source(tzif_source).zone_metadata(key))


@dataclass(frozen=True)
class _Rule:
    frequency: str
    interval: int
    weekdays: tuple[int, ...]
    monthdays: tuple[int, ...]
    count: int | None
    until: datetime | None
    canonical: str


def _positive(value: str, field: str, maximum: int) -> int:
    if not re.fullmatch(r"[0-9]{1,10}", value):
        raise _error("invalid_rrule", f"{field} must be a positive integer")
    number = int(value)
    if not 1 <= number <= maximum:
        raise _error("invalid_rrule", f"URT v1 requires 1 <= {field} <= {maximum}")
    return number


def _parse_rule(text: object, start: datetime) -> _Rule:
    if not isinstance(text, str) or not text or len(text) > 1024 or not text.isascii():
        raise _error("invalid_rrule", "RRULE must be a nonempty ASCII string of at most 1024 characters")
    fields: dict[str, str] = {}
    for part in text.upper().split(";"):
        if part.count("=") != 1:
            raise _error("invalid_rrule", "RRULE parts must be KEY=VALUE without empty or duplicate parts")
        key, value = part.split("=", 1)
        if key not in _RULE_KEYS or key in fields or not value or any(c.isspace() for c in part):
            raise _error("invalid_rrule", f"Unsupported, duplicate, or malformed RRULE part: {key!r}")
        fields[key] = value
    frequency = fields.get("FREQ")
    if frequency not in ("DAILY", "WEEKLY", "MONTHLY"):
        raise _error("invalid_rrule", "FREQ must be DAILY, WEEKLY, or MONTHLY")
    interval = _positive(fields.get("INTERVAL", "1"), "INTERVAL", 10000)
    if fields.get("WKST", "MO") != "MO":
        raise _error("invalid_rrule", "URT v1 supports WKST=MO only")
    if "COUNT" in fields and "UNTIL" in fields:
        raise _error("invalid_rrule", "COUNT and UNTIL are mutually exclusive")
    count = _positive(fields["COUNT"], "COUNT", 100000) if "COUNT" in fields else None
    until = None
    if "UNTIL" in fields:
        value = fields["UNTIL"]
        if not re.fullmatch(r"[0-9]{8}T[0-9]{6}Z", value):
            raise _error("invalid_rrule", "UNTIL must be a UTC basic date-time YYYYMMDDTHHMMSSZ")
        try:
            until = datetime(int(value[:4]), int(value[4:6]), int(value[6:8]),
                             int(value[9:11]), int(value[11:13]), int(value[13:15]), tzinfo=_UTC)
        except ValueError as exc:
            raise _error("invalid_rrule", "UNTIL contains an invalid date-time or leap second") from exc

    weekdays: tuple[int, ...] = ()
    monthdays: tuple[int, ...] = ()
    if "BYDAY" in fields and frequency != "WEEKLY":
        raise _error("invalid_rrule", "URT v1 supports nonordinal BYDAY only with WEEKLY")
    if "BYMONTHDAY" in fields and frequency != "MONTHLY":
        raise _error("invalid_rrule", "URT v1 supports BYMONTHDAY only with MONTHLY")
    if frequency == "WEEKLY":
        names = fields.get("BYDAY", _WEEKDAYS[start.weekday()]).split(",")
        if any(name not in _WEEKDAYS for name in names):
            raise _error("invalid_rrule", "BYDAY must contain weekday names without ordinals")
        weekdays = tuple(sorted({_WEEKDAYS.index(name) for name in names}))
        if start.weekday() not in weekdays:
            raise _error("invalid_schedule", "DTSTART must match BYDAY")
    if frequency == "MONTHLY":
        tokens = fields.get("BYMONTHDAY", str(start.day)).split(",")
        if any(not re.fullmatch(r"[+-]?[0-9]{1,2}", token) for token in tokens):
            raise _error("invalid_rrule", "BYMONTHDAY values must be signed nonzero integers from -31 to 31")
        numbers = {int(token) for token in tokens}
        if any(n == 0 or not -31 <= n <= 31 for n in numbers):
            raise _error("invalid_rrule", "BYMONTHDAY values must be signed nonzero integers from -31 to 31")
        monthdays = tuple(sorted(numbers))
        last_day = calendar.monthrange(start.year, start.month)[1]
        matching = {n if n > 0 else last_day + 1 + n for n in monthdays}
        if start.day not in matching:
            raise _error("invalid_schedule", "DTSTART must match BYMONTHDAY")

    canonical = [f"FREQ={frequency}", f"INTERVAL={interval}"]
    if weekdays:
        canonical.extend(("BYDAY=" + ",".join(_WEEKDAYS[n] for n in weekdays), "WKST=MO"))
    if monthdays:
        canonical.append("BYMONTHDAY=" + ",".join(str(n) for n in monthdays))
    if count is not None:
        canonical.append(f"COUNT={count}")
    if until is not None:
        canonical.append("UNTIL=" + fields["UNTIL"])
    return _Rule(frequency, interval, weekdays, monthdays, count, until, ";".join(canonical))


def _resolve_local(nominal: datetime, zone: ZoneInfo) -> datetime | None:
    """UTC round-trip validates gaps; the earlier valid instant resolves folds.

    datetime(..., tzinfo=zone) alone does not validate a local wall time.  Use
    UTC for comparisons: equality between same-zone datetimes ignores fold.
    """
    candidates: set[datetime] = set()
    for fold in (0, 1):
        try:
            candidate = nominal.replace(tzinfo=zone, fold=fold).astimezone(_UTC)
            returned = candidate.astimezone(zone).replace(tzinfo=None)
        except (OverflowError, ValueError) as exc:
            raise _error("invalid_schedule", "Local time cannot be represented within the supported UTC years 1..9999") from exc
        if returned == nominal:
            candidates.add(candidate)
    return min(candidates) if candidates else None


@dataclass(frozen=True)
class _Prepared:
    document: dict[str, Any]
    start: datetime
    start_utc: datetime
    zone: ZoneInfo
    rule: _Rule
    exdates: frozenset[datetime]


def _prepare(document: object, *, tzif_source: Any = None) -> _Prepared:
    # Local imports keep load_zone usable while timeutil is being imported.
    from .timeutil import format_instant, parse_instant, parse_local

    if not isinstance(document, dict) or set(document) - _SCHEDULE_KEYS:
        raise _error("invalid_schedule", "Schedule must be an object with only URT schedule fields")
    if document.get("urt") != "1" or document.get("kind") != "schedule":
        raise _error("invalid_schedule", "Schedule requires urt='1' and kind='schedule'")
    required = {"dtstart", "tzid", "tzdb", "rrule"}
    if not required <= document.keys():
        raise _error("invalid_schedule", "Schedule requires dtstart, tzid, tzdb, and rrule")
    tzid = _validate_tzid(document["tzid"])
    actual = zone_metadata(tzid, tzif_source=tzif_source)
    if not isinstance(document["tzdb"], dict) or document["tzdb"] != actual:
        raise _error("tzdb_mismatch", "Schedule tzdb metadata does not match the installed zone bytes; explicit migration is required")
    zone = load_zone(tzid, tzif_source=tzif_source)
    start = parse_local(document["dtstart"])
    rule = _parse_rule(document["rrule"], start)
    start_utc = _resolve_local(start, zone)
    if start_utc is None:
        raise _error("invalid_schedule", "DTSTART is a nonexistent local time")
    if rule.until is not None and rule.until < start_utc:
        raise _error("invalid_schedule", "URT v1 requires UNTIL at or after the resolved DTSTART")
    excluded = document.get("exdates", [])
    if not isinstance(excluded, list):
        raise _error("invalid_schedule", "exdates must be an array of UTC instants")
    exdates = frozenset(parse_instant(item) for item in excluded)
    normalized = {"urt": "1", "kind": "schedule", "dtstart": start.isoformat(timespec="seconds"),
                  "tzid": tzid, "tzdb": actual, "rrule": rule.canonical}
    if exdates:
        normalized["exdates"] = [format_instant(item) for item in sorted(exdates)]
    return _Prepared(normalized, start, start_utc, zone, rule, exdates)


def normalize_schedule(document: dict[str, Any], *, tzif_source: Any = None) -> dict[str, Any]:
    """Validate and canonicalize a full schedule descriptor without expansion."""
    return _prepare(document, tzif_source=tzif_source).document


class _Budget:
    def __init__(self, maximum: int) -> None:
        self.maximum = maximum
        self.used = 0

    def take(self) -> None:
        self.used += 1
        if self.used > self.maximum:
            raise _error("scan_limit", "Calendar expansion exceeded max_scan; no partial result is returned")


def _bucket_start(start: datetime, rule: _Rule, index: int) -> date | None:
    if rule.frequency == "MONTHLY":
        month = (start.year - 1) * 12 + start.month - 1 + index * rule.interval
        return date(month // 12 + 1, month % 12 + 1, 1) if month <= _MAX_MONTH else None
    anchor = start.date().toordinal()
    if rule.frequency == "WEEKLY":
        anchor -= start.weekday()
        ordinal = anchor + index * rule.interval * 7
    else:
        ordinal = anchor + index * rule.interval
    return date.fromordinal(ordinal) if ordinal <= _MAX_ORDINAL else None


def _seek_bucket(start: datetime, rule: _Rule, earliest_ordinal: int) -> int:
    if rule.frequency == "MONTHLY":
        earliest = date.fromordinal(earliest_ordinal)
        difference = (earliest.year - start.year) * 12 + earliest.month - start.month
        return max(0, difference // rule.interval)
    anchor = start.date().toordinal()
    divisor = rule.interval
    if rule.frequency == "WEEKLY":
        anchor -= start.weekday()
        divisor *= 7
    return max(0, (earliest_ordinal - anchor) // divisor)


def _bucket_dates(bucket: date, rule: _Rule, budget: _Budget) -> list[date]:
    if rule.frequency == "DAILY":
        budget.take()
        return [bucket]
    if rule.frequency == "WEEKLY":
        dates = []
        for weekday in rule.weekdays:
            budget.take()
            ordinal = bucket.toordinal() + weekday
            if ordinal <= _MAX_ORDINAL:
                dates.append(date.fromordinal(ordinal))
        return dates
    last_day = calendar.monthrange(bucket.year, bucket.month)[1]
    days: set[int] = set()
    for selected in rule.monthdays:
        budget.take()  # Invalid dates and selector aliases still consume work.
        day = selected if selected > 0 else last_day + 1 + selected
        if 1 <= day <= last_day:
            days.add(day)
    return [date(bucket.year, bucket.month, day) for day in sorted(days)]


def _query_instant(value: object, name: str) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise _error("invalid_schedule", f"{name} must be an aware datetime")
    try:
        return value.astimezone(_UTC)
    except (OverflowError, ValueError) as exc:
        raise _error("invalid_schedule", f"{name} is outside the supported UTC range") from exc


def expand_schedule(document: dict[str, Any], *, after: datetime, before: datetime,
                    limit: int, max_scan: int, tzif_source: Any = None) -> list[tuple[datetime, str, int | None]]:
    """Expand [after, before), or raise if the whole result cannot fit budgets.

    COUNT counts valid resolved occurrences before EXDATE and before the query
    filter.  Its returned ordinal is zero-based.  Without COUNT, ordinal is
    None because a fast seek does not count historical DST gaps.
    """
    if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
        raise _error("invalid_schedule", "limit must be a positive integer")
    if isinstance(max_scan, bool) or not isinstance(max_scan, int) or max_scan <= 0:
        raise _error("invalid_schedule", "max_scan must be a positive integer")
    after = _query_instant(after, "after")
    before = _query_instant(before, "before")
    if before < after:
        raise _error("invalid_schedule", "before must be at or after after")
    prepared = _prepare(document, tzif_source=tzif_source)
    start, rule = prepared.start, prepared.rule
    if before == after or before <= prepared.start_utc or (rule.until is not None and rule.until < after):
        return []

    # Every Python UTC offset is strictly inside (-24h, +24h).  These bounds
    # retain fold candidates on either side of the query without trusting
    # ordering in local wall-clock time.  They also cover date-line changes.
    earliest_ordinal = max(1, after.date().toordinal() - 1)
    upper = before if rule.until is None else min(before, rule.until)
    latest_ordinal = min(_MAX_ORDINAL, upper.date().toordinal() + 1)
    index = 0 if rule.count is not None else _seek_bucket(start, rule, earliest_ordinal)
    budget = _Budget(max_scan)
    generated = 0
    output: list[tuple[datetime, str, int | None]] = []

    while True:
        bucket = _bucket_start(start, rule, index)
        if bucket is None or bucket.toordinal() > latest_ordinal:
            break
        budget.take()  # Empty and wholly excluded buckets are still bounded.
        for candidate_date in _bucket_dates(bucket, rule, budget):
            nominal = datetime.combine(candidate_date, start.time())
            if nominal < start:
                continue
            due = _resolve_local(nominal, prepared.zone)
            if due is None or (rule.until is not None and due > rule.until):
                continue
            ordinal = generated if rule.count is not None else None
            generated += 1
            if after <= due < before and due not in prepared.exdates:
                if len(output) >= limit:
                    raise _error("occurrence_limit", "Calendar expansion exceeded limit; no partial result is returned")
                output.append((due, nominal.isoformat(timespec="seconds"), ordinal))
            if rule.count is not None and generated >= rule.count:
                return sorted(output, key=lambda item: (item[0], item[1]))
        index += 1
    return sorted(output, key=lambda item: (item[0], item[1]))
