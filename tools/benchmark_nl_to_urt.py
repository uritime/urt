"""URT-012 deterministic NL-to-URT benchmark harness over 200 synthetic cases.

Generators are injected callables so the harness runs without any LLM, model
network access or wall-clock dependence in case selection.
"""
from __future__ import annotations

import hashlib
import math
import time
from typing import Any, Callable, Mapping, Sequence

from uritime_urt.canonical import canonical_bytes
from uritime_urt.intents import validate_ast

SCHEMA = "uritime.urt.nl-urt-benchmark/v1"


def build_nl_to_urt_cases(count: int = 200) -> list[dict[str, Any]]:
    if isinstance(count, bool) or not isinstance(count, int) or count < 1:
        raise ValueError("count must be a positive integer")
    cases: list[dict[str, Any]] = []
    for index in range(count):
        kind = index % 4
        if kind == 0:
            day = (index % 28) + 1
            at = f"2026-01-{day:02d}T12:00:00Z"
            text = f"at {at} case {index}"
            ast = {"op": "instant", "at": at}
        elif kind == 1:
            phase = ("morning", "afternoon", "evening")[index % 3]
            text = f"next day {phase} case {index}"
            ast = {"op": "calendar_window", "day": "next_calendar_day", "day_part": phase, "fold": 0}
        elif kind == 2:
            minutes = index % 60
            text = f"{minutes} minutes after 2026-02-01T00:00:00Z case {index}"
            ast = {"op": "after", "anchor": {"at": "2026-02-01T00:00:00Z"}, "offset": f"PT{minutes}M"}
        else:
            hours = (index % 10) + 1
            text = f"window from 2026-03-01T00:00:00Z to 2026-03-01T{hours:02d}:00:00Z case {index}"
            ast = {
                "op": "range",
                "start": "2026-03-01T00:00:00Z",
                "end": f"2026-03-01T{hours:02d}:00:00Z",
            }
        validate_ast(ast)
        cases.append({"case_id": f"case-{index:03d}", "text": text, "expected_ast": ast})
    return cases


def ast_digest(ast: Mapping[str, Any]) -> str:
    return "sha256:" + hashlib.sha256(canonical_bytes(dict(ast))).hexdigest()


def percentile(values: Sequence[float], p: float) -> float | None:
    if isinstance(p, bool) or not isinstance(p, (int, float)) or not math.isfinite(float(p)) or not 0 <= float(p) <= 100:
        raise ValueError("p must be a finite number between 0 and 100")
    data = sorted(float(value) for value in values)
    if not data:
        return None
    if len(data) == 1:
        return data[0]
    rank = (len(data) - 1) * (float(p) / 100.0)
    low = math.floor(rank)
    high = math.ceil(rank)
    if low == high:
        return data[low]
    fraction = rank - low
    return data[low] + (data[high] - data[low]) * fraction


def run_nl_to_urt_benchmark(
    cases: Sequence[Mapping[str, Any]],
    generators: Mapping[str, Callable[[str], Mapping[str, Any]]],
    *,
    rounds: int = 1,
) -> dict[str, Any]:
    if not cases:
        raise ValueError("cases must not be empty")
    if isinstance(rounds, bool) or not isinstance(rounds, int) or rounds < 1:
        raise ValueError("rounds must be a positive integer")
    if not isinstance(generators, Mapping) or not generators:
        raise ValueError("generators must be a non-empty mapping")
    results: list[dict[str, Any]] = []
    for name in sorted(generators):
        generator = generators[name]
        if not callable(generator):
            raise ValueError(f"generator {name!r} must be callable")
        correct = 0
        incorrect = 0
        error_count = 0
        errors_by_type: dict[str, int] = {}
        sample_errors: list[dict[str, Any]] = []
        latencies: list[float] = []
        attempts = 0
        for _round in range(rounds):
            for case in cases:
                expected = ast_digest(case["expected_ast"])
                started = time.perf_counter_ns()
                attempts += 1
                try:
                    produced = generator(str(case["text"]))
                    validate_ast(produced)
                    actual = ast_digest(produced)
                except Exception as exc:  # noqa: BLE001 - benchmark records generator errors
                    error_count += 1
                    error_type = type(exc).__name__
                    errors_by_type[error_type] = errors_by_type.get(error_type, 0) + 1
                    if len(sample_errors) < 5:
                        sample_errors.append({
                            "case_id": case.get("case_id"),
                            "type": error_type,
                            "message": str(exc)[:256],
                        })
                else:
                    if actual == expected:
                        correct += 1
                    else:
                        incorrect += 1
                latencies.append((time.perf_counter_ns() - started) / 1_000_000.0)
        results.append({
            "generator": name,
            "commands": attempts,
            "correct_ast": correct,
            "incorrect_ast": incorrect,
            "errors": error_count,
            "accuracy": correct / attempts if attempts else 0.0,
            "latency_ms": {
                "p50": percentile(latencies, 50),
                "p95": percentile(latencies, 95),
                "p99": percentile(latencies, 99),
                "mean": sum(latencies) / len(latencies) if latencies else None,
            },
            "errors_by_type": {key: errors_by_type[key] for key in sorted(errors_by_type)},
            "sample_errors": sample_errors,
        })
    return {
        "schema": SCHEMA,
        "total_cases": len(cases),
        "rounds": rounds,
        "generators": results,
    }


__all__ = [
    "SCHEMA",
    "ast_digest",
    "build_nl_to_urt_cases",
    "percentile",
    "run_nl_to_urt_benchmark",
]
