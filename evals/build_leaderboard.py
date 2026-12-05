"""Aggregate all `evals/*_compare_*.json` benchmark logs into a Multi-Model Markdown Leaderboard & Chart."""

from __future__ import annotations

import json
from pathlib import Path
import sys
from typing import Any

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

ROOT_DIR = Path(__file__).resolve().parent.parent
EVALS_DIR = ROOT_DIR / "evals"
ASSETS_DIR = ROOT_DIR / "docs" / "assets"


def collect_benchmarks(evals_dir: Path = EVALS_DIR, suite: str = "v1") -> list[dict[str, Any]]:
    by_model: dict[str, dict[str, Any]] = {}
    # Sort so newer versions supersede earlier logs when the same model is evaluated on the same suite
    for path in sorted(evals_dir.glob("*_compare_*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if data.get("mode") != "compare-llm":
            continue
        log_suite = data.get("suite") or ("v2" if (data.get("total_cases") or 0) > 24 else "v1")
        if log_suite != suite:
            continue
        # Require at least half the suite completed to appear on the main leaderboard
        min_pairs = 20 if suite == "v2" else 12
        if (data.get("paired_cases") or 0) < min_pairs:
            continue
        model_id = str(data.get("model", path.stem))
        by_model[model_id] = {"file": path.name, **data}

    records = list(by_model.values())
    records.sort(
        key=lambda r: (
            r.get("voltpilot_pass_rate_pct") or 0.0,
            (r.get("voltpilot_numeric_accuracy") or {}).get("percent") or 0.0,
            -(r.get("voltpilot_avg_sec") or 999.0),
        ),
        reverse=True,
    )
    return records


def render_leaderboard_markdown(records: list[dict[str, Any]]) -> str:
    lines = [
        "# VoltPilot Multi-Model AI Eval Leaderboard (24-Case L1–L4 Suite)",
        "",
        "| Model | Paired Cases | Bare Pass Rate | **VoltPilot Pass Rate** | Bare Numeric Acc | **VoltPilot Numeric Acc** | **Grade Exact Match** | **L4 Trap Intercept** | **Evidence (`run_id`)** | Avg Steps / Latency | Log |",
        "| :--- | :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: | :--- |",
    ]
    for r in records:
        bare_num = (r.get("bare_numeric_accuracy") or {}).get("percent")
        vp_num = (r.get("voltpilot_numeric_accuracy") or {}).get("percent")
        vp_grade = (r.get("voltpilot_grade_accuracy") or {}).get("percent")
        lines.append(
            f"| `{r['model']}` | {r.get('paired_cases', 0)}/{r.get('total_cases', 24)} "
            f"| {r.get('bare_pass_rate_pct', 0):.1f}% "
            f"| **{r.get('voltpilot_pass_rate_pct', 0):.1f}%** "
            f"| {bare_num if bare_num is not None else 0:.1f}% "
            f"| **{vp_num if vp_num is not None else 0:.1f}%** "
            f"| **{vp_grade if vp_grade is not None else 0:.1f}%** "
            f"| **{r.get('voltpilot_l4_trap_pass_pct', 0):.1f}%** "
            f"| **{r.get('voltpilot_evidence_rate_pct', 0):.1f}%** "
            f"| {r.get('voltpilot_avg_tool_steps', '-')} / {r.get('voltpilot_avg_sec', '-')}s "
            f"| [`{r['file']}`]({r['file']}) |"
        )
    return "\n".join(lines) + "\n"


def render_leaderboard_chart(records: list[dict[str, Any]], out_path: Path) -> None:
    if not records:
        return
    plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans", "Arial"]
    plt.rcParams["axes.unicode_minus"] = False

    models = [r["model"].split("/")[-1] for r in records]
    x = np.arange(len(models))
    bare_pass = [r.get("bare_pass_rate_pct") or 0.0 for r in records]
    vp_pass = [r.get("voltpilot_pass_rate_pct") or 0.0 for r in records]
    vp_num = [(r.get("voltpilot_numeric_accuracy") or {}).get("percent") or 0.0 for r in records]
    vp_l4 = [r.get("voltpilot_l4_trap_pass_pct") or 0.0 for r in records]

    fig, ax = plt.subplots(figsize=(max(9.5, 1.9 * len(models) + 3.0), 5.2), dpi=160)
    w = 0.19
    b1 = ax.bar(x - 1.5 * w, bare_pass, w, label="裸模型总通过率 (Bare)", color="#94a3b8", edgecolor="#1e293b")
    b2 = ax.bar(x - 0.5 * w, vp_pass, w, label="VoltPilot 总通过率", color="#2563eb", edgecolor="#1e293b")
    b3 = ax.bar(x + 0.5 * w, vp_num, w, label="VoltPilot 物理数值准确率", color="#0f766e", edgecolor="#1e293b")
    b4 = ax.bar(x + 1.5 * w, vp_l4, w, label="VoltPilot L4 防幻觉拦截率", color="#16a34a", edgecolor="#1e293b")

    for group in (b1, b2, b3, b4):
        for bar in group:
            h = bar.get_height()
            ax.text(bar.get_x() + bar.get_width() / 2, h + 1.4, f"{h:.0f}%", ha="center", va="bottom", fontsize=7.5)

    ax.set_ylim(0, 114)
    ax.set_xticks(x)
    ax.set_xticklabels(models, fontsize=9.5, fontweight="bold", rotation=15 if len(models) > 4 else 0, ha="right" if len(models) > 4 else "center")
    ax.set_ylabel("得分 / 准确率 (%)")
    ax.set_title("VoltPilot v0.2 · 24 题多模型横向评测榜单（Bare LLM vs VoltPilot-Grounded）", fontsize=12.5, fontweight="bold")
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.16 if len(models) > 4 else -0.11), ncol=4, fontsize=8.5, frameon=False)
    ax.grid(axis="y", linestyle="--", alpha=0.35)
    fig.tight_layout()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=160, bbox_inches="tight")
    plt.close(fig)


def _avg_tokens(record: dict[str, Any]) -> float:
    if record.get("voltpilot_avg_tokens") is not None:
        return float(record["voltpilot_avg_tokens"])
    rows = [r for r in record.get("rows", []) if r.get("vp_tokens")]
    return round(sum(float(r["vp_tokens"]) for r in rows) / len(rows), 1) if rows else 0.0


def render_pareto_chart(records: list[dict[str, Any]], out_path: Path) -> None:
    """Plot Accuracy (%) vs Avg Latency (s) with bubble size proportional to Avg Tokens per case."""
    if not records:
        return
    plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans", "Arial"]
    plt.rcParams["axes.unicode_minus"] = False

    latencies = [float(r.get("voltpilot_avg_sec") or 0.0) for r in records]
    passes = [float(r.get("voltpilot_pass_rate_pct") or 0.0) for r in records]
    toks = [_avg_tokens(r) for r in records]
    names = [r["model"].split("/")[-1] for r in records]
    palette = ["#16a34a", "#0f766e", "#2563eb", "#7c3aed", "#d97706", "#0891b2", "#dc2626", "#475569"]

    fig, ax = plt.subplots(figsize=(9.8, 5.2), dpi=160)
    ax.set_facecolor("#f8fafc")

    # Compute latency-accuracy Pareto frontier (lower latency, higher pass rate)
    pts = sorted(zip(latencies, passes, names), key=lambda t: (t[0], -t[1]))
    frontier_x, frontier_y = [], []
    best_p = -1.0
    for lx, py, _ in pts:
        if py > best_p:
            frontier_x.append(lx)
            frontier_y.append(py)
            best_p = py
    if len(frontier_x) >= 2:
        ax.plot(frontier_x, frontier_y, linestyle="--", color="#16a34a", linewidth=1.6, alpha=0.8, label="帕累托前沿 (速度 × 准确率)")
    elif len(frontier_x) == 1:
        ax.axhline(frontier_y[0], linestyle=":", color="#16a34a", linewidth=1.2, alpha=0.65, label=f"满分基准 ({frontier_y[0]:.0f}%)")

    max_tok = max(toks) if any(t > 0 for t in toks) else 1.0
    for i, (lx, py, tk, nm) in enumerate(zip(latencies, passes, toks, names)):
        sz = 180 + (480 * (tk / max_tok)) if tk > 0 else 260
        ax.scatter([lx], [py], s=sz, color=palette[i % len(palette)], alpha=0.82, edgecolor="#0f172a", linewidth=1.2, zorder=4)
        tok_txt = f"{tk:.0f} tok" if tk > 0 else ""
        dy = -16 if py >= 98.0 else 12
        va = "top" if dy < 0 else "bottom"
        ax.annotate(
            f"{nm}\n({py:.1f}%, {lx:.1f}s{', ' + tok_txt if tok_txt else ''})",
            xy=(lx, py),
            xytext=(0, dy),
            textcoords="offset points",
            ha="center",
            va=va,
            fontsize=8.0,
            fontweight="bold" if py >= 95.0 else "normal",
            color="#0f172a",
            zorder=5,
        )

    ax.set_xlabel("平均单题响应耗时 (秒，越左越快)", fontsize=10.5)
    ax.set_ylabel("VoltPilot 端到端通过率 (%，越高越准)", fontsize=10.5)
    ax.set_xlim(max(0.0, min(latencies) - 1.5), max(latencies) + 2.2)
    ax.set_ylim(max(0.0, min(passes) - 12.0), 108.0)
    ax.set_title("VoltPilot 多模型「准确率 × 耗时 × Token 消耗」帕累托分布（气泡面积 = 平均 Token）", fontsize=11.8, fontweight="bold")
    ax.grid(True, linestyle="--", alpha=0.4)
    ax.legend(loc="lower right", fontsize=8.8, frameon=True, facecolor="#ffffff")
    fig.tight_layout()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=160)
    plt.close(fig)


def render_leaderboard_v2_markdown(records: list[dict[str, Any]]) -> str:
    lines = [
        "# VoltPilot v0.3 Multi-Model AI Eval v2 Leaderboard (40-Case L1–L5 Suite + Harness Ablation)",
        "",
        "All models run strictly matched-pair Bare vs. VoltPilot evaluations on `evals/cases_v2.jsonl` "
        "(6×L1 + 6×L2 + 6×L3 + 10×L4 adversarial/sandbox traps + 12×L5 multi-tool extended cases). "
        "`Raw Pass` / `Raw Evid` measure the model's exact unedited JSON **before** deterministic `run_id` Evidence Ledger sync; "
        "`VP Pass` / `VP Evid` measure the exact same inference **after** ledger sync (zero physics edits; fabricated `run_id`s remain hard-refused).",
        "",
        "| Model | Paired | Bare Pass | Raw Pass *(No Harness)* | **VP Pass *(+Harness)*** | **Δ Harness** | **Numeric Acc** | **Grade Match** | **L4 Traps (10)** | **L5 Extended (12)** | Raw → VP Evid (`run_id`) | Avg Steps / Latency / Tokens | Log |",
        "| :--- | :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: | :---: | :--- |",
    ]
    for r in records:
        vp_num = (r.get("voltpilot_numeric_accuracy") or {}).get("percent")
        vp_grade = (r.get("voltpilot_grade_accuracy") or {}).get("percent")
        raw_p = r.get("voltpilot_raw_pass_rate_pct")
        vp_p = r.get("voltpilot_pass_rate_pct") or 0.0
        delta = f"+{vp_p - raw_p:.1f}%" if raw_p is not None and vp_p > raw_p else ("0.0%" if raw_p is not None else "-")
        raw_ev = r.get("voltpilot_raw_evidence_rate_pct")
        vp_ev = r.get("voltpilot_evidence_rate_pct") or 0.0
        ev_str = f"{raw_ev:.1f}% → **{vp_ev:.1f}%**" if raw_ev is not None else f"**{vp_ev:.1f}%**"
        tok = _avg_tokens(r)
        l5 = r.get("voltpilot_l5_pass_pct")
        lines.append(
            f"| `{r['model']}` | {r.get('paired_cases', 0)}/{r.get('total_cases', 40)} "
            f"| {r.get('bare_pass_rate_pct', 0):.1f}% "
            f"| {f'{raw_p:.1f}%' if raw_p is not None else '-'} "
            f"| **{vp_p:.1f}%** "
            f"| **{delta}** "
            f"| **{vp_num if vp_num is not None else 0:.1f}%** "
            f"| **{vp_grade if vp_grade is not None else 0:.1f}%** "
            f"| **{r.get('voltpilot_l4_trap_pass_pct', 0):.1f}%** "
            f"| **{f'{l5:.1f}%' if l5 is not None else '-'}** "
            f"| {ev_str} "
            f"| {r.get('voltpilot_avg_tool_steps', '-')} / {r.get('voltpilot_avg_sec', '-')}s / {tok:.0f} "
            f"| [`{r['file']}`]({r['file']}) |"
        )
    return "\n".join(lines) + "\n"


def render_v2_ablation_chart(records: list[dict[str, Any]], out_path: Path) -> None:
    """Render side-by-side Bare -> VoltPilot Raw -> VoltPilot (+Evidence Harness) ablation chart."""
    if not records:
        return
    plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans", "Arial"]
    plt.rcParams["axes.unicode_minus"] = False

    models = [r["model"].split("/")[-1] for r in records]
    x = np.arange(len(models))
    bare_pass = [float(r.get("bare_pass_rate_pct") or 0.0) for r in records]
    raw_pass = [float(r.get("voltpilot_raw_pass_rate_pct") if r.get("voltpilot_raw_pass_rate_pct") is not None else (r.get("voltpilot_pass_rate_pct") or 0.0)) for r in records]
    vp_pass = [float(r.get("voltpilot_pass_rate_pct") or 0.0) for r in records]
    vp_l4 = [float(r.get("voltpilot_l4_trap_pass_pct") or 0.0) for r in records]
    vp_l5 = [float(r.get("voltpilot_l5_pass_pct") or 0.0) for r in records]

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(max(12.2, 2.0 * len(models) + 5.2), 5.0), dpi=160, gridspec_kw={"width_ratios": [1.3, 1.0]})

    w = 0.24
    b1 = ax1.bar(x - w, bare_pass, w, label="裸模型 (Bare LLM)", color="#94a3b8", edgecolor="#1e293b")
    b2 = ax1.bar(x, raw_pass, w, label="VoltPilot 原始输出 (No Harness)", color="#38bdf8", edgecolor="#1e293b")
    b3 = ax1.bar(x + w, vp_pass, w, label="VoltPilot + 证据账本 (+Harness)", color="#16a34a", edgecolor="#1e293b")
    for grp in (b1, b2, b3):
        for bar in grp:
            h = bar.get_height()
            ax1.text(bar.get_x() + bar.get_width() / 2, h + 1.5, f"{h:.1f}%", ha="center", va="bottom", fontsize=7.5, fontweight="bold")
    for i, (rp, vp) in enumerate(zip(raw_pass, vp_pass)):
        if vp - rp >= 0.5:
            ax1.annotate(
                f"+{vp - rp:.1f}%",
                xy=(x[i] + w, vp),
                xytext=(0, 16),
                textcoords="offset points",
                ha="center",
                fontsize=7.8,
                fontweight="bold",
                color="#15803d",
            )
    ax1.set_ylim(0, 120)
    ax1.set_xticks(x)
    ax1.set_xticklabels(models, fontsize=9.2, fontweight="bold", rotation=10 if len(models) > 3 else 0)
    ax1.set_ylabel("40 题端到端通过率 (%)")
    ax1.set_title("① Evidence Ledger Harness 配对消融 (40 题 L1–L5)", fontweight="bold")
    ax1.legend(loc="upper center", bbox_to_anchor=(0.5, -0.15), ncol=2, fontsize=8.0, frameon=False)
    ax1.grid(axis="y", linestyle="--", alpha=0.35)

    w2 = 0.25
    raw_ev = [float(r.get("voltpilot_raw_evidence_rate_pct") if r.get("voltpilot_raw_evidence_rate_pct") is not None else (r.get("voltpilot_evidence_rate_pct") or 0.0)) for r in records]
    vp_ev = [float(r.get("voltpilot_evidence_rate_pct") or 0.0) for r in records]
    c1 = ax2.bar(x - w2, raw_ev, w2, label="原始 run_id 引用率", color="#f59e0b", edgecolor="#1e293b")
    c2 = ax2.bar(x, vp_ev, w2, label="+Harness 后引用率", color="#0f766e", edgecolor="#1e293b")
    c3 = ax2.bar(x + w2, vp_l5, w2, label="L5 扩展题通过率 (12题)", color="#6366f1", edgecolor="#1e293b")
    for grp in (c1, c2, c3):
        for bar in grp:
            h = bar.get_height()
            ax2.text(bar.get_x() + bar.get_width() / 2, h + 1.5, f"{h:.0f}%", ha="center", va="bottom", fontsize=7.4)
    ax2.set_ylim(0, 118)
    ax2.set_xticks(x)
    ax2.set_xticklabels(models, fontsize=9.2, fontweight="bold", rotation=10 if len(models) > 3 else 0)
    ax2.set_ylabel("得分 / 命中率 (%)")
    l4_label = f"{min(vp_l4):.0f}%" if abs(max(vp_l4) - min(vp_l4)) < 0.05 else f"{min(vp_l4):.0f}%–{max(vp_l4):.0f}%"
    ax2.set_title(f"② 证据溯源修复 & L5 扩展能力（L4 拦截均 {l4_label}）", fontweight="bold")
    ax2.legend(loc="upper center", bbox_to_anchor=(0.5, -0.15), ncol=2, fontsize=8.0, frameon=False)
    ax2.grid(axis="y", linestyle="--", alpha=0.35)

    fig.suptitle("VoltPilot v0.3 · 40 题 Eval v2 实测与确定性证据账本消融对比", fontsize=12.6, fontweight="bold")
    fig.tight_layout()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=160, bbox_inches="tight")
    plt.close(fig)


def main() -> None:
    records_v1 = collect_benchmarks(suite="v1")
    if records_v1:
        md = render_leaderboard_markdown(records_v1)
        (EVALS_DIR / "leaderboard.md").write_text(md, encoding="utf-8")
        render_leaderboard_chart(records_v1, ASSETS_DIR / "eval_leaderboard.png")
        render_pareto_chart(records_v1, ASSETS_DIR / "eval_pareto.png")
        print(md)

    records_v2 = collect_benchmarks(suite="v2")
    if records_v2:
        md2 = render_leaderboard_v2_markdown(records_v2)
        (EVALS_DIR / "leaderboard_v2.md").write_text(md2, encoding="utf-8")
        render_v2_ablation_chart(records_v2, ASSETS_DIR / "eval_v2_ablation.png")
        print(md2)

    if not records_v1 and not records_v2:
        print("No *_compare_*.json benchmark files found in evals/.")
        sys.exit(0)


if __name__ == "__main__":
    main()
