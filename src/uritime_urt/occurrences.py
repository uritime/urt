"""Bounded resolution into immutable occurrences; never executes a task."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Mapping

from .canonical import digest, reference_uri
from .errors import URTError
from .model import normalize
from .timeutil import ensure_utc, parse_instant, format_instant, parse_duration


@dataclass(frozen=True)
class Occurrence:
    reference: str
    occurrence_id: str
    due: datetime
    end: datetime | None = None
    nominal: str | None = None
    ordinal: int | None = None

    def as_dict(self) -> dict:
        return {"reference": self.reference, "occurrence_id": self.occurrence_id,
                "due": format_instant(self.due), "end": format_instant(self.end) if self.end else None,
                "nominal": self.nominal, "ordinal": self.ordinal}


def _occurrence(reference, due, end=None, nominal=None, ordinal=None):
    identity = {"schema": "urt.occurrence/v1", "reference": reference,
                "due": format_instant(due), "end": format_instant(end) if end else None}
    return Occurrence(reference, "urt:v1:occurrence:" + digest(identity), due, end, nominal, ordinal)


def expand(document: dict, *, after: datetime, before: datetime, limit: int = 100,
           max_scan: int = 100_000, anchors: Mapping[str, str] | None = None) -> list[Occurrence]:
    after, before = ensure_utc(after), ensure_utc(before)
    if after >= before:
        raise URTError("invalid_range", "Expansion range must be nonempty [after,before)")
    if type(limit) is not int or not 1 <= limit <= 10_000:
        raise URTError("invalid_limit", "limit must be an integer from 1 to 10000")
    if type(max_scan) is not int or not 1 <= max_scan <= 1_000_000:
        raise URTError("invalid_scan_limit", "max_scan must be an integer from 1 to 1000000")
    doc = normalize(document)
    reference = reference_uri(doc)
    kind = doc["kind"]
    if kind == "schedule":
        from .recurrence import expand_schedule
        rows = expand_schedule(doc, after=after, before=before, limit=limit, max_scan=max_scan)
        return [_occurrence(reference, due, nominal=nominal, ordinal=ordinal) for due, nominal, ordinal in rows]
    if kind == "rate":
        start = parse_instant(doc["start"])
        step = timedelta(seconds=parse_duration(doc["every"]))
        # Timedelta floor division is exact; no floating-point timestamp arithmetic.
        index = max(0, (after - start) // step)
        if start + step * index < after:
            index += 1
        count = doc.get("count")
        until = parse_instant(doc["until"]) if "until" in doc else None
        excluded = set(doc.get("exdates", []))
        result = []
        scanned = 0
        while count is None or index < count:
            try:
                due = start + step * index
            except OverflowError:
                break  # No representable instant remains in the bounded datetime query.
            if due >= before or (until is not None and due > until):
                break
            scanned += 1
            if scanned > max_scan:
                raise URTError("scan_limit", "Rate expansion exceeded candidate budget")
            if format_instant(due) not in excluded:
                result.append(_occurrence(reference, due, ordinal=index))
                if len(result) > limit:
                    raise URTError("occurrence_limit", "Narrow the range or increase limit; partial output is not returned")
            index += 1
        return result
    end = None
    if kind == "relative":
        anchor = doc["anchor"]
        if anchors is None or anchor not in anchors:
            raise URTError("unresolved_anchor", f"No immutable observed instant for {anchor}")
        value = parse_instant(anchors[anchor])
        try:
            due = value + timedelta(seconds=parse_duration(doc["offset"], allow_negative=True))
        except OverflowError as exc:
            raise URTError("time_overflow", "Relative result is outside representable time") from exc
    elif kind == "interval":
        due, end = parse_instant(doc["start"]), parse_instant(doc["end"])
    else:
        due = parse_instant(doc["at"])
    return [_occurrence(reference, due, end=end, ordinal=0)] if after <= due < before else []


def contains(document: dict, at: datetime, *, anchors: Mapping[str, str] | None = None) -> bool:
    """Membership in a temporal value. Execution windows belong to task bindings."""
    doc, at = normalize(document), ensure_utc(at)
    if doc["kind"] == "interval":
        return parse_instant(doc["start"]) <= at < parse_instant(doc["end"])
    try:
        before = at + timedelta(microseconds=1)
    except OverflowError as exc:
        raise URTError("time_overflow", "Membership query at maximum representable timestamp") from exc
    return bool(expand(doc, after=at, before=before, limit=1, anchors=anchors))

