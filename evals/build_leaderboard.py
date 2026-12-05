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


def main() -> None:
    records = collect_benchmarks(suite="v1")
    if not records:
        print("No *_compare_*.json benchmark files found in evals/.")
        sys.exit(0)
    md = render_leaderboard_markdown(records)
    (EVALS_DIR / "leaderboard.md").write_text(md, encoding="utf-8")
    render_leaderboard_chart(records, ASSETS_DIR / "eval_leaderboard.png")
    render_pareto_chart(records, ASSETS_DIR / "eval_pareto.png")
    print(md)


if __name__ == "__main__":
    main()
