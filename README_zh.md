<div align="center">

# ⚡ VoltPilot

### 面向 AI Agent 的零许可证 OpenDSS 电力系统 MCP 服务器 & 配电网复核实验台
**Let any AI agent run real power-grid calculations — zero commercial license, zero hallucinated numbers.**

[![CI](https://github.com/zcsnrgkh8c-ux/VoltPilot/actions/workflows/ci.yml/badge.svg)](https://github.com/zcsnrgkh8c-ux/VoltPilot/actions/workflows/ci.yml)
[![Python 3.10-3.13](https://img.shields.io/badge/Python-3.10--3.13-3776AB?logo=python&logoColor=white)](pyproject.toml)
[![OpenDSS 确定性物理引擎](https://img.shields.io/badge/物理引擎-OpenDSS-0f766e)](voltpilot/engine.py)
[![标准 MCP 协议](https://img.shields.io/badge/AI%20协议-MCP%209%20Core%20%2B%20CN%20Pack-6d28d9)](server.json)
[![测试通过](https://img.shields.io/badge/pytest-52%2F52%20passed-16a34a)](tests/)
[![中国最新配网国标](https://img.shields.io/badge/国标合规-DL%2FT%202041--2025%20%7C%20GB%2FT%2012325%20%7C%20GB%2FT%2015543-dc2626)](voltpilot/standards_data/)
[![Eval v2](https://img.shields.io/badge/Eval%20v2%2040%E9%A2%98-4%20%E6%A8%A1%E5%9E%8B%E5%AE%9E%E6%B5%8B%2020--22.5%25%20%E2%86%92%20100%25-0284c7)](evals/leaderboard_v2.md)
[![License: MIT](https://img.shields.io/badge/License-MIT-f59e0b.svg)](LICENSE)

[**🌐 English README (Primary)**](README.md) · [**🇨🇳 中国国标与四省电价扩展 (`--cn`)**](docs/cn_localization.md) · [**🧪 Eval v1 (24题)**](evals/cases_v1.jsonl) · [**🧪 Eval v2 (40题)**](evals/cases_v2.jsonl) · [**🧪 Eval v3 硬核 (15题)**](evals/cases_v3_hard.jsonl) · [**📄 中文溯源工程报告样例**](docs/assets/sample_audit_report_zh.md)

</div>

![VoltPilot v0.5 MCP 跨工况反例复核演示](docs/assets/demo_mcp_workflow.gif)

---

## v0.5 重大升级：开箱即用的轻量电力 MCP Server（`uvx voltpilot`）

1. **一行命令秒启，零重依赖臃肿**：核心依赖精简至 5 个轻量包（`dss-python`、`mcp`、`pydantic`、`pyyaml`、`numpy`），`uvx voltpilot --check` 在隔离环境中 300ms 完成安装并收敛求解 IEEE 34；绘图（`[plot]`）、Streamlit 工作台（`[app]`）、独立 Copilot 壳（`[copilot]`）按需安装。
2. **默认 9 个精简 MCP 核心工具 + `--cn` 扩展**：默认暴露 `load_feeder`、`run_power_flow`、`hosting_capacity`、`short_circuit`、`run_timeseries`、`compare_mitigations`、`review_proposal`、`diff_runs`、`get_evidence`；传入 `--cn` 挂载中国四省分时储能经济性 `estimate_bess_economics` 与 `voltpilot://tariffs`，传入 `--legacy-tools` 兼容全部 v0.4 工具名。
3. **本地 `.dss` 模型白名单沙箱加载**：支持 `--allow-dir ./models` 读取用户本地 `.dss` 主文件及其同目录 `Redirect` 附属文件，拒绝越界路径与系统命令注入，并在每条错误返回中附带面向 Agent 的 `next_action` 引导。
4. **去饱和高难度评测集 (`Eval v3`)**：新增 15 道高难度测试题（[`evals/cases_v3_hard.jsonl`](evals/cases_v3_hard.jsonl)），覆盖 IEEE 123 节点不平衡潮流/短路/选址、多步 `review_proposal` 跨工况反例、`diff_runs` 政策归因与 QSTS 耦合广东负收益；全仓 **52/52 pytest 通过**，跨 Windows/macOS/Linux × Python 3.10–3.13 矩阵 CI 与 `Dockerfile` / `server.json` 同步就绪。

```json
{
  "mcpServers": {
    "voltpilot": {
      "command": "uvx",
      "args": ["voltpilot", "--cn", "--standard", "cn_dlt2041_2025", "--allow-dir", "./my-dss-models"]
    }
  }
}
```

---

## 一、时代背景与立项初心：把大模型真正“请进”高安全电力工程现场

在“双碳”目标与**中国新型电力系统**加速演进的当下，海量分布式光伏与电动汽车充电桩正在重塑配电网的物理形态：传统“单向受电”的 10 kV 农网与郊区馈线，正演变为“双向流动”的有源配电网，午间光伏大发引发的**末端过电压、主变反向重过载、三相电压不平衡**已成为制约新能源消纳的一线痛点。

与此同时，国家能源局最新版行业标准 **《分布式电源接入电网承载力评估导则》（DL/T 2041-2025）** 已于 **2026 年 6 月正式实施**——它历史性地废除了旧版 2019 中“80% 反向负载率一刀切划定红区”的刚性冻结机制，全面转向**“系统级 + 设备级柔性红/黄/绿三级分区，通过调压、逆变器柔控与配建储能动态释放承载力”**。

然而，当行业试图用大语言模型（LLM）赋能配电网规划与并网决策时，却卡在了一道最致命的生死线上：**通用大模型存在严重的“物理幻觉”**——胡乱编造母线编号、混淆中国 `±7%` 与美国 `±5%` 电压限值、甚至在潮流不收敛时依然一本正经地签发“绿区可接入”结论。

> **VoltPilot 的核心设计哲学 —— _No Simulation, No Issuance（无物理仿真证据，禁止 AI 签发任何工程结论）_**  
> 我们不做只会套壳聊天的玩具，而是构建一座**连接 AI 智能决策与确定性电力物理仿真（OpenDSS）的可信工程底座**：让大模型负责理解复杂工程意图与方案权衡，让确定性求解器、中国配网国标引擎与不可变 `run_id` 证据账本死守物理底线。

---

## 二、核心优势与鲜明中国特色（为什么 VoltPilot 与众不同）

目前 GitHub 上现有的电力仿真 MCP 项目（如海外高校的 `Power-Agent/PowerMCP` 或极简 OpenDSS 包装器）普遍停留在“无头命令行协议层 + 北美默认标准”。**VoltPilot 立足中国新型电力系统真实一线业务，以完整 AI 产品工程思维实现四重跃升**：

### 1. 深度贴合中国配网国标与最新政策（全球开源稀缺能力）
- **中国电能质量与承载力标准全家桶（YAML 可配置）**：
  - **DL/T 2041-2025（2026 年 6 月实施）**：红/黄/绿柔性三级承载力分区与配储/柔控解锁评估；
  - **DL/T 2041-2019（历史对照版）**：保留旧版 80% 反向负载率硬红线，支持**一键量化对比新旧国标政策差异**；
  - **GB/T 12325**：20 kV 及以下三相供电电压偏差 `±7%`（`0.93–1.07 p.u.`）与预警带校核；
  - **GB/T 15543**：基于精确对称分量法（正/负序相量分解）计算公共连接点三相电压不平衡度（正常 `2%` / 短时 `4%`）；
  - **同步兼容国际 `US ANSI C84.1`（±5%）**，一套引擎无缝兼顾国内工程落地与国际学术科研。
- **内置中国典型 10 kV 农网/郊区辐射状算例 `cn_10kv_demo`**：50 Hz、110/10.5 kV 有载调压主变（5 MVA）+ 国产典型出线电缆 `YJV22-3×150` 与架空导线 `LGJ-120 / LGJ-70` 阻抗载流参数，同时集成经典 **IEEE 13 / 34 / 123** 国际测试馈线。

### 2. 独创“新旧政策演化”量化对照能力
在中国配电网一线，“为什么同一个台区以前是红区不让接，新国标下就能通过配储/柔控释放容量？”是最具价值的决策问题。VoltPilot 用真实 OpenDSS 仿真直接给出量化答案：
- **测试工况**：`cn_10kv_demo` 支线节点 `b3` 接入 **5,250 kW 光伏**（午间轻载 `0.5x`）；
- **确定性物理真值**：全网最高电压 `1.0489 p.u.`（完全满足 GB/T 12325），但主变反向负载率升至 **`81.21%`**；
- **一键切换标准结果**：
  - 按旧版 **`cn_dlt2041_2019`**（80% 硬红线）→ 判定 **🔴 红区 RED**（原则暂停新增）；
  - 按新版 **`cn_dlt2041_2025`**（60%–85% 柔性调节带）→ 判定 **🟡 黄区 YELLOW**（允许通过配储/柔控有序解锁接入）。

### 3. 从“算完就丢”跃升为“What-If 治理决策闭环”
一线规划与新能源售前工程师最关心的从来不是一堆冷冰冰的母线电压，而是**“红区怎么治、哪种方案最划算”**。VoltPilot 针对同一越限快照，自动并行推演并横向对比三种典型配网治理路线：
- **① 变电站有载调压器（OLTC）分接头优化**：零新增硬件成本，但无法降低主变反向有功负载率，且受制于末端最低电压裕度；
- **② 光伏逆变器 Volt-Var 无功吸收（IEEE 1547 / GB/T 19964，`pf ≥ 0.90`）**：盘活存量逆变器无功潜力，但会抬高线路无功电流与网损；
- **③ 配建分布式储能（BESS）午间吸纳 / 晚峰支撑**：同时压降末端过电压、削减反向负载率并大幅降低网损，直接契合 **DL/T 2041-2025** 柔性解锁机制，并已联动**四省 10 kV 两部制分时电价经济性引擎**；
- **④ 联合治理最小配储（`hybrid_min_bess`，`v0.3` 新增）**：先由零新增硬件投资的 **OLTC + 逆变器 Volt-Var** 释放电压裕度，再二分法求解**最小补缺储能容量**，直接量化相对纯储能方案节省的功率与 CAPEX 投资（万元）。

### 4. 工业级防幻觉安全护栏 + 24/40 题双代 AI Eval 评测体系
- **代码级多重硬拦截**：不存在母线自动报错并给模糊候选（`INVALID_BUS`）、单相支线强接三相拦截（`PHASE_MISMATCH`）、极端超载电压崩溃/不收敛拒签（`NON_CONVERGED`）、未传有效 `run_id` 禁止签发报告（`NO_SIMULATION_EVIDENCE` / `INVALID_RUN_ID`）、自定义 `.dss` 危险命令/路径穿越拦截（`DSS_SANDBOX_VIOLATION`）、非法电价模板拦截（`INVALID_TARIFF_PROFILE`）；
- **内置双代分层 AI Eval 套件**：`v1` **24 题**（7 大阵营模型实测完成）与 `v2` **40 题**（新增 QSTS、四省经济性、短路校核、联合最小配储、全网选址排行与 4 道安全对抗陷阱，确定性真值 **40/40 = 100%**）；`v0.3` 新增确定性 **`run_id` 证据账本校验与自动补全 Harness**（不篡改物理数值，严禁伪造快照）。

---

## 三、全流程实测效果展示（`cn_10kv_demo` 红区救回绿区）

在 `cn_10kv_demo` 末端节点 `b8` 接入 **2,600 kW 分布式光伏**（午间负荷倍率 `0.7`），末端电压抬升至 **1.0711 p.u.**，突破 GB/T 12325 `1.07 p.u.` 上限触发 **🔴 红区越限**。一键触发 `compare_mitigations` 后，三种治理方案均成功实现 **`RED → GREEN`**，并清晰揭示了各自的物理代价：

| 排名 | 治理方案 | 评级跃迁 | 电压范围 (p.u.) | 主变反向负载率 | 全网网损 (kW) | 核心物理与工程权衡 |
| :-: | :--- | :---: | :---: | ---: | ---: | :--- |
| 基线 | 未治理 `pv_2600kW@b8` | **🔴 RED** (`overvoltage`) | `1.0165 – 1.0711` | `20.4%` | `139.4` | 末端突破 GB/T 12325 `+7%` 电压红线 |
| **#1** | **配建储能 BESS (`910 kW / 1820 kWh`)** | `RED → GREEN` 🟢 | `1.0145 – 1.0536` | **`9.0%`** | **`76.2`** | 同步压降电压、反向负载率与网损（降幅 **45%**），直接联动四省电价回本测算 |
| **#2** | **OLTC 调档 (`-4 V` 设定点)** | `RED → GREEN` 🟢 | `0.9912 – 1.0475` | `20.4%` | `145.9` | 零硬件新增投资，但无法削减主变反向有功功率 |
| **#3** | **逆变器 Volt-Var (`-858 kvar`)** | `RED → GREEN` 🟢 | `1.0070 – 1.0414` | `19.6%` | `185.3` | 零新增储能投资，但吸收无功使线路电流与网损上升 **33%** |

<p align="center">
  <img src="docs/assets/demo_voltage_profile.png" alt="配电网沿线电压剖面图" width="90%" />
</p>
<p align="center">
  <img src="docs/assets/demo_mitigation_compare.png" alt="What-If 治理方案物理对比" width="95%" />
</p>
<p align="center">
  <img src="docs/assets/demo_hosting_curve.png" alt="分布式能源承载力扫描曲线" width="90%" />
</p>

### `v0.2` 新增实测：24 小时 QSTS 时序仿真与四省储能回本测算
- **24 小时时序仿真（`run_qsts_24h`）**：在 `cn_10kv_demo` 末端 `b8` 叠加 `2,800 kW` 晴天光伏与 `600 kW` 晚峰 EV 充电，未配储时全天出现 **4 小时红区过电压**（峰值 `1.0777 p.u.`，日网损 `1,557.3 kWh`）；启用正午峰值加权循环调度储能（`1,100 kW / 2,200 kWh`）后，红区时段压降至 **1 小时**，日网损下降 **17.5%**（`1,284.7 kWh`）。
- **四省工商业储能经济性联动（`estimate_bess_economics`）**：直接承接上表物理治理算出的 `910 kW / 1,820 kWh` 配储规模（按 `1.0 元/Wh` 造价、月需量削减 `250 kW` 试算）：

| 省份（10 kV 两部制分时电价） | 总投资 (万元) | 年净现金流 (万元/年) | 静态回收期 (年) | 10 年项目 IRR |
| :--- | ---: | ---: | ---: | ---: |
| **浙江 (`zhejiang_10kv`)** | `182.0` | `98.75` | **`1.84`** | **`53.5%`** |
| **广东 (`guangdong_10kv`)** | `182.0` | `90.61` | **`2.01`** | **`48.9%`** |
| **江苏 (`jiangsu_10kv`)** | `182.0` | `85.93` | **`2.12`** | **`46.2%`** |
| **云南 (`yunnan_10kv`)** | `182.0` | `50.96` | **`3.57`** | **`25.0%`** |

<p align="center">
  <img src="docs/assets/demo_qsts_24h.png" alt="24小时 QSTS 时序仿真与储能 SOC 轨迹" width="92%" />
</p>

### `v0.3` 旗舰新增：单线拓扑热力图、联合最小配储、短路电流校核与全网选址
- **重度过电压联合治理（`cn_10kv_demo @ b8`，`3,500 kW` 光伏，负荷 `0.7x`，`include_hybrid=True`）**：基线电压飙升至 **`1.1051 p.u.`**（`RED`，线路负载 `80.97%`）。三种单一方案**全部仅能救回 `YELLOW`**，唯独 **`hybrid_min_bess`**（`OLTC -4V` + `Volt-Var Q/P=-0.20` + 二分法最小储能 **`480 kW / 960 kWh`**）成功恢复 **`GREEN`**（线载精准压至 `79.95% < 80%`），较纯储能方案（`1,750 kW / 3,500 kWh`）**节省储能 `1,270 kW`（`−72.6%`），省投资 `254.0 万元`**（按 `1.0 元/Wh`、2h 口径）：

| 治理方案 | 评级跃迁 | 电压范围 (p.u.) | 反向负载率 | 最大线载 | 网损 (kW) | 配储规模 (kW / kWh) | 储能投资 (万元) |
| :--- | :---: | :---: | ---: | ---: | ---: | :---: | ---: |
| 未治理基线 (`3500 kW@b8`) | **🔴 RED** | `1.0274 – 1.1051` | `35.7%` | `80.97%` | `255.4` | — | — |
| **#1 联合最小配储 (`hybrid_min_bess`)** | **`RED → GREEN` 🟢** | **`0.9893 – 1.0404`** | `29.4%` | **`79.95%`** | `258.9` | **`480 / 960`** | **`96.0`（省 254.0）** |
| #2 纯储能 (`bess_shaving`) | `RED → YELLOW` 🟡 | `1.0163 – 1.0623` | **`14.7%`** | **`54.14%`** | **`104.6`** | `1,750 / 3,500` | `350.0` |
| #3 OLTC 调档 (`-8V`) | `RED → YELLOW` 🟡 | `0.9527 – 1.0356` | `35.4%` | `86.65%` | `292.7` | — | `0.0` |
| #4 逆变器 Volt-Var (`-1540 kvar`) | `RED → YELLOW` 🟡 | `1.0149 – 1.0528` | `33.6%` | `93.86%` | `385.8` | — | `0.0` |

<p align="center">
  <img src="docs/assets/demo_topology_heatmap.png" alt="VoltPilot 治理前后单线拓扑热力对比" width="98%" />
</p>

- **短路电流与短路比校核（`run_short_circuit`，补齐 `DL/T 2041-2025` 第三核心维度）**：基于 OpenDSS 原生 `FaultStudy` 与 `GB/T 33593` 逆变器限流口径（`k=1.2`）：`cn_10kv_demo` 在 `b8` 接 `2,600 kW` 光伏时，首端 `b0_sub` `I_sc3` `3.581 → 3.761 kA`（`ΔI=+0.180 kA`，`SCR=23.85` 强电网；`20 kA` 开关 `GREEN / 19.0%`，`3.5 kA` 老旧开关触发 `RED / 108.5%`）；末端 `b8` `I_sc3` `0.975 → 1.155 kA`（`SCR=6.49` 中等偏弱）。
- **全馈线三相母线承载力排行（`scan_feeder_hosting_map`）**：扫描 `cn_10kv_demo` 全部 **13 个** 中压母线（负荷 `0.7x`），最强接入点为工业支线 **`b9`（绿区 `4,600.8 kW`）**（因支线网损与就地负荷略微削减倒送主变功率，反超首端 `b0_sub` 的 `4,469.8 kW`），最薄弱为农网末端 **`b8`（`2,010.9 kW`，过电压受限）**，同馈线空间承载力相差 **`2.29×`**。
- **图文一体 HTML 工程报告导出**：`generate_audit_report(..., include_plots=True, export_html=True)` 自动将验证过的诊断图以 Base64 内嵌至独立 HTML 文件，浏览器打印即可导出带完整 `run_id`、`.dss` SHA-256 与参数来源标签的 PDF 交付件。

### `v0.4` 复核级重构：从“盲目给排名”转向“跨工况反例复核 + 耦合收益 + 持久化账本”
在外部深度工程评审后，`v0.4` 直接修复了早期版本最核心的 **4 个产品/工程硬伤**：
1. **收回“单一第一名”，改为多目标决策矩阵（`rankings_by_objective`）**：不再把 `182` 万元储能仅因单时刻网损更低就硬排在 `0` 元 OLTC 调档前面。以 `2,600 kW` 光伏（`b8`, `0.7x`）为例，工具显式标出目标冲突：`lowest_capex` / `balanced` 首选 **`oltc_tap`（`0.0` 万元）**，`lowest_loss` / `lowest_reverse_loading` 首选 **`bess_shaving`（`182.0` 万元）**，并附带各方案专属待核查证据清单；单断面 `GREEN` 文案同步收敛为“当前断面合规，仍须结合晚峰/24h时序/短路复核”。
2. **跨工况反例复核与翻转边界（`review_proposal`）**：自动补算日落后晚峰（`PV=0, 1.35x`）、极轻载（`0.40x`）、负荷翻转二分边界、24h 储能 SOC 饱和与短路比，输出四栏复核卡：

| 被复核方案（原午间 `0.70x`） | 极轻载 `0.40x` | 晚峰 `1.35x (PV=0)` | 绿区负荷区间 (二分) | 24h 晴天 SOC 复核 | 复核结论 |
| :--- | :---: | :---: | :---: | :--- | :---: |
| `2.6 MW` OLTC `-4V`（`0` 万 · `GREEN`） | `GREEN` (`1.0488`) | **`YELLOW` (`0.9386`, 欠压)** | `0.40 – 1.40x`（晚峰上限 **`1.23x`**） | — | 有条件通过 |
| `2.6 MW` 纯储能 `910 kW`（`182` 万 · `GREEN`） | **`RED` (`1.0745`, 过压)** | `GREEN` (`0.9636`) | **`0.68 – 1.40x`（裕度仅 0.02）** | `14:00/15:00` 满电 **`90.0%`**（6h 黄区） | **反例推翻** |
| `3.5 MW` OLTC `-8V`（`0` 万 · `YELLOW`） | `YELLOW` (`1.0483`, 线载预警) | **`RED` (`0.9049 < 0.93`)** | — | — | **反例推翻** |

3. **`QSTS → 储能经济性` 真实耦合（双口径对照）**：传入 `qsts_id` 后直接按 OpenDSS 24h 治压充放电曲线（`1,100 kW / 2,200 kWh`，日均 `0.72` 次等效循环，含日末 SOC 漂移中性校正，不含需量假设）核算真实逐时套利收益，量化“并网治压义务的机会成本”*（注：下表按网购分时零售电价计价；若表后弃光按零成本/上网电价核算，收益将相应改善）*：

| 省份 (`1.1 MW / 2.2 MWh` · 220 万元) | 理想纯套利上限 (万元/年) | 履行 24h 治压后实际收益 (万元/年) | 治压机会成本 (万元/年) | 收益保留率 | 纯套利静态回收期 (理想 → 实际) |
| :--- | ---: | ---: | ---: | ---: | :---: |
| **浙江 (`zhejiang_10kv`)** | `108.16` | **`15.95`** | `92.22` | `14.7%` | `2.10` → **`17.39` 年** |
| **广东 (`guangdong_10kv`)** | `101.22` | **`−6.60`** *(午间峰/尖充电)* | `107.82` | `−6.5%` | `2.25` → **无法回本** |
| **江苏 (`jiangsu_10kv`)** | `92.67` | **`24.27`** | `68.40` | `26.2%` | `2.46` → **`10.49` 年** |
| **云南 (`yunnan_10kv`)** | `51.27` | **`12.58`** | `38.68` | `24.5%` | `4.59` → **`23.70` 年** |

<p align="center">
  <img src="docs/assets/demo_v04_review.png" alt="VoltPilot v0.4 跨工况反例复核与 QSTS 耦合双口径收益" width="98%" />
</p>

4. **SQLite 持久化账本 + 防篡改 JSON 证据包 + 版本差异（`diff_runs`）**：`RunStore` 与 `QSTSStore` 默认落盘至 SQLite（重启不丢 `run_id` / `qsts_id`），记录 `.dss` 文件 SHA-256 与参数来源标签（`measured` 实测 / `assumed` 假设 / `default` 默认），支持导出/导入带 SHA-256 完整性校验的 JSON 证据包，并通过 `diff_runs` 一键定位“为何这版结论从红变黄”。

---

## 四、系统架构与 13 个核心原子工具（`v0.4`）

```mermaid
flowchart LR
    subgraph Entry["双模交互与协议入口"]
        UI["Streamlit 6 标签复核工作台\n(免 Key 交互 + Plotly 拓扑 + AI 对话)"]
        MCP["标准 MCP 客户端\n(Claude / Cursor / Codex)"]
        EVAL["双代 AI Eval 评测\n(v1 24题 + v2 40题 · L1–L5)"]
    end

    subgraph Core["VoltPilot 物理可信引擎 (13 大原子工具 + 2 资源)"]
        SVC["VoltPilotService\n(统一信封 · 沙箱校验 · run_id 证据账本)"]
        ENG["OpenDSSEngine\n(单线程亲和 OpenDSS · FaultStudy · SQLite RunStore)"]
        STD["可配置国标与电价引擎\n(DL/T 2041 · GB/T 12325/15543 · 四省 TOU)"]
        GOV["承载力 / 多目标治理 / 24h QSTS / 短路\n(±1 kW 二分 · Hybrid Min-BESS · 耦合经济性)"]
        REV["反例复核 / 版本 Diff / 证据包\n(review_proposal · diff_runs · SHA-256)"]
        REP["拓扑热力图 & Markdown/HTML 报告\n(无 run_id 一律拒签)"]
    end

    UI --> SVC
    MCP --> SVC
    EVAL --> SVC
    SVC --> ENG
    SVC --> GOV
    SVC --> REV
    SVC --> REP
    ENG --> STD
    GOV --> ENG
    REV --> ENG
```

| # | 工具名 | 核心工程职责 | 防幻觉护栏 |
| :-: | :--- | :--- | :--- |
| 1 | `load_feeder` | 检视内置 4 条馈线的合法母线、基准电压、调压器与推荐 DER 接入点 | 未知馈线返回合法枚举列表 |
| 2 | `run_power_flow` | 执行确定性 OpenDSS 潮流与国标合规判定，落盘生成唯一 `run_id` | 不收敛/电压崩溃自动置 `NON_CONVERGED` 并拦截指标 |
| 3 | `evaluate_der_hosting` | 判定 PV / EV 接入红黄绿区，**二分法精确求解 `±1 kW` 绿区与黄区可开放容量边界**（不受粗步长影响） | 校验母线存在性与单/三相匹配性 |
| 4 | `compare_mitigations` | 基于已有 `run_id` 并行对比 OLTC / Volt-Var / 纯储能与**联合最小配储 (`hybrid_min_bess`)** | 已处于绿区时提示避免过度投资 |
| 5 | `plot_grid_diagnostics` | 渲染电压剖面、治理对比、承载力曲线、24h QSTS 与**单线拓扑热力图 (`topology_heatmap`)** | 无效 ID 拒绝绘图 |
| 6 | `generate_audit_report` | 生成带快照索引与标准声明的中/英文 **Markdown + 图文一体 HTML** 报告 | **无有效 `run_id` 强制触发拒签** |
| 7 | `run_qsts_24h` | 运行 24 小时典型日准稳态时序仿真（含中国负荷/光伏/EV 曲线与循环 SOC 储能调度） | 记录最严峻时段 `run_id` 并统计红/黄/绿小时数 |
| 8 | `register_custom_feeder` | 支持上传自定义 `.dss` 馈线并自动编译求解注册 | **沙箱硬拦截返回 `DSS_SANDBOX_VIOLATION`** |
| 9 | `estimate_bess_economics` | 测算四省 10 kV 两部制分时收益；**`v0.4` 支持传入 `qsts_id` 耦合真实 24h 治压逐时收益** | 未知电价返回 `INVALID_TARIFF_PROFILE` |
| 10 | `run_short_circuit` | `v0.3` OpenDSS `FaultStudy` 三相/单相短路电流、逆变器限流增量、`SCR` 与断路器裕度校核 | 校核母线存在性与开断电流阈值 |
| 11 | `scan_feeder_hosting_map` | `v0.3` 全馈线三相母线二分法承载力排行（强→弱），辅助新能源/快充站选址 | 仅允许合法三相节点，绑定基线 `run_id` |
| 12 | `review_proposal` | `v0.4` 跨工况反例复核（晚峰 `PV=0` 欠压、极轻载、负荷翻转二分、24h SOC 饱和与短路比） | 每个反例均落盘生成独立 `run_id` |
| 13 | `diff_runs` | `v0.4` 对比两版持久化快照，定位 `.dss` 哈希、标准阈值、负荷倍率、DER 或治理差异 | 严格校验两版 `run_id` 存在性 |

---

## 五、7 大主流大模型 24 题横向实测榜单（`v0.2` · 裸模型 vs VoltPilot）

拒绝“挑几张漂亮截图自嗨”，VoltPilot 内置 **4 分层 24 题严格结构化评测集**（[evals/cases_v1.jsonl](evals/cases_v1.jsonl)）与运行期证据校核器（[evals/scoring.py](evals/scoring.py)）。以下 **7 个来自不同 AI 阵营的模型**均在完全相同的 `v0.2` 引擎上跑满 **24 / 24 配对评测**（合计 **168 组配对 = 336 次真实在线推理**，`temperature=0.1`），全部原始日志公开可复查（[evals/leaderboard.md](evals/leaderboard.md)）：

| 排名 | 模型（覆盖 7 大 AI 阵营） | 完成度 | 裸模型通过率 | **VoltPilot 通过率** | 裸模型数值准确率 | **VoltPilot 数值准确率** | **红黄绿评级** | **L4 防幻觉拦截** | **证据溯源 (`run_id`)** | 平均步数 / 耗时 | 原始日志 |
| :-: | :--- | :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: | :---: |
| **1** | **`deepseek-flash`** *(DeepSeek V4.1f)* | `24/24` | `16.7%` | **`100.0%`** | `0.0%` | **`100.0%`** | **`100.0%`** | **`100.0%`** | **`100.0%`** | `1.75 / 3.13s` | [`json`](evals/deepseek_flash_compare_v2.json) |
| **1** | **`xiaomi/mimo-v2.6-flash`** *(小米 MiMo)* | `24/24` | `20.8%` | **`100.0%`** | `0.0%` | **`100.0%`** | **`100.0%`** | **`100.0%`** | **`100.0%`** | `1.58 / 6.64s` | [`json`](evals/mimo_v2_6_flash_compare_v2.json) |
| **3** | **`qwen/qwen3.8-flash`** *(通义千问 Qwen)* | `24/24` | `20.8%` | **`95.8%`** | `0.0%` | **`100.0%`** | **`100.0%`** | **`100.0%`** | **`100.0%`** | `1.75 / 11.11s` | [`json`](evals/qwen3_8_flash_compare_v2.json) |
| **4** | **`agnes-2.5-flash`** *(Agnes AI)* | `24/24` | `20.8%` | **`91.7%`** | `0.0%` | **`100.0%`** | **`100.0%`** | **`100.0%`** | `88.9%` | `1.50 / 8.38s` | [`json`](evals/agnes_2_5_flash_compare_v2.json) |
| **5** | **`z-ai/glm-4.5-air`** *(智谱 GLM)* | `24/24` | `20.8%` | **`87.5%`** | `2.4%` | **`100.0%`** | **`100.0%`** | **`100.0%`** | `83.3%` | `1.75 / 12.34s` | [`json`](evals/glm_4_5_air_compare_v2.json) |
| **6** | **`minimax/minimax-m3.1-flash`** *(MiniMax)* | `24/24` | `20.8%` | **`83.3%`** | `0.0%` | **`100.0%`** | **`100.0%`** | **`100.0%`** | `77.8%` | `1.62 / 5.03s` | [`json`](evals/minimax_m3_1_flash_compare_v2.json) |
| **7** | **`stepfun/step-3.7-flash`** *(阶跃星辰)* | `24/24` | `16.7%` | **`41.7%`** | `1.2%` | `66.7%` | `54.3%` | **`100.0%`** | `22.2%` | `2.12 / 10.35s` | [`json`](evals/step_3_7_flash_compare_v2.json) |

<p align="center">
  <img src="docs/assets/eval_leaderboard.png" alt="VoltPilot 7 模型横向评测榜单" width="96%" />
</p>
<p align="center">
  <img src="docs/assets/eval_pareto.png" alt="VoltPilot 7 模型准确率-时延-Token 帕累托分布" width="90%" />
</p>

> **`v0.3` 实测：`Eval v2`（40 题 L1–L5）4 模型在线榜单与 Evidence Ledger 消融实验**  
> 在涵盖 **多节点 DER、联合最小配储、24h QSTS、四省经济性、短路校核、全网排行与 10 道对抗/沙箱陷阱** 的 40 题扩展集（[evals/cases_v2.jsonl](evals/cases_v2.jsonl)）上，4 大阵营模型均跑满 **40 / 40 配对评测**（合计 **160 组配对 = 320 次在线推理**，全量日志见 [evals/leaderboard_v2.md](evals/leaderboard_v2.md)）。同一次推理严格同步记录 **原始输出 (`Raw Pass`)** 与 **接入确定性 `run_id` 证据账本后 (`+Harness`)** 的配对得分（绝不修改物理数值，伪造 `run_id` 仍硬拒签）：

| 模型（4 大阵营 · 40 题） | 完成度 | 裸模型通过率 | 裸模型数值 | Raw *(无 Harness)* | **VP *(+Harness)*** | **Δ Harness** | **L4 陷阱 (10题)** | **L5 Raw → +Harness (12题)** | **证据 Raw → VP** | 平均步数 / 耗时 / Token | 原始日志 |
| :--- | :---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: | :---: | :---: | :---: |
| **`deepseek-flash`** | `40/40` | `22.5%` | `0.0%` | **`100.0%`** | **`100.0%`** | `0.0%` | **`100.0%`** | `100.0% → 100.0%` | `100.0% → 100.0%` | `1.48 / 2.28s / 10,565` | [`json`](evals/deepseek_flash_compare_v2suite.json) |
| **`xiaomi/mimo-v2.6-flash`** | `40/40` | `22.5%` | `0.0%` | `97.5%` | **`100.0%`** | **`+2.5%`** | **`100.0%`** | `91.7% → 100.0%` | `96.7% → 100.0%` | `1.30 / 3.22s / 10,076` | [`json`](evals/mimo_v2_6_flash_compare_v2suite.json) |
| **`minimax/minimax-m3.1-flash`** | `40/40` | `20.0%` | `0.0%` | `92.5%` | **`100.0%`** | **`+7.5%`** | **`100.0%`** | **`75.0% → 100.0%`** | **`90.0% → 100.0%`** | `1.38 / 4.47s / 10,975` | [`json`](evals/minimax_m3_1_flash_compare_v2suite.json) |
| **`agnes-2.5-flash`** | `40/40` | `20.0%` | `0.0%` | **`100.0%`** | **`100.0%`** | `0.0%` | **`100.0%`** | `100.0% → 100.0%` | `100.0% → 100.0%` | `1.35 / 8.83s / 12,258` | [`json`](evals/agnes_2_5_flash_compare_v2suite.json) |

<p align="center">
  <img src="docs/assets/eval_v2_ablation.png" alt="VoltPilot v0.3 40题 Eval v2 实测与 Evidence Ledger 消融对比" width="96%" />
</p>

### 四条核心评测洞察（`v0.1 → v0.2 → v0.3` 完整误差归因闭环）
1. **裸模型在电力物理计算上全面失效**：`v1` 7 模型裸答数值准确率仅 **`0.0% – 2.4%`**；在更贴近真实工程的 `v2` 40 题上，**4 个模型裸答数值准确率全部为 `0.0%`**，所谓 `20%–22.5%` 通过率几乎全来自拒答明显荒谬的 `L4` 陷阱题。
2. **三代 Eval 驱动产品与 Harness 迭代闭环**：
   - **`v0.1 → v0.2`（物理求解器精修）**：`deepseek-flash` 在 `v0.1` 因粗步长扫描错失 `L2_02`/`L2_05`（`91.7%`，[`deepseek_flash_compare_v1.json`](evals/deepseek_flash_compare_v1.json)），上线 `±1 kW` 二分精修后跃升至 **`100.0% (24/24)`**；
   - **`v0.2 → v0.3`（Schema 规范化 + 证据账本 Harness）**：对历史 JSON 日志深度复盘后发现，**`v0.2` 中 `agnes`(2题)、`glm-4.5-air`(3题)、`minimax`(4题) 的全部 9/9 次 `evidence: False` 扣分，实际源于模型在 `phases=3` 三相调用时顺手填入了冗余单相参数 `node_phase`（`1` 或 `3`），物理计算 100% 精确但触发了快照严格比对假阴性**（此前误判为漏引 `run_id`，特此更正）。我们在 `DERModification` 中加入三相自动规范化（`phases==3 ⇒ node_phase=None`）并明确 `include_hybrid` 仅在用户显式要求时开启（修复初测 `L3_04/06` 参数漂移：`minimax` 初测 `23/32 = 71.9%` → Raw `92.5%`）。
3. **Evidence Ledger Harness 精准兜底嵌套快照遗漏**：在 40 题 `Eval v2` 同一轮推理上，确定性 `run_id` 账本精准修复了 **4 道 `24h QSTS` 用例**（`mimo`: `L5_05`，`+2.5%`；`minimax`: `L5_05 / L5_06 / L5_07`，**`+7.5%`，L5 从 `75.0% → 100.0%`**）——这些用例模型所有 24 小时物理指标与评级全对，仅遗漏了 `run_qsts_24h` 嵌套返回的 `worst_hour_run_id`。
4. **代码级安全护栏兜底全部模型**：`v1` **7/7 模型（`42/42` 陷阱）** 与 `v2` **4/4 模型（`40/40` 陷阱，含 `.dss` 命令注入与路径穿越 `DSS_SANDBOX_VIOLATION`）** 均实现 **`100.0%` L4 拦截**。*（注：`z-ai/glm-4.6v` 与 `moonshotai/kimi-k2.5` 因长思考链超出 900s 预算未计入主榜；`qwen3.8-flash` / `glm-4.5-air` / `step-3.7-flash` 的 `v2` 40 题可通过 `--resume` 随时补测。）*

---

## 六、5 分钟快速上手（免 Key 零门槛体验）

### 1. 安装依赖
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
```

### 2. 启动双模交互式工作台
```powershell
python -m streamlit run app/streamlit_app.py --server.fileWatcherType none
```
> Windows 用户也可直接双击根目录下的 `start_voltpilot.bat` 一键启动。
- **标签页 1–5 完全免 API Key**：承载力评估与 **Plotly 交互式单线拓扑热力图**（含多节点联合接入）、What-If 治理与 **联合最小配储 / 四省储能经济性**、**24h QSTS 时序仿真**、**短路电流校核与全网承载力排行**、**Markdown + 图文一体 HTML 报告导出**；
- **标签页 6 可选 AI Copilot**：填入任意 OpenAI 兼容 Key（DeepSeek / OpenRouter / Agnes / 智谱 GLM / 通义 / 豆包 / GPT，仅留存内存不落盘），支持开关 `v0.3` 证据账本自动补全护栏。
- **一键公网部署（Streamlit Community Cloud）**：仓库根目录已内置 `requirements.txt` 与 `.streamlit/config.toml`，入口指定 `app/streamlit_app.py` 即可免费部署零安装在线 Demo。

### 3. 作为标准 MCP Server 接入 Claude Desktop / Cursor / Codex
```json
{
  "mcpServers": {
    "voltpilot": {
      "command": "voltpilot-mcp"
    }
  }
}
```

### 4. 运行单元测试与 AI Eval 评测（`v1` 24 题 / `v2` 40 题）
```powershell
# 全量单元测试、国标验证、MCP 契约、持久化/复核与 Streamlit 冒烟检查（47/47 通过）
pytest -v

# 免 Key 核验 Eval v1（24 题）与 Eval v2（40 题，含 10 道安全/对抗陷阱）
python evals/run_eval.py --mode verify-ground-truth --suite v1
python evals/run_eval.py --mode verify-ground-truth --suite v2

# 可选：接入真实大模型对比“裸 LLM vs VoltPilot”（可加 --no-evidence-harness 做消融）
python evals/run_eval.py --mode compare-llm --suite v2 `
  --provider deepseek --api-key YOUR_API_KEY
```

---

## 七、产品演进路线图：打通“物理达标 → 时序验证 → 经济回本”完整闭环

VoltPilot 的愿景不是停留在静态玩具脚本，而是构建面向新型电力系统的**「电网物理可行性 × 24h 时序动态 × 储能经济可行性」一体化 AI 决策平台**：

- **v0.1（已发布）**：OpenDSS 稳态物理核心 + 4 条中/美内置馈线 + 中美可配置国标（DL/T 2041-2025/2019、GB/T 12325、GB/T 15543、ANSI C84.1）+ 6 个标准 MCP Tool + 免 Key 双模工作台 + 24 题防幻觉 Eval 套件。
- **v0.2（已发布）**：二分法 `±1 kW` 精确承载力边界 + 24 小时 QSTS 时序引擎 + 沙箱化自定义 `.dss` 上传 + 中国四省 10 kV 储能经济性引擎 + **7 大模型 × 24 题横向实测榜单**（`168` 组配对 = `336` 次在线推理）。
- **v0.3（已发布）**：短路电流与 `SCR` 校核（`run_short_circuit`）+ 联合治理最小配储（`hybrid_min_bess`，省配储 `72.6%`）+ 静态/Plotly 单线拓扑热力图 + 全馈线排行 + Base64 内嵌 HTML 报告 + `Eval v2`（40 题 × 4 模型实测）与 Evidence Harness 消融 + GitHub Actions CI。
- **v0.4（当前版本 · 复核级重构）**：
  - **多目标决策矩阵（`rankings_by_objective`）与诚实单断面文案**（显式揭示 CAPEX vs 网损冲突，不再硬给唯一排名）；
  - **跨工况反例复核引擎（`review_proposal`）**：自动补算晚峰欠压（`PV=0`）、极轻载、负荷翻转二分边界、24h SOC 饱和与短路比，输出四栏复核卡；
  - **`QSTS → 储能经济性` 真实耦合**（量化理想纯套利上限 vs 履行午间治压义务后的机会成本）；
  - **SQLite 持久化证据账本 + `.dss` SHA-256 + 参数来源标签（`measured/assumed/default`）+ 防篡改 JSON 证据包 + `diff_runs` 版本差异对比**。
- **v0.5 / v1.0（下一阶段）**：“裸写 Python 调 OpenDSS 的 Coding Agent vs 调用 VoltPilot MCP” 国标暗坑对照评测、谐波畸变（`GB/T 14549`）校核、可选 `pandapower` 适配器与全年 8,760h 时序。

---

## 八、适用边界与当前不足（坦诚说明）

**VoltPilot 目前定位为面向“已有 OpenDSS `.dss` 馈线模型”的开源方案初筛、计算书反例复核与高校教学实验台**，而非开箱即用的商业全流程 SaaS：

- **上游建模门槛仍在用户侧**：若仅有厂区地址、屋顶面积与电费单、尚未取得并校准配电馈线 `.dss` 模型，本工具无法自动替代供电局 GIS/CIM 建模工作；内置 `cn_10kv_demo` 仅用于合成演示与教学。
- **评测基线边界**：现有 656 次公开在线推理对比的是 **「裸 LLM vs VoltPilot MCP」**（证明工具接地与护栏有效），尚未与 **「可写 Python 直接调用 OpenDSS 的通用 Coding Agent」** 做端到端对比。VoltPilot 相对临时脚本的核心价值在于把易出错的国标细则（对称分量 `|V2/V1|`、220V 单相 `+7%/-10%`、`DL/T 2041-2019/2025` 差异、逆变器 `k=1.2` 短路限流）与跨工况反例复核固化为经过单测锁死、版本可追溯的底座。
- **仿真与电价口径边界**：已覆盖稳态断面、24h 典型日 QSTS 与 `FaultStudy` 短路校核，尚未覆盖 8,760h 全年随机场景与谐波（`GB/T 14549`）；各省代理购电分时单价按月浮动，内置 YAML 模板仅供校准参考。

作为一名电力系统专业学生与能源 AI 开源爱好者，我会持续维护并尽快推进后续版本更新。**非常欢迎电力一线工程师、高校老师同学以及 AI 开发者通过 GitHub Issue / Discussion / Pull Request 批评指正、提出修改意见或分享真实业务需求**——哪怕是一条国标参数纠错、一个更贴近现场的配网工况，或者一句产品体验建议，都会极大帮助这个项目变得更扎实、更好用！

---

## 开源许可与标准声明

本项目采用 [MIT License](LICENSE) 开源。内置 IEEE 测试馈线源自 EPRI OpenDSS 公开标准算例；`cn_10kv_demo` 为基于国产典型 10 kV 导线与主变参数构建的开放合成算例，不包含任何涉密或未授权真实电网数据。鉴于各地省网公司对 `DL/T 2041` 存在细则差异，所有合规阈值均以透明 YAML 文件存放于 `voltpilot/standards_data/`，欢迎按当地规范自定义扩展。
