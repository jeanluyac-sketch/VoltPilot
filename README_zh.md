<div align="center">

# ⚡ VoltPilot

### 面向新型电力系统的物理可信配电网 AI 决策工作台与标准 MCP 底座
**Physics-Grounded AI Copilot & MCP Infrastructure for New Power Systems**

[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)](pyproject.toml)
[![OpenDSS 确定性物理引擎](https://img.shields.io/badge/物理引擎-OpenDSS-0f766e)](voltpilot/engine.py)
[![标准 MCP 协议](https://img.shields.io/badge/AI%20协议-MCP%202.x%20Native-6d28d9)](voltpilot/mcp_server.py)
[![中国最新配网国标](https://img.shields.io/badge/国标合规-DL%2FT%202041--2025%20%7C%20GB%2FT%2012325%20%7C%20GB%2FT%2015543-dc2626)](voltpilot/standards_data/)
[![7 模型实测榜单](https://img.shields.io/badge/7%20模型实测榜单-裸模型%2017%E2%80%9321%25%20%E2%86%92%20VoltPilot%20最高%20100%25%20%7C%2042%2F42%20防幻觉-16a34a)](evals/leaderboard.md)
[![License: MIT](https://img.shields.io/badge/License-MIT-f59e0b.svg)](LICENSE)

[**🌐 English README**](README.md) · [**📋 产品需求文档 (PRD)**](docs/PRD.md) · [**🧪 24 题 AI Eval 评测集**](evals/cases_v1.jsonl) · [**📄 中文溯源工程报告样例**](docs/assets/sample_audit_report_zh.md)

</div>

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
- **③ 配建分布式储能（BESS）午间吸纳 / 晚峰支撑**：同时压降末端过电压、削减反向负载率并大幅降低网损，直接契合 **DL/T 2041-2025** 柔性解锁机制，并原生预留**二期分省电价经济性测算接口**。

### 4. 工业级防幻觉安全护栏 + 24 题 AI Eval 评测体系
- **代码级四重硬拦截**：不存在母线自动报错并给模糊候选（`INVALID_BUS`）、单相支线强接三相拦截（`PHASE_MISMATCH`）、极端超载电压崩溃/不收敛拒签（`NON_CONVERGED`）、未传有效 `run_id` 禁止签发报告（`NO_SIMULATION_EVIDENCE` / `INVALID_RUN_ID`）；
- **内置 4 分层 24 题 AI Eval 套件**（含 6 道对抗防幻觉陷阱题），不仅支持免 Key 一键核验物理真值与护栏拦截率（**24/24 = 100%**），更支持接入任意大模型量化对比 **「裸 LLM vs VoltPilot 工具接地」** 的准确率、幻觉下降幅度与 Token 成本。

---

## 三、全流程实测效果展示（`cn_10kv_demo` 红区救回绿区）

在 `cn_10kv_demo` 末端节点 `b8` 接入 **2,600 kW 分布式光伏**（午间负荷倍率 `0.7`），末端电压抬升至 **1.0711 p.u.**，突破 GB/T 12325 `1.07 p.u.` 上限触发 **🔴 红区越限**。一键触发 `compare_mitigations` 后，三种治理方案均成功实现 **`RED → GREEN`**，并清晰揭示了各自的物理代价：

| 排名 | 治理方案 | 评级跃迁 | 电压范围 (p.u.) | 主变反向负载率 | 全网网损 (kW) | 核心物理与工程权衡 |
| :-: | :--- | :---: | :---: | ---: | ---: | :--- |
| 基线 | 未治理 `pv_2600kW@b8` | **🔴 RED** (`overvoltage`) | `1.0165 – 1.0711` | `20.4%` | `139.4` | 末端突破 GB/T 12325 `+7%` 电压红线 |
| **#1** | **配建储能 BESS (`910 kW / 1820 kWh`)** | `RED → GREEN` 🟢 | `1.0145 – 1.0536` | **`9.0%`** | **`76.2`** | 同步压降电压、反向负载率与网损（降幅 **45%**），且直接对接二期电价回本测算 |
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

---

## 四、系统架构与 6 个核心原子工具

```mermaid
flowchart LR
    subgraph Entry["双模交互与协议入口"]
        UI["Streamlit 双模工作台\n(免 Key 交互 + 可选 AI Copilot)"]
        MCP["标准 MCP 客户端\n(Claude / Cursor / Codex)"]
        EVAL["24 题 AI Eval 评测系统\n(L1–L4 真值与对抗陷阱)"]
    end

    subgraph Core["VoltPilot 物理可信引擎 (6 大原子工具)"]
        SVC["VoltPilotService\n(统一响应信封与安全护栏)"]
        ENG["OpenDSSEngine\n(单线程亲和执行器 + RunStore 快照账本)"]
        STD["可配置国标引擎\n(DL/T 2041-2025/2019 · GB/T 12325/15543 · ANSI)"]
        GOV["承载力扫描与 What-If 治理\n(OLTC · Volt-Var · BESS)"]
        REP["诊断出图与溯源报告签发\n(无 run_id 一律拒签)"]
    end

    UI --> SVC
    MCP --> SVC
    EVAL --> SVC
    SVC --> ENG
    SVC --> GOV
    SVC --> REP
    ENG --> STD
    GOV --> ENG
```

| # | 工具名 | 核心工程职责 | 防幻觉护栏 |
| :-: | :--- | :--- | :--- |
| 1 | `load_feeder` | 检视内置 4 条馈线的合法母线、基准电压、调压器与推荐 DER 接入点 | 未知馈线返回合法枚举列表 |
| 2 | `run_power_flow` | 执行确定性 OpenDSS 潮流与国标合规判定，落盘生成唯一 `run_id` | 不收敛/电压崩溃自动置 `NON_CONVERGED` 并拦截指标 |
| 3 | `evaluate_der_hosting` | 判定 PV / EV 接入红黄绿区，**二分法精确求解 `±1 kW` 绿区与黄区可开放容量边界**（不受粗步长影响） | 校验母线存在性与单/三相匹配性 |
| 4 | `compare_mitigations` | 基于已有 `run_id` 并行对比 OLTC / Volt-Var / BESS 三种方案并排序 | 已处于绿区时提示避免过度投资 |
| 5 | `plot_grid_diagnostics` | 基于已核验 `run_id` / `qsts_id` 渲染电压剖面、治理对比、承载力曲线与 24h QSTS 图 | 无效 ID 拒绝绘图 |
| 6 | `generate_audit_report` | 生成带快照索引、标准依据与假设边界声明的中/英文 Markdown 报告 | **无有效 `run_id` 强制触发拒签** |
| 7 | `run_qsts_24h` | 运行 24 小时典型日准稳态时序仿真（含中国负荷/光伏/EV 曲线与循环 SOC 储能调度） | 记录最严峻时段 `run_id` 并统计红/黄/绿小时数 |
| 8 | `register_custom_feeder` | 支持上传自定义 `.dss` 馈线并自动编译求解注册 | **沙箱硬拦截 `System`/`DOSCmd`/越界 `../` 路径** |
| 9 | `estimate_bess_economics` | 对接浙江/广东/江苏/云南 10 kV 两部制分时电价，测算套利/需量收益、回收期与 IRR | 显式标注参考电价声明并支持 YAML 覆盖 |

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

### 四条核心评测洞察（AI 产品经理级误差归因）
1. **裸模型在电力物理计算上几乎全面失效**：7 个模型无工具时的物理数值准确率仅为 **`0.0% – 2.4%`**；所谓 `16.7%–20.8%` 的裸答通过率几乎全来自拒答明显荒谬的 `L4` 陷阱题。
2. **用 Eval 驱动产品迭代的完整闭环（`v0.1 → v0.2`）**：`v0.1` 中 `deepseek-flash` 因固定粗步长扫描错失 `L2_02`/`L2_05` 两题（`91.7%`，见历史日志 [`deepseek_flash_compare_v1.json`](evals/deepseek_flash_compare_v1.json)）；`v0.2` 上线二分法 `±1 kW` 精确边界后，**同一模型直接跃升至 `100.0% (24/24)` 满分**。
3. **代码级安全护栏兜底所有模型**：无论底层模型工具调用强弱，**全部 7 / 7 模型（`42 / 42` 次对抗陷阱测试）实现 `100.0%` L4 幻觉拦截**，证明安全底线不能只靠 Prompt，必须靠确定性代码护栏。
4. **坦诚区分“算错物理”与“漏引快照”**：`agnes-2.5-flash`（失 2 题）、`glm-4.5-air`（失 3 题）、`minimax-m3.1-flash`（失 4 题）的**物理数值与红黄绿评级全部 100% 正确**，扣分原因均是多步治理场景下在 JSON `run_ids` 数组中漏列了基线/中间快照 ID；`qwen3.8-flash` 仅在 `L3_04` 多出一个 schema 键。*（注：`z-ai/glm-4.6v` 与 `moonshotai/kimi-k2.5` 因长思考链在 OpenRouter 上超出单模型 900s 预算，按严谨口径未计入 24/24 主榜。）*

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
- **标签页 1–3 完全免 API Key**：零成本体验中国 10 kV 与 IEEE 馈线潮流、DL/T 2041 新旧标准切换、What-If 三方案对比与报告导出；
- **标签页 4 可选 AI Copilot**：填入任意 OpenAI 兼容 Key（DeepSeek / 豆包 / 通义 / GPT / Gemini，仅留存内存不落盘），立刻开启自然语言调工具、实时查看工具调用物理证据链。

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

### 4. 运行单元测试与 24 题 AI Eval 评测
```powershell
# 全量单元测试、国标验证与 MCP 契约检查
pytest -v

# 免 Key 核验 24 题确定性真值与 6 道防幻觉对抗陷阱（100% 通过）
python evals/run_eval.py --mode verify-ground-truth

# 可选：接入真实大模型对比“裸 LLM vs VoltPilot 工具接地”量化差异
python evals/run_eval.py --mode compare-llm `
  --base-url https://api.deepseek.com `
  --model deepseek-flash `
  --api-key YOUR_API_KEY
```

---

## 七、产品演进路线图：打通“物理达标 → 时序验证 → 经济回本”完整闭环

VoltPilot 的愿景不是停留在静态玩具脚本，而是构建面向新型电力系统的**「电网物理可行性 × 24h 时序动态 × 储能经济可行性」一体化 AI 决策平台**：

- **v0.1（已发布）**：OpenDSS 稳态物理核心 + 4 条中/美内置馈线 + 中美可配置国标（DL/T 2041-2025/2019、GB/T 12325、GB/T 15543、ANSI C84.1）+ 6 个标准 MCP Tool + 免 Key 双模工作台 + 24 题防幻觉 Eval 套件。
- **v0.2（当前版本 · 已落地）**：
  - **二分法 `±1 kW` 精确承载力边界求解**（彻底消除粗步长离散误差）；
  - **24 小时 QSTS 准稳态时序引擎**（`run_qsts_24h` + 正午峰值加权循环储能调度 + 三联时序诊断图）；
  - **沙箱化自定义 `.dss` 馈线上传**（`register_custom_feeder`，代码层拦截危险系统指令与路径穿越）；
  - **中国四省 10 kV 储能经济性试算引擎**（`estimate_bess_economics`，覆盖浙江/广东/江苏/云南两部制分时电价、回收期与 10 年 IRR）；
  - **多模型横向评测框架与榜单生成器**（支持 `--provider deepseek / glm / qwen / doubao / openai` 与 `--resume` 断点续跑）。
- **v0.3 / v1.0（下一阶段）**：接入 GLM / Qwen / DeepSeek / GPT 多模型横向实测榜单、补齐短路电流与谐波（`GB/T 14549`）校核、可选 `pandapower` 后端适配器及 8,760 小时全年时序滚动优化。

---

## 八、当前不足与共创邀请（欢迎指正与提建议）

**VoltPilot 目前处于 `v0.2` 持续迭代阶段**，特此坦诚说明当前工程边界：

- **仿真维度仍有扩展空间**：`v0.2` 已支持稳态断面与典型日 24 小时 QSTS 时序仿真，但尚未覆盖 8,760 小时全年随机场景、短路电流整定以及电能质量谐波（`GB/T 14549`）校核；
- **各省电价与导则细则按月浮动**：各地省网公司的代理购电分时单价按月公布、`DL/T 2041-2025` 执行细则因省而异，内置国标（`voltpilot/standards_data/`）与电价（`voltpilot/tariffs_data/`）均以透明 YAML 提供，方便按当地真实口径校准；
- **多模型实测榜单持续扩充中**：目前已完成 7 大主流阵营模型（`168` 组配对 = `336` 次在线推理）全量 24 题实测；`glm-4.6v` 与 `kimi-k2.5` 等长思考链模型可通过 `--resume` 断点续跑陆续补齐。

作为一名电力系统专业学生与能源 AI 开源爱好者，我会持续维护并尽快推进后续版本更新。**非常欢迎电力一线工程师、高校老师同学以及 AI 开发者通过 GitHub Issue / Discussion / Pull Request 批评指正、提出修改意见或分享真实业务需求**——哪怕是一条国标参数纠错、一个更贴近现场的配网工况，或者一句产品体验建议，都会极大帮助这个项目变得更扎实、更好用！

---

## 开源许可与标准声明

本项目采用 [MIT License](LICENSE) 开源。内置 IEEE 测试馈线源自 EPRI OpenDSS 公开标准算例；`cn_10kv_demo` 为基于国产典型 10 kV 导线与主变参数构建的开放合成算例，不包含任何涉密或未授权真实电网数据。鉴于各地省网公司对 `DL/T 2041` 存在细则差异，所有合规阈值均以透明 YAML 文件存放于 `voltpilot/standards_data/`，欢迎按当地规范自定义扩展。
