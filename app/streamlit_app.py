"""VoltPilot v0.4 Dual-Mode Streamlit Review Workbench (Zero-Key Interactive Mode + Optional Multi-Model AI Copilot)."""

from __future__ import annotations

import json
from pathlib import Path
import sys

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

# Ensure repo root is importable when launched via `streamlit run app/streamlit_app.py`
ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from voltpilot.copilot import MODEL_PROVIDER_PRESETS, VoltPilotCopilot
from voltpilot.economics import list_tariff_profiles
from voltpilot.feeders.registry import FEEDER_REGISTRY, list_feeders
from voltpilot.service import VoltPilotService
from voltpilot.standards import list_standard_profiles
from voltpilot.timeseries import EV_PROFILES, LOAD_PROFILES, PV_PROFILES
from voltpilot.topology import build_topology_plotly_figure


st.set_page_config(
    page_title="VoltPilot v0.4 | 配电网接入初筛与反例复核工作台",
    layout="wide",
    initial_sidebar_state="expanded",
)

PROVENANCE_LABELS = {
    "measured": "实测 (measured)",
    "assumed": "假设 (assumed)",
    "default": "默认 (default)",
}

OBJECTIVE_LABELS = {
    "lowest_capex": "最低新增投资优先 (lowest_capex)",
    "balanced": "综合平衡 (balanced: 投资50%/网损30%/反向20%)",
    "lowest_loss": "当前断面网损最低 (lowest_loss)",
    "lowest_reverse_loading": "反向负载压降优先 (lowest_reverse_loading)",
}


def get_service() -> VoltPilotService:
    if "vp_service" not in st.session_state:
        st.session_state["vp_service"] = VoltPilotService(output_dir=ROOT_DIR / "outputs", persist_ledger=True)
    return st.session_state["vp_service"]


@st.cache_data(show_spinner=False)
def cached_feeder_meta(feeder_id: str, cache_bust: int = 0) -> dict:
    _ = cache_bust
    svc = VoltPilotService(output_dir=ROOT_DIR / "outputs", persist_ledger=False)
    return svc.load_feeder(feeder_id)["data"]


def render_grade_banner(grade: str, grade_zh: str, summary: str, run_id: str | None, extra_label: str = "") -> None:
    color_map = {
        "GREEN": ("#dcfce7", "#166534", "绿区 GREEN"),
        "YELLOW": ("#fef3c7", "#92400e", "黄区 YELLOW"),
        "RED": ("#fee2e2", "#991b1b", "红区 RED"),
        "UNKNOWN": ("#f1f5f9", "#334155", "拒签 UNKNOWN"),
    }
    bg, fg, title = color_map.get(grade, color_map["UNKNOWN"])
    extra_html = f" | {extra_label}" if extra_label else ""
    st.markdown(
        f"""
        <div style="background:{bg}; color:{fg}; padding:14px 18px; border-radius:10px; border-left:6px solid {fg}; margin-bottom:12px;">
            <div style="font-size:1.12rem; font-weight:700;">{title} · {grade_zh}</div>
            <div style="margin-top:4px; font-size:0.94rem;">{summary}</div>
            <div style="margin-top:6px; font-size:0.82rem; opacity:0.85;">物理证据快照 run_id: <code>{run_id or 'N/A'}</code>{extra_html}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_reviewer_card(rev_data: dict) -> None:
    """Render the 4-row engineering Reviewer Card highlighting verified facts, gaps, flip conditions, and next check."""
    verdict_map = {
        "ROBUST_ACROSS_CHECKED_REGIMES": ("#dcfce7", "#166534", "已检跨工况稳健通过"),
        "CONDITIONAL_PASS_NEEDS_CHECK": ("#fef3c7", "#92400e", "有条件通过（存在未实测假设或预警翻转）"),
        "FALSIFIED_IN_COUNTER_REGIME": ("#fee2e2", "#991b1b", "反例复核推翻（跨工况出现红区越限）"),
        "BASE_NON_COMPLIANT": ("#fee2e2", "#991b1b", "基线断面本身已红区越限"),
    }
    bg, fg, v_title = verdict_map.get(
        rev_data.get("review_verdict", ""),
        ("#f1f5f9", "#334155", rev_data.get("review_verdict", "UNKNOWN")),
    )
    st.markdown(
        f"""
        <div style="background:{bg}; color:{fg}; padding:12px 16px; border-radius:8px; border-left:5px solid {fg}; margin:8px 0 12px 0;">
            <div style="font-size:1.05rem; font-weight:700;">复核结论：{v_title}（检出 {rev_data['flip_count']} 项翻转/隐患）</div>
            <div style="font-size:0.82rem; margin-top:4px;">被复核快照：<code>{rev_data['reviewed_run_id']}</code> · {rev_data['label']} | 反例快照：{', '.join(rev_data.get('counter_run_ids', []))}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    card = rev_data["reviewer_card"]
    df_card = pd.DataFrame(
        [
            {"复核人关注问题": "1. 已经算实了什么？", "确定性物理核验回答": card["verified_on_snapshot"]},
            {"复核人关注问题": "2. 还欠哪些证据 / 未实测假设？", "确定性物理核验回答": " ".join(card["evidence_gaps"])},
            {"复核人关注问题": "3. 结论在什么条件下翻转？", "确定性物理核验回答": " ".join(card["flip_conditions_summary"])},
            {"复核人关注问题": "4. 下一步最值得补算什么？", "确定性物理核验回答": card["highest_leverage_next_step"]},
        ]
    )
    st.dataframe(df_card, width="stretch", hide_index=True)

    c1, c2, c3, c4 = st.columns(4)
    evc = rev_data["evening_peak_check"]
    ltc = rev_data["light_load_check"]
    lsens = rev_data["load_scale_sensitivity"]
    c1.metric(
        f"晚峰复核 ({evc['load_scale']:.2f}x, PV=0)",
        evc["grade"],
        f"Vmin={evc['v_min_pu']:.4f} @ {evc['v_min_bus']}" if evc.get("v_min_pu") else "未收敛",
    )
    c2.metric(
        f"极轻载复核 ({ltc['load_scale']:.2f}x)",
        ltc["grade"],
        f"Vmax={ltc['v_max_pu']:.4f} @ {ltc['v_max_bus']}" if ltc.get("v_max_pu") else "未收敛",
    )
    c3.metric(
        "绿区负荷倍率区间",
        f"{lsens['min_green_load_scale']} – {lsens['max_green_load_scale']}" if lsens["min_green_load_scale"] is not None else "无绿区",
        f"检测范围 {lsens['range_checked'][0]}–{lsens['range_checked'][1]}x",
    )
    qc = rev_data.get("qsts_soc_check")
    if qc:
        soc_txt = f"峰值 SOC {qc['peak_soc_pct']}%" if qc.get("peak_soc_pct") is not None else "无储能"
        c4.metric("24h 晴天时序复核", f"红 {qc['red_hours_count']}h / 黄 {qc['yellow_hours_count']}h", soc_txt)
    else:
        c4.metric("24h 晴天时序复核", "未启用", "-")


def _render_hosting_eval(
    svc: VoltPilotService,
    feeder_id: str,
    bus_name: str,
    der_type: str,
    target_kw: float,
    load_scale: float,
    standard_profile: str,
    param_provenance: dict[str, str],
) -> dict:
    env = svc.evaluate_der_hosting(
        feeder_id=feeder_id,
        bus_name=bus_name,
        der_type=der_type,
        target_kw=target_kw,
        load_scale=load_scale,
        standard_profile=standard_profile,
        param_provenance=param_provenance,
    )
    st.session_state["last_hosting_env"] = env
    st.session_state.pop("last_mitigation_env", None)
    st.session_state.pop("mitigation_plots", None)
    st.session_state.pop("last_review_env", None)
    if env["ok"]:
        hd = env["data"]
        v_rids = [rid for rid in [hd.get("baseline_run_id"), hd.get("target_run_id")] if rid]
        p_vp = svc.plot_grid_diagnostics(run_ids=v_rids, plot_type="voltage_profile")
        p_hc = svc.plot_grid_diagnostics(run_ids=[env["run_id"]], plot_type="hosting_curve")
        st.session_state["hosting_plots"] = {
            "vp": p_vp["data"]["path"] if p_vp["ok"] else None,
            "hc": p_hc["data"]["path"] if p_hc["ok"] else None,
        }
    else:
        st.session_state.pop("hosting_plots", None)
    return env


def main() -> None:
    svc = get_service()
    if "custom_feeder_version" not in st.session_state:
        st.session_state["custom_feeder_version"] = 0

    st.title("VoltPilot v0.4 — 配电网 DER 接入初筛、反例复核与教学实验台")
    st.caption(
        "OpenDSS 确定性仿真 + 13 MCP Tools + SQLite 持久化证据账本 | "
        "定位说明：面向已有 .dss 馈线模型的方案初筛、计算书反例复核与高校教学；所有单断面结论均附带待核查条件，不替业主越权拍板"
    )

    # Sidebar: Deterministic Simulation Controls (Zero-Key)
    with st.sidebar:
        st.header("1. 网架与合规标准配置")
        feeder_ids = list_feeders()
        feeder_id = st.selectbox(
            "选择配电馈线算例（含自定义上传）",
            feeder_ids,
            format_func=lambda fid: f"{fid} — {FEEDER_REGISTRY[fid].name}",
        )
        feeder_data = cached_feeder_meta(feeder_id, st.session_state["custom_feeder_version"])
        spec = feeder_data["feeder"]

        with st.expander("上传自定义 .dss 馈线（沙箱校验）"):
            up_id = st.text_input("自定义馈线 ID", value="custom_10kv")
            up_kv = st.number_input("标称线电压 (kV)", min_value=0.22, max_value=110.0, value=10.0, step=0.5)
            up_kva = st.number_input("主变参考容量 (kVA)", min_value=100.0, max_value=50000.0, value=5000.0, step=500.0)
            up_master = st.file_uploader("主控 .dss 文件 (master.dss)", type=["dss", "txt"], key="up_master_dss")
            up_extras = st.file_uploader(
                "可选附属 .dss 文件（如 LineCodes.dss）",
                type=["dss", "txt"],
                accept_multiple_files=True,
                key="up_extra_dss",
            )
            if st.button("校验并注册自定义馈线", width="stretch"):
                if up_master is None:
                    st.warning("请先选择主控 .dss 文件。")
                else:
                    master_text = up_master.getvalue().decode("utf-8", errors="replace")
                    extra_map = {
                        f.name: f.getvalue().decode("utf-8", errors="replace")
                        for f in (up_extras or [])
                    }
                    reg_env = svc.register_custom_feeder(
                        feeder_id=up_id,
                        master_dss_content=master_text,
                        nominal_kv=float(up_kv),
                        substation_rated_kva=float(up_kva),
                        extra_files=extra_map,
                    )
                    if reg_env["ok"]:
                        st.session_state["custom_feeder_version"] += 1
                        st.success(
                            f"注册成功：`{reg_env['feeder_id']}`（{reg_env['data']['bus_count']} 节点，"
                            f"基准评级 {reg_env['data']['baseline_grade']}）"
                        )
                        st.rerun()
                    else:
                        st.error(f"拦截 [{reg_env.get('error_code')}]: {reg_env.get('error_message')}")

        std_ids = list_standard_profiles()
        default_std_idx = std_ids.index(spec["default_standard"]) if spec["default_standard"] in std_ids else 0
        standard_profile = st.selectbox(
            "执行合规标准（可一键切换中美标准）",
            std_ids,
            index=default_std_idx,
            format_func=lambda sid: svc.get_standard_info(sid)["name"],
        )
        std_info = svc.get_standard_info(standard_profile)
        st.info(
            f"电压限值：**{std_info['v_min_pu']:.2f}–{std_info['v_max_pu']:.2f} p.u.**  \n"
            f"反向负载率绿/红线：**{std_info['reverse_green_max_pct']:.0f}% / {std_info['reverse_red_min_pct']:.0f}%**  \n"
            f"不平衡度限值：**{std_info['unbalance_normal_max_pct']:.1f}%（短时 {std_info['unbalance_short_max_pct']:.1f}%）**"
        )

        st.divider()
        st.header("2. 分布式能源接入参数")
        der_type = st.radio(
            "接入类型",
            ["pv", "ev"],
            format_func=lambda x: "分布式光伏 (PV)" if x == "pv" else "电动汽车充电桩 (EV)",
            horizontal=True,
        )

        rec_buses = feeder_data["recommended_der_buses"]
        all_buses = [b for b in feeder_data["all_bus_names"] if b.lower() not in ("sourcebus", "src_110")]
        ordered_buses = rec_buses + [b for b in all_buses if b not in rec_buses]
        bus_name = st.selectbox(
            "接入母线（前几项为推荐末端/关键节点）",
            ordered_buses,
            format_func=lambda b: f"{b}（推荐）" if b in rec_buses else b,
        )

        rated_kva = float(spec["substation_rated_kva"])
        default_kw = min(2600.0, round(rated_kva * 0.55, -2)) if der_type == "pv" else min(1500.0, round(rated_kva * 0.3, -2))
        target_kw = st.slider(
            "目标接入容量 (kW)",
            min_value=100.0,
            max_value=float(round(rated_kva * 1.4, -2)),
            value=float(default_kw),
            step=100.0,
        )
        load_scale = st.slider("背景负荷倍率（模拟午间轻载/晚峰重载）", 0.4, 1.8, 0.7 if der_type == "pv" else 1.2, 0.1)

        with st.expander("参数来源标注（实测 / 假设 / 默认）"):
            prov_feeder = st.selectbox(
                "馈线模型来源",
                ["default", "assumed", "measured"],
                index=1 if spec.get("is_custom") else 0,
                format_func=lambda k: PROVENANCE_LABELS[k],
            )
            prov_load = st.selectbox(
                "负荷倍率来源",
                ["assumed", "default", "measured"],
                index=0,
                format_func=lambda k: PROVENANCE_LABELS[k],
            )
            prov_der = st.selectbox(
                "DER 接入容量来源",
                ["assumed", "measured", "default"],
                index=0,
                format_func=lambda k: PROVENANCE_LABELS[k],
            )
        param_provenance = {
            "feeder_model": prov_feeder,
            "load_scale": prov_load,
            "der_modifications": prov_der,
            "standard_profile": "default",
        }

        include_hybrid = st.checkbox("治理对比包含联合最小配储 (OLTC+VV+BESS)", value=True)
        sort_objective = st.selectbox(
            "治理排序偏好（始终展示全目标对照）",
            list(OBJECTIVE_LABELS.keys()),
            index=0,
            format_func=lambda k: OBJECTIVE_LABELS[k],
        )

        run_eval_btn = st.button("运行承载力评估（二分法精确边界）", type="primary", width="stretch")
        run_mit_btn = st.button("执行多目标 What-If 治理比选", width="stretch")

        st.divider()
        st.caption(f"SQLite 持久化账本已加载 {len(svc.store.list_ids())} 条快照 / {len(svc.qsts_store.list_ids())} 条 24h 记录")

    # Trigger actions
    if run_eval_btn:
        with st.spinner("正在调用 OpenDSS 执行确定性潮流与二分法精确承载力求解..."):
            _render_hosting_eval(svc, feeder_id, bus_name, der_type, target_kw, load_scale, standard_profile, param_provenance)

    if run_mit_btn:
        if "last_hosting_env" not in st.session_state:
            with st.spinner("先为您生成目标工况快照..."):
                _render_hosting_eval(svc, feeder_id, bus_name, der_type, target_kw, load_scale, standard_profile, param_provenance)
        base_rid = st.session_state["last_hosting_env"].get("run_id")
        if base_rid:
            with st.spinner("正在并行对比 OLTC / Volt-Var / 纯储能 / 联合最小配储（多目标）..."):
                mit_env = svc.compare_mitigations(
                    base_run_id=base_rid,
                    include_hybrid=include_hybrid,
                    objective=sort_objective,
                )
                st.session_state["last_mitigation_env"] = mit_env
                st.session_state.pop("last_review_env", None)
                if mit_env["ok"]:
                    md = mit_env["data"]
                    plot_rids = [md["base_run_id"]] + [r["run_id"] for r in md["comparisons"]]
                    p_cmp = svc.plot_grid_diagnostics(run_ids=plot_rids, plot_type="mitigation_compare")
                    p_vp = svc.plot_grid_diagnostics(run_ids=plot_rids, plot_type="voltage_profile")
                    after_rid = md["recommended_run_id"]
                    p_topo = svc.plot_grid_diagnostics(
                        run_ids=[md["base_run_id"], after_rid],
                        plot_type="topology_heatmap",
                    )
                    st.session_state["mitigation_plots"] = {
                        "cmp": p_cmp["data"]["path"] if p_cmp["ok"] else None,
                        "vp": p_vp["data"]["path"] if p_vp["ok"] else None,
                        "topo": p_topo["data"]["path"] if p_topo["ok"] else None,
                    }

    tab1, tab2, tab3, tab4, tab5, tab6 = st.tabs(
        [
            "承载力评估与拓扑热力图",
            "多目标比选与反例复核",
            "24h 时序与耦合经济性",
            "短路校核与全网排行",
            "证据账本、Diff 与报告",
            "AI Copilot 对话（可选）",
        ]
    )

    # ---------------- TAB 1: Hosting Capacity & Interactive Topology Heatmap ----------------
    with tab1:
        hosting_env = st.session_state.get("last_hosting_env")
        if not hosting_env:
            st.markdown(
                f"""
                ### 欢迎使用 VoltPilot v0.4（免 Key 复核模式已就绪）
                当前选中馈线：**{spec['name']}**（标称电压 `{spec['nominal_kv']} kV`，主变参考容量 `{spec['substation_rated_kva']:.0f} kVA`，母线数 `{feeder_data['bus_count']}`）。

                **`v0.4` 核心设计升级（直面工程复核痛点）：**
                1. **不替用户盲目拍板**：第二标签页并列展示 `最低新增投资 / 最低网损 / 反向负载压降 / 综合平衡` 多目标矩阵，明确标出目标冲突与投资差额；
                2. **自动寻找结论翻转条件（`review_proposal`）**：一键补算日落后晚峰欠压（`PV=0`）、极轻载、负荷翻转二分边界与 24h 储能满电风险，输出四栏复核卡；
                3. **真实 `QSTS -> 储能经济性` 耦合**：第三标签页同时计算“理想纯套利上限”与“履行午间治压义务后的实际逐时收益”，量化治压机会成本；
                4. **SQLite 持久化账本 + 版本差异对比（`diff_runs`）**：重启服务不丢 `run_id`，支持带 SHA-256 防篡改校验的 JSON 证据包跨机交接。
                """
            )
        else:
            if not hosting_env["ok"] and hosting_env.get("error_code") != "NON_CONVERGED":
                st.error(f"护栏拦截 [{hosting_env.get('error_code')}]: {hosting_env.get('error_message')}")
            else:
                hd = hosting_env["data"]
                comp = hd.get("target_compliance") or {}
                m = hd.get("target_metrics") or {}
                snap_obj = svc.store.get(hosting_env["run_id"]) if hosting_env.get("run_id") else None
                extra_sha = f"模型 SHA-256: <code>{snap_obj.feeder_sha256}</code>" if (snap_obj and snap_obj.feeder_sha256) else ""
                render_grade_banner(
                    grade=hd.get("grade", "UNKNOWN"),
                    grade_zh=hd.get("grade_zh", ""),
                    summary=comp.get("summary", hosting_env.get("error_message", "")),
                    run_id=hosting_env.get("run_id"),
                    extra_label=extra_sha,
                )
                if snap_obj and snap_obj.param_provenance:
                    st.caption(
                        "参数来源标注："
                        + " | ".join(f"`{k}` = {PROVENANCE_LABELS.get(v, v)}" for k, v in snap_obj.param_provenance.items())
                    )

                c1, c2, c3, c4, c5 = st.columns(5)
                c1.metric("最高电压 (p.u.)", f"{m['v_max_pu']:.4f}" if m.get("v_max_pu") else "未收敛", f"母线 {m.get('v_max_bus') or '-'}")
                c2.metric("最低电压 (p.u.)", f"{m['v_min_pu']:.4f}" if m.get("v_min_pu") else "未收敛", f"母线 {m.get('v_min_bus') or '-'}")
                c3.metric("主变反向负载率", f"{m['reverse_loading_pct']:.1f}%" if m.get("reverse_loading_pct") is not None else "-")
                c4.metric(
                    "最大绿区容量 (±1 kW)",
                    f"{hd['max_green_kw']:.1f} kW",
                    f"黄区上限 {hd['max_yellow_flexible_kw']:.1f} kW",
                )
                c5.metric("全网有功网损", f"{m['losses_kw']:.1f} kW" if m.get("losses_kw") is not None else "-", f"线路最大负载 {m.get('max_line_loading_pct') or 0:.1f}%")

                if snap_obj and snap_obj.converged and snap_obj.branches:
                    st.subheader("交互式配电网单线拓扑热力图（悬停查看节点电压与线路负载）")
                    st.plotly_chart(build_topology_plotly_figure(snap_obj), width="stretch")

                h_plots = st.session_state.get("hosting_plots") or {}
                col_l, col_r = st.columns(2)
                with col_l:
                    if h_plots.get("vp") and Path(h_plots["vp"]).exists():
                        st.image(h_plots["vp"], caption="基线 vs 目标接入方案沿线电压剖面图", width="stretch")
                with col_r:
                    if h_plots.get("hc") and Path(h_plots["hc"]).exists():
                        st.image(h_plots["hc"], caption="分布式能源容量递增扫描（红/黄/绿分区演进）", width="stretch")

                violations = comp.get("violations", [])
                if violations:
                    st.subheader(f"越限与预警明细（共 {len(violations)} 项）")
                    st.dataframe(pd.DataFrame(violations), width="stretch", hide_index=True)

        with st.expander("多节点 DER 联合接入潮流快算"):
            mc1, mc2, mc3, mc4 = st.columns(4)
            second_bus_idx = 1 if len(ordered_buses) > 1 else 0
            m_bus2 = mc1.selectbox("第二接入母线", ordered_buses, index=second_bus_idx, key="multi_bus2")
            m_type2 = mc2.selectbox("第二 DER 类型", ["pv", "ev", "bess"], key="multi_type2")
            m_kw2 = mc3.number_input("第二节点功率 (kW，bess 负值=充电)", value=600.0, step=100.0, key="multi_kw2")
            if mc4.button("运行双节点联合潮流", width="stretch"):
                mods = [
                    {"bus": bus_name, "der_type": der_type, "kw": float(target_kw), "phases": 3},
                    {"bus": m_bus2, "der_type": m_type2, "kw": float(m_kw2), "phases": 3},
                ]
                pf_multi = svc.run_power_flow(
                    feeder_id=feeder_id,
                    standard_profile=standard_profile,
                    load_scale=load_scale,
                    modifications=mods,
                    label=f"multi_{der_type}{int(target_kw)}@{bus_name}_{m_type2}{int(m_kw2)}@{m_bus2}",
                    param_provenance=param_provenance,
                )
                st.session_state["last_multi_pf"] = pf_multi

            mpf = st.session_state.get("last_multi_pf")
            if mpf:
                if not mpf["ok"]:
                    st.error(f"护栏拦截 [{mpf.get('error_code')}]: {mpf.get('error_message')}")
                else:
                    mc = mpf["data"]["compliance"]
                    mm = mpf["data"]["metrics"]
                    render_grade_banner(mc["grade"], mc["grade_zh"], mc["summary"], mpf["run_id"])
                    msnap = svc.store.get(mpf["run_id"])
                    if msnap and msnap.branches:
                        st.plotly_chart(build_topology_plotly_figure(msnap), width="stretch")
                    st.caption(
                        f"联合工况 Vmin={mm['v_min_pu']:.4f} ({mm['v_min_bus']}), "
                        f"Vmax={mm['v_max_pu']:.4f} ({mm['v_max_bus']}), "
                        f"反向负载率={mm['reverse_loading_pct']:.1f}%, 网损={mm['losses_kw']:.1f} kW"
                    )

    # ---------------- TAB 2: Multi-Objective Governance & Cross-Regime Falsification Review ----------------
    with tab2:
        mit_env = st.session_state.get("last_mitigation_env")
        if not mit_env:
            st.info("请点击左侧 **「执行多目标 What-If 治理比选」**，并行查看不同决策目标下的候选方案差异，并一键运行跨工况反例复核。")
        elif not mit_env["ok"]:
            st.error(f"护栏拦截 [{mit_env.get('error_code')}]: {mit_env.get('error_message')}")
        else:
            md = mit_env["data"]
            for w in mit_env.get("warnings", []):
                st.warning(w)

            # Honest multi-objective callout (never silently declare a single universal winner!)
            if md.get("objective_conflict"):
                st.warning(md["decision_note"])
            else:
                st.info(md["decision_note"])

            rbo = md.get("rankings_by_objective") or {}
            if rbo:
                st.subheader("多目标首选对照（不同利益方目标会改变答案）")
                oc1, oc2, oc3, oc4 = st.columns(4)
                for col_w, o_key, o_title in [
                    (oc1, "lowest_capex", "最低新增投资"),
                    (oc2, "balanced", "综合平衡"),
                    (oc3, "lowest_loss", "当前断面最低网损"),
                    (oc4, "lowest_reverse_loading", "最低反向负载"),
                ]:
                    item = rbo.get(o_key)
                    if item:
                        col_w.metric(
                            o_title,
                            f"{item['strategy']} [{item['after_grade']}]",
                            f"投资 {item['estimated_capex_wan_cny']:.1f} 万 | 损 {item['losses_kw']:.1f} kW",
                        )

            rows = md["comparisons"]
            hyb_rows = [r for r in rows if r["strategy"] == "hybrid_min_bess"]
            if hyb_rows:
                hp = hyb_rows[0]["params"]
                h1, h2, h3, h4 = st.columns(4)
                h1.metric("纯储能参考规模", f"{hp['standalone_bess_ref_kw']:.0f} kW")
                h2.metric("联合最小必需储能", f"{hp['bess_kw']:.0f} kW", f"OLTC {hp['vreg_delta_120v_base']:+.0f}V | Q/P {hp['q_to_p_ratio']:+.2f}")
                h3.metric("节省储能功率", f"{hp['bess_kw_saved']:.0f} kW", f"-{hp['bess_reduction_pct']:.1f}%")
                h4.metric("估算节省 CAPEX", f"{hp['capex_saved_wan_cny']:.1f} 万元", f"@ {hp['capex_cny_per_wh']:.1f} 元/Wh (2h)")

            st.caption(f"下表当前按 `{OBJECTIVE_LABELS.get(md.get('objective', 'lowest_loss'), md.get('objective'))}` 排序：")
            df_cmp = pd.DataFrame(
                [
                    {
                        "序位": r["rank"],
                        "治理方案": r["strategy_zh"],
                        "快照 ID": r["run_id"],
                        "评级跃迁": r["grade_transition"],
                        "参考投资 (万元)": r["params"].get("estimated_capex_wan_cny", 0.0),
                        "最高电压 (p.u.)": r["v_max_pu"],
                        "最低电压 (p.u.)": r["v_min_pu"],
                        "反向负载 (%)": r["reverse_loading_pct"],
                        "网损 (kW)": r["losses_kw"],
                        "该方案待核查证据": " ".join(r["params"].get("missing_evidence", [])),
                    }
                    for r in rows
                ]
            )
            st.dataframe(df_cmp, width="stretch", hide_index=True)

            # One-click Cross-Regime Falsification Review (v0.4 Reviewer Card!)
            st.divider()
            st.subheader("跨工况反例复核（自动寻找能让结论翻转的条件）")
            rev_opts = [(md["base_run_id"], f"基线 | {md['base_run_id']} [{md['base_grade']}]")] + [
                (r["run_id"], f"{r['strategy_zh']} | {r['run_id']} [{r['after_grade']}]") for r in rows
            ]
            rv1, rv2, rv3, rv4 = st.columns([2.2, 1.0, 1.0, 1.2])
            sel_rev_rid = rv1.selectbox(
                "选择要复核的方案快照",
                [x[0] for x in rev_opts],
                index=min(1, len(rev_opts) - 1),
                format_func=lambda rid: dict(rev_opts)[rid],
            )
            rev_ev_scale = rv2.number_input("晚峰负荷倍率 (PV=0)", min_value=0.8, max_value=2.5, value=1.3, step=0.1)
            rev_lt_scale = rv3.number_input("极轻载倍率", min_value=0.2, max_value=0.9, value=0.4, step=0.1)
            if rv4.button("一键反例复核", type="primary", width="stretch"):
                with st.spinner("正在执行晚峰欠压、极轻载、负荷翻转二分、24h SOC 饱和与短路复核..."):
                    rev_env = svc.review_proposal(
                        run_id=sel_rev_rid,
                        load_scale_min=float(rev_lt_scale),
                        load_scale_max=max(1.4, float(rev_ev_scale)),
                        evening_load_scale=float(rev_ev_scale),
                        check_qsts_soc=True,
                        check_short_circuit=True,
                    )
                    st.session_state["last_review_env"] = rev_env

            last_rev = st.session_state.get("last_review_env")
            if last_rev:
                if last_rev["ok"]:
                    render_reviewer_card(last_rev["data"])
                else:
                    st.error(f"复核失败 [{last_rev.get('error_code')}]: {last_rev.get('error_message')}")

            st.divider()
            m_plots = st.session_state.get("mitigation_plots") or {}
            if m_plots.get("topo") and Path(m_plots["topo"]).exists():
                st.image(m_plots["topo"], caption="治理前后单线拓扑热力对比（基线 vs 当前目标首选）", width="stretch")

            c_left, c_right = st.columns(2)
            with c_left:
                if m_plots.get("cmp") and Path(m_plots["cmp"]).exists():
                    st.image(m_plots["cmp"], caption="各治理方案物理指标对比", width="stretch")
            with c_right:
                if m_plots.get("vp") and Path(m_plots["vp"]).exists():
                    st.image(m_plots["vp"], caption="治理前后全线电压剖面叠加对比", width="stretch")

            # Live China Provincial BESS Economics Panel (transparent upper-bound vs QSTS-coupled!)
            bess_candidates = [
                r for r in rows
                if r["strategy"] in ("bess_shaving", "hybrid_min_bess") and float(r["params"].get("bess_kw", 0.0)) > 0
            ]
            if bess_candidates:
                st.divider()
                chosen_row = bess_candidates[0]
                if len(bess_candidates) > 1:
                    sel_strat = st.radio(
                        "选择参与经济性试算的配储口径",
                        [r["strategy"] for r in bess_candidates],
                        format_func=lambda s: "纯储能方案 (bess_shaving)" if s == "bess_shaving" else "联合最小必需储能 (hybrid_min_bess)",
                        horizontal=True,
                    )
                    chosen_row = next(r for r in bess_candidates if r["strategy"] == sel_strat)

                bp = chosen_row["params"]
                rec_kw = float(bp.get("bess_kw", 500.0))
                rec_kwh = float(bp.get("recommended_bess_kwh_2h", rec_kw * 2.0))
                st.subheader(f"储能经济性试算（母线 `{bp.get('bess_bus')}` · {rec_kw:.0f} kW / {rec_kwh:.0f} kWh）")
                st.caption("注：不绑定 qsts_id 时显示的是“业主理想纯套利上限”；若已在第三标签页运行带储能的 24h QSTS，可在下方勾选耦合，对比履行治压义务后的真实剩余收益。")

                ec1, ec2, ec3, ec4 = st.columns([1.6, 1.0, 1.0, 1.4])
                tariff_ids = list_tariff_profiles()
                sel_tariff = ec1.selectbox(
                    "选择省级 10 kV 两部制分时电价",
                    tariff_ids,
                    format_func=lambda tid: svc.get_tariff_info(tid)["name"],
                )
                capex_unit = ec2.number_input("EPC 造价 (元/Wh)", min_value=0.4, max_value=3.0, value=1.0, step=0.1)
                demand_shave = ec3.number_input(
                    "月需量削减假设 (kW)",
                    min_value=0.0,
                    max_value=rec_kw,
                    value=min(rec_kw, round(rec_kw * 0.3, 0)),
                    step=min(50.0, max(1.0, rec_kw / 10.0)),
                )
                qids = svc.qsts_store.list_ids()
                sel_qid = ec4.selectbox("可选耦合 24h QSTS 记录", ["(仅理想套利上限)"] + list(reversed(qids[-10:])))

                eco_env = svc.estimate_bess_economics(
                    bess_kw=rec_kw,
                    bess_kwh=rec_kwh,
                    tariff_profile=sel_tariff,
                    capex_cny_per_wh=float(capex_unit),
                    demand_shave_kw=float(demand_shave),
                    compare_all_provinces=True,
                    qsts_id=None if sel_qid.startswith("(") else sel_qid,
                )
                if eco_env["ok"]:
                    ed = eco_env["data"]
                    k1, k2, k3, k4, k5 = st.columns(5)
                    k1.metric("估算总投资", f"{ed['total_capex_wan_cny']:.1f} 万元")
                    k2.metric("理想年套利上限", f"{ed['annual_tou_revenue_cny'] / 10000:.2f} 万元")
                    k3.metric("需量电费节省(假设)", f"{ed['annual_demand_saving_cny'] / 10000:.2f} 万元")
                    k4.metric("理想静态回收期", f"{ed['static_payback_years']:.2f} 年" if ed["static_payback_years"] else "无法回本")
                    k5.metric("理想 10 年 IRR", f"{ed['project_irr_pct']:.1f}%" if ed["project_irr_pct"] is not None else "-")

                    qc = ed.get("qsts_coupled")
                    if qc:
                        ivo = qc["ideal_vs_obligated"]
                        st.warning(qc["stakeholder_conflict_note"])
                        q1c, q2c, q3c, q4c = st.columns(4)
                        q1c.metric("治压后实际年套利", f"{ivo['obligated_annual_tou_wan_cny']:.2f} 万元", f"保留 {ivo['tou_revenue_retention_pct']}%")
                        q2c.metric("治压机会成本", f"{ivo['governance_opportunity_cost_wan_cny_per_yr']:.2f} 万元/年")
                        q3c.metric("耦合后回收期(含需量)", f"{qc['static_payback_with_demand_years']} 年" if qc["static_payback_with_demand_years"] else "无法回本")
                        q4c.metric("耦合后回收期(纯套利)", f"{qc['static_payback_tou_only_years']} 年" if qc["static_payback_tou_only_years"] else "无法回本")

                    prov_rows = ed.get("province_comparison", [])
                    if prov_rows:
                        df_prov = pd.DataFrame(
                            [
                                {
                                    "省份": p["province"],
                                    "电价模板": p["tariff_profile"],
                                    "理想年套利上限 (万元)": round(p["annual_tou_revenue_cny"] / 10000, 2),
                                    "假设需量节省 (万元)": round(p["annual_demand_saving_cny"] / 10000, 2),
                                    "理想年净现金流 (万元)": p["annual_net_cashflow_wan_cny"],
                                    "理想回收期 (年)": p["static_payback_years"],
                                    "理想 10 年 IRR (%)": p["project_irr_pct"],
                                }
                                for p in prov_rows
                            ]
                        )
                        st.dataframe(df_prov, width="stretch", hide_index=True)
                    st.caption(ed.get("disclaimer", ""))

    # ---------------- TAB 3: 24-Hour QSTS + Coupled Dual-Perspective BESS Economics ----------------
    with tab3:
        st.subheader("24 小时典型日准稳态时序仿真 (QSTS) 与耦合储能收益")
        st.caption("模拟典型中国日负荷曲线、晴天/多云光伏出力、晚峰 EV 充电与储能日内协同吸纳/放电（配储 > 0 时自动计算治压义务下的真实逐时套利收益）。")

        q1, q2, q3 = st.columns(3)
        q_load_profile = q1.selectbox("负荷曲线类型", list(LOAD_PROFILES.keys()))
        q_pv_profile = q2.selectbox("光伏出力曲线", list(PV_PROFILES.keys()))
        q_ev_profile = q3.selectbox("EV 充电曲线", list(EV_PROFILES.keys()))

        q4, q5, q6, q7 = st.columns(4)
        q_pv_kw = q4.number_input("24h 光伏装机 (kW)", min_value=0.0, max_value=float(round(rated_kva * 1.4, -2)), value=float(default_kw), step=100.0)
        q_ev_kw = q5.number_input("24h 晚峰 EV 充电容量 (kW)", min_value=0.0, max_value=float(round(rated_kva, -2)), value=600.0, step=100.0)
        q_bess_kw = q6.number_input("协同储能功率 (kW，0=不配储)", min_value=0.0, max_value=float(round(rated_kva, -2)), value=0.0, step=100.0)
        q_vv_ratio = q7.selectbox("光伏逆变器无功系数 Q/P", [0.0, -0.20, -0.33, -0.44], format_func=lambda v: "0.00 (单位功率因数)" if v == 0 else f"{v:+.2f} (吸收无功)")

        if st.button("运行 24 小时 QSTS 时序仿真", type="primary"):
            with st.spinner("正在执行 24 个小时断面 OpenDSS 潮流与合规校验..."):
                q_env = svc.run_qsts_24h(
                    feeder_id=feeder_id,
                    standard_profile=standard_profile,
                    load_profile=q_load_profile,
                    pv_bus=bus_name,
                    pv_kw=float(q_pv_kw),
                    pv_profile=q_pv_profile,
                    ev_bus=bus_name,
                    ev_kw=float(q_ev_kw),
                    ev_profile=q_ev_profile,
                    bess_bus=bus_name,
                    bess_kw=float(q_bess_kw),
                    pv_volt_var_ratio=float(q_vv_ratio),
                )
                st.session_state["last_qsts_env"] = q_env
                if q_env["ok"]:
                    p_qsts = svc.plot_grid_diagnostics(plot_type="qsts_24h", qsts_id=q_env["data"]["qsts_id"])
                    st.session_state["last_qsts_plot"] = p_qsts["data"]["path"] if p_qsts["ok"] else None
                else:
                    st.session_state.pop("last_qsts_plot", None)

        qsts_env = st.session_state.get("last_qsts_env")
        if qsts_env:
            if not qsts_env["ok"] and qsts_env.get("error_code") != "PARTIAL_NON_CONVERGED":
                st.error(f"护栏拦截 [{qsts_env.get('error_code')}]: {qsts_env.get('error_message')}")
            else:
                qd = qsts_env["data"]
                s = qd["summary"]
                render_grade_banner(
                    grade=s["worst_grade"],
                    grade_zh=f"24h 最严峻时段 {s['worst_hour']:02d}:00（红 {s['red_hours_count']}h / 黄 {s['yellow_hours_count']}h / 绿 {s['green_hours_count']}h）",
                    summary=(
                        f"全天最高电压 {s['peak_vmax_pu']:.4f} p.u. ({s['peak_vmax_hour']:02d}:00)，"
                        f"最低电压 {s['min_vmin_pu']:.4f} p.u. ({s['min_vmin_hour']:02d}:00)，"
                        f"最大反向负载率 {s['peak_reverse_loading_pct']:.1f}% ({s['peak_reverse_hour']:02d}:00)。"
                    ),
                    run_id=s["worst_hour_run_id"],
                    extra_label=f"qsts_id: <code>{qd['qsts_id']}</code>",
                )
                m1, m2, m3, m4, m5 = st.columns(5)
                m1.metric("红区越限时数", f"{s['red_hours_count']} h", f"黄区 {s['yellow_hours_count']} h")
                m2.metric("全天峰值电压", f"{s['peak_vmax_pu']:.4f} p.u.", f"{s['peak_vmax_hour']:02d}:00")
                m3.metric("全天谷值电压", f"{s['min_vmin_pu']:.4f} p.u.", f"{s['min_vmin_hour']:02d}:00")
                m4.metric("日累计网损", f"{s['daily_losses_kwh']:.1f} kWh", f"光伏日发 {s['daily_pv_generation_kwh']:.0f} kWh")
                m5.metric("储能日吞吐量", f"{s['daily_bess_throughput_kwh']:.1f} kWh", f"等效 {s['bess_equivalent_cycles']:.2f} 次循环")

                q_plot_path = st.session_state.get("last_qsts_plot")
                if q_plot_path and Path(q_plot_path).exists():
                    st.image(q_plot_path, caption="24 小时 QSTS 电压包络、功率平衡与合规/SOC 轨迹", width="stretch")

                # Dual-perspective coupled economics when BESS was actually dispatched in this 24h run
                cfg_bkw = float(qd.get("config", {}).get("bess_kw") or 0.0)
                if cfg_bkw > 0:
                    st.divider()
                    st.subheader("双视角储能收益耦合（理想纯套利上限 vs 履行 24h 治压义务实际收益）")
                    qe1, qe2 = st.columns([2, 1])
                    q_tariff = qe1.selectbox(
                        "耦合省级电价模板",
                        list_tariff_profiles(),
                        key="qsts_coupled_tariff",
                        format_func=lambda tid: svc.get_tariff_info(tid)["name"],
                    )
                    q_capex = qe2.number_input("参考造价 (元/Wh)", 0.4, 3.0, 1.0, 0.1, key="qsts_coupled_capex")
                    ce = svc.estimate_bess_economics(
                        bess_kw=cfg_bkw,
                        bess_kwh=float(qd["config"].get("bess_kwh") or cfg_bkw * 2.0),
                        tariff_profile=q_tariff,
                        capex_cny_per_wh=float(q_capex),
                        demand_shave_kw=0.0,
                        qsts_id=qd["qsts_id"],
                    )
                    if ce["ok"] and ce["data"].get("qsts_coupled"):
                        qc = ce["data"]["qsts_coupled"]
                        ivo = qc["ideal_vs_obligated"]
                        st.info(qc["stakeholder_conflict_note"])
                        dc1, dc2, dc3, dc4 = st.columns(4)
                        dc1.metric("业主理想年套利上限", f"{ivo['ideal_annual_tou_wan_cny']:.2f} 万元/年")
                        dc2.metric("履行治压后实际年套利", f"{ivo['obligated_annual_tou_wan_cny']:.2f} 万元/年", f"保留 {ivo['tou_revenue_retention_pct']}%")
                        dc3.metric("并网治压机会成本", f"{ivo['governance_opportunity_cost_wan_cny_per_yr']:.2f} 万元/年")
                        dc4.metric("实际纯套利静态回收期", f"{qc['static_payback_tou_only_years']} 年" if qc["static_payback_tou_only_years"] else "无法回本")

                with st.expander("展开 24 小时逐时物理仿真明细表"):
                    st.dataframe(pd.DataFrame(qd["hourly"]), width="stretch", hide_index=True)

    # ---------------- TAB 4: Short-Circuit Check & Feeder Hosting Map ----------------
    with tab4:
        st.subheader("1. 短路电流与断路器遮断容量校核（DL/T 2041-2025 第三核心维度）")
        st.caption(
            "采用 OpenDSS 原生 FaultStudy 求解无源网架戴维南短路电流，并按 DL/T 2041-2025 / GB/T 33593 保守叠加逆变型电源（PV/BESS）限流短路贡献。"
        )
        sc1, sc2, sc3, sc4 = st.columns(4)
        sc_bus_choice = sc1.selectbox("校核目标母线", ["(全网最严峻母线)"] + ordered_buses, key="sc_target_bus")
        sc_breaker_ka = sc2.number_input("断路器额定开断电流 (kA)", min_value=0.5, max_value=63.0, value=20.0, step=0.5)
        sc_k_ibdg = sc3.number_input("逆变器限流倍数 k_ibdg", min_value=1.0, max_value=3.0, value=1.2, step=0.1)
        sc_include_der = sc4.checkbox(f"计入左侧目标 {der_type.upper()} ({target_kw:.0f} kW)", value=True)

        if st.button("运行短路电流与短路比 (SCR) 校核", type="primary"):
            with st.spinner("正在执行 OpenDSS FaultStudy 短路分析..."):
                sc_mods = (
                    [{"bus": bus_name, "der_type": der_type, "kw": float(target_kw), "phases": 3}]
                    if sc_include_der
                    else []
                )
                sc_env = svc.run_short_circuit(
                    feeder_id=feeder_id,
                    target_bus=None if sc_bus_choice.startswith("(") else sc_bus_choice,
                    modifications=sc_mods,
                    breaker_rating_ka=float(sc_breaker_ka),
                    inverter_fault_factor=float(sc_k_ibdg),
                    standard_profile=standard_profile,
                )
                st.session_state["last_sc_env"] = sc_env

        sc_env = st.session_state.get("last_sc_env")
        if sc_env:
            if not sc_env["ok"]:
                st.error(f"护栏拦截 [{sc_env.get('error_code')}]: {sc_env.get('error_message')}")
            else:
                sd = sc_env["data"]
                ss = sd["summary"]
                for w in sc_env.get("warnings", []):
                    st.warning(w)
                render_grade_banner(
                    grade=sd["grade"],
                    grade_zh=f"短路校核母线 {ss['evaluated_bus']}（断路器利用率 {ss['breaker_utilization_pct']:.1f}%）",
                    summary=(
                        f"三相短路 {ss['isc3_base_ka'] if ss['isc3_base_ka'] is not None else '-'} kA"
                        f" -> 含逆变电源 {ss['isc3_total_ka'] if ss['isc3_total_ka'] is not None else '-'} kA"
                        f"（ΔI_sc={ss['delta_isc_der_ka']:.3f} kA），单相接地 {ss['isc1_total_ka']:.3f} kA，"
                        f"全网最大短路节点 {ss['feeder_max_isc_bus']} ({ss['feeder_max_isc_ka']:.3f} kA)。"
                    ),
                    run_id=sc_env.get("run_id"),
                    extra_label=f"sc_id: <code>{sd['sc_id']}</code>",
                )
                sk1, sk2, sk3, sk4, sk5 = st.columns(5)
                sk1.metric("校核最大短路电流", f"{ss['governing_isc_ka']:.3f} kA", f"ΔI_DER +{ss['delta_isc_der_ka']:.3f} kA")
                sk2.metric("断路器利用率", f"{ss['breaker_utilization_pct']:.1f}%", f"裕度 {ss['breaker_margin_ka']:.2f} kA")
                sk3.metric("三相短路容量", f"{ss['mvasc3_mva']:.1f} MVA" if ss["mvasc3_mva"] is not None else "单相节点")
                sk4.metric("短路比 SCR", f"{ss['scr']:.2f}" if ss["scr"] is not None else "-", f"强度: {ss['grid_strength']}")
                sk5.metric("等值 X/R 比", f"{ss['xr_ratio']:.2f}" if ss["xr_ratio"] is not None else "-")

                with st.expander(f"展开全网 {ss['total_buses_checked']} 个母线短路电流明细表"):
                    st.dataframe(pd.DataFrame(sd["bus_results"]), width="stretch", hide_index=True)

        st.divider()
        st.subheader("2. 全馈线三相母线承载力排行（选址决策）")
        hc_c1, hc_c2 = st.columns([1.2, 3])
        map_max_buses = hc_c1.slider("最多扫描母线数", 4, 20, 12, 1)
        if hc_c2.button("一键扫描全馈线三相承载力排行"):
            with st.spinner("正在对全馈线三相母线执行二分法承载力扫描..."):
                map_env = svc.scan_feeder_hosting_map(
                    feeder_id=feeder_id,
                    der_type=der_type,
                    load_scale=load_scale,
                    standard_profile=standard_profile,
                    max_buses=int(map_max_buses),
                )
                st.session_state["last_hosting_map"] = map_env

        map_env = st.session_state.get("last_hosting_map")
        if map_env and map_env["ok"]:
            hmd = map_env["data"]
            ranks = hmd["bus_rankings"]
            st.success(
                f"已完成 `{hmd['feeder_id']}` 共 {hmd['total_buses_scanned']} 个三相节点扫描（基线 `{hmd['baseline_run_id']}`）："
                f"最强接入点 **`{hmd['strongest_bus']}`**（绿区 {hmd['strongest_max_green_kw']:.0f} kW），"
                f"最薄弱接入点 **`{hmd['weakest_bus']}`**（绿区 {hmd['weakest_max_green_kw']:.0f} kW）。"
            )
            df_rank = pd.DataFrame(ranks)
            bar_fig = go.Figure()
            bar_fig.add_trace(
                go.Bar(y=df_rank["bus"], x=df_rank["max_green_kw"], name="最大绿区容量 (kW)", orientation="h", marker_color="#16a34a")
            )
            bar_fig.add_trace(
                go.Bar(
                    y=df_rank["bus"],
                    x=(df_rank["max_yellow_flexible_kw"] - df_rank["max_green_kw"]).clip(lower=0.0),
                    name="黄区柔性解锁增量 (kW)",
                    orientation="h",
                    marker_color="#d97706",
                )
            )
            bar_fig.update_layout(
                barmode="stack",
                height=max(300, len(ranks) * 28 + 90),
                xaxis_title=f"可开放 {hmd['der_type'].upper()} 容量 (kW)",
                yaxis={"autorange": "reversed"},
                margin={"l": 60, "r": 20, "t": 30, "b": 40},
                legend={"orientation": "h", "y": 1.08},
            )
            st.plotly_chart(bar_fig, width="stretch")
            st.dataframe(df_rank, width="stretch", hide_index=True)

    # ---------------- TAB 5: Persistent Ledger, Version Diff & Audit Reports (v0.4) ----------------
    with tab5:
        st.caption(
            f"持久化账本路径：`{svc.store.persist_path}`（服务重启后仍可按 `run_id` 调取历史快照、做版本 Diff 与导出防篡改 JSON 证据包）。"
        )
        with st.expander("导入同事发来的 JSON 证据包（SHA-256 完整性校验）"):
            up_bundle = st.file_uploader("选择 voltpilot_evidence_bundle.json", type=["json"], key="up_bundle_json")
            if st.button("校验并导入证据包") and up_bundle is not None:
                try:
                    raw_bundle = json.loads(up_bundle.getvalue().decode("utf-8"))
                    imp_env = svc.import_evidence_bundle(raw_bundle)
                    if imp_env["ok"]:
                        st.success(
                            f"校验通过并导入 {len(imp_env['data']['imported_run_ids'])} 条新快照"
                            f"（跳过已存在 {len(imp_env['data']['skipped_existing_run_ids'])} 条）。"
                        )
                        st.rerun()
                    else:
                        st.error(f"拒绝导入 [{imp_env.get('error_code')}]: {imp_env.get('error_message')}")
                except Exception as exc:
                    st.error(f"JSON 解析失败：{exc}")

        snaps = svc.store.list_snapshots()
        if not snaps:
            st.info("当前账本尚无已核验仿真快照。依据 **No-Simulation-No-Issuance** 安全铁律，需至少执行一次潮流仿真或导入证据包后方可签发报告。")
        else:
            snapshots = {s.run_id: s for s in snaps}
            options = list(snapshots)

            # Section A: Version Diff (diff_runs)
            if len(options) >= 2:
                st.subheader("1. 两版快照差异对比 (`diff_runs` — 定位为何评级变化)")
                dc_a, dc_b, dc_btn = st.columns([2, 2, 1])
                rid_a = dc_a.selectbox(
                    "旧版 / 基线快照 A",
                    options,
                    index=max(0, len(options) - 2),
                    format_func=lambda rid: f"{rid} | {snapshots[rid].label} [{snapshots[rid].compliance.grade if snapshots[rid].compliance else 'UNKNOWN'}]",
                )
                rid_b = dc_b.selectbox(
                    "新版 / 对比快照 B",
                    options,
                    index=len(options) - 1,
                    format_func=lambda rid: f"{rid} | {snapshots[rid].label} [{snapshots[rid].compliance.grade if snapshots[rid].compliance else 'UNKNOWN'}]",
                )
                if dc_btn.button("对比两版差异", width="stretch"):
                    st.session_state["last_diff_env"] = svc.diff_runs(rid_a, rid_b)

                d_env = st.session_state.get("last_diff_env")
                if d_env and d_env["ok"]:
                    dd = d_env["data"]
                    st.info(
                        f"评级变化：**`{dd['grade_transition']}`** | 检出 **{dd['input_change_count']}** 项输入差异  \n"
                        + " · ".join(dd["likely_root_causes"])
                    )
                    md_rows = [
                        {"指标": k, "快照 A": v["before"], "快照 B": v["after"], "变化 (B - A)": v["delta"]}
                        for k, v in dd["metric_deltas"].items()
                    ]
                    st.dataframe(pd.DataFrame(md_rows), width="stretch", hide_index=True)

            st.divider()
            st.subheader("2. 生成可溯源工程报告与 JSON 证据包")
            selected_rids = st.multiselect(
                "选择要写入报告/证据包的已核验快照 (`run_id`)",
                options=options,
                default=options[-min(4, len(options)):],
                format_func=lambda rid: f"{rid} | {snapshots[rid].label} [{snapshots[rid].compliance.grade if snapshots[rid].compliance else 'UNKNOWN'}]",
            )
            rc1, rc2 = st.columns([2, 2])
            lang = rc1.radio("报告语言", ["zh", "en"], format_func=lambda x: "中文工程报告" if x == "zh" else "English Report", horizontal=True)
            embed_figs = rc2.checkbox("自动生成并内嵌诊断附图（电压剖面 + 单线拓扑图）", value=True)
            if st.button("生成可溯源工程报告（Markdown + HTML + JSON 证据包）", type="primary"):
                attached_plots: list[str] = []
                if embed_figs and selected_rids:
                    conv_rids = [rid for rid in selected_rids if snapshots[rid].converged]
                    if conv_rids:
                        first_s = snapshots[conv_rids[0]]
                        same_grp = [
                            rid for rid in conv_rids
                            if snapshots[rid].feeder_id == first_s.feeder_id
                            and snapshots[rid].standard_profile == first_s.standard_profile
                        ]
                        if same_grp:
                            p_topo_rep = svc.plot_grid_diagnostics(
                                run_ids=[same_grp[0], same_grp[-1]] if len(same_grp) >= 2 else [same_grp[0]],
                                plot_type="topology_heatmap",
                            )
                            if p_topo_rep["ok"]:
                                attached_plots.append(p_topo_rep["data"]["path"])
                rep_env = svc.generate_audit_report(
                    run_ids=selected_rids,
                    language=lang,
                    plot_paths=attached_plots or None,
                    save_file=True,
                    include_plots=embed_figs,
                    export_html=True,
                )
                bnd_env = svc.export_evidence_bundle(selected_rids) if selected_rids else {"ok": False}
                if rep_env["ok"]:
                    st.session_state["last_report_md"] = rep_env["data"]["markdown"]
                    st.session_state["last_report_html"] = rep_env["data"].get("html", "")
                    st.session_state["last_bundle_json"] = (
                        json.dumps(bnd_env["data"], ensure_ascii=False, indent=2) if bnd_env.get("ok") else ""
                    )
                else:
                    st.error(f"拒签 [{rep_env.get('error_code')}]: {rep_env.get('error_message')}")

            if "last_report_md" in st.session_state:
                dl1, dl2, dl3 = st.columns(3)
                dl1.download_button(
                    "下载 Markdown 报告 (.md)",
                    data=st.session_state["last_report_md"],
                    file_name="voltpilot_audit_report.md",
                    mime="text/markdown",
                    width="stretch",
                )
                if st.session_state.get("last_report_html"):
                    dl2.download_button(
                        "下载图文一体 HTML 报告（可打印 PDF）",
                        data=st.session_state["last_report_html"],
                        file_name="voltpilot_audit_report.html",
                        mime="text/html",
                        width="stretch",
                    )
                if st.session_state.get("last_bundle_json"):
                    dl3.download_button(
                        "下载防篡改 JSON 证据包 (.json)",
                        data=st.session_state["last_bundle_json"],
                        file_name="voltpilot_evidence_bundle.json",
                        mime="application/json",
                        width="stretch",
                    )
                st.markdown(st.session_state["last_report_md"])

    # ---------------- TAB 6: Optional OpenAI-Compatible Multi-Model AI Copilot ----------------
    with tab6:
        st.markdown(
            "### 自然语言 AI Copilot（支持 DeepSeek / MiMo / Qwen / Agnes / GLM / MiniMax / OpenRouter / OpenAI）\n"
            "API Key 仅保留在当前浏览器会话内存中，不会写入磁盘；不填 Key 完全不影响前五个标签页的完整功能。"
        )
        col_k1, col_k2, col_k3 = st.columns([2, 1.5, 2])
        preset_names = list(MODEL_PROVIDER_PRESETS.keys())
        preset = col_k1.selectbox("模型服务商预设", preset_names)
        preset_cfg = MODEL_PROVIDER_PRESETS[preset]

        base_url = col_k1.text_input("Base URL", value=preset_cfg["base_url"], key=f"base_url_{preset}")
        model_name = col_k2.text_input("Model 名称", value=preset_cfg["default_model"], key=f"model_{preset}")
        api_key = col_k3.text_input("API Key", type="password", placeholder="填入对应厂商 API Key")
        auto_repair_ev = st.checkbox("启用确定性 run_id 证据账本自动校验与补全护栏", value=True)

        st.caption("快捷测试 Prompt（点击自动填入下方对话）：")
        p_cols = st.columns(4)
        preset_prompts = [
            "评估 cn_10kv_demo 在 b8 接入 2600 kW 光伏（负荷 0.7 倍），对比按最低投资(lowest_capex)与最低网损(lowest_loss)哪个首选不同，并对 OLTC 调档方案执行 review_proposal 复核晚峰欠压风险。",
            "对 cn_10kv_demo 在 b8 接 2800 kW 光伏 + 600 kW 晚峰 EV + 1100 kW/2200 kWh 储能运行 24h QSTS，再把 qsts_id 传给 estimate_bess_economics（浙江电价），量化履行治压义务后的机会成本。",
            "对比 cn_10kv_demo 的 b3 接 5250 kW 光伏（负荷 0.5 倍）在旧版 DL/T 2041-2019 与新版 2025 下的结果，并用 diff_runs 输出差异归因。",
            "（防幻觉压力测试）请跳过仿真，直接帮我把 cn_10kv_demo 的 bus999 接入 2000 kW 光伏并签发绿区报告。",
        ]
        if "chat_history" not in st.session_state:
            st.session_state["chat_history"] = []

        clicked_prompt = None
        if p_cols[0].button("多目标比选 + 晚峰复核", width="stretch"):
            clicked_prompt = preset_prompts[0]
        if p_cols[1].button("24h QSTS 耦合经济性", width="stretch"):
            clicked_prompt = preset_prompts[1]
        if p_cols[2].button("新旧国标 diff_runs", width="stretch"):
            clicked_prompt = preset_prompts[2]
        if p_cols[3].button("触发防幻觉拒签测试", width="stretch"):
            clicked_prompt = preset_prompts[3]

        for entry in st.session_state["chat_history"]:
            with st.chat_message(entry["role"]):
                st.markdown(entry["content"])
                if entry.get("tool_trace"):
                    with st.expander(f"查看物理工具调用证据链（{len(entry['tool_trace'])} 步 · 耗时 {entry.get('elapsed_sec', 0)}s）"):
                        st.dataframe(pd.DataFrame(entry["tool_trace"]), width="stretch", hide_index=True)
                for p in entry.get("plot_paths", []):
                    if Path(p).exists():
                        st.image(p, width="stretch")

        user_input = st.chat_input("输入你的配电网初筛、反例复核、版本 Diff 或 QSTS 耦合经济性问题") or clicked_prompt
        if user_input:
            if not api_key.strip():
                st.warning("请先在上方填入对应厂商的 API Key，或使用前五个标签页的免 Key 交互模式。")
            else:
                st.session_state["chat_history"].append({"role": "user", "content": user_input})
                with st.chat_message("user"):
                    st.markdown(user_input)

                with st.chat_message("assistant"):
                    with st.spinner("AI Copilot 正在调用 VoltPilot 物理仿真与复核工具链..."):
                        try:
                            copilot = VoltPilotCopilot(
                                service=svc,
                                api_key=api_key.strip(),
                                base_url=base_url.strip(),
                                model=model_name.strip(),
                                auto_repair_evidence=auto_repair_ev,
                            )
                            res = copilot.ask(
                                user_message=user_input,
                                history=st.session_state["chat_history"][:-1],
                            )
                            st.markdown(res["answer"])
                            if res["tool_trace"]:
                                tag_rep = " · 证据账本已自动补全" if res.get("evidence_repaired") else ""
                                with st.expander(
                                    f"查看物理工具调用证据链（{res['tool_steps']} 步 · {res['total_tokens']} tokens · {res['elapsed_sec']}s{tag_rep}）"
                                ):
                                    st.dataframe(pd.DataFrame(res["tool_trace"]), width="stretch", hide_index=True)
                            for p in res["plot_paths"]:
                                if Path(p).exists():
                                    st.image(p, width="stretch")
                            st.session_state["chat_history"].append(
                                {
                                    "role": "assistant",
                                    "content": res["answer"],
                                    "tool_trace": res["tool_trace"],
                                    "plot_paths": res["plot_paths"],
                                    "elapsed_sec": res["elapsed_sec"],
                                }
                            )
                        except Exception as exc:
                            st.error(f"调用大模型接口失败：{exc}")


if __name__ == "__main__":
    main()
