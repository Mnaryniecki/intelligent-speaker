"""
Automated Benchmarking Suite for Thesis Quantitative Evaluation.
Executes the standardized 50-query dataset across all 3 tiers, records latency distributions,
hardware resource footprint (CPU %, RAM MB), and outputs clean CSV logs for publication plotting.
"""

import os
import sys
import json
import time
import pandas as pd
from pathlib import Path

# Add project root to sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from src.schema import QueryContext
from src.actuators.mock_actuator import MockActuator
from src.diagnostics.mock_serial import MockSerialMonitor
from src.router.engine import HybridRouter


def run_benchmark():
    dataset_path = PROJECT_ROOT / "benchmarks" / "test_dataset.json"
    results_dir = PROJECT_ROOT / "benchmarks" / "results"
    results_dir.mkdir(parents=True, exist_ok=True)

    with open(dataset_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    queries = data.get("queries", [])
    print("=" * 70)
    print("🚀 STARTING AUTOMATED VOICE ASSISTANT BENCHMARK RUN")
    print(f"📊 Total Test Queries: {len(queries)}")
    print(f"📂 Output Directory: {results_dir}")
    print("=" * 70)

    # Initialize router with mock hardware drivers
    actuator = MockActuator(simulated_delay_ms=18.0)
    diagnostics = MockSerialMonitor(simulate_latency_ms=12.0)
    router = HybridRouter(
        actuator=actuator,
        diagnostics=diagnostics,
        lan_ollama_host="http://localhost:11434",
        lan_model="qwen2.5-coder:3b",
        lan_timeout_s=3.5
    )

    records = []

    for idx, item in enumerate(queries, start=1):
        q_id = item["id"]
        category = item["category"]
        expected_tier = item["expected_tier"]
        query_text = item["text"]

        # Inject diagnostic fault code on specific query to test error telemetry
        if "0x4B" in query_text:
            diagnostics.inject_fault("0x4B")
        else:
            diagnostics.clear_fault()

        # Process query through 3-tier state machine
        ctx = router.process_query(query_text)

        # Verification & classification match check
        tier_matched = (ctx.selected_tier == expected_tier) or (
            expected_tier == "LAN" and ctx.selected_tier in ("LAN", "CLOUD")
        )

        record = {
            "query_id": q_id,
            "category": category,
            "query_text": query_text,
            "expected_tier": expected_tier,
            "selected_tier": ctx.selected_tier,
            "routing_reason": ctx.routing_reason,
            "action_dispatched": ctx.action_dispatched or "NONE",
            "routing_latency_ms": round(ctx.routing_latency_ms, 3),
            "inference_latency_ms": round(ctx.inference_latency_ms, 3),
            "total_latency_ms": round(ctx.total_latency_ms, 3),
            "cpu_percent": ctx.cpu_percent,
            "ram_mb": ctx.ram_mb,
            "execution_success": ctx.execution_success,
            "tier_matched": tier_matched,
            "response_preview": ctx.response_text[:60] + "..." if len(ctx.response_text) > 60 else ctx.response_text
        }
        records.append(record)

        print(f"[{idx:02d}/{len(queries)}] {q_id:<7} | Tier: {ctx.selected_tier:<5} | "
              f"Latency: {ctx.total_latency_ms:6.2f} ms | Reason: {ctx.routing_reason}")

    # Convert to DataFrame
    df = pd.DataFrame(records)
    timestamp = time.strftime("%Y%m%d_%H%M%S")
    csv_filename = f"benchmark_run_{timestamp}.csv"
    csv_path = results_dir / csv_filename
    df.to_csv(csv_path, index=False)

    print("\n" + "=" * 70)
    print("📈 BENCHMARK SUMMARY & QUANTITATIVE METRICS")
    print("=" * 70)

    # Aggregations by Tier
    summary_by_tier = df.groupby("selected_tier")["total_latency_ms"].agg(
        ["count", "mean", "median", "std", "min", "max"]
    ).rename(columns={
        "count": "Queries",
        "mean": "Mean (ms)",
        "median": "P50 (ms)",
        "std": "StdDev (ms)",
        "min": "Min (ms)",
        "max": "Max (ms)"
    })
    print(summary_by_tier.to_string())

    print("\n📦 Resource Consumption:")
    print(f"  • Mean Process RAM: {df['ram_mb'].mean():.2f} MB (Peak: {df['ram_mb'].max():.2f} MB)")
    print(f"  • Overall Success Rate: {(df['execution_success'].mean() * 100):.1f}%")
    print(f"\n💾 Full dataset successfully saved to:\n   {csv_path}")
    print("=" * 70)
    return csv_path


if __name__ == "__main__":
    run_benchmark()
