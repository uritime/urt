"""URT-009 deterministic clock regression tests (no sleep, no wall clock)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from uritime_urt import Clock, FakeClock, SystemClock
from uritime_urt.errors import URTError


def test_fake_clock_is_deterministic_and_injectable():
    clock: Clock = FakeClock("2026-03-29T01:30:00Z")
    first = clock.now()
    assert first == datetime(2026, 3, 29, 1, 30, tzinfo=timezone.utc)
    assert clock.now() == first
    assert clock.advance(90) == datetime(2026, 3, 29, 1, 31, 30, tzinfo=timezone.utc)
    assert clock.advance(timedelta(minutes=2)) == datetime(2026, 3, 29, 1, 33, 30, tzinfo=timezone.utc)


def test_same_operations_produce_identical_results():
    left = FakeClock("2026-10-25T00:00:00Z")
    right = FakeClock("2026-10-25T00:00:00Z")
    for _ in range(5):
        left.advance(3600)
        right.advance(3600)
    assert left.now() == right.now() == datetime(2026, 10, 25, 5, tzinfo=timezone.utc)


def test_set_and_validation_are_deterministic():
    clock = FakeClock("2026-01-01T00:00:00+02:00")
    assert clock.now() == datetime(2025, 12, 31, 22, tzinfo=timezone.utc)
    assert clock.set("2026-06-01T12:00:00Z") == datetime(2026, 6, 1, 12, tzinfo=timezone.utc)
    with pytest.raises(URTError):
        clock.advance(float("nan"))
    with pytest.raises(URTError):
        clock.advance(True)
    with pytest.raises(URTError):
        FakeClock(datetime(2026, 1, 1))


def test_system_clock_protocol_conformance():
    assert isinstance(SystemClock(), Clock)
    assert isinstance(FakeClock(), Clock)
    assert SystemClock().now().tzinfo is not None
