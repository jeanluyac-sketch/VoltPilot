"""Evidence-grounded Markdown audit report generator enforcing No-Simulation-No-Issuance."""

from __future__ import annotations

import base64
from datetime import datetime, timezone
import html
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

from voltpilot.engine import OpenDSSEngine, SimulationError
from voltpilot.schemas import RunSnapshot
from voltpilot.standards import snapshot_standard


def _render_html_report(
    snaps: list[RunSnapshot],
    language: str,
    now_str: str,
    plot_paths: list[str],
) -> str:
    """Render a self-contained, print-to-PDF-ready HTML audit report with embedded base64 figures."""
    esc = html.escape
    is_en = language == "en"
    title = (
        "VoltPilot Distribution Grid Diagnostic & Governance Report"
        if is_en
        else "VoltPilot 配电网承载力评估与电压治理诊断报告"
    )
    subtitle = (
        "Strictly follows No-Simulation-No-Issuance — all metrics trace back to deterministic OpenDSS snapshots."
        if is_en
        else "严格遵循 No-Simulation-No-Issuance（无物理仿真证据不签发）原则，全部指标均可回溯至 OpenDSS 确定性仿真快照。"
    )
    badge_styles = {
        "GREEN": ("#dcfce7", "#166534"),
        "YELLOW": ("#fef3c7", "#92400e"),
        "RED": ("#fee2e2", "#991b1b"),
        "UNKNOWN": ("#e2e8f0", "#334155"),
    }

    rows_html: list[str] = []
    for s in snaps:
        m = s.metrics
        g = s.compliance.grade if s.compliance else "UNKNOWN"
        bg, fg = badge_styles.get(g, badge_styles["UNKNOWN"])
        badge = f'<span class="badge" style="background:{bg};color:{fg};">{esc(g)}</span>'
        bot = (s.compliance.dominant_bottleneck or ("-" if is_en else "无")) if s.compliance else "non_converged"
        if not s.converged:
            rows_html.append(
                f"<tr><td><code>{esc(s.run_id)}</code></td><td>{esc(s.label)}</td>"
                f"<td>{'No' if is_en else '否'}</td><td>{badge}</td>"
                f"<td>-</td><td>-</td><td>-</td><td>-</td><td>-</td><td><code>{esc(bot)}</code></td></tr>"
            )
        else:
            rows_html.append(
                f"<tr><td><code>{esc(s.run_id)}</code></td><td>{esc(s.label)}</td>"
                f"<td>{'Yes' if is_en else '是'}</td><td>{badge}</td>"
                f"<td>{m.v_min_pu:.4f} (<code>{esc(str(m.v_min_bus or '-'))}</code>)</td>"
                f"<td>{m.v_max_pu:.4f} (<code>{esc(str(m.v_max_bus or '-'))}</code>)</td>"
                f"<td>{m.reverse_loading_pct:.1f}%</td>"
                f"<td>{m.max_line_loading_pct:.1f}%</td>"
                f"<td>{m.losses_kw:.2f}</td>"
                f"<td><code>{esc(bot)}</code></td></tr>"
            )

    findings_html: list[str] = []
    for s in snaps:
        g = s.compliance.grade if s.compliance else "UNKNOWN"
        bg, fg = badge_styles.get(g, badge_styles["UNKNOWN"])
        if not s.converged:
            msg = (
                "NON-CONVERGED: Power flow failed to converge. Issuance is blocked."
                if is_en
                else "拦截提示：潮流计算未收敛或发生电压崩溃，按安全护栏禁止输出承载力许可结论。"
            )
            findings_html.append(
                f'<div class="card"><h3><code>{esc(s.run_id)}</code> · {esc(s.label)}</h3>'
                f'<p class="warn">{esc(msg)}</p></div>'
            )
            continue
        assert s.compliance is not None
        vio_items = "".join(
            f"<li><code>[{esc(v.severity)}]</code> {esc(v.detail if not is_en else f'{v.category} on {v.element}: {v.value} {v.unit} (limit {v.limit} {v.unit})')}</li>"
            for v in s.compliance.violations[:8]
        )
        vio_block = (
            f"<ul>{vio_items}</ul>"
            if vio_items
            else f"<p>{'No compliance violations detected.' if is_en else '未检出电压越限、线路/主变重载、反向负载率或三相不平衡越限。'}</p>"
        )
        mit_line = (
            f"<p><b>{'Mitigation' if is_en else '治理策略'}</b>: <code>{esc(s.mitigation_applied)}</code></p>"
            if s.mitigation_applied
            else ""
        )
        findings_html.append(
            f'<div class="card">'
            f'<h3><code>{esc(s.run_id)}</code> · {esc(s.label)} '
            f'<span class="badge" style="background:{bg};color:{fg};">{esc(g)}</span></h3>'
            f"<p>{esc(s.compliance.summary)}</p>{mit_line}{vio_block}</div>"
        )

    figures_html: list[str] = []
    for p_str in plot_paths:
        p = Path(p_str)
        if p.is_file() and p.suffix.lower() in (".png", ".jpg", ".jpeg"):
            mime = "image/png" if p.suffix.lower() == ".png" else "image/jpeg"
            b64 = base64.b64encode(p.read_bytes()).decode("ascii")
            figures_html.append(
                f'<figure><img src="data:{mime};base64,{b64}" alt="{esc(p.name)}" />'
                f"<figcaption>{esc(p.name)}</figcaption></figure>"
            )

    assumptions_html: list[str] = []
    for s in snaps:
        std = snapshot_standard(s)
        refs = "".join(f"<li>{esc(r)}</li>" for r in std.references)
        assumps = "".join(f"<li>{esc(a)}</li>" for a in s.assumptions)
        prov_str = ", ".join(f"{k}={v}" for k, v in (s.param_provenance or {}).items()) or ("default" if is_en else "默认")
        sha_line = f"<li><b>{'Feeder SHA-256' if is_en else '馈线模型 SHA-256'}:</b> <code>{esc(s.feeder_sha256 or 'N/A')}</code> | <b>{'Provenance' if is_en else '参数来源'}:</b> <code>{esc(prov_str)}</code></li>"
        assumptions_html.append(
            f'<div class="card"><h4><code>{esc(s.run_id)}</code> · <code>{esc(s.feeder_id)}</code> · <code>{esc(std.id)}</code></h4>'
            f"<p>{esc(std.name_en if is_en else std.name)}</p><ul>{sha_line}{refs}{assumps}</ul></div>"
        )

    feeders = ", ".join(f"<code>{esc(f)}</code>" for f in dict.fromkeys(s.feeder_id for s in snaps))
    standards = ", ".join(f"<code>{esc(st)}</code>" for st in dict.fromkeys(s.standard_profile for s in snaps))
    rids = ", ".join(f"<code>{esc(s.run_id)}</code>" for s in snaps)

    headers = (
        ("Run ID", "Scenario", "Conv.", "Grade", "Vmin (p.u.)", "Vmax (p.u.)", "Rev. (%)", "Line (%)", "Losses (kW)", "Bottleneck")
        if is_en
        else ("快照 ID", "工况 / 方案", "收敛", "评级", "最低电压 (p.u.)", "最高电压 (p.u.)", "反向负载", "最大线载", "网损 (kW)", "主导瓶颈")
    )
    th_row = "".join(f"<th>{h}</th>" for h in headers)
    fig_section = (
        f"<h2>{'Diagnostic Figures' if is_en else '三、物理诊断附图（内嵌快照）'}</h2>{''.join(figures_html)}"
        if figures_html
        else ""
    )
    sec3_title = "Modeling Assumptions & References" if is_en else ("四、标准依据与物理假设声明" if figures_html else "三、标准依据与物理假设声明")

    return f"""<!DOCTYPE html>
<html lang="{'en' if is_en else 'zh-CN'}">
<head>
<meta charset="utf-8" />
<title>{esc(title)}</title>
<style>
  body {{ font-family: "Microsoft YaHei", -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; color: #0f172a; background: #f8fafc; margin: 0; padding: 28px; line-height: 1.55; }}
  .container {{ max-width: 1100px; margin: 0 auto; background: #ffffff; padding: 32px 38px; border-radius: 12px; border: 1px solid #cbd5e1; }}
  h1 {{ margin: 0 0 8px 0; font-size: 1.65rem; color: #0f172a; border-bottom: 3px solid #0f766e; padding-bottom: 10px; }}
  h2 {{ margin-top: 28px; font-size: 1.2rem; color: #0f766e; border-left: 4px solid #0f766e; padding-left: 10px; }}
  h3, h4 {{ margin: 0 0 8px 0; font-size: 1rem; }}
  .subtitle {{ background: #f0fdfa; border-left: 4px solid #0f766e; padding: 10px 14px; font-size: 0.92rem; color: #115e59; margin-bottom: 16px; }}
  .meta {{ display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 6px 20px; font-size: 0.9rem; background: #f8fafc; padding: 12px 16px; border-radius: 8px; border: 1px solid #e2e8f0; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 0.86rem; margin-top: 12px; }}
  th, td {{ border: 1px solid #cbd5e1; padding: 7px 9px; text-align: left; }}
  th {{ background: #f1f5f9; font-weight: 700; }}
  code {{ background: #f1f5f9; padding: 1px 5px; border-radius: 4px; font-family: Consolas, monospace; font-size: 0.85em; }}
  .badge {{ display: inline-block; padding: 2px 8px; border-radius: 999px; font-weight: 700; font-size: 0.78rem; }}
  .card {{ border: 1px solid #e2e8f0; border-radius: 8px; padding: 12px 16px; margin-top: 10px; background: #ffffff; }}
  .warn {{ color: #991b1b; font-weight: 600; }}
  figure {{ margin: 16px 0; padding: 10px; border: 1px solid #cbd5e1; border-radius: 8px; background: #f8fafc; text-align: center; page-break-inside: avoid; }}
  figure img {{ max-width: 100%; height: auto; border-radius: 4px; }}
  figcaption {{ font-size: 0.82rem; color: #475569; margin-top: 6px; }}
  footer {{ margin-top: 28px; font-size: 0.8rem; color: #64748b; text-align: right; border-top: 1px solid #e2e8f0; padding-top: 10px; }}
  @media print {{ body {{ background: #ffffff; padding: 0; }} .container {{ border: none; padding: 0; max-width: 100%; }} }}
</style>
</head>
<body>
<div class="container">
  <h1>{esc(title)}</h1>
  <div class="subtitle">{esc(subtitle)}</div>
  <div class="meta">
    <div><b>{'Generated At' if is_en else '生成时间'}:</b> <code>{esc(now_str)}</code></div>
    <div><b>{'Feeders' if is_en else '评估馈线'}:</b> {feeders}</div>
    <div><b>{'Standards' if is_en else '执行标准'}:</b> {standards}</div>
    <div><b>{'Evidence Snapshots' if is_en else '物理证据快照'}:</b> {rids}</div>
  </div>
  <h2>{'1. Verified Simulation Summary' if is_en else '一、核心物理仿真结果对照表'}</h2>
  <table><thead><tr>{th_row}</tr></thead><tbody>{''.join(rows_html)}</tbody></table>
  <h2>{'2. Compliance Findings & Guardrails' if is_en else '二、合规越限定位与治理结论'}</h2>
  {''.join(findings_html)}
  {fig_section}
  <h2>{sec3_title}</h2>
  {''.join(assumptions_html)}
  <footer>Generated by VoltPilot v0.4 · OpenDSS Physics-Grounded Review &amp; Persistent Audit Ledger</footer>
</div>
</body>
</html>
"""


def generate_audit_report(
    engine: OpenDSSEngine,
    run_ids: list[str],
    language: str = "zh",
    plot_paths: list[str] | None = None,
    save_path: Path | None = None,
    export_html: bool = False,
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
        if snap.feeder_sha256:
            lines.append(f"- {'Feeder `.dss` SHA-256' if language == 'en' else '馈线 `.dss` SHA-256'}：`{snap.feeder_sha256}`")
        if snap.param_provenance:
            prov_text = ", ".join(f"`{k}={v}`" for k, v in snap.param_provenance.items())
            lines.append(f"- {'Input Provenance (measured/assumed/default)' if language == 'en' else '参数来源标注（measured 实测 / assumed 假设 / default 默认）'}：{prov_text}")
        for reference in standard.references:
            lines.append(f"- {reference}")
        for assumption in snap.assumptions:
            lines.append(f"- {assumption}")
        lines.append("")
        evidence.append({
            "run_id": snap.run_id,
            "feeder_id": snap.feeder_id,
            "feeder_sha256": snap.feeder_sha256,
            "standard_profile": standard.id,
            "param_provenance": snap.param_provenance,
        })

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

    html_text: str | None = None
    html_path_str: str | None = None
    if export_html:
        html_text = _render_html_report(snaps, language, now_str, plot_paths or [])
        if save_path is not None:
            html_save_path = save_path.with_suffix(".html")
            html_save_path.parent.mkdir(parents=True, exist_ok=True)
            temp_html = None
            try:
                with NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n", dir=html_save_path.parent, delete=False) as h_handle:
                    temp_html = Path(h_handle.name)
                    h_handle.write(html_text)
                temp_html.replace(html_save_path)
            finally:
                if temp_html is not None:
                    temp_html.unlink(missing_ok=True)
            html_path_str = str(html_save_path.resolve())

    result_dict: dict[str, Any] = {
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
    if export_html:
        result_dict["html"] = html_text
        result_dict["html_report_path"] = html_path_str
    return result_dict
