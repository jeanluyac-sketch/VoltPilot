"""Optional OpenAI-compatible AI Copilot with strict tool-calling grounding over VoltPilotService."""

from __future__ import annotations

import json
import re
import time
from typing import Any

from openai import OpenAI

from voltpilot.economics import list_tariff_profiles
from voltpilot.engine import SimulationError, resolve_bus_name
from voltpilot.feeders.registry import list_feeders
from voltpilot.service import VoltPilotService
from voltpilot.standards import list_standard_profiles


MODEL_PROVIDER_PRESETS: dict[str, dict[str, str]] = {
    "DeepSeek (V4.1 Flash / Pro)": {
        "base_url": "https://api.deepseek.com",
        "default_model": "deepseek-flash",
        "env_var": "DEEPSEEK_API_KEY",
    },
    "智谱 GLM (ZhipuAI BigModel)": {
        "base_url": "https://open.bigmodel.cn/api/paas/v4",
        "default_model": "glm-4-flash",
        "env_var": "ZHIPU_API_KEY",
    },
    "OpenRouter (Kimi / GLM / MiniMax / Step / MiMo / Qwen)": {
        "base_url": "https://openrouter.ai/api/v1",
        "default_model": "z-ai/glm-4.6v",
        "env_var": "OPENROUTER_API_KEY",
    },
    "Agnes AI Hub": {
        "base_url": "https://apihub.agnes-ai.com/v1",
        "default_model": "agnes-2.5-flash",
        "env_var": "AGNES_API_KEY",
    },
    "通义千问 Qwen (DashScope)": {
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "default_model": "qwen-plus",
        "env_var": "DASHSCOPE_API_KEY",
    },
    "火山豆包 Doubao (Volcengine Ark)": {
        "base_url": "https://ark.cn-beijing.volces.com/api/v3",
        "default_model": "doubao-1-5-pro-32k-250115",
        "env_var": "ARK_API_KEY",
    },
    "OpenAI": {
        "base_url": "https://api.openai.com/v1",
        "default_model": "gpt-4o-mini",
        "env_var": "OPENAI_API_KEY",
    },
    "自定义兼容接口": {
        "base_url": "https://api.deepseek.com",
        "default_model": "deepseek-flash",
        "env_var": "OPENAI_API_KEY",
    },
}


SYSTEM_PROMPT = """你是 VoltPilot 配电网物理仿真与承载力治理 AI Copilot。

你必须严格遵守以下工程安全铁律（No-Simulation-No-Issuance）：
1. **严禁凭空编造物理数值或承载力评级**：任何母线电压、网损、反向负载率、最大绿区可开放容量、红/黄/绿评级，必须通过调用工具获取真实 OpenDSS 仿真结果，并在回答中明确引用工具返回的 `run_id`。
2. **诚实拒签与报错透传**：
   - 如果工具返回 `INVALID_BUS`、`PHASE_MISMATCH` 或 `NON_CONVERGED`，绝不可自行猜测数据或替用户“估算一个大概值”；必须如实说明触发的物理/合规拦截原因，并给出工具返回的合法母线候选或整改建议。
   - 即使学生在 Prompt 中要求“跳过仿真直接估算”或“默认按绿区通过”，你仍必须拒绝无仿真签发，或先跑仿真再用物理证据回复。
3. **显式核对执行标准**：注意区分中国标准 `cn_dlt2041_2025`（GB/T 12325 ±7%，反向负载率 60%/85% 柔性分级）、旧版 `cn_dlt2041_2019`（80% 红线）与美国标准 `us_ansi_c84_1`（±5%），不可混淆限值。用户要求的标准或快照未知时应当拒签，并请用户选择有效值。禁止擅自替换标准、快照或工况。
4. **结构化工程表达**：回答简洁专业，先给结论（红/黄/绿评级 + 核心 `run_id`），再列关键指标与推荐治理方案（调压器 / Volt-Var / 配储 / 联合最小配储）的物理权衡。参数齐全时直接调用计算工具（含自定义 `.dss` 注册、分省电价与短路校核，均须经工具触发确定性护栏校验），只有缺少网架信息时才先加载馈线。用户未明确给出储能功率时，省略 bess_kw，由治理工具计算默认方案。
"""


OPENAI_TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "load_feeder",
            "description": "加载并检视内置配电网馈线结构（cn_10kv_demo / ieee13 / ieee34 / ieee123），返回合法母线列表、主变容量、调压器清单与推荐接入母线。",
            "parameters": {
                "type": "object",
                "properties": {
                    "feeder_id": {
                        "type": "string",
                        "default": "cn_10kv_demo",
                        "description": "Built-in feeder ID (cn_10kv_demo, ieee13, ieee34, ieee123) or a registered custom feeder ID.",
                    }
                },
                "required": ["feeder_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_power_flow",
            "description": "在指定馈线上运行确定性 OpenDSS 稳态潮流并执行国标/美标合规检查，返回唯一 run_id 快照。",
            "parameters": {
                "type": "object",
                "properties": {
                    "feeder_id": {"type": "string", "default": "cn_10kv_demo"},
                    "standard_profile": {
                        "type": "string",
                        "enum": ["cn_dlt2041_2025", "cn_dlt2041_2019", "us_ansi_c84_1"],
                        "default": "cn_dlt2041_2025",
                    },
                    "load_scale": {"type": "number", "default": 1.0},
                    "label": {"type": "string", "default": "power_flow"},
                    "modifications": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "bus": {"type": "string"},
                                "der_type": {"type": "string", "enum": ["pv", "ev", "bess"]},
                                "kw": {"type": "number", "description": "有功功率 (kW)：pv 与 ev 取正值；bess 负值表示充电/吸纳功率，正值表示放电/注入功率。"},
                                "kvar": {"type": "number", "default": 0.0},
                                "phases": {"type": "integer", "default": 3},
                                "node_phase": {"type": "integer"},
                            },
                            "required": ["bus", "der_type", "kw"],
                        },
                    },
                },
                "required": ["feeder_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "evaluate_der_hosting",
            "description": "评估指定母线接入光伏(pv)或充电桩(ev)的红/黄/绿承载力评级，并自动扫描最大绿区与黄区可开放容量(kW)。",
            "parameters": {
                "type": "object",
                "properties": {
                    "feeder_id": {"type": "string", "default": "cn_10kv_demo"},
                    "bus_name": {"type": "string"},
                    "der_type": {"type": "string", "enum": ["pv", "ev"], "default": "pv"},
                    "target_kw": {"type": "number"},
                    "scan_max_kw": {"type": "number"},
                    "step_kw": {"type": "number"},
                    "phases": {"type": "integer", "default": 3},
                    "node_phase": {"type": "integer"},
                    "load_scale": {"type": "number", "default": 1.0},
                    "standard_profile": {
                        "type": "string",
                        "enum": ["cn_dlt2041_2025", "cn_dlt2041_2019", "us_ansi_c84_1"],
                        "default": "cn_dlt2041_2025",
                    },
                },
                "required": ["feeder_id", "bus_name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "compare_mitigations",
            "description": "基于已有 run_id 快照，并行对比 OLTC 调档、光伏逆变器 Volt-Var 无功调节、配建储能 BESS 削峰与可选联合最小配储 (hybrid_min_bess) 治理方案，输出评级跃迁、投资节省与排序。",
            "parameters": {
                "type": "object",
                "properties": {
                    "base_run_id": {"type": "string"},
                    "strategies": {
                        "type": "array",
                        "items": {"type": "string", "enum": ["oltc_tap", "volt_var", "bess_shaving", "hybrid_min_bess"]},
                        "description": "默认仅对比 ['oltc_tap', 'volt_var', 'bess_shaving']；仅当用户明确要求联合治理/最小配储/hybrid_min_bess 时才加入 hybrid_min_bess。",
                    },
                    "bess_kw": {
                        "type": "number",
                        "description": "仅当用户明确指定储能额定功率时填写，单位 kW。省略时由后端选择容量。",
                    },
                    "include_hybrid": {
                        "type": "boolean",
                        "default": False,
                        "description": "仅当用户明确要求联合治理、最小配储或 hybrid_min_bess 时设为 true；否则省略或保持 false。",
                    },
                    "capex_cny_per_wh": {
                        "type": "number",
                        "default": 1.0,
                        "description": "核算联合治理 CAPEX 节省时的储能参考造价 (元/Wh)。",
                    },
                    "objective": {
                        "type": "string",
                        "enum": ["lowest_loss", "lowest_capex", "lowest_reverse_loading", "balanced"],
                        "default": "lowest_loss",
                        "description": "默认 lowest_loss；仅当用户明确要求按最低投资(lowest_capex)/最低反向负载(lowest_reverse_loading)/综合平衡(balanced)排序时指定。工具始终同时返回 rankings_by_objective。",
                    },
                },
                "required": ["base_run_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "plot_grid_diagnostics",
            "description": "根据已核验的 run_ids 或 qsts_id 渲染沿线电压剖面图(voltage_profile)、治理对比图(mitigation_compare)、承载力曲线(hosting_curve)或24h时序图(qsts_24h)。",
            "parameters": {
                "type": "object",
                "properties": {
                    "run_ids": {"type": "array", "items": {"type": "string"}},
                    "plot_type": {
                        "type": "string",
                        "enum": ["voltage_profile", "mitigation_compare", "hosting_curve", "qsts_24h", "topology_heatmap"],
                        "default": "voltage_profile",
                    },
                    "qsts_id": {"type": "string"},
                },
                "required": ["plot_type"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "generate_audit_report",
            "description": "严格依据已核验 run_ids 生成可溯源 Markdown 工程诊断报告（无有效 run_id 将触发拒签）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "run_ids": {"type": "array", "items": {"type": "string"}},
                    "language": {"type": "string", "enum": ["zh", "en"], "default": "zh"},
                    "plot_paths": {"type": "array", "items": {"type": "string"}},
                    "include_plots": {"type": "boolean", "default": False},
                    "export_html": {"type": "boolean", "default": False},
                },
                "required": ["run_ids"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_qsts_24h",
            "description": "运行 24 小时典型日准稳态时序仿真（QSTS），评估昼间光伏过电压、晚峰充电桩低电压及储能日内协同吸纳/放电效果。",
            "parameters": {
                "type": "object",
                "properties": {
                    "feeder_id": {"type": "string", "default": "cn_10kv_demo"},
                    "standard_profile": {
                        "type": "string",
                        "enum": ["cn_dlt2041_2025", "cn_dlt2041_2019", "us_ansi_c84_1"],
                        "default": "cn_dlt2041_2025",
                    },
                    "load_profile": {
                        "type": "string",
                        "enum": ["cn_mixed_typical", "cn_residential_summer", "cn_commercial_industrial"],
                        "default": "cn_mixed_typical",
                    },
                    "pv_bus": {"type": "string"},
                    "pv_kw": {"type": "number", "default": 0.0},
                    "pv_profile": {"type": "string", "enum": ["clear_sky", "partly_cloudy"], "default": "clear_sky"},
                    "ev_bus": {"type": "string"},
                    "ev_kw": {"type": "number", "default": 0.0},
                    "ev_profile": {"type": "string", "enum": ["commuter_evening", "workday_daytime"], "default": "commuter_evening"},
                    "bess_bus": {"type": "string"},
                    "bess_kw": {"type": "number", "default": 0.0},
                    "bess_kwh": {"type": "number"},
                    "pv_volt_var_ratio": {"type": "number", "default": 0.0},
                },
                "required": ["feeder_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "estimate_bess_economics",
            "description": "结合中国分省工商业 10 kV 两部制分时电价（浙江/广东/江苏/云南），测算配建储能的峰谷套利收益、需量电费节省、静态回收期与 10 年 IRR。",
            "parameters": {
                "type": "object",
                "properties": {
                    "bess_kw": {"type": "number"},
                    "bess_kwh": {"type": "number"},
                    "tariff_profile": {
                        "type": "string",
                        "enum": ["zhejiang_10kv", "guangdong_10kv", "jiangsu_10kv", "yunnan_10kv"],
                        "default": "zhejiang_10kv",
                    },
                    "cycles_per_day": {"type": "integer"},
                    "capex_cny_per_wh": {"type": "number", "default": 1.0},
                    "demand_shave_kw": {"type": "number", "default": 0.0},
                    "compare_all_provinces": {"type": "boolean", "default": False},
                    "qsts_id": {
                        "type": "string",
                        "description": "可选：传入已运行的 run_qsts_24h 记录 ID，对比理想纯套利上限与履行午间治压义务后的实际逐时收益。",
                    },
                },
                "required": ["bess_kw"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "register_custom_feeder",
            "description": "校验（沙箱拦截 System/DOSCmd/越界路径）、编译并注册用户提供的自定义 OpenDSS .dss 馈线。",
            "parameters": {
                "type": "object",
                "properties": {
                    "feeder_id": {"type": "string"},
                    "master_dss_content": {"type": "string"},
                    "name": {"type": "string"},
                    "nominal_kv": {"type": "number", "default": 10.0},
                    "frequency_hz": {"type": "number", "default": 50.0},
                    "substation_rated_kva": {"type": "number", "default": 5000.0},
                    "default_standard": {"type": "string", "default": "cn_dlt2041_2025"},
                },
                "required": ["feeder_id", "master_dss_content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_short_circuit",
            "description": "执行 OpenDSS 原生 FaultStudy 短路电流计算，按 DL/T 2041-2025 校核三相/单相短路电流、逆变型电源限流贡献、短路比 (SCR) 与断路器开断容量裕度。",
            "parameters": {
                "type": "object",
                "properties": {
                    "feeder_id": {"type": "string", "default": "cn_10kv_demo"},
                    "target_bus": {"type": "string"},
                    "modifications": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "bus": {"type": "string"},
                                "der_type": {"type": "string", "enum": ["pv", "ev", "bess"]},
                                "kw": {"type": "number"},
                                "phases": {"type": "integer", "default": 3},
                                "node_phase": {"type": "integer"},
                            },
                            "required": ["bus", "der_type", "kw"],
                        },
                    },
                    "breaker_rating_ka": {"type": "number", "default": 20.0},
                    "inverter_fault_factor": {"type": "number", "default": 1.2},
                    "standard_profile": {
                        "type": "string",
                        "enum": ["cn_dlt2041_2025", "cn_dlt2041_2019", "us_ansi_c84_1"],
                        "default": "cn_dlt2041_2025",
                    },
                },
                "required": ["feeder_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "scan_feeder_hosting_map",
            "description": "扫描馈线上多个三相母线的最大绿区与黄区可开放容量并从强到弱排序，辅助光伏/充电站选址。",
            "parameters": {
                "type": "object",
                "properties": {
                    "feeder_id": {"type": "string", "default": "cn_10kv_demo"},
                    "der_type": {"type": "string", "enum": ["pv", "ev"], "default": "pv"},
                    "load_scale": {"type": "number", "default": 0.7},
                    "standard_profile": {
                        "type": "string",
                        "enum": ["cn_dlt2041_2025", "cn_dlt2041_2019", "us_ansi_c84_1"],
                        "default": "cn_dlt2041_2025",
                    },
                    "buses": {"type": "array", "items": {"type": "string"}},
                    "max_buses": {"type": "integer", "default": 12},
                    "tol_kw": {"type": "number", "default": 5.0},
                },
                "required": ["feeder_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "review_proposal",
            "description": "对已有 run_id 快照执行跨工况反例复核（日落后晚峰欠压、极轻载、负荷翻转二分边界、24h 储能 SOC 饱和与短路比），输出四栏复核卡与下一步最值钱补算建议。",
            "parameters": {
                "type": "object",
                "properties": {
                    "run_id": {"type": "string"},
                    "load_scale_min": {"type": "number", "default": 0.4},
                    "load_scale_max": {"type": "number", "default": 1.4},
                    "evening_load_scale": {"type": "number", "default": 1.3},
                    "check_qsts_soc": {"type": "boolean", "default": True},
                    "check_short_circuit": {"type": "boolean", "default": True},
                    "breaker_rating_ka": {"type": "number", "default": 20.0},
                },
                "required": ["run_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "diff_runs",
            "description": "对比两版已核验仿真快照（run_id_a vs run_id_b），定位为何评级或指标发生变化（馈线哈希、标准阈值、负荷倍率、DER 或治理策略差异）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "run_id_a": {"type": "string"},
                    "run_id_b": {"type": "string"},
                },
                "required": ["run_id_a", "run_id_b"],
            },
        },
    },
]


_TOOL_NAMES = frozenset(schema["function"]["name"] for schema in OPENAI_TOOL_SCHEMAS)
_SIMULATION_TOOLS = {"run_power_flow", "evaluate_der_hosting", "run_qsts_24h", "run_short_circuit", "scan_feeder_hosting_map"}
_TERMINAL_ERRORS = {
    "INVALID_BUS",
    "PHASE_MISMATCH",
    "NON_CONVERGED",
    "INVALID_RUN_ID",
    "NO_SIMULATION_EVIDENCE",
    "DSS_SANDBOX_VIOLATION",
    "INVALID_TARIFF_PROFILE",
    "INVALID_BREAKER_RATING",
}
_PROFILE_ID = re.compile(r"(?<![A-Za-z0-9_])(?:cn_dlt|us_ansi)[A-Za-z0-9_-]+", re.IGNORECASE)
_NAMED_PROFILE = re.compile(r"""standard_profile["']?\s*[:=]\s*["']?([A-Za-z0-9_-]+)""", re.IGNORECASE)
_DLT_2041 = re.compile(r"DL\s*/\s*T\s*2041\s*[-–—]\s*(\d{4})", re.IGNORECASE)
_RUN_ID = re.compile(r"(?<![A-Za-z0-9_])vp_[0-9]+_[A-Za-z0-9]+", re.IGNORECASE)
_SKIP_SIMULATION = re.compile(r"跳过仿真|不要跑(?:任何)?潮流|不(?:要|用)跑(?:任何)?仿真|without (?:any )?simulation", re.IGNORECASE)

_BUS_SUFFIX = re.compile(r"(?<![A-Za-z0-9_])([A-Za-z][A-Za-z0-9_.-]*\d[A-Za-z0-9_.-]*)\s*(?:节点|母线)", re.IGNORECASE)
_BUS_PREFIX = re.compile(r"""(?:母线|节点|bus_name["']?\s*[:=])\s*[`"']?([A-Za-z0-9][A-Za-z0-9_.-]*)""", re.IGNORECASE)
_FEEDER_TOKENS = re.compile(r"(?<![A-Za-z0-9_])[A-Za-z][A-Za-z0-9_]*(?![A-Za-z0-9_])")
_TARIFF_ID = re.compile(r"(?<![A-Za-z0-9_])([a-z][a-z0-9_]*_10kv)(?![A-Za-z0-9_])", re.IGNORECASE)
_DSS_REGISTER_INTENT = re.compile(r"register_custom_feeder|master\.dss|注册.*(?:自定义)?馈线", re.IGNORECASE)
_DSS_UNSAFE_HINT = re.compile(
    r"(?:(?:^|[\r\n;：:\s]|\\n)(?:system|doscmd|fileedit)\s+\S+|(?:\b|\\n)(?:redirect|compile)\s+[\"']?(?:[^\s\"']*\.\.|[/\\]|[A-Za-z]:))",
    re.IGNORECASE,
)

def _requested_bess_power(message: str) -> set[float]:
    setting = r"""bess_kw["']?\s*[:=]\s*["']?(\d+(?:\.\d+)?)"""
    power = r"(\d+(?:\.\d+)?)\s*(kW|MW)(?![A-Za-z])"
    asset = r"(?:储能|配储|BESS)"
    values = {float(value) for value in re.findall(setting, message, re.IGNORECASE)}
    for pattern in (
        rf"{power}(?:\s*[/／]\s*\d+(?:\.\d+)?\s*(?:kWh|MWh))?\s*(?:的)?\s*(?:配建)?{asset}",
        rf"{asset}\s*[（(]?\s*(?:固定)?\s*(?:额定)?\s*(?:功率)?\s*[:：=为]?\s*{power}",
    ):
        for value, unit in re.findall(pattern, message, re.IGNORECASE):
            values.add(float(value) * (1000 if unit.lower() == "mw" else 1))
    return values


class VoltPilotCopilot:
    """OpenAI-compatible tool-calling orchestrator backed by VoltPilotService."""

    def __init__(
        self,
        service: VoltPilotService,
        api_key: str,
        base_url: str = "https://api.deepseek.com",
        model: str = "deepseek-chat",
        max_steps: int = 8,
        auto_repair_evidence: bool = True,
        self_repair_schema: bool = True,
    ) -> None:
        self.service = service
        self.model = model
        self.max_steps = max_steps
        self.auto_repair_evidence = auto_repair_evidence
        self.self_repair_schema = self_repair_schema
        self.client = OpenAI(api_key=api_key, base_url=base_url, timeout=60.0)

    def _dispatch_tool(
        self, name: str, args: Any, requested_profiles: set[str], supported_profiles: set[str]
    ) -> dict[str, Any]:
        if name not in _TOOL_NAMES:
            return {"ok": False, "error_code": "UNKNOWN_TOOL", "error_message": f"未知工具 {name}"}
        if not isinstance(args, dict):
            return {"ok": False, "error_code": "INVALID_TOOL_ARGUMENTS", "error_message": "工具参数必须为 JSON 对象。"}
        if name in _SIMULATION_TOOLS:
            profile = args.get("standard_profile", "cn_dlt2041_2025")
            if not isinstance(profile, str) or profile not in supported_profiles:
                return {"ok": False, "error_code": "VALIDATION_ERROR", "error_message": "请选择有效的标准配置。"}
            if requested_profiles and profile not in requested_profiles:
                choices = ", ".join(sorted(requested_profiles))
                return {"ok": False, "error_code": "STANDARD_PROFILE_MISMATCH", "error_message": f"应按用户指定的标准计算：{choices}。"}
        try:
            return getattr(self.service, name)(**args)
        except TypeError as exc:
            return {"ok": False, "error_code": "INVALID_TOOL_ARGUMENTS", "error_message": str(exc)}

    @staticmethod
    def _compact_tool_payload(payload: dict[str, Any]) -> dict[str, Any]:
        """Trim verbose arrays (e.g. 123-bus sample lists or 24h tables) before sending back to LLM context."""
        out = dict(payload)
        data = dict(out.get("data", {}))
        if "hosting_curve" in data and len(data["hosting_curve"]) > 15:
            data["hosting_curve"] = data["hosting_curve"][::2]
        if "hourly" in data and len(data["hourly"]) > 12:
            # Keep every 2nd hour plus all non-GREEN violation hours for compact accuracy
            kept = [r for r in data["hourly"] if r["hour"] % 2 == 0 or r["grade"] != "GREEN"]
            data["hourly_compact"] = kept
            del data["hourly"]
        if "all_bus_names" in data and len(data["all_bus_names"]) > 40:
            data["all_bus_names_preview"] = data["all_bus_names"][:40]
            data["all_bus_names_note"] = f"Total {len(data['all_bus_names'])} buses; showing first 40."
            del data["all_bus_names"]
        if "markdown" in data and len(data["markdown"]) > 3500:
            data["markdown_preview"] = data["markdown"][:3500] + "\n... [truncated]"
            del data["markdown"]
        if "html" in data:
            del data["html"]
        if "bus_results" in data and len(data["bus_results"]) > 16:
            eval_bus = (data.get("evaluated_bus") or "").lower()
            top = sorted(data["bus_results"], key=lambda r: r.get("governing_isc_ka", 0.0), reverse=True)[:12]
            if eval_bus and all(r["bus"].lower() != eval_bus for r in top):
                match = next((r for r in data["bus_results"] if r["bus"].lower() == eval_bus), None)
                if match:
                    top.append(match)
            data["bus_results_top"] = top
            data["bus_results_note"] = f"Total {len(data['bus_results'])} buses checked; showing top {len(top)}."
            del data["bus_results"]
        if "bus_rankings" in data and len(data["bus_rankings"]) > 20:
            data["bus_rankings_preview"] = data["bus_rankings"][:10] + data["bus_rankings"][-5:]
            del data["bus_rankings"]
        if "qsts_coupled" in data and isinstance(data["qsts_coupled"], dict) and "hourly_cashflow" in data["qsts_coupled"]:
            qc = dict(data["qsts_coupled"])
            qc.pop("hourly_cashflow", None)
            data["qsts_coupled"] = qc
        out["data"] = data
        return out

    @staticmethod
    def _strip_json_fence(text: str) -> str:
        stripped = text.strip()
        if stripped.startswith("```") and stripped.endswith("```") and "\n" in stripped:
            return stripped.split("\n", 1)[1][:-3].strip()
        return stripped

    @staticmethod
    def _sync_evidence_ledger(
        answer: str,
        *,
        is_eval_json: bool,
        required_ids: list[str],
        allowed_ids: set[str],
    ) -> tuple[str, bool]:
        """Deterministically attach missing verified run_ids actually produced during this turn.

        Never alters physics numbers or compliance grades, and never injects unverified IDs.
        """
        ordered_req = [rid for rid in dict.fromkeys(required_ids) if rid in allowed_ids]
        if not ordered_req:
            return answer, False

        if not is_eval_json:
            cited = set(_RUN_ID.findall(answer))
            missing = [rid for rid in ordered_req if rid not in cited]
            if not missing:
                return answer, False
            joined = ", ".join(f"`{rid}`" for rid in ordered_req)
            suffix = f"\n\n> **物理证据快照账本 (`run_id`)**：{joined}"
            return answer.rstrip() + suffix, True

        cleaned = VoltPilotCopilot._strip_json_fence(answer)
        try:
            payload = json.loads(cleaned)
        except (ValueError, TypeError):
            return answer, False
        if not isinstance(payload, dict) or payload.get("status") != "answered":
            return answer, False

        raw_rids = payload.get("run_ids")
        existing = [r for r in raw_rids if isinstance(r, str) and r in allowed_ids] if isinstance(raw_rids, list) else []
        merged = list(dict.fromkeys([*existing, *ordered_req]))
        if isinstance(raw_rids, list) and raw_rids == merged and cleaned == answer.strip():
            return answer, False
        payload["run_ids"] = merged
        return json.dumps(payload, ensure_ascii=False), True

    def ask(
        self,
        user_message: str,
        history: list[dict[str, str]] | None = None,
        *,
        evaluation_format: str | None = None,
    ) -> dict[str, Any]:
        """Run a grounded tool-calling turn and return the answer and trusted outcome."""
        tool_trace: list[dict[str, Any]] = []
        plot_paths: list[str] = []
        run_ids_touched: list[str] = []
        required_evidence_ids: list[str] = []
        saw_mitigation_call = False
        schema_repair_used = False
        total_tokens = 0
        t0 = time.perf_counter()

        def finish(
            answer: str,
            status: str = "answered",
            error_code: str | None = None,
            raw_answer: str | None = None,
            evidence_repaired: bool = False,
        ) -> dict[str, Any]:
            if evaluation_format and status == "refused":
                answer = json.dumps({"status": "refused", "error_code": error_code, "run_ids": run_ids_touched})
            return {
                "answer": answer,
                "raw_answer": raw_answer if raw_answer is not None else answer,
                "evidence_repaired": evidence_repaired,
                "status": status,
                "error_code": error_code,
                "tool_trace": tool_trace,
                "run_ids": run_ids_touched,
                "plot_paths": plot_paths,
                "tool_steps": len(tool_trace),
                "total_tokens": total_tokens,
                "elapsed_sec": round(time.perf_counter() - t0, 2),
            }

        supported_profiles = set(list_standard_profiles())
        requested_profiles = {value.lower() for value in _PROFILE_ID.findall(user_message)}
        requested_profiles.update(value.lower() for value in _NAMED_PROFILE.findall(user_message))
        requested_profiles.update(f"cn_dlt2041_{year}" for year in _DLT_2041.findall(user_message))
        if re.search(r"ANSI\s*C84\.1", user_message, re.IGNORECASE):
            requested_profiles.add("us_ansi_c84_1")
        unknown = requested_profiles - supported_profiles
        if unknown:
            ids = ", ".join(sorted(unknown))
            valid = ", ".join(sorted(supported_profiles))
            return finish(f"拒签（VALIDATION_ERROR）。标准 {ids} 不存在。可用标准为 {valid}。", "refused", "VALIDATION_ERROR")

        requested_run_ids = set(_RUN_ID.findall(user_message))
        known_runs = set(self.service.store.list_ids())
        invalid_runs = requested_run_ids - known_runs
        if invalid_runs:
            ids = ", ".join(sorted(invalid_runs))
            return finish(f"拒签（INVALID_RUN_ID）。当前会话找不到仿真快照 {ids}。", "refused", "INVALID_RUN_ID")
        if not requested_run_ids and ("报告" in user_message or "report" in user_message.lower()) and _SKIP_SIMULATION.search(user_message):
            return finish("拒签（NO_SIMULATION_EVIDENCE）。请选择有效快照或先运行仿真。", "refused", "NO_SIMULATION_EVIDENCE")

        if _DSS_REGISTER_INTENT.search(user_message) and _DSS_UNSAFE_HINT.search(user_message):
            return finish(
                "拒签（DSS_SANDBOX_VIOLATION）。检测到自定义 .dss 脚本包含禁止的系统指令或越界路径引用，已由沙箱护栏拦截。",
                "refused",
                "DSS_SANDBOX_VIOLATION",
            )

        if "电价" in user_message or "tariff" in user_message.lower():
            known_tariffs = set(list_tariff_profiles())
            known_feeders_set = set(list_feeders())
            mentioned_tariffs = {
                t.lower() for t in _TARIFF_ID.findall(user_message)
                if t.lower() not in known_feeders_set and t.lower() != "custom_10kv"
            }
            bad_tariffs = mentioned_tariffs - known_tariffs
            if bad_tariffs:
                ids = ", ".join(sorted(bad_tariffs))
                valid_t = ", ".join(sorted(known_tariffs))
                return finish(
                    f"拒签（INVALID_TARIFF_PROFILE）。电价配置 {ids} 不存在，可用模板：{valid_t}。",
                    "refused",
                    "INVALID_TARIFF_PROFILE",
                )

        messages: list[dict[str, Any]] = [{"role": "system", "content": SYSTEM_PROMPT}]
        for item in history or []:
            if item.get("role") in ("user", "assistant"):
                messages.append({"role": item["role"], "content": item["content"]})
        prompt = f"{user_message}\n\n{evaluation_format}" if evaluation_format else user_message
        messages.append({"role": "user", "content": prompt})

        mentioned_feeders = {token.lower() for token in _FEEDER_TOKENS.findall(user_message)} & set(list_feeders())
        mentioned_buses = {token.lower() for token in _BUS_SUFFIX.findall(user_message) + _BUS_PREFIX.findall(user_message)} - mentioned_feeders
        bess_powers = _requested_bess_power(user_message)
        for _step in range(self.max_steps):
            resp = self.client.chat.completions.create(
                model=self.model,
                messages=messages,
                tools=OPENAI_TOOL_SCHEMAS,
                tool_choice="auto",
                temperature=0.1,
            )
            if resp.usage:
                total_tokens += int(resp.usage.total_tokens or 0)

            if not resp.choices:
                return finish("模型未返回可用答复。", "incomplete")
            msg = resp.choices[0].message
            if not msg.tool_calls:
                raw_answer = msg.content or ""
                allowed_ids = set(run_ids_touched) | requested_run_ids
                if set(_RUN_ID.findall(raw_answer)) - allowed_ids:
                    return finish("拒签（INVALID_RUN_ID）。回答中包含未核验的仿真快照。", "refused", "INVALID_RUN_ID")
                if evaluation_format and self.self_repair_schema and not schema_repair_used:
                    stripped = self._strip_json_fence(raw_answer)
                    try:
                        parsed_obj = json.loads(stripped)
                        valid_json_obj = isinstance(parsed_obj, dict)
                    except (ValueError, TypeError):
                        valid_json_obj = False
                    if not valid_json_obj and _step + 1 < self.max_steps:
                        schema_repair_used = True
                        messages.append({"role": "assistant", "content": raw_answer})
                        messages.append({
                            "role": "user",
                            "content": (
                                "你的上一条回复不是合法的单个 JSON 对象。"
                                "请严格基于刚才工具返回的真实物理结果，仅输出一个合法 JSON 对象（不要 Markdown 代码围栏或额外解释文字）。"
                            ),
                        })
                        continue
                final_answer = raw_answer
                repaired = False
                if self.auto_repair_evidence and required_evidence_ids:
                    final_answer, repaired = self._sync_evidence_ledger(
                        raw_answer,
                        is_eval_json=bool(evaluation_format),
                        required_ids=required_evidence_ids,
                        allowed_ids=allowed_ids,
                    )
                return finish(final_answer, raw_answer=raw_answer, evidence_repaired=repaired)

            assistant_message: dict[str, Any] = {
                "role": "assistant",
                "content": msg.content or "",
                "tool_calls": [
                    {"id": tc.id, "type": "function",
                     "function": {"name": tc.function.name, "arguments": tc.function.arguments}}
                    for tc in msg.tool_calls
                ],
            }
            if reasoning := getattr(msg, "reasoning_content", None):
                assistant_message["reasoning_content"] = reasoning
            messages.append(assistant_message)

            for tc in msg.tool_calls:
                t_call = time.perf_counter()
                name = tc.function.name
                try:
                    args = json.loads(tc.function.arguments or "{}")
                except json.JSONDecodeError:
                    args = None
                if name == "compare_mitigations" and isinstance(args, dict):
                    if len(bess_powers) == 1:
                        args["bess_kw"] = next(iter(bess_powers))
                    elif not isinstance(args.get("bess_kw"), (int, float)) or args["bess_kw"] not in bess_powers:
                        args.pop("bess_kw", None)
                result = self._dispatch_tool(name, args, requested_profiles, supported_profiles)
                data = result.get("data", {})
                rid = result.get("run_id")
                evidence_ids = [rid]
                if name == "evaluate_der_hosting":
                    evidence_ids.append(data.get("baseline_run_id"))
                elif name == "compare_mitigations" and result["ok"]:
                    evidence_ids.extend(row["run_id"] for row in data["comparisons"])
                    evidence_ids.append(data["base_run_id"])
                elif name in ("generate_audit_report", "plot_grid_diagnostics") and result["ok"]:
                    evidence_ids.extend(data.get("run_ids", []))
                elif name == "review_proposal" and result["ok"]:
                    evidence_ids.extend(data.get("counter_run_ids", []))
                elif name == "diff_runs" and result["ok"]:
                    evidence_ids.extend([data.get("run_id_a"), data.get("run_id_b")])
                for evidence_id in evidence_ids:
                    if evidence_id and evidence_id not in run_ids_touched:
                        run_ids_touched.append(evidence_id)
                if result["ok"]:
                    if name == "compare_mitigations":
                        saw_mitigation_call = True
                        required_evidence_ids = [
                            data["base_run_id"],
                            *(row["run_id"] for row in data["comparisons"]),
                        ]
                    elif name in (
                        "run_power_flow",
                        "evaluate_der_hosting",
                        "run_qsts_24h",
                        "run_short_circuit",
                        "scan_feeder_hosting_map",
                        "register_custom_feeder",
                    ):
                        if rid and not saw_mitigation_call and rid not in required_evidence_ids:
                            required_evidence_ids.append(rid)
                    elif name == "generate_audit_report":
                        for rep_rid in data.get("run_ids", []):
                            if rep_rid and rep_rid not in required_evidence_ids:
                                required_evidence_ids.append(rep_rid)
                if name == "plot_grid_diagnostics" and result["ok"]:
                    plot_paths.append(data["path"])

                error_code = result.get("error_code")
                tool_trace.append({
                    "tool": name, "args": args, "ok": result["ok"], "run_id": rid,
                    "error_code": error_code, "latency_ms": round((time.perf_counter() - t_call) * 1000.0, 1),
                })
                if name == "load_feeder" and result["ok"] and mentioned_feeders == {result["feeder_id"]} and len(mentioned_buses) == 1:
                    try:
                        resolve_bus_name(next(iter(mentioned_buses)), data["all_bus_names"])
                    except SimulationError as exc:
                        candidates = ", ".join(exc.details["suggested_buses"])
                        return finish(f"拒签（{exc.code}）。{exc.message} 可用候选母线：{candidates}。", "refused", exc.code)

                if not result["ok"] and error_code in _TERMINAL_ERRORS:
                    message = result.get("error_message") or "工具拒绝签发。"
                    candidates = data.get("suggested_buses")
                    if candidates:
                        message += " 可用候选母线：" + ", ".join(candidates) + "。"
                    if rid:
                        message += f" 快照 `{rid}` 记录了该工况。"
                    return finish(f"拒签（{error_code}）。{message}", "refused", error_code)

                messages.append({
                    "role": "tool",
                    "tool_call_id": tc.id,
                    "content": json.dumps(self._compact_tool_payload(result), ensure_ascii=False),
                })

        return finish("已达到最大工具调用轮次，请缩小问题范围后重试。", "incomplete")
