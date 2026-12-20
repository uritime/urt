"""URT-007 interval algebra regression tests over half-open intervals."""
from __future__ import annotations

import pytest

from uritime_urt import (
    Interval,
    interval_contains,
    interval_intersection,
    intervals_overlap,
    union_intervals,
)
from uritime_urt.errors import URTError


def _doc(start: str, end: str) -> dict:
    return {"urt": "1", "kind": "interval", "start": start, "end": end}


def test_intersection_overlap_and_half_open_boundaries():
    left = _doc("2026-01-01T10:00:00Z", "2026-01-01T12:00:00Z")
    right = _doc("2026-01-01T11:00:00Z", "2026-01-01T13:00:00Z")
    assert intervals_overlap(left, right)
    result = interval_intersection(left, right)
    assert result == Interval("2026-01-01T11:00:00Z", "2026-01-01T12:00:00Z")
    assert result.to_urt() == _doc("2026-01-01T11:00:00Z", "2026-01-01T12:00:00Z")
    assert result.contains("2026-01-01T11:00:00Z")
    assert not result.contains("2026-01-01T12:00:00Z")


def test_adjacent_and_disjoint_intervals_do_not_overlap_but_union_merges_adjacent():
    left = _doc("2026-01-01T10:00:00Z", "2026-01-01T11:00:00Z")
    right = _doc("2026-01-01T11:00:00Z", "2026-01-01T12:00:00Z")
    far = _doc("2026-01-01T13:00:00Z", "2026-01-01T14:00:00Z")
    assert not intervals_overlap(left, right)
    assert interval_intersection(left, right) is None
    assert union_intervals(left, right) == [Interval("2026-01-01T10:00:00Z", "2026-01-01T12:00:00Z")]
    assert union_intervals(right, left, far) == [
        Interval("2026-01-01T10:00:00Z", "2026-01-01T12:00:00Z"),
        Interval("2026-01-01T13:00:00Z", "2026-01-01T14:00:00Z"),
    ]


def test_empty_interval_semantics():
    empty = Interval("2026-01-01T10:00:00Z", "2026-01-01T10:00:00Z")
    other = _doc("2026-01-01T09:00:00Z", "2026-01-01T11:00:00Z")
    assert empty.is_empty
    assert not empty.contains("2026-01-01T10:00:00Z")
    assert not empty.overlaps(other)
    assert interval_intersection(empty, other) is None
    assert union_intervals(empty, other) == [Interval("2026-01-01T09:00:00Z", "2026-01-01T11:00:00Z")]
    assert union_intervals(empty) == []
    with pytest.raises(URTError):
        empty.to_urt()
    with pytest.raises(URTError):
        Interval("2026-01-01T11:00:00Z", "2026-01-01T10:00:00Z")


def test_containment_and_open_unbounded_intervals():
    outer = _doc("2026-01-01T00:00:00Z", "2026-01-02T00:00:00Z")
    inner = _doc("2026-01-01T12:00:00Z", "2026-01-01T13:00:00Z")
    assert interval_contains(outer, inner)
    assert not interval_contains(inner, outer)
    assert interval_contains(outer, outer)
    open_start = Interval(None, "2026-01-01T12:00:00Z")
    open_end = Interval("2026-01-01T00:00:00Z", None)
    assert open_start.contains("0001-01-01T00:00:00Z")
    assert not open_start.contains("2026-01-01T12:00:00Z")
    assert interval_intersection(open_start, open_end) == Interval(
        "2026-01-01T00:00:00Z", "2026-01-01T12:00:00Z"
    )
    assert interval_contains(Interval(None, None), open_start)
    assert union_intervals(open_start, open_end) == [Interval(None, None)]
    assert interval_intersection(Interval(None, "2026-01-01T00:00:00Z"), open_end) is None


def test_inputs_are_not_mutated_and_accept_timezone_offsets():
    left = _doc("2026-01-01T11:00:00+01:00", "2026-01-01T13:00:00+01:00")
    snapshot = dict(left)
    result = interval_intersection(left, _doc("2026-01-01T11:00:00Z", "2026-01-01T12:00:00Z"))
    assert left == snapshot
    assert result == Interval("2026-01-01T11:00:00Z", "2026-01-01T12:00:00Z")
