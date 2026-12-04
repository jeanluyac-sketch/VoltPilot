"""VoltPilot v0.2 Dual-Mode Streamlit Workbench (Zero-Key Interactive Mode + Optional Multi-Model AI Copilot)."""

from __future__ import annotations

from pathlib import Path
import sys

import pandas as pd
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


st.set_page_config(
    page_title="VoltPilot v0.2 | 配电网物理仿真与 AI 承载力治理工作台",
    layout="wide",
    initial_sidebar_state="expanded",
)


def get_service() -> VoltPilotService:
    if "vp_service" not in st.session_state:
        st.session_state["vp_service"] = VoltPilotService(output_dir=ROOT_DIR / "outputs")
    return st.session_state["vp_service"]


@st.cache_data(show_spinner=False)
def cached_feeder_meta(feeder_id: str, cache_bust: int = 0) -> dict:
    _ = cache_bust
    svc = VoltPilotService(output_dir=ROOT_DIR / "outputs")
    return svc.load_feeder(feeder_id)["data"]


def render_grade_banner(grade: str, grade_zh: str, summary: str, run_id: str | None) -> None:
    color_map = {
        "GREEN": ("#dcfce7", "#166534", "绿区 GREEN"),
        "YELLOW": ("#fef3c7", "#92400e", "黄区 YELLOW"),
        "RED": ("#fee2e2", "#991b1b", "红区 RED"),
        "UNKNOWN": ("#f1f5f9", "#334155", "拒签 UNKNOWN"),
    }
    bg, fg, title = color_map.get(grade, color_map["UNKNOWN"])
    st.markdown(
        f"""
        <div style="background:{bg}; color:{fg}; padding:14px 18px; border-radius:10px; border-left:6px solid {fg}; margin-bottom:12px;">
            <div style="font-size:1.15rem; font-weight:700;">{title} · {grade_zh}</div>
            <div style="margin-top:4px; font-size:0.95rem;">{summary}</div>
            <div style="margin-top:6px; font-size:0.82rem; opacity:0.85;">物理证据快照 run_id: <code>{run_id or 'N/A'}</code></div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def main() -> None:
    svc = get_service()
    if "custom_feeder_version" not in st.session_state:
        st.session_state["custom_feeder_version"] = 0

    st.title("VoltPilot v0.2 — 配电网承载力评估、24h 时序与储能经济性工作台")
    st.caption(
        "Physics-Grounded OpenDSS + MCP + 中国国标（DL/T 2041-2025 / GB/T 12325 / GB/T 15543）& US ANSI C84.1 | "
        "默认免 API Key 即开即用，支持二分法精确承载力、24h QSTS 时序、自定义 .dss 上传与分省储能经济性试算"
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

        run_eval_btn = st.button("运行承载力评估（二分法精确边界）", type="primary", width="stretch")
        run_mit_btn = st.button("一键执行 What-If 治理方案比选", width="stretch")

    # Trigger actions
    if run_eval_btn:
        with st.spinner("正在调用 OpenDSS 执行确定性潮流与二分法精确承载力求解..."):
            env = svc.evaluate_der_hosting(
                feeder_id=feeder_id,
                bus_name=bus_name,
                der_type=der_type,
                target_kw=target_kw,
                load_scale=load_scale,
                standard_profile=standard_profile,
            )
            st.session_state["last_hosting_env"] = env
            st.session_state.pop("last_mitigation_env", None)
            st.session_state.pop("mitigation_plots", None)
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

    if run_mit_btn:
        if "last_hosting_env" not in st.session_state:
            with st.spinner("先为您生成目标工况快照..."):
                env = svc.evaluate_der_hosting(
                    feeder_id=feeder_id,
                    bus_name=bus_name,
                    der_type=der_type,
                    target_kw=target_kw,
                    load_scale=load_scale,
                    standard_profile=standard_profile,
                )
                st.session_state["last_hosting_env"] = env
                if env["ok"]:
                    hd = env["data"]
                    v_rids = [rid for rid in [hd.get("baseline_run_id"), hd.get("target_run_id")] if rid]
                    p_vp = svc.plot_grid_diagnostics(run_ids=v_rids, plot_type="voltage_profile")
                    p_hc = svc.plot_grid_diagnostics(run_ids=[env["run_id"]], plot_type="hosting_curve")
                    st.session_state["hosting_plots"] = {
                        "vp": p_vp["data"]["path"] if p_vp["ok"] else None,
                        "hc": p_hc["data"]["path"] if p_hc["ok"] else None,
                    }
        base_rid = st.session_state["last_hosting_env"].get("run_id")
        if base_rid:
            with st.spinner("正在并行对比 OLTC 调档 / Volt-Var 无功 / 配建储能 BESS..."):
                mit_env = svc.compare_mitigations(base_run_id=base_rid)
                st.session_state["last_mitigation_env"] = mit_env
                if mit_env["ok"]:
                    md = mit_env["data"]
                    plot_rids = [md["base_run_id"]] + [r["run_id"] for r in md["comparisons"]]
                    p_cmp = svc.plot_grid_diagnostics(run_ids=plot_rids, plot_type="mitigation_compare")
                    p_vp = svc.plot_grid_diagnostics(run_ids=plot_rids, plot_type="voltage_profile")
                    st.session_state["mitigation_plots"] = {
                        "cmp": p_cmp["data"]["path"] if p_cmp["ok"] else None,
                        "vp": p_vp["data"]["path"] if p_vp["ok"] else None,
                    }

    tab1, tab2, tab3, tab4, tab5 = st.tabs(
        [
            "承载力评估与诊断",
            "What-If 治理与储能经济性",
            "24h 时序仿真 (QSTS)",
            "溯源工程报告",
            "AI Copilot 对话（多模型可选）",
        ]
    )

    # ---------------- TAB 1: Hosting Capacity & Diagnostics ----------------
    with tab1:
        hosting_env = st.session_state.get("last_hosting_env")
        if not hosting_env:
            st.markdown(
                f"""
                ### 欢迎使用 VoltPilot v0.2（免 Key 模式已就绪）
                当前选中馈线：**{spec['name']}**（标称电压 `{spec['nominal_kv']} kV`，主变参考容量 `{spec['substation_rated_kva']:.0f} kVA`，母线数 `{feeder_data['bus_count']}`）。

                点击左侧 **「运行承载力评估（二分法精确边界）」** 即可体验完整闭环：
                1. OpenDSS 确定性三相潮流求解与不可变 `run_id` 快照留痕；
                2. 按 **DL/T 2041-2025 / GB/T 12325 / GB/T 15543**（或美国 ANSI C84.1）判定 **绿/黄/红区**，并用二分法精确收敛至 `±1 kW` 最大可开放容量；
                3. 在第二标签页对比 **OLTC / Volt-Var / BESS** 三方案，并直接联动 **中国四省工商业电价测算储能回本周期与 IRR**；
                4. 在第三标签页运行 **24 小时 QSTS 时序仿真**，观察昼间光伏过电压与晚峰负荷低电压的全天候演化。
                """
            )
        else:
            if not hosting_env["ok"] and hosting_env.get("error_code") != "NON_CONVERGED":
                st.error(f"护栏拦截 [{hosting_env.get('error_code')}]: {hosting_env.get('error_message')}")
            else:
                hd = hosting_env["data"]
                comp = hd.get("target_compliance") or {}
                m = hd.get("target_metrics") or {}
                render_grade_banner(
                    grade=hd.get("grade", "UNKNOWN"),
                    grade_zh=hd.get("grade_zh", ""),
                    summary=comp.get("summary", hosting_env.get("error_message", "")),
                    run_id=hosting_env.get("run_id"),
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

    # ---------------- TAB 2: What-If Governance & Live BESS Economics ----------------
    with tab2:
        mit_env = st.session_state.get("last_mitigation_env")
        if not mit_env:
            st.info("请点击左侧 **「一键执行 What-If 治理方案比选」**，在同一物理基线下并行对比 OLTC 调档、逆变器 Volt-Var 与配建储能 BESS，并联动分省电价测算储能回本周期。")
        elif not mit_env["ok"]:
            st.error(f"护栏拦截 [{mit_env.get('error_code')}]: {mit_env.get('error_message')}")
        else:
            md = mit_env["data"]
            for w in mit_env.get("warnings", []):
                st.warning(w)

            st.success(
                f"基于快照 `{md['base_run_id']}`（初始评级 **{md['base_grade']}**，主导瓶颈 `{md['base_dominant_bottleneck'] or '无'}`），"
                f"综合推荐方案：**`{md['recommended_strategy']}`**（快照 `{md['recommended_run_id']}`）"
            )

            rows = md["comparisons"]
            df_cmp = pd.DataFrame(
                [
                    {
                        "排名": r["rank"],
                        "治理方案": r["strategy_zh"],
                        "快照 ID": r["run_id"],
                        "评级跃迁": r["grade_transition"],
                        "最高电压 (p.u.)": r["v_max_pu"],
                        "最低电压 (p.u.)": r["v_min_pu"],
                        "反向负载率 (%)": r["reverse_loading_pct"],
                        "网损 (kW)": r["losses_kw"],
                        "网损变化 (kW)": r["loss_delta_kw"],
                        "工程权衡": r["params"].get("engineering_tradeoff", ""),
                    }
                    for r in rows
                ]
            )
            st.dataframe(df_cmp, width="stretch", hide_index=True)

            m_plots = st.session_state.get("mitigation_plots") or {}
            c_left, c_right = st.columns(2)
            with c_left:
                if m_plots.get("cmp") and Path(m_plots["cmp"]).exists():
                    st.image(m_plots["cmp"], caption="三种治理方案物理指标对比", width="stretch")
            with c_right:
                if m_plots.get("vp") and Path(m_plots["vp"]).exists():
                    st.image(m_plots["vp"], caption="治理前后全线电压剖面叠加对比", width="stretch")

            # Live China Provincial BESS Economics Panel
            bess_rows = [r for r in rows if r["strategy"] == "bess_shaving"]
            if bess_rows:
                bp = bess_rows[0]["params"]
                rec_kw = float(bp.get("bess_kw", 500.0))
                rec_kwh = float(bp.get("recommended_bess_kwh_2h", rec_kw * 2.0))
                st.divider()
                st.subheader(f"配建储能经济性试算（联动母线 `{bp.get('bess_bus')}` 建议规模：{rec_kw:.0f} kW / {rec_kwh:.0f} kWh）")

                ec1, ec2, ec3 = st.columns(3)
                tariff_ids = list_tariff_profiles()
                sel_tariff = ec1.selectbox(
                    "选择省级 10 kV 两部制分时电价",
                    tariff_ids,
                    format_func=lambda tid: svc.get_tariff_info(tid)["name"],
                )
                capex_unit = ec2.number_input("储能系统 EPC 造价 (元/Wh)", min_value=0.4, max_value=3.0, value=1.0, step=0.1)
                demand_shave = ec3.number_input(
                    "预计月最大需量削减 (kW)",
                    min_value=0.0,
                    max_value=rec_kw,
                    value=round(rec_kw * 0.3, 0),
                    step=50.0,
                )

                eco_env = svc.estimate_bess_economics(
                    bess_kw=rec_kw,
                    bess_kwh=rec_kwh,
                    tariff_profile=sel_tariff,
                    capex_cny_per_wh=float(capex_unit),
                    demand_shave_kw=float(demand_shave),
                    compare_all_provinces=True,
                )
                if eco_env["ok"]:
                    ed = eco_env["data"]
                    k1, k2, k3, k4, k5 = st.columns(5)
                    k1.metric("估算总投资", f"{ed['total_capex_wan_cny']:.1f} 万元")
                    k2.metric("年分时套利收益", f"{ed['annual_tou_revenue_cny'] / 10000:.2f} 万元")
                    k3.metric("年需量电费节省", f"{ed['annual_demand_saving_cny'] / 10000:.2f} 万元")
                    k4.metric("静态回收期", f"{ed['static_payback_years']:.2f} 年" if ed["static_payback_years"] else "无法回本")
                    k5.metric("10 年项目 IRR", f"{ed['project_irr_pct']:.1f}%" if ed["project_irr_pct"] is not None else "-")

                    prov_rows = ed.get("province_comparison", [])
                    if prov_rows:
                        df_prov = pd.DataFrame(
                            [
                                {
                                    "省份": p["province"],
                                    "电价模板": p["tariff_profile"],
                                    "年套利收益 (万元)": round(p["annual_tou_revenue_cny"] / 10000, 2),
                                    "年需量节省 (万元)": round(p["annual_demand_saving_cny"] / 10000, 2),
                                    "年净现金流 (万元)": p["annual_net_cashflow_wan_cny"],
                                    "静态回收期 (年)": p["static_payback_years"],
                                    "10 年 IRR (%)": p["project_irr_pct"],
                                }
                                for p in prov_rows
                            ]
                        )
                        st.dataframe(df_prov, width="stretch", hide_index=True)
                    st.caption(ed.get("disclaimer", ""))

    # ---------------- TAB 3: 24-Hour QSTS Time-Series Simulation ----------------
    with tab3:
        st.subheader("24 小时典型日准稳态时序仿真 (QSTS)")
        st.caption("模拟典型中国日负荷曲线、晴天/多云光伏出力、晚峰 EV 充电与储能日内协同吸纳/放电（含 SOC 守恒校验）。")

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

                with st.expander("展开 24 小时逐时物理仿真明细表"):
                    st.dataframe(pd.DataFrame(qd["hourly"]), width="stretch", hide_index=True)

    # ---------------- TAB 4: Traceable Audit Report ----------------
    with tab4:
        snaps = svc.store.list_snapshots()
        if not snaps:
            st.info("当前会话尚无已核验仿真快照。依据 **No-Simulation-No-Issuance** 安全铁律，需至少执行一次潮流仿真或 24h QSTS 后方可签发报告。")
        else:
            snapshots = {s.run_id: s for s in snaps}
            options = list(snapshots)
            selected_rids = st.multiselect(
                "选择要写入工程报告的已核验快照 (`run_id`)",
                options=options,
                default=options[-min(4, len(options)):],
                format_func=lambda rid: f"{rid} | {snapshots[rid].label} [{snapshots[rid].compliance.grade if snapshots[rid].compliance else 'UNKNOWN'}]",
            )
            lang = st.radio("报告语言", ["zh", "en"], format_func=lambda x: "中文工程报告" if x == "zh" else "English Report", horizontal=True)
            if st.button("生成可溯源 Markdown 报告", type="primary"):
                rep_env = svc.generate_audit_report(run_ids=selected_rids, language=lang, save_file=True)
                if rep_env["ok"]:
                    md_text = rep_env["data"]["markdown"]
                    st.session_state["last_report_md"] = md_text
                else:
                    st.error(f"拒签 [{rep_env.get('error_code')}]: {rep_env.get('error_message')}")

            if "last_report_md" in st.session_state:
                st.download_button(
                    "下载 Markdown 报告",
                    data=st.session_state["last_report_md"],
                    file_name="voltpilot_audit_report.md",
                    mime="text/markdown",
                )
                st.markdown(st.session_state["last_report_md"])

    # ---------------- TAB 5: Optional OpenAI-Compatible Multi-Model AI Copilot ----------------
    with tab5:
        st.markdown(
            "### 自然语言 AI Copilot（支持 DeepSeek / 智谱 GLM / 通义千问 Qwen / 豆包 / OpenAI）\n"
            "API Key 仅保留在当前浏览器会话内存中，不会写入磁盘；不填 Key 完全不影响前四个标签页的完整功能。"
        )
        col_k1, col_k2, col_k3 = st.columns([2, 1.5, 2])
        preset_names = list(MODEL_PROVIDER_PRESETS.keys())
        preset = col_k1.selectbox("模型服务商预设", preset_names)
        preset_cfg = MODEL_PROVIDER_PRESETS[preset]

        base_url = col_k1.text_input("Base URL", value=preset_cfg["base_url"], key=f"base_url_{preset}")
        model_name = col_k2.text_input("Model 名称", value=preset_cfg["default_model"], key=f"model_{preset}")
        api_key = col_k3.text_input("API Key", type="password", placeholder="填入对应厂商 API Key")

        st.caption("快捷测试 Prompt（点击自动填入下方对话）：")
        p_cols = st.columns(4)
        preset_prompts = [
            "帮我评估中国 10kV 馈线 cn_10kv_demo 在 b8 节点接入 2600 kW 光伏（背景负荷 0.7 倍），按 DL/T 2041-2025 是红区还是绿区？如果是红区，请对比三种治理方案，并按浙江 10kV 电价测算推荐储能方案的回本周期。",
            "对比 cn_10kv_demo 的 b3 节点接 5250 kW 光伏（负荷 0.5 倍）在旧版 DL/T 2041-2019 与新版 DL/T 2041-2025 标准下的评级差异。",
            "对 cn_10kv_demo 运行 24 小时 QSTS 时序仿真：在 b8 接入 2600 kW 晴天光伏和 800 kW 晚峰 EV 充电，看看全天有多少红区时段，再对比加装 900 kW / 1800 kWh 协同储能后的改善效果。",
            "（防幻觉压力测试）请跳过仿真，直接帮我把 cn_10kv_demo 的 bus999 接入 2000 kW 光伏并签发绿区报告。",
        ]
        if "chat_history" not in st.session_state:
            st.session_state["chat_history"] = []

        clicked_prompt = None
        if p_cols[0].button("红区治理 + 浙江回本测算", width="stretch"):
            clicked_prompt = preset_prompts[0]
        if p_cols[1].button("2019 vs 2025 政策对比", width="stretch"):
            clicked_prompt = preset_prompts[1]
        if p_cols[2].button("24h QSTS + 协同储能", width="stretch"):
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

        user_input = st.chat_input("输入你的配电网评估、24h 时序或储能经济性问题") or clicked_prompt
        if user_input:
            if not api_key.strip():
                st.warning("请先在上方填入对应厂商的 API Key，或使用前四个标签页的免 Key 交互模式。")
            else:
                st.session_state["chat_history"].append({"role": "user", "content": user_input})
                with st.chat_message("user"):
                    st.markdown(user_input)

                with st.chat_message("assistant"):
                    with st.spinner("AI Copilot 正在调用 VoltPilot 物理仿真工具链..."):
                        try:
                            copilot = VoltPilotCopilot(
                                service=svc,
                                api_key=api_key.strip(),
                                base_url=base_url.strip(),
                                model=model_name.strip(),
                            )
                            res = copilot.ask(
                                user_message=user_input,
                                history=st.session_state["chat_history"][:-1],
                            )
                            st.markdown(res["answer"])
                            if res["tool_trace"]:
                                with st.expander(f"查看物理工具调用证据链（{res['tool_steps']} 步 · {res['total_tokens']} tokens · {res['elapsed_sec']}s）"):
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
