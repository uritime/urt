"""URT-012 NL to URT benchmark harness regression tests."""
from __future__ import annotations

from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

from benchmark_nl_to_urt import (  # noqa: E402
    SCHEMA,
    ast_digest,
    build_nl_to_urt_cases,
    percentile,
    run_nl_to_urt_benchmark,
)


def test_build_200_cases_is_deterministic_and_valid():
    first = build_nl_to_urt_cases(200)
    second = build_nl_to_urt_cases(200)
    assert first == second
    assert len(first) == 200
    assert len({case["case_id"] for case in first}) == 200
    assert len({case["text"] for case in first}) == 200
    assert all(ast_digest(case["expected_ast"]).startswith("sha256:") for case in first)
    with pytest.raises(ValueError):
        build_nl_to_urt_cases(0)


def test_benchmark_reports_accuracy_latency_and_errors_for_injected_generators():
    cases = build_nl_to_urt_cases(200)
    lookup = {case["text"]: case["expected_ast"] for case in cases}

    def perfect(text):
        return lookup[text]

    def wrong(_text):
        return {"op": "instant", "at": "2026-01-01T00:00:00Z"}

    def failing(_text):
        raise RuntimeError("model failure")

    report = run_nl_to_urt_benchmark(cases, {"perfect": perfect, "wrong": wrong, "failing": failing})
    assert report["schema"] == SCHEMA
    assert report["total_cases"] == 200
    assert report["rounds"] == 1
    by_name = {item["generator"]: item for item in report["generators"]}
    assert by_name["perfect"]["correct_ast"] == 200
    assert by_name["perfect"]["errors"] == 0
    assert by_name["perfect"]["accuracy"] == 1.0
    assert by_name["perfect"]["latency_ms"]["p50"] is not None
    assert by_name["perfect"]["latency_ms"]["p95"] is not None
    assert by_name["perfect"]["latency_ms"]["p99"] is not None
    assert by_name["wrong"]["incorrect_ast"] == 200
    assert by_name["wrong"]["accuracy"] == 0.0
    assert by_name["failing"]["errors"] == 200
    assert by_name["failing"]["errors_by_type"] == {"RuntimeError": 200}
    assert len(by_name["failing"]["sample_errors"]) == 5

    repeated = run_nl_to_urt_benchmark(cases[:4], {"perfect": perfect}, rounds=2)
    assert repeated["generators"][0]["commands"] == 8
    assert repeated["generators"][0]["correct_ast"] == 8
    assert percentile([], 50) is None
    assert percentile([1.0, 2.0, 3.0, 4.0], 50) == 2.5

    with pytest.raises(ValueError):
        run_nl_to_urt_benchmark([], {"perfect": perfect})
    with pytest.raises(ValueError):
        run_nl_to_urt_benchmark(cases[:1], {})
    with pytest.raises(ValueError):
        run_nl_to_urt_benchmark(cases[:1], {"bad": "not-callable"})
    with pytest.raises(ValueError):
        run_nl_to_urt_benchmark(cases[:1], {"perfect": perfect}, rounds=0)
