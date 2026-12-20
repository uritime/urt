"""Deterministic virtual clock protocol for URT (URT-009).

Callers inject a ``Clock`` instead of reading the wall clock so that temporal
resolution, scheduling and replay produce identical results for identical
inputs and can be tested without sleeping.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from typing import Protocol, runtime_checkable

from .errors import URTError
from .timeutil import ensure_utc, parse_instant


@runtime_checkable
class Clock(Protocol):
    """Source of an explicit timezone-aware UTC instant."""

    def now(self) -> datetime:
        """Return the current instant as an aware UTC datetime."""


class SystemClock:
    """UTC system clock; the only URT clock that reads the host time."""

    def now(self) -> datetime:
        return datetime.now(timezone.utc)


class FakeClock:
    """Deterministic clock advanced only by explicit caller operations.

    The clock never sleeps and never consults the host time.  The same sequence
    of ``advance`` and ``set`` calls always returns the same instants.
    """

    def __init__(self, initial: datetime | str = "1970-01-01T00:00:00Z") -> None:
        self._now = self._coerce(initial)

    @staticmethod
    def _coerce(value: datetime | str) -> datetime:
        if isinstance(value, str):
            return parse_instant(value)
        return ensure_utc(value)

    def now(self) -> datetime:
        return self._now

    def advance(self, seconds: int | float | timedelta = 0) -> datetime:
        if isinstance(seconds, timedelta):
            delta = seconds
        else:
            if isinstance(seconds, bool) or not isinstance(seconds, (int, float)):
                raise URTError("invalid_clock_delta", "Clock advance must be a finite number of seconds")
            if not math.isfinite(float(seconds)):
                raise URTError("invalid_clock_delta", "Clock advance must be finite")
            delta = timedelta(seconds=float(seconds))
        try:
            self._now = self._now + delta
        except OverflowError as exc:
            raise URTError("time_overflow", "Clock advance exceeds the supported datetime range") from exc
        return self._now

    def set(self, value: datetime | str) -> datetime:
        self._now = self._coerce(value)
        return self._now


__all__ = ["Clock", "FakeClock", "SystemClock"]
