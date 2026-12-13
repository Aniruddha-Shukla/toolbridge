"""Measures what the gateway adds to a tool call: p50 and p95 latency for the same read
calls made three ways, saved to evals/results/latency.json (Phase 8). Run with Postgres up:

    uv run python -m evals.latency             # 200 calls per way, after 20 warm-up calls

The three ways, all to the demo database, one call at a time:
  1. direct    the Postgres connector alone (tb_reader), no gateway at all;
  2. pipeline  gateway.pipeline.run_call as a viewer, in-process: policy, the same query,
               PII masking and the audit row, each stage timed (StageTimer);
  3. mcp_http  a real MCP client over HTTP to uvicorn: adds the API-key check, MCP
               JSON-RPC and HTTP on top of the pipeline.
Gateway overhead = pipeline total minus its `execute` stage, per call; for HTTP, the
difference between its percentiles and the direct percentiles.

A viewer is used on purpose: viewers get masked results, the slower and common path.
Each run adds its pipeline and HTTP calls to the local audit_log, like any real call.
"""

import argparse
import asyncio
import dataclasses
import json
import platform
import socket
import sys
import tempfile
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx2
import uvicorn
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from gateway.auth import Caller, save_new_key
from gateway.main import create_app
from gateway.pipeline import with_defaults
from gateway.settings import load_settings
from gateway.wiring import build_gateway

RESULTS_FILE = Path(__file__).parent / "results" / "latency.json"
DEFAULT_CALLS = 200
WARM_UP_CALLS = 20
TARGET_P95_OVERHEAD_MS = 50  # BUILD_PLAN Phase 8, excluding the target query
BENCH_USER = "latency-bench"

# A mix of the read tools an agent uses most: searches and single-row lookups.
WORKLOAD = [
    ("demo_search_customers", {"city": "Mandya"}),
    ("demo_get_customers_by_id", {"id": 17}),
    ("demo_search_orders", {"status": "shipped", "limit": 20}),
    ("demo_get_products_by_id", {"id": 5}),
    ("demo_search_products", {"category": "Spices"}),
]


def percentile(values: list[float], fraction: float) -> float:
    """Nearest-rank percentile: the smallest value with at least `fraction` of the values
    at or below it. Simple, and always one of the measured values."""
    ordered = sorted(values)
    rank = max(1, round(fraction * len(ordered) + 0.4999))  # ceil without importing math
    return ordered[min(rank, len(ordered)) - 1]


def summary(values: list[float]) -> dict:
    return {
        "p50_ms": round(percentile(values, 0.50), 2),
        "p95_ms": round(percentile(values, 0.95), 2),
        "mean_ms": round(sum(values) / len(values), 2),
        "max_ms": round(max(values), 2),
    }


def calls(count: int) -> list[tuple[str, dict]]:
    return [WORKLOAD[number % len(WORKLOAD)] for number in range(count)]


def timed(function) -> float:
    started = time.perf_counter()
    function()
    return (time.perf_counter() - started) * 1000


# --- the three ways ----------------------------------------------------------------------


def run_direct(gateway, count: int) -> list[float]:
    reader = gateway.readers["demo"]
    tools = gateway.registry.tools
    return [
        timed(
            lambda name=name, args=args: reader.run_read(
                tools[name].binding, with_defaults(tools[name], args)
            )
        )
        for name, args in calls(count)
    ]


def run_pipeline(gateway, count: int) -> list[dict]:
    collected: list[dict] = []
    gateway.pipeline.on_timings = lambda tool, stages: collected.append(stages)
    caller = Caller(BENCH_USER, "viewer")
    try:
        for name, args in calls(count):
            gateway.pipeline.run_call(caller, name, args)
    finally:
        gateway.pipeline.on_timings = None
    return collected


def run_mcp_http(settings, api_key: str, count: int) -> list[float]:
    port = free_port()
    server = uvicorn.Server(
        uvicorn.Config(create_app(settings), host="127.0.0.1", port=port, log_level="warning")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.05)
    try:
        return asyncio.run(mcp_calls(f"http://127.0.0.1:{port}/mcp", api_key, count))
    finally:
        server.should_exit = True
        thread.join(timeout=5)


async def mcp_calls(url: str, api_key: str, count: int) -> list[float]:
    http_client = httpx2.AsyncClient(headers={"Authorization": f"Bearer {api_key}"}, timeout=30)
    async with Client(streamable_http_client(url, http_client=http_client)) as client:
        durations = []
        for name, args in calls(count):
            started = time.perf_counter()
            result = await client.call_tool(name, args)
            durations.append((time.perf_counter() - started) * 1000)
            if result.is_error:
                raise RuntimeError(f"{name} failed: {result.content[0].text}")
        return durations


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


# --- the report --------------------------------------------------------------------------


def report(direct: list[float], stages: list[dict], http: list[float], seconds: dict) -> dict:
    stage_names = ["policy", "execute", "masking", "audit", "total"]
    per_stage = {name: summary([call[name] for call in stages]) for name in stage_names}
    overhead = [call["total"] - call["execute"] for call in stages]
    direct_summary, http_summary = summary(direct), summary(http)
    http_overhead = {
        "p50_ms": round(http_summary["p50_ms"] - direct_summary["p50_ms"], 2),
        "p95_ms": round(http_summary["p95_ms"] - direct_summary["p95_ms"], 2),
    }
    return {
        "date": datetime.now(UTC).isoformat(timespec="seconds"),
        "machine": f"{platform.system()} {platform.machine()}, Python {platform.python_version()}",
        "calls_per_way": len(direct),
        "warm_up_calls": WARM_UP_CALLS,
        "concurrency": 1,
        "calls_per_second": {way: round(len(direct) / secs, 1) for way, secs in seconds.items()},
        "role": "viewer (results masked)",
        "workload": [name for name, _ in WORKLOAD],
        "direct": direct_summary,
        "pipeline_stages": per_stage,
        "pipeline_overhead": summary(overhead),
        "mcp_http": http_summary,
        "mcp_http_overhead_vs_direct": http_overhead,
        "target_p95_overhead_ms": TARGET_P95_OVERHEAD_MS,
        "meets_target": {
            "pipeline": summary(overhead)["p95_ms"] < TARGET_P95_OVERHEAD_MS,
            "mcp_http": http_overhead["p95_ms"] < TARGET_P95_OVERHEAD_MS,
        },
    }


def row(label: str, values: dict) -> str:
    return f"  {label:<20} p50 {values['p50_ms']:7.2f} ms   p95 {values['p95_ms']:7.2f} ms"


def print_report(result: dict) -> None:
    print(f"{result['calls_per_way']} calls per way, one at a time, as a viewer")
    print(row("direct to Postgres", result["direct"]))
    for name, values in result["pipeline_stages"].items():
        print(row(f"pipeline {name}", values))
    print(row("pipeline overhead", result["pipeline_overhead"]))
    print(row("MCP over HTTP", result["mcp_http"]))
    print(row("HTTP overhead", result["mcp_http_overhead_vs_direct"]))
    target = result["target_p95_overhead_ms"]
    print(f"  target p95 overhead < {target} ms: {result['meets_target']}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--calls", type=int, default=DEFAULT_CALLS)
    parser.add_argument("--out", type=Path, default=RESULTS_FILE)
    args = parser.parse_args()

    with tempfile.TemporaryDirectory() as folder:
        # A throwaway viewer key in a throwaway users file: config/users.yaml is untouched.
        users_file = Path(folder) / "users.yaml"
        api_key = save_new_key(users_file, BENCH_USER, "viewer")
        settings = dataclasses.replace(
            load_settings(), systems=["demo"], erpnext=None, users_file=users_file
        )
        gateway = build_gateway(settings)
        gateway.check_systems()
        try:
            run_direct(gateway, WARM_UP_CALLS)
            run_pipeline(gateway, WARM_UP_CALLS)
            seconds = {}
            started = time.perf_counter()
            direct = run_direct(gateway, args.calls)
            seconds["direct"] = time.perf_counter() - started
            started = time.perf_counter()
            stages = run_pipeline(gateway, args.calls)
            seconds["pipeline"] = time.perf_counter() - started
        finally:
            gateway.close()
        # The HTTP run warms up inside its own measurement window only for the first
        # calls, so run the warm-up calls first and keep the rest.
        http_all = run_mcp_http(settings, api_key, WARM_UP_CALLS + args.calls)
        http = http_all[WARM_UP_CALLS:]
        seconds["mcp_http"] = sum(http) / 1000

    result = report(direct, stages, http, seconds)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print_report(result)
    print(f"Wrote {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
