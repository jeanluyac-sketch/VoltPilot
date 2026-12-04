"""Evidence-grounded Markdown audit report generator enforcing No-Simulation-No-Issuance."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

from voltpilot.engine import OpenDSSEngine, SimulationError
from voltpilot.standards import snapshot_standard


def generate_audit_report(
    engine: OpenDSSEngine,
    run_ids: list[str],
    language: str = "zh",
    plot_paths: list[str] | None = None,
    save_path: Path | None = None,
) -> dict[str, Any]:
    """Generate a traceable engineering diagnostic report strictly from verified RunSnapshots."""
    if not run_ids:
        raise SimulationError(
            code="NO_SIMULATION_EVIDENCE",
            message="依据 No-Simulation-No-Issuance 安全铁律，未提供有效仿真快照 run_ids 时拒绝签发工程评估报告。",
        )

    snaps = [engine.store.require(rid) for rid in run_ids]
    if language not in ("zh", "en"):
        raise SimulationError(code="INVALID_REPORT_LANGUAGE", message="language must be 'zh' or 'en'.")

    feeders = list(dict.fromkeys(s.feeder_id for s in snaps))
    standards = list(dict.fromkeys(s.standard_profile for s in snaps))
    feeder_names = ", ".join(f"`{value}`" for value in feeders)
    standard_names = ", ".join(f"`{value}`" for value in standards)
    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    lines: list[str] = []
    if language == "en":
        lines.append(f"# VoltPilot Distribution Grid Diagnostic & Governance Report")
        lines.append("")
        lines.append(f"- **Generated At**: `{now_str}`")
        lines.append(f"- **Feeders**: {feeder_names}")
        lines.append(f"- **Compliance Profiles**: {standard_names}")
        lines.append(f"- **Verified Evidence Snapshots (`run_id`)**: {', '.join(f'`{s.run_id}`' for s in snaps)}")
        lines.append("")
        lines.append("## 1. Verified Simulation Summary")
        lines.append("")
        lines.append("| Run ID | Scenario | Converged | Grade | Vmin (p.u.) | Vmax (p.u.) | Reverse Load (%) | Max Line (%) | Losses (kW) | Bottleneck |")
        lines.append("| :--- | :--- | :---: | :---: | ---: | ---: | ---: | ---: | ---: | :--- |")
        for s in snaps:
            m = s.metrics
            grade = s.compliance.grade if s.compliance else "UNKNOWN"
            bot = (s.compliance.dominant_bottleneck or "-") if s.compliance else "non_converged"
            if not s.converged:
                lines.append(f"| `{s.run_id}` | {s.label} | ❌ | UNKNOWN | - | - | - | - | - | `non_converged` |")
            else:
                lines.append(
                    f"| `{s.run_id}` | {s.label} | ✅ | **{grade}** | "
                    f"{m.v_min_pu:.4f} (`{m.v_min_bus}`) | {m.v_max_pu:.4f} (`{m.v_max_bus}`) | "
                    f"{m.reverse_loading_pct:.1f}% | {m.max_line_loading_pct:.1f}% | {m.losses_kw:.2f} | `{bot}` |"
                )
        lines.append("")
        lines.append("## 2. Compliance Findings & Guardrails")
        for s in snaps:
            lines.append(f"### Snapshot `{s.run_id}` — {s.label}")
            if not s.converged:
                lines.append("> ⚠️ **NON-CONVERGED**: Power flow failed to converge. Issuance of hosting approval is blocked.")
                continue
            assert s.compliance is not None
            lines.append(f"- **Grade**: `{s.compliance.grade}`")
            lines.append(f"- **Summary**: {s.compliance.summary}")
            if s.compliance.violations:
                lines.append("- **Top Violations / Warnings**:")
                for v in s.compliance.violations[:8]:
                    lines.append(f"  - `[{v.severity}]` `{v.category}` on `{v.element}`: `{v.value} {v.unit}` (limit `{v.limit} {v.unit}`)")
            else:
                lines.append("- No voltage, thermal, reverse-loading, or unbalance violations detected.")
        lines.append("")
        lines.append("## 3. Modeling Assumptions & Standard References")

    else:
        lines.append("# VoltPilot 配电网承载力评估与电压治理诊断报告")
        lines.append("")
        lines.append("> 本报告严格遵循 **No-Simulation-No-Issuance（无物理仿真证据不签发）** 原则，以下全部指标均可回溯至 OpenDSS 确定性仿真快照。")
        lines.append("")
        lines.append(f"- **生成时间**：`{now_str}`")
        lines.append(f"- **评估馈线**：{feeder_names}")
        lines.append(f"- **执行标准**：{standard_names}")
        lines.append(f"- **物理证据快照索引（`run_id`）**：{', '.join(f'`{s.run_id}`' for s in snaps)}")
        lines.append("")
        lines.append("## 一、核心物理仿真结果对照表")
        lines.append("")
        lines.append("| 快照 ID | 工况 / 方案 | 收敛 | 承载力评级 | 最低电压 (p.u.) | 最高电压 (p.u.) | 反向负载率 | 最大线路负载 | 网损 (kW) | 主导瓶颈 |")
        lines.append("| :--- | :--- | :---: | :---: | ---: | ---: | ---: | ---: | ---: | :--- |")
        for s in snaps:
            m = s.metrics
            grade = s.compliance.grade if s.compliance else "UNKNOWN"
            bot = (s.compliance.dominant_bottleneck or "无") if s.compliance else "non_converged"
            if not s.converged:
                lines.append(f"| `{s.run_id}` | {s.label} | ❌ | **拒签 (UNKNOWN)** | - | - | - | - | - | `non_converged` |")
            else:
                lines.append(
                    f"| `{s.run_id}` | {s.label} | ✅ | **{grade}** | "
                    f"{m.v_min_pu:.4f} (`{m.v_min_bus}`) | {m.v_max_pu:.4f} (`{m.v_max_bus}`) | "
                    f"{m.reverse_loading_pct:.1f}% | {m.max_line_loading_pct:.1f}% | {m.losses_kw:.2f} | `{bot}` |"
                )
        lines.append("")
        lines.append("## 二、合规越限定位与治理结论")
        for s in snaps:
            lines.append(f"### 快照 `{s.run_id}` · {s.label}")
            if not s.converged:
                lines.append("> ⚠️ **拦截提示**：当前工况潮流计算未收敛或发生电压崩溃，按安全护栏禁止输出承载力许可结论。")
                continue
            assert s.compliance is not None
            lines.append(f"- **综合评级**：**{s.compliance.grade}**（{s.compliance.grade_zh}）")
            lines.append(f"- **诊断摘要**：{s.compliance.summary}")
            if s.mitigation_applied:
                lines.append(f"- **已施治理策略**：`{s.mitigation_applied}`，参数：`{s.mitigation_params}`")
            if s.compliance.violations:
                lines.append(f"- **关键越限与预警明细（共 {len(s.compliance.violations)} 项，展示前 8 项）**：")
                for v in s.compliance.violations[:8]:
                    lines.append(f"  - `[{v.severity}]` {v.detail}")
            else:
                lines.append("- **越限情况**：未检出电压越限、线路/主变重载、反向负载率超标或三相不平衡超标。")
            lines.append("")

        lines.append("## 三、标准依据与物理假设边界声明")


    evidence = []
    for snap in snaps:
        standard = snapshot_standard(snap)
        lines.append(f"### `{snap.run_id}` · `{snap.feeder_id}` · `{standard.id}`")
        lines.append(f"- {standard.name_en if language == 'en' else standard.name}")
        for reference in standard.references:
            lines.append(f"- {reference}")
        for assumption in snap.assumptions:
            lines.append(f"- {assumption}")
        lines.append("")
        evidence.append({"run_id": snap.run_id, "feeder_id": snap.feeder_id, "standard_profile": standard.id})

    if plot_paths:
        lines.append("## 附图索引" if language != "en" else "## Diagnostic Figures")
        for p in plot_paths:
            lines.append(f"- `{p}`")

    markdown_text = "\n".join(lines).strip() + "\n"

    report_path_str: str | None = None
    if save_path is not None:
        save_path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = None
        try:
            with NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n", dir=save_path.parent, delete=False) as handle:
                temp_path = Path(handle.name)
                handle.write(markdown_text)
            temp_path.replace(save_path)
        finally:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)
        report_path_str = str(save_path.resolve())

    return {
        "run_ids": [s.run_id for s in snaps],
        "feeder_id": feeders[0] if len(feeders) == 1 else None,
        "standard_profile": standards[0] if len(standards) == 1 else None,
        "feeder_ids": feeders,
        "standard_profiles": standards,
        "evidence": evidence,
        "plot_paths": plot_paths or [],
        "language": language,
        "report_path": report_path_str,
        "markdown": markdown_text,
    }
