"""URT-011 deterministic seeded property and fuzz checks over public APIs."""
from __future__ import annotations

import json
import random

import pytest

from uritime_urt import (
    URTError,
    expand,
    normalize,
    parse_uri,
    to_uri,
)
from uritime_urt.canonical import canonical_bytes, digest, read_json
from uritime_urt.timeutil import parse_instant


def _instant_text(rng: random.Random) -> str:
    year = rng.randint(1970, 2099)
    month = rng.randint(1, 12)
    day = rng.randint(1, 28)
    hour = rng.randint(0, 23)
    minute = rng.randint(0, 59)
    second = rng.randint(0, 59)
    micro = rng.choice(["", f".{rng.randint(1, 999999)}"])
    offset_minutes = rng.choice([0, 60, 120, -60, -120, 330, -300])
    if offset_minutes == 0:
        offset = "Z"
    else:
        sign = "+" if offset_minutes > 0 else "-"
        hours, minutes = divmod(abs(offset_minutes), 60)
        offset = f"{sign}{hours:02d}:{minutes:02d}"
    return f"{year:04d}-{month:02d}-{day:02d}T{hour:02d}:{minute:02d}:{second:02d}{micro}{offset}"


def test_seeded_instant_normalization_roundtrip_and_digest():
    rng = random.Random(20261220)
    for _ in range(120):
        document = {"urt": "1", "kind": "instant", "at": _instant_text(rng)}
        normalized = normalize(document)
        assert normalize(normalized) == normalized
        assert to_uri(normalized, inline=True) == to_uri(normalize(normalized), inline=True)
        assert parse_uri(to_uri(normalized, inline=True)) == normalized
        assert digest(normalized) == digest(normalize(normalized))
        assert canonical_bytes(normalized) == canonical_bytes(normalize(normalized))


def test_seeded_interval_rate_and_relative_properties():
    rng = random.Random(20261221)
    for _ in range(80):
        start = f"2026-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}T00:00:00Z"
        delta = rng.randint(1, 86_400)
        from datetime import datetime, timedelta, timezone

        end_dt = parse_instant(start) + timedelta(seconds=delta)
        end = end_dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        interval = normalize({"urt": "1", "kind": "interval", "start": start, "end": end})
        assert normalize(interval) == interval
        assert parse_uri(to_uri(interval, inline=True)) == interval

        count = rng.randint(1, 10)
        rate = normalize({
            "urt": "1",
            "kind": "rate",
            "start": start,
            "every": f"PT{rng.randint(1, 3600)}S",
            "count": count,
        })
        assert normalize(rate) == rate
        rows = expand(rate, after=parse_instant(start), before=parse_instant(start) + timedelta(days=10), limit=count + 1)
        assert expand(rate, after=parse_instant(start), before=parse_instant(start) + timedelta(days=10), limit=count + 1) == rows
        assert len(rows) <= count

        relative = normalize({
            "urt": "1",
            "kind": "relative",
            "anchor": "urn:uuid:00d8bc11-82fd-4dc7-b0d7-c33fd101d25a",
            "offset": f"-PT{rng.randint(0, 3600)}S",
        })
        assert normalize(relative) == relative


def test_random_interval_descriptors_normalize_roundtrip():
    rng = random.Random(20261222)
    from datetime import datetime, timedelta, timezone

    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    for _ in range(80):
        start_seconds = rng.randint(0, 1_000_000)
        duration = rng.randint(1, 50_000)
        start = (base + timedelta(seconds=start_seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")
        end = (base + timedelta(seconds=start_seconds + duration)).strftime("%Y-%m-%dT%H:%M:%SZ")
        document = {"urt": "1", "kind": "interval", "start": start, "end": end}
        normalized = normalize(document)
        assert normalized == document
        assert normalize(normalized) == normalized
        assert parse_uri(to_uri(normalized, inline=True)) == normalized
        rows = expand(
            normalized,
            after=parse_instant(start),
            before=parse_instant(end) + timedelta(seconds=1),
        )
        assert len(rows) == 1
        assert rows == expand(
            normalized,
            after=parse_instant(start),
            before=parse_instant(end) + timedelta(seconds=1),
        )


def test_seeded_invalid_inputs_and_length_limits_fail_closed():
    rng = random.Random(20261223)
    alphabet = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789:-+._/[](){}?&=%@# \t"
    for _ in range(200):
        text = "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 80)))
        for operation in (parse_instant, lambda value: parse_uri(value), lambda value: read_json(value)):
            try:
                operation(text)
            except URTError:
                pass

    invalid_descriptors = [
        {"urt": "1", "kind": "instant", "at": "2026-02-30T00:00:00Z"},
        {"urt": "1", "kind": "instant", "at": "2026-01-01T00:00:00Z", "extra": 1},
        {"urt": "1", "kind": "interval", "start": "2026-01-01T00:00:00Z", "end": "2026-01-01T00:00:00Z"},
        {"urt": "1", "kind": "rate", "start": "2026-01-01T00:00:00Z", "every": "PT0S"},
        {"urt": "1", "kind": "rate", "start": "2026-01-01T00:00:00Z", "every": "PT1S", "count": True},
        {"urt": "1", "kind": "relative", "anchor": "now", "offset": "PT1S"},
    ]
    for document in invalid_descriptors:
        with pytest.raises(URTError):
            normalize(document)

    oversized = {"urt": "1", "kind": "instant", "at": "2026-01-01T00:00:00Z", "pad": "x" * 70_000}
    with pytest.raises(URTError):
        normalize(oversized)
    with pytest.raises(URTError):
        read_json(json.dumps({"pad": "x" * 1_100_000}))
