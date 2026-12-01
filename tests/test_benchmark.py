"""
Unit tests for Multi-Modal Latency Benchmark Runner.
"""

import pytest
from aetherhound.engine.benchmark_runner import MultiModalBenchmark


def test_benchmark_sla_compliance():
    runner = MultiModalBenchmark(iterations=30)
    results = runner.run_benchmark()

    assert results["iterations"] == 30
    assert results["p50_latency_ms"] < 20.0
    assert results["sla_20ms_passed"] is True
