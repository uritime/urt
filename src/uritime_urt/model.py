"""Closed temporal descriptor profile. Execution policy is deliberately separate."""
from __future__ import annotations

import re
from typing import Any

from .canonical import canonical_bytes
from .errors import URTError
from .timeutil import parse_instant, format_instant, parse_duration, format_duration

_FIELDS = {
    "instant": ({"at"}, set()),
    "interval": ({"start", "end"}, set()),
    "relative": ({"anchor", "offset"}, set()),
    "rate": ({"start", "every"}, {"count", "until", "exdates"}),
    "schedule": ({"dtstart", "tzid", "tzdb", "rrule"}, {"exdates"}),
}


def absolute_identifier(value: Any) -> str:
    if (not isinstance(value, str) or len(value) > 2048 or
            not re.fullmatch(r"[A-Za-z][A-Za-z0-9+.-]*:[\x21-\x7e]+", value) or
            re.search(r'[<>"{}|\\^`]', value) or re.search(r"%(?![0-9A-Fa-f]{2})", value)):
        raise URTError("invalid_anchor", "Anchor must be a bounded absolute ASCII URI; no moving 'now' or implicit network lookup")
    return value


def _exdates(value: Any) -> list[str]:
    if not isinstance(value, list) or len(value) > 1024:
        raise URTError("invalid_exdates", "EXDATE list must have at most 1024 instants")
    instants = {parse_instant(v) for v in value}
    return [format_instant(t) for t in sorted(instants)]


def normalize(document: Any) -> dict:
    if (type(document) is not dict or document.get("urt") != "1" or
            not isinstance(document.get("kind"), str) or document.get("kind") not in _FIELDS):
        raise URTError("invalid_descriptor", "Expected a URT v1 object with a supported kind")
    if any(not isinstance(k, str) for k in document):
        raise URTError("invalid_descriptor", "Object keys must be strings")
    if len(canonical_bytes(document)) > 65_536:
        raise URTError("descriptor_limit", "Descriptor exceeds 64 KiB")
    kind = document["kind"]
    required, optional = _FIELDS[kind]
    allowed = {"urt", "kind"} | required | optional
    if not required <= document.keys() or set(document) - allowed:
        raise URTError("invalid_descriptor_fields", f"Allowed fields for {kind}: {sorted(allowed)}")
    result = {"urt": "1", "kind": kind}
    if kind == "instant":
        result["at"] = format_instant(parse_instant(document["at"]))
    elif kind == "interval":
        start, end = parse_instant(document["start"]), parse_instant(document["end"])
        if start >= end:
            raise URTError("invalid_interval", "Intervals are nonempty and half-open [start,end)")
        result.update(start=format_instant(start), end=format_instant(end))
    elif kind == "relative":
        result.update(anchor=absolute_identifier(document["anchor"]),
                      offset=format_duration(parse_duration(document["offset"], allow_negative=True)))
    elif kind == "rate":
        start = parse_instant(document["start"])
        every = parse_duration(document["every"])
        if every <= 0:
            raise URTError("invalid_rate", "every must be positive elapsed seconds")
        result.update(start=format_instant(start), every=format_duration(every))
        if "count" in document and "until" in document:
            raise URTError("invalid_rate", "COUNT and UNTIL are mutually exclusive")
        if "count" in document:
            count = document["count"]
            if type(count) is not int or not 1 <= count <= 100_000:
                raise URTError("invalid_count", "count must be an integer from 1 to 100000")
            result["count"] = count
        if "until" in document:
            until = parse_instant(document["until"])
            if until < start:
                raise URTError("invalid_rate", "until precedes start")
            result["until"] = format_instant(until)
    elif kind == "schedule":
        from .recurrence import normalize_schedule
        candidate = dict(document)
        if "exdates" in candidate:
            candidate["exdates"] = _exdates(candidate["exdates"])
        result = normalize_schedule(candidate)
    if "exdates" in document:
        dates = _exdates(document["exdates"])
        if dates:
            result["exdates"] = dates
        else:
            result.pop("exdates", None)
    return result


def make_schedule(dtstart: str, tzid: str, rrule: str, exdates=()) -> dict:
    from .recurrence import zone_metadata
    value = {"urt": "1", "kind": "schedule", "dtstart": dtstart, "tzid": tzid,
             "tzdb": zone_metadata(tzid), "rrule": rrule}
    if exdates:
        value["exdates"] = list(exdates)
    return normalize(value)

