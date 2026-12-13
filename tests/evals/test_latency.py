"""Tests for the arithmetic in evals/latency.py (the benchmark itself needs Postgres)."""

from evals.latency import percentile, report, summary


def test_nearest_rank_percentile_is_always_a_measured_value():
    values = list(range(1, 101))  # 1..100
    assert percentile(values, 0.50) == 50
    assert percentile(values, 0.95) == 95
    assert percentile([7.0], 0.95) == 7.0
    assert percentile([3, 1, 2], 0.5) == 2  # sorts first


def test_summary_fields():
    assert summary([1.0, 2.0, 3.0, 4.0]) == {
        "p50_ms": 2.0,
        "p95_ms": 4.0,
        "mean_ms": 2.5,
        "max_ms": 4.0,
    }


def test_overhead_excludes_the_target_query_and_is_checked_against_the_target():
    stages = [{"policy": 0.1, "execute": 30.0, "masking": 1.0, "audit": 2.0, "total": 33.1}] * 20
    result = report([30.0] * 20, stages, [40.0] * 20, {"direct": 1, "pipeline": 1, "mcp_http": 1})
    assert result["pipeline_overhead"]["p95_ms"] == 3.1
    assert result["mcp_http_overhead_vs_direct"]["p95_ms"] == 10.0
    assert result["meets_target"] == {"pipeline": True, "mcp_http": True}
