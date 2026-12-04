"""Publication-grade diagnostic plotting for VoltPilot (voltage profile, mitigation comparison, hosting curve)."""

from __future__ import annotations

from hashlib import sha256
from pathlib import Path
import threading
from typing import Any

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from voltpilot.engine import OpenDSSEngine, SimulationError
from voltpilot.schemas import RunSnapshot
from voltpilot.standards import StandardProfile, load_standard_profile, snapshot_standard

_PLOT_LOCK = threading.RLock()


def _configure_fonts() -> None:
    plt.rcParams["font.sans-serif"] = [
        "Microsoft YaHei",
        "SimHei",
        "DejaVu Sans",
        "Arial",
    ]
    plt.rcParams["axes.unicode_minus"] = False


DEFAULT_OUTPUT_DIR = Path("outputs/plots")

GRADE_COLORS = {
    "GREEN": "#16a34a",
    "YELLOW": "#d97706",
    "RED": "#dc2626",
    "UNKNOWN": "#64748b",
}


def plot_voltage_profile(
    snapshots: list[RunSnapshot],
    output_path: Path,
) -> dict[str, Any]:
    """Plot feeder voltage profile vs electrical distance (or bus index) with standard compliance bands."""
    _configure_fonts()
    if not snapshots:
        raise SimulationError(code="EMPTY_RUN_IDS", message="至少需要提供 1 个有效 run_id 才能绘制电压剖面图。")

    primary = snapshots[0]
    std = snapshot_standard(primary)

    fig, ax = plt.subplots(figsize=(10.5, 5.4), dpi=160)
    palette = ["#2563eb", "#dc2626", "#16a34a", "#7c3aed", "#ea580c", "#0891b2"]

    # Check if distance_km has meaningful spread across buses
    use_distance = any(b.distance_km > 0.01 for b in primary.bus_voltages)

    # Shaded standard safe & warning bands
    ax.axhspan(std.v_min_pu, std.v_max_pu, color="#ecfdf5", alpha=0.65, label=f"合规带 ({std.v_min_pu:.2f}–{std.v_max_pu:.2f} p.u.)")
    ax.axhline(std.v_max_pu, color="#dc2626", linestyle="--", linewidth=1.4, label=f"红区上限 ({std.v_max_pu:.2f} p.u.)")
    ax.axhline(std.v_min_pu, color="#dc2626", linestyle="--", linewidth=1.4, label=f"红区下限 ({std.v_min_pu:.2f} p.u.)")
    ax.axhline(std.v_warn_max_pu, color="#d97706", linestyle=":", linewidth=1.1, alpha=0.85)
    ax.axhline(std.v_warn_min_pu, color="#d97706", linestyle=":", linewidth=1.1, alpha=0.85)
    ax.axhline(1.0, color="#94a3b8", linestyle="-", linewidth=0.8, alpha=0.7)

    max_v_seen = std.v_max_pu + 0.015
    min_v_seen = std.v_min_pu - 0.015

    for idx, snap in enumerate(snapshots):
        if not snap.converged or not snap.bus_voltages:
            continue
        color = palette[idx % len(palette)]
        xs = (
            [b.distance_km for b in snap.bus_voltages]
            if use_distance
            else list(range(len(snap.bus_voltages)))
        )
        v_maxs = [b.v_max_pu for b in snap.bus_voltages]
        v_mins = [b.v_min_pu for b in snap.bus_voltages]
        v_means = [b.v_mean_pu for b in snap.bus_voltages]

        grade = snap.compliance.grade if snap.compliance else "UNKNOWN"
        lbl = f"{snap.label} [{grade}] ({snap.run_id})"
        ax.plot(xs, v_means, marker="o", markersize=4.0, linewidth=2.0, color=color, label=lbl)
        if len(snapshots) <= 2:
            ax.fill_between(xs, v_mins, v_maxs, color=color, alpha=0.14)

        max_v_seen = max(max_v_seen, max(v_maxs) + 0.015)
        min_v_seen = min(min_v_seen, min(v_mins) - 0.015)

        # Annotate worst overvoltage / undervoltage point on the first two runs
        if idx < 2:
            worst_hi = max(range(len(v_maxs)), key=lambda i: v_maxs[i])
            if v_maxs[worst_hi] > std.v_warn_max_pu:
                ax.annotate(
                    f"{snap.bus_voltages[worst_hi].bus}: {v_maxs[worst_hi]:.3f}",
                    xy=(xs[worst_hi], v_maxs[worst_hi]),
                    xytext=(0, 8),
                    textcoords="offset points",
                    ha="center",
                    fontsize=8,
                    color=color,
                    fontweight="bold",
                )

    ax.set_xlabel("电气距离 (km)" if use_distance else "母线拓扑序号", fontsize=11)
    ax.set_ylabel("节点电压标幺值 (p.u.)", fontsize=11)
    ax.set_ylim(min_v_seen, max_v_seen)
    ax.set_title(
        f"VoltPilot 配电网沿线电压剖面图 | 馈线: {primary.feeder_id} | 标准: {std.id}",
        fontsize=12.5,
        fontweight="bold",
        pad=10,
    )
    ax.grid(True, linestyle="--", alpha=0.35)
    ax.legend(loc="best", fontsize=8.5, framealpha=0.92)
    fig.tight_layout()

    output_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output_path, dpi=160)
    plt.close(fig)

    return {
        "plot_type": "voltage_profile",
        "path": str(output_path.resolve()),
        "run_ids": [s.run_id for s in snapshots],
        "feeder_id": primary.feeder_id,
        "standard_profile": std.id,
        "v_limits_pu": [std.v_min_pu, std.v_max_pu],
    }


def plot_mitigation_comparison(
    snapshots: list[RunSnapshot],
    output_path: Path,
) -> dict[str, Any]:
    """Side-by-side comparison of Voltage Range, Reverse Loading, and Losses across baseline & mitigations."""
    _configure_fonts()
    valid = [s for s in snapshots if s.converged]
    if not valid:
        raise SimulationError(code="NO_CONVERGED_RUNS", message="所选 run_id 均未收敛，无法绘制治理对比图。")

    std = snapshot_standard(valid[0])
    labels = [s.label for s in valid]
    x = np.arange(len(valid))

    v_maxs = [s.metrics.v_max_pu or 1.0 for s in valid]
    v_mins = [s.metrics.v_min_pu or 1.0 for s in valid]
    revs = [s.metrics.reverse_loading_pct or 0.0 for s in valid]
    losses = [s.metrics.losses_kw or 0.0 for s in valid]
    colors = [GRADE_COLORS.get(s.compliance.grade if s.compliance else "UNKNOWN", "#64748b") for s in valid]

    fig, axes = plt.subplots(1, 3, figsize=(13.5, 4.6), dpi=160)

    # Panel 1: Max/Min Voltage
    ax0 = axes[0]
    ax0.axhspan(std.v_min_pu, std.v_max_pu, color="#ecfdf5", alpha=0.7)
    ax0.axhline(std.v_max_pu, color="#dc2626", linestyle="--", linewidth=1.2)
    ax0.axhline(std.v_min_pu, color="#dc2626", linestyle="--", linewidth=1.2)
    bars0 = ax0.bar(x - 0.16, v_maxs, width=0.30, color=colors, edgecolor="#1e293b", label="最高电压")
    ax0.bar(x + 0.16, v_mins, width=0.30, color="#94a3b8", edgecolor="#1e293b", alpha=0.75, label="最低电压")
    for b, val in zip(bars0, v_maxs):
        ax0.text(b.get_x() + b.get_width() / 2, val + 0.004, f"{val:.3f}", ha="center", va="bottom", fontsize=8)
    ax0.set_ylim(min(min(v_mins) - 0.03, std.v_min_pu - 0.02), max(max(v_maxs) + 0.03, std.v_max_pu + 0.02))
    ax0.set_xticks(x)
    ax0.set_xticklabels(labels, rotation=16, ha="right", fontsize=8.5)
    ax0.set_ylabel("电压标幺值 (p.u.)")
    ax0.set_title("① 全网最高/最低电压对比", fontweight="bold")
    ax0.legend(fontsize=8)
    ax0.grid(axis="y", linestyle="--", alpha=0.35)

    # Panel 2: Reverse Power Loading (%)
    ax1 = axes[1]
    ax1.axhline(std.reverse_red_min_pct, color="#dc2626", linestyle="--", linewidth=1.2, label=f"红区线 {std.reverse_red_min_pct:.0f}%")
    ax1.axhline(std.reverse_green_max_pct, color="#d97706", linestyle=":", linewidth=1.2, label=f"黄区线 {std.reverse_green_max_pct:.0f}%")
    bars1 = ax1.bar(x, revs, width=0.52, color=colors, edgecolor="#1e293b")
    for b, val in zip(bars1, revs):
        ax1.text(b.get_x() + b.get_width() / 2, val + 1.2, f"{val:.1f}%", ha="center", va="bottom", fontsize=8.5)
    ax1.set_ylim(0, max(max(revs) + 15, std.reverse_red_min_pct + 15))
    ax1.set_xticks(x)
    ax1.set_xticklabels(labels, rotation=16, ha="right", fontsize=8.5)
    ax1.set_ylabel("主变反向负载率 (%)")
    ax1.set_title("② 反向负载率对比 (DL/T 2041)", fontweight="bold")
    ax1.legend(fontsize=8)
    ax1.grid(axis="y", linestyle="--", alpha=0.35)

    # Panel 3: Total Feeder Losses (kW)
    ax2 = axes[2]
    bars2 = ax2.bar(x, losses, width=0.52, color="#3b82f6", edgecolor="#1e293b")
    for b, val in zip(bars2, losses):
        ax2.text(b.get_x() + b.get_width() / 2, val + max(losses) * 0.025 + 0.5, f"{val:.1f}", ha="center", va="bottom", fontsize=8.5)
    ax2.set_ylim(0, max(losses) * 1.18 + 5)
    ax2.set_xticks(x)
    ax2.set_xticklabels(labels, rotation=16, ha="right", fontsize=8.5)
    ax2.set_ylabel("全网有功网损 (kW)")
    ax2.set_title("③ 全网网损代价对比", fontweight="bold")
    ax2.grid(axis="y", linestyle="--", alpha=0.35)

    fig.suptitle(
        f"VoltPilot What-If 治理方案物理对比 | 馈线: {valid[0].feeder_id} | 标准: {std.id}",
        fontsize=12.5,
        fontweight="bold",
    )
    fig.tight_layout()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output_path, dpi=160)
    plt.close(fig)

    return {
        "plot_type": "mitigation_compare",
        "path": str(output_path.resolve()),
        "run_ids": [s.run_id for s in valid],
        "feeder_id": valid[0].feeder_id,
        "standard_profile": std.id,
    }


def plot_hosting_curve(
    hosting_result: dict[str, Any],
    output_path: Path,
    std: StandardProfile | None = None,
) -> dict[str, Any]:
    """Plot DER capacity sweep showing Voltage & Reverse Loading against Green/Yellow/Red zones."""
    _configure_fonts()
    points = [p for p in hosting_result.get("hosting_curve", []) if p.get("converged")]
    if not points:
        raise SimulationError(code="EMPTY_CURVE", message="无有效收敛的承载力扫描点，无法绘图。")

    std = std if std is not None else load_standard_profile(hosting_result["standard_profile"])
    kws = [p["kw"] for p in points]
    v_maxs = [p["v_max_pu"] for p in points]
    v_mins = [p["v_min_pu"] for p in points]
    revs = [p["reverse_loading_pct"] for p in points]
    point_colors = [GRADE_COLORS.get(p["grade"], "#64748b") for p in points]

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(11.5, 4.6), dpi=160)

    # Left: Voltage vs DER kW
    ax1.axhspan(std.v_min_pu, std.v_max_pu, color="#ecfdf5", alpha=0.7)
    ax1.axhline(std.v_max_pu, color="#dc2626", linestyle="--", linewidth=1.3, label=f"电压上限 {std.v_max_pu:.2f} p.u.")
    ax1.axhline(std.v_min_pu, color="#dc2626", linestyle="--", linewidth=1.3, label=f"电压下限 {std.v_min_pu:.2f} p.u.")
    ax1.plot(kws, v_maxs, color="#2563eb", linewidth=1.8, label="全网最高电压")
    ax1.plot(kws, v_mins, color="#64748b", linewidth=1.5, linestyle="-.", label="全网最低电压")
    ax1.scatter(kws, v_maxs, c=point_colors, s=46, zorder=5, edgecolor="#0f172a", linewidth=0.6)
    ax1.axvline(hosting_result["max_green_kw"], color="#16a34a", linestyle=":", linewidth=1.4, label=f"最大绿区 {hosting_result['max_green_kw']:.0f} kW")
    ax1.set_xlabel(f"接入 {hosting_result['der_type'].upper()} 容量 (kW) @ 母线 {hosting_result['bus_name']}")
    ax1.set_ylabel("节点电压 (p.u.)")
    ax1.set_title("电压随接入容量变化（点色=红黄绿评级）", fontweight="bold")
    ax1.legend(fontsize=8)
    ax1.grid(True, linestyle="--", alpha=0.35)

    # Right: Reverse Loading vs DER kW
    ax2.axhline(std.reverse_red_min_pct, color="#dc2626", linestyle="--", linewidth=1.3, label=f"红区线 {std.reverse_red_min_pct:.0f}%")
    ax2.axhline(std.reverse_green_max_pct, color="#d97706", linestyle=":", linewidth=1.3, label=f"黄区线 {std.reverse_green_max_pct:.0f}%")
    ax2.plot(kws, revs, color="#0f766e", linewidth=1.8, label="主变反向负载率")
    ax2.scatter(kws, revs, c=point_colors, s=46, zorder=5, edgecolor="#0f172a", linewidth=0.6)
    ax2.set_xlabel(f"接入 {hosting_result['der_type'].upper()} 容量 (kW)")
    ax2.set_ylabel("主变反向负载率 (%)")
    ax2.set_title("反向负载率演进曲线", fontweight="bold")
    ax2.legend(fontsize=8)
    ax2.grid(True, linestyle="--", alpha=0.35)

    fig.suptitle(
        f"VoltPilot 分布式能源承载力评估曲线 | {hosting_result['feeder_id']} @ {hosting_result['bus_name']} | {std.id}",
        fontsize=12,
        fontweight="bold",
    )
    fig.tight_layout()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output_path, dpi=160)
    plt.close(fig)

    return {
        "plot_type": "hosting_curve",
        "path": str(output_path.resolve()),
        "feeder_id": hosting_result["feeder_id"],
        "bus_name": hosting_result["bus_name"],
        "standard_profile": std.id,
    }


def plot_grid_diagnostics(
    engine: OpenDSSEngine,
    run_ids: list[str],
    plot_type: str = "voltage_profile",
    output_dir: Path | None = None,
    hosting_result: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Unified plotting entry enforcing valid run_id verification (thread-safe)."""
    out_dir = output_dir or DEFAULT_OUTPUT_DIR
    with _PLOT_LOCK:
        snaps = [engine.store.require(rid) for rid in run_ids]
        if plot_type == "hosting_curve":
            if not hosting_result:
                raise SimulationError(
                    code="MISSING_HOSTING_RESULT",
                    message="绘制 hosting_curve 需要先执行 evaluate_der_hosting 获取扫描结果。",
                )
            primary_run_id = hosting_result["primary_run_id"]
            source_ids = list(dict.fromkeys([hosting_result["baseline_run_id"], primary_run_id]))
            if any(rid not in source_ids for rid in run_ids):
                raise SimulationError(
                    code="HOSTING_RUN_MISMATCH",
                    message="所选 run_id 不属于同一次承载力扫描。",
                    details={"scan_run_ids": source_ids},
                )
            std = snapshot_standard(engine.store.require(primary_run_id))
            chart = plot_hosting_curve(hosting_result, out_dir / f"hosting_{primary_run_id}.png", std)
            return {**chart, "run_id": primary_run_id, "run_ids": source_ids}

        if not run_ids:
            raise SimulationError(code="EMPTY_RUN_IDS", message="必须提供至少一个有效 run_id 才能生成诊断图。")

        first = snaps[0]
        standard = snapshot_standard(first)
        if any(s.feeder_id != first.feeder_id or snapshot_standard(s).raw != standard.raw for s in snaps[1:]):
            raise SimulationError(code="INCOMPATIBLE_RUNS", message="同一张诊断图须使用同一馈线及同一套规则。")
        valid = [s for s in snaps if s.converged]
        if not valid:
            raise SimulationError(code="NO_CONVERGED_RUNS", message="所选 run_id 均未收敛，无法绘制诊断图。")

        tag = sha256("|".join(run_ids).encode("utf-8")).hexdigest()[:16]
        if plot_type == "voltage_profile":
            return plot_voltage_profile(valid, out_dir / f"voltage_profile_{tag}.png")
        if plot_type == "mitigation_compare":
            return plot_mitigation_comparison(valid, out_dir / f"mitigation_compare_{tag}.png")

        raise SimulationError(
            code="INVALID_PLOT_TYPE",
            message=f"不支持的 plot_type='{plot_type}'，可选: voltage_profile, mitigation_compare, hosting_curve。",
        )
