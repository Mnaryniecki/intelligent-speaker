"""
Plotting Script for Thesis Figures.
Generates publication-quality charts from benchmark CSV results:
1. Boxplot: End-to-End Latency by Execution Tier (Log and Linear scales)
2. Latency Breakdown: Routing vs Inference Overhead
3. Domain Breakdown: Latency across Functional Categories
4. Resource Footprint: RAM Consumption and CPU utilization
"""

import sys
import glob
from pathlib import Path
import pandas as pd
import matplotlib.pyplot as plt

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def generate_thesis_plots(csv_path: str = None):
    results_dir = PROJECT_ROOT / "benchmarks" / "results"
    figures_dir = PROJECT_ROOT / "benchmarks" / "figures"
    figures_dir.mkdir(parents=True, exist_ok=True)

    if not csv_path:
        csv_files = sorted(glob.glob(str(results_dir / "benchmark_run_*.csv")))
        if not csv_files:
            print("❌ No benchmark CSV files found in benchmarks/results/!")
            return
        csv_path = csv_files[-1]

    print(f"📊 Loading benchmark data from: {csv_path}")
    df = pd.read_csv(csv_path)

    # Style configuration for academic thesis (clean, sans-serif, high DPI)
    plt.style.use("seaborn-v0_8-whitegrid" if "seaborn-v0_8-whitegrid" in plt.style.available else "default")
    plt.rcParams.update({
        "font.size": 11,
        "axes.labelsize": 12,
        "axes.titlesize": 13,
        "xtick.labelsize": 10,
        "ytick.labelsize": 10,
        "figure.titlesize": 14,
        "figure.autolayout": True
    })

    # --- Figure 1: End-to-End Latency by Tier (Box Plot) ---
    fig, ax = plt.subplots(figsize=(8, 5))
    tiers = [t for t in ["EDGE", "LAN", "CLOUD"] if t in df["selected_tier"].unique()]
    data = [df[df["selected_tier"] == t]["total_latency_ms"] for t in tiers]

    box = ax.boxplot(
        data,
        tick_labels=tiers,
        patch_artist=True,
        medianprops=dict(color="black", linewidth=1.5),
        flierprops=dict(marker="o", markersize=5, alpha=0.6)
    )

    colors = ["#4CAF50", "#2196F3", "#FF9800"]
    for patch, color in zip(box["boxes"], colors):
        patch.set_facecolor(color)
        patch.set_alpha(0.7)

    ax.set_title("End-to-End Query Latency Distribution by Execution Tier")
    ax.set_xlabel("Selected Architectural Tier")
    ax.set_ylabel("Total Latency (milliseconds)")
    ax.axhline(150, color="red", linestyle="--", alpha=0.7, label="Deterministic Edge Target (<150 ms)")
    ax.legend(loc="upper left")

    f1_path = figures_dir / "figure1_latency_by_tier.png"
    plt.savefig(f1_path, dpi=300)
    plt.close()
    print(f"✅ Generated: {f1_path}")

    # --- Figure 2: Latency Breakdown (Routing Decision vs Inference) ---
    fig, ax = plt.subplots(figsize=(8, 5))
    grouped = df.groupby("selected_tier")[["routing_latency_ms", "inference_latency_ms"]].mean()
    
    grouped.plot(
        kind="bar",
        stacked=True,
        ax=ax,
        color=["#9C27B0", "#00BCD4"],
        alpha=0.85
    )
    ax.set_title("Latency Breakdown: Routing Classification vs. Task Execution")
    ax.set_xlabel("Architectural Tier")
    ax.set_ylabel("Average Latency (ms)")
    ax.set_xticklabels(grouped.index, rotation=0)
    ax.legend(["Router Decision Overhead", "Execution / Inference Latency"])

    f2_path = figures_dir / "figure2_latency_breakdown.png"
    plt.savefig(f2_path, dpi=300)
    plt.close()
    print(f"✅ Generated: {f2_path}")

    # --- Figure 3: Mean Latency by Functional Category ---
    if "category" in df.columns:
        fig, ax = plt.subplots(figsize=(10, 5))
        cat_latency = df.groupby("category")["total_latency_ms"].mean().sort_values()
        cat_labels = [c.replace("_", " ").title() for c in cat_latency.index]
        bars = ax.barh(cat_labels, cat_latency.values, color="#3F51B5", alpha=0.8)
        ax.set_title("Average Total Latency Across Functional HRI Domains")
        ax.set_xlabel("Mean End-to-End Latency (ms)")
        ax.set_ylabel("Evaluation Domain")
        for bar in bars:
            width = bar.get_width()
            ax.text(width + 20, bar.get_y() + bar.get_height() / 2, f"{width:.1f} ms",
                    va="center", ha="left", fontsize=9)
        f3_path = figures_dir / "figure3_category_latency.png"
        plt.savefig(f3_path, dpi=300)
        plt.close()
        print(f"✅ Generated: {f3_path}")

    # --- Figure 4: Resource Footprint (RAM & CPU Profile) ---
    if "ram_mb" in df.columns and "cpu_percent" in df.columns:
        fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(11, 4.5))
        df.groupby("selected_tier")["ram_mb"].mean().plot(kind="bar", ax=ax1, color="#FF5722", alpha=0.8)
        ax1.set_title("Mean Process RSS Memory")
        ax1.set_ylabel("Resident Set Size (MB)")
        ax1.set_xlabel("Architectural Tier")
        ax1.set_xticklabels(ax1.get_xticklabels(), rotation=0)

        df.groupby("selected_tier")["cpu_percent"].mean().plot(kind="bar", ax=ax2, color="#009688", alpha=0.8)
        ax2.set_title("Mean CPU Load During Execution")
        ax2.set_ylabel("CPU Utilization (%)")
        ax2.set_xlabel("Architectural Tier")
        ax2.set_xticklabels(ax2.get_xticklabels(), rotation=0)

        f4_path = figures_dir / "figure4_resource_footprint.png"
        plt.savefig(f4_path, dpi=300)
        plt.close()
        print(f"✅ Generated: {f4_path}")

    print(f"\n🎉 All publication-ready thesis figures saved to: {figures_dir}")


if __name__ == "__main__":
    target_csv = sys.argv[1] if len(sys.argv) > 1 else None
    generate_thesis_plots(target_csv)
