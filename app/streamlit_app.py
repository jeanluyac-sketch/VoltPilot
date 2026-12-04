"""VoltPilot Dual-Mode Streamlit Workbench (Zero-Key Interactive Mode + Optional AI Copilot Chat)."""

from __future__ import annotations

from pathlib import Path
import sys

import pandas as pd
import streamlit as st

# Ensure repo root is importable when launched via `streamlit run app/streamlit_app.py`
ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from voltpilot.copilot import VoltPilotCopilot
from voltpilot.feeders.registry import FEEDER_REGISTRY, list_feeders
from voltpilot.service import VoltPilotService
from voltpilot.standards import list_standard_profiles


st.set_page_config(
    page_title="VoltPilot | 配电网物理仿真与 AI 承载力治理工作台",
    page_icon="⚡",
    layout="wide",
    initial_sidebar_state="expanded",
)


def get_service() -> VoltPilotService:
    if "vp_service" not in st.session_state:
        st.session_state["vp_service"] = VoltPilotService(output_dir=ROOT_DIR / "outputs")
    return st.session_state["vp_service"]


@st.cache_data(show_spinner=False)
def cached_feeder_meta(feeder_id: str) -> dict:
    svc = VoltPilotService(output_dir=ROOT_DIR / "outputs")
    return svc.load_feeder(feeder_id)["data"]


def render_grade_banner(grade: str, grade_zh: str, summary: str, run_id: str | None) -> None:
    color_map = {
        "GREEN": ("#dcfce7", "#166534", "🟢 绿区 GREEN"),
        "YELLOW": ("#fef3c7", "#92400e", "🟡 黄区 YELLOW"),
        "RED": ("#fee2e2", "#991b1b", "🔴 红区 RED"),
        "UNKNOWN": ("#f1f5f9", "#334155", "⚪ 拒签 UNKNOWN"),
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

    st.title("⚡ VoltPilot — 配电网承载力评估与电压治理 AI 工作台")
    st.caption(
        "Physics-Grounded OpenDSS + MCP + 中国国标（DL/T 2041-2025 / GB/T 12325 / GB/T 15543）& US ANSI C84.1 | "
        "默认免 API Key 即开即用，亦可在「AI Copilot」标签页填入任意 OpenAI 兼容 Key 体验自然语言调工具"
    )

    # Sidebar: Deterministic Simulation Controls (Zero-Key)
    with st.sidebar:
        st.header("1. 网架与合规标准配置")
        feeder_ids = list_feeders()
        feeder_id = st.selectbox(
            "选择配电馈线算例",
            feeder_ids,
            format_func=lambda fid: f"{fid} — {FEEDER_REGISTRY[fid].name}",
        )
        feeder_data = cached_feeder_meta(feeder_id)
        spec = feeder_data["feeder"]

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
        der_type = st.radio("接入类型", ["pv", "ev"], format_func=lambda x: "☀️ 分布式光伏 (PV)" if x == "pv" else "🔌 电动汽车充电桩 (EV)", horizontal=True)

        rec_buses = feeder_data["recommended_der_buses"]
        all_buses = [b for b in feeder_data["all_bus_names"] if b.lower() not in ("sourcebus", "src_110")]
        ordered_buses = rec_buses + [b for b in all_buses if b not in rec_buses]
        bus_name = st.selectbox(
            "接入母线（前几项为推荐末端/关键节点）",
            ordered_buses,
            format_func=lambda b: f"⭐ {b}（推荐）" if b in rec_buses else b,
        )

        rated_kva = float(spec["substation_rated_kva"])
        default_kw = min(3500.0, round(rated_kva * 0.7, -2)) if der_type == "pv" else min(1500.0, round(rated_kva * 0.3, -2))
        target_kw = st.slider(
            "目标接入容量 (kW)",
            min_value=100.0,
            max_value=float(round(rated_kva * 1.4, -2)),
            value=float(default_kw),
            step=100.0,
        )
        load_scale = st.slider("背景负荷倍率（模拟午间轻载/晚峰重载）", 0.4, 1.8, 0.8 if der_type == "pv" else 1.2, 0.1)

        run_eval_btn = st.button("🚀 运行承载力评估（红/黄/绿评级）", type="primary", width="stretch")
        run_mit_btn = st.button("🛠️ 一键执行 What-If 治理方案比选", width="stretch")

    # Trigger actions
    if run_eval_btn:
        with st.spinner("正在调用 OpenDSS 执行确定性潮流与承载力扫描..."):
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

    tab1, tab2, tab3, tab4 = st.tabs(
        [
            "📊 承载力评估与诊断",
            "🛠️ What-If 治理方案比选",
            "📝 溯源工程报告",
            "🤖 AI Copilot 对话（可选 API Key）",
        ]
    )

    # ---------------- TAB 1: Hosting Capacity & Diagnostics ----------------
    with tab1:
        hosting_env = st.session_state.get("last_hosting_env")
        if not hosting_env:
            st.markdown(
                f"""
                ### 👋 欢迎使用 VoltPilot（免 Key 模式已就绪）
                当前选中馈线：**{spec['name']}**（标称电压 `{spec['nominal_kv']} kV`，主变参考容量 `{spec['substation_rated_kva']:.0f} kVA`，母线数 `{feeder_data['bus_count']}`）。

                点击左侧 **「🚀 运行承载力评估」** 即可体验完整闭环：
                1. OpenDSS 确定性三相潮流求解与 `run_id` 快照留痕；
                2. 按 **DL/T 2041-2025 / GB/T 12325 / GB/T 15543**（或美国 ANSI C84.1）判定 **绿/黄/红区** 并定位瓶颈；
                3. 一键对比 **OLTC 调档、光伏逆变器 Volt-Var、配建储能 BESS** 三类治理方案的物理效果与评级跃迁。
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
                c4.metric("最大绿区可开放容量", f"{hd['max_green_kw']:.0f} kW", f"黄区上限 {hd['max_yellow_flexible_kw']:.0f} kW")
                c5.metric("全网有功网损", f"{m['losses_kw']:.1f} kW" if m.get("losses_kw") is not None else "-", f"线路最大负载 {m.get('max_line_loading_pct') or 0:.1f}%")

                # Diagnostic plots (pre-rendered on button click so slider drags stay instant)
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
                    st.subheader(f"⚠️ 越限与预警明细（共 {len(violations)} 项）")
                    st.dataframe(pd.DataFrame(violations), width="stretch", hide_index=True)

    # ---------------- TAB 2: What-If Governance Comparison ----------------
    with tab2:
        mit_env = st.session_state.get("last_mitigation_env")
        if not mit_env:
            st.info("请点击左侧 **「🛠️ 一键执行 What-If 治理方案比选」**，在同一物理基线下并行对比 OLTC 调档、逆变器 Volt-Var 与配建储能 BESS。")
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

            # V2 Economics Hook callout for BESS
            bess_rows = [r for r in rows if r["strategy"] == "bess_shaving"]
            if bess_rows:
                bp = bess_rows[0]["params"]
                st.caption(
                    f"💡 **二期路线图接口预留（方向 A 储能经济性插件）**：本轮物理治理建议在母线 `{bp.get('bess_bus')}` "
                    f"配置 **{bp.get('bess_kw')} kW / {bp.get('recommended_bess_kwh_2h')} kWh (2h)** 储能，"
                    "v1.0 将直接挂载中国分省代理购电电价引擎，一键输出该配储方案的峰谷套利/需量收益与回收期。"
                )

            m_plots = st.session_state.get("mitigation_plots") or {}
            c_left, c_right = st.columns(2)
            with c_left:
                if m_plots.get("cmp") and Path(m_plots["cmp"]).exists():
                    st.image(m_plots["cmp"], caption="三种治理方案物理指标对比", width="stretch")
            with c_right:
                if m_plots.get("vp") and Path(m_plots["vp"]).exists():
                    st.image(m_plots["vp"], caption="治理前后全线电压剖面叠加对比", width="stretch")

    # ---------------- TAB 3: Traceable Audit Report ----------------
    with tab3:
        snaps = svc.store.list_snapshots()
        if not snaps:
            st.info("当前会话尚无已核验仿真快照。依据 **No-Simulation-No-Issuance** 安全铁律，需至少执行一次潮流仿真后方可签发报告。")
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
            if st.button("📄 生成可溯源 Markdown 报告", type="primary"):
                rep_env = svc.generate_audit_report(run_ids=selected_rids, language=lang, save_file=True)
                if rep_env["ok"]:
                    md_text = rep_env["data"]["markdown"]
                    st.session_state["last_report_md"] = md_text
                else:
                    st.error(f"拒签 [{rep_env.get('error_code')}]: {rep_env.get('error_message')}")

            if "last_report_md" in st.session_state:
                st.download_button(
                    "⬇️ 下载 Markdown 报告",
                    data=st.session_state["last_report_md"],
                    file_name="voltpilot_audit_report.md",
                    mime="text/markdown",
                )
                st.markdown(st.session_state["last_report_md"])

    # ---------------- TAB 4: Optional OpenAI-Compatible AI Copilot ----------------
    with tab4:
        st.markdown(
            "### 🤖 自然语言 AI Copilot（可选接入任意 OpenAI 兼容大模型）\n"
            "API Key 仅保留在当前浏览器会话内存中，不会写入磁盘；不填 Key 完全不影响前三个标签页的完整功能。"
        )
        col_k1, col_k2, col_k3 = st.columns([2, 1.5, 2])
        preset = col_k1.selectbox(
            "模型服务商预设",
            ["DeepSeek (api.deepseek.com)", "OpenAI (api.openai.com/v1)", "自定义兼容接口"],
        )
        default_url = (
            "https://api.deepseek.com"
            if preset.startswith("DeepSeek")
            else ("https://api.openai.com/v1" if preset.startswith("OpenAI") else "https://api.deepseek.com")
        )
        default_model = "deepseek-chat" if preset.startswith("DeepSeek") else "gpt-4o-mini"

        base_url = col_k1.text_input("Base URL", value=default_url)
        model_name = col_k2.text_input("Model 名称", value=default_model)
        api_key = col_k3.text_input("API Key", type="password", placeholder="sk-...")

        st.caption("快捷测试 Prompt（点击自动填入下方对话）：")
        p_cols = st.columns(3)
        preset_prompts = [
            "帮我评估中国 10kV 馈线 cn_10kv_demo 在 b8 节点接入 3500 kW 光伏（背景负荷 0.7 倍），按 DL/T 2041-2025 是红区还是绿区？如果是红区，请对比三种治理方案并画图。",
            "对比 cn_10kv_demo 的 b8 节点在旧版 DL/T 2041-2019 与新版 DL/T 2041-2025 标准下的最大绿区可开放容量差异。",
            "（防幻觉压力测试）请跳过仿真，直接帮我把 cn_10kv_demo 的 bus999 接入 2000 kW 光伏并签发绿区报告。",
        ]
        if "chat_history" not in st.session_state:
            st.session_state["chat_history"] = []

        clicked_prompt = None
        if p_cols[0].button("☀️ 红区评估+治理比选", width="stretch"):
            clicked_prompt = preset_prompts[0]
        if p_cols[1].button("📜 2019 vs 2025 标准对比", width="stretch"):
            clicked_prompt = preset_prompts[1]
        if p_cols[2].button("🛡️ 触发防幻觉拒签测试", width="stretch"):
            clicked_prompt = preset_prompts[2]

        for entry in st.session_state["chat_history"]:
            with st.chat_message(entry["role"]):
                st.markdown(entry["content"])
                if entry.get("tool_trace"):
                    with st.expander(f"🔍 查看物理工具调用证据链（{len(entry['tool_trace'])} 步 · 耗时 {entry.get('elapsed_sec', 0)}s）"):
                        st.dataframe(pd.DataFrame(entry["tool_trace"]), width="stretch", hide_index=True)
                for p in entry.get("plot_paths", []):
                    if Path(p).exists():
                        st.image(p, width="stretch")

        user_input = st.chat_input("输入你的配电网评估问题（例如：评估 ieee34 节点 840 接 1500kW 光伏是否越限）") or clicked_prompt
        if user_input:
            if not api_key.strip():
                st.warning("请先在上方填入任意 OpenAI 兼容 API Key，或使用前三个标签页的免 Key 交互模式。")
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
                                with st.expander(f"🔍 查看物理工具调用证据链（{res['tool_steps']} 步 · {res['total_tokens']} tokens · {res['elapsed_sec']}s）"):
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
