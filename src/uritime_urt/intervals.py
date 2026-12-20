"""Deterministic interval algebra over half-open URT intervals (URT-007).

An interval is a half-open range ``[start, end)``.  Either bound may be
``None`` to represent an open (unbounded) side.  An interval whose bounds are
equal is the empty set.  Operations never mutate their inputs and return new
immutable ``Interval`` values in canonical order.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Iterable, Mapping

from .errors import URTError
from .model import normalize
from .timeutil import ensure_utc, format_instant, parse_instant

_MIN_UTC = datetime.min.replace(tzinfo=timezone.utc)
_MAX_UTC = datetime.max.replace(tzinfo=timezone.utc)


def _parse_bound(value: Any, label: str) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, str):
        return parse_instant(value)
    if isinstance(value, datetime):
        return ensure_utc(value)
    raise URTError("invalid_interval", f"Interval {label} must be an instant or None")


def _is_bound(value: Any) -> bool:
    return value is None or isinstance(value, (str, datetime))


def _order_key(interval: "Interval") -> tuple[datetime, datetime]:
    return (
        interval.start if interval.start is not None else _MIN_UTC,
        interval.end if interval.end is not None else _MAX_UTC,
    )


def _adjacent(left: "Interval", right: "Interval") -> bool:
    return (
        (left.end is not None and right.start is not None and left.end == right.start)
        or (right.end is not None and left.start is not None and right.end == left.start)
    )


@dataclass(frozen=True)
class Interval:
    """Immutable half-open interval with optional unbounded bounds."""

    start: datetime | None = None
    end: datetime | None = None

    def __post_init__(self) -> None:
        start = _parse_bound(self.start, "start")
        end = _parse_bound(self.end, "end")
        object.__setattr__(self, "start", start)
        object.__setattr__(self, "end", end)
        if start is not None and end is not None and start > end:
            raise URTError("invalid_interval", "Interval start must not be after end")

    @property
    def is_empty(self) -> bool:
        return self.start is not None and self.end is not None and self.start >= self.end

    @property
    def is_bounded(self) -> bool:
        return self.start is not None and self.end is not None

    @classmethod
    def from_value(cls, value: "Interval | Mapping[str, Any] | tuple[Any, Any] | list[Any]") -> "Interval":
        if isinstance(value, cls):
            return value
        if isinstance(value, Mapping):
            if "kind" in value and value.get("kind") != "interval":
                raise URTError("invalid_interval", "Expected an interval descriptor")
            if "urt" in value and value.get("urt") != "1":
                raise URTError("invalid_interval", "Expected a URT v1 interval descriptor")
            if "start" not in value or "end" not in value:
                raise URTError("invalid_interval", "Interval requires start and end")
            return cls(value["start"], value["end"])
        if isinstance(value, (tuple, list)) and len(value) == 2:
            return cls(value[0], value[1])
        raise URTError("invalid_interval", "Expected Interval, interval mapping or (start, end) pair")

    def contains(self, at: datetime | str) -> bool:
        point = parse_instant(at) if isinstance(at, str) else ensure_utc(at)
        if self.is_empty:
            return False
        if self.start is not None and point < self.start:
            return False
        if self.end is not None and point >= self.end:
            return False
        return True

    def overlaps(self, other: "Interval | Mapping[str, Any] | tuple[Any, Any]") -> bool:
        left, right = Interval.from_value(self), Interval.from_value(other)
        if left.is_empty or right.is_empty:
            return False
        if left.end is not None and right.start is not None and left.end <= right.start:
            return False
        if right.end is not None and left.start is not None and right.end <= left.start:
            return False
        return True

    def intersection(self, other: "Interval | Mapping[str, Any] | tuple[Any, Any]") -> "Interval | None":
        left, right = Interval.from_value(self), Interval.from_value(other)
        if not left.overlaps(right):
            return None
        starts = [bound for bound in (left.start, right.start) if bound is not None]
        ends = [bound for bound in (left.end, right.end) if bound is not None]
        result = Interval(max(starts) if starts else None, min(ends) if ends else None)
        return None if result.is_empty else result

    def union(self, other: "Interval | Mapping[str, Any] | tuple[Any, Any]") -> tuple["Interval", ...]:
        left, right = Interval.from_value(self), Interval.from_value(other)
        if left.is_empty:
            return () if right.is_empty else (right,)
        if right.is_empty:
            return (left,)
        if not left.overlaps(right) and not _adjacent(left, right):
            return tuple(sorted((left, right), key=_order_key))
        start = None if left.start is None or right.start is None else min(left.start, right.start)
        end = None if left.end is None or right.end is None else max(left.end, right.end)
        return (Interval(start, end),)

    def to_urt(self) -> dict[str, Any]:
        if not self.is_bounded or self.is_empty:
            raise URTError("invalid_interval", "URT v1 descriptors require a nonempty bounded interval")
        assert self.start is not None and self.end is not None
        return normalize({
            "urt": "1",
            "kind": "interval",
            "start": format_instant(self.start),
            "end": format_instant(self.end),
        })


def interval_intersection(
    left: "Interval | Mapping[str, Any] | tuple[Any, Any]",
    right: "Interval | Mapping[str, Any] | tuple[Any, Any]",
) -> Interval | None:
    return Interval.from_value(left).intersection(Interval.from_value(right))


def intervals_overlap(
    left: "Interval | Mapping[str, Any] | tuple[Any, Any]",
    right: "Interval | Mapping[str, Any] | tuple[Any, Any]",
) -> bool:
    return Interval.from_value(left).overlaps(Interval.from_value(right))


def interval_contains(
    container: "Interval | Mapping[str, Any] | tuple[Any, Any]",
    contained: "Interval | Mapping[str, Any] | tuple[Any, Any]",
) -> bool:
    outer, inner = Interval.from_value(container), Interval.from_value(contained)
    if outer.is_empty:
        return inner.is_empty
    if inner.is_empty:
        return True
    if outer.start is not None and (inner.start is None or inner.start < outer.start):
        return False
    if outer.end is not None and (inner.end is None or inner.end > outer.end):
        return False
    return True


def union_intervals(
    *values: "Interval | Mapping[str, Any] | tuple[Any, Any] | Iterable[Any]",
) -> list[Interval]:
    items: list[Interval] = []

    def collect(value: Any) -> None:
        if isinstance(value, Interval) or isinstance(value, Mapping):
            items.append(Interval.from_value(value))
            return
        if isinstance(value, (tuple, list)) and len(value) == 2 and all(_is_bound(bound) for bound in value):
            items.append(Interval.from_value(value))
            return
        if isinstance(value, Iterable) and not isinstance(value, (str, bytes)):
            for item in value:
                collect(item)
            return
        items.append(Interval.from_value(value))

    for value in values:
        collect(value)
    nonempty = [item for item in items if not item.is_empty]
    if not nonempty:
        return []
    ordered = sorted(nonempty, key=_order_key)
    merged: list[Interval] = [ordered[0]]
    for current in ordered[1:]:
        previous = merged[-1]
        if previous.overlaps(current) or _adjacent(previous, current):
            start = None if previous.start is None or current.start is None else min(previous.start, current.start)
            end = None if previous.end is None or current.end is None else max(previous.end, current.end)
            merged[-1] = Interval(start, end)
        else:
            merged.append(current)
    return merged


__all__ = [
    "Interval",
    "interval_contains",
    "interval_intersection",
    "intervals_overlap",
    "union_intervals",
]
