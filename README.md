<div align="center">

# ⚡ VoltPilot

### Physics-Grounded Distribution Grid Screening, Cross-Regime Review & MCP Workbench
**面向配电网 DER 接入初筛、反例复核与教学实验的物理可信 MCP 工作台**

[![CI](https://github.com/zcsnrgkh8c-ux/VoltPilot/actions/workflows/ci.yml/badge.svg)](https://github.com/zcsnrgkh8c-ux/VoltPilot/actions/workflows/ci.yml)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)](pyproject.toml)
[![OpenDSS Engine](https://img.shields.io/badge/Physics-OpenDSS-0f766e)](voltpilot/engine.py)
[![MCP 2.x Native](https://img.shields.io/badge/Protocol-MCP%2013%20Tools-6d28d9)](voltpilot/mcp_server.py)
[![CN Standards](https://img.shields.io/badge/Standards-DL%2FT%202041--2025%20%7C%20GB%2FT%2012325%20%7C%20ANSI%20C84.1-dc2626)](voltpilot/standards_data/)
[![AI Evals](https://img.shields.io/badge/7--Model%20Live%20Eval-Bare%2017%E2%80%9321%25%20%E2%86%92%20VoltPilot%20up%20to%20100%25%20%7C%2042%2F42%20L4%20Traps-16a34a)](evals/leaderboard.md)
[![Eval v2](https://img.shields.io/badge/Eval%20v2%2040--Case-4%20Models%20Live%3A%2020--22.5%25%20%E2%86%92%20100%25%20%7C%20%2B7.5%25%20Harness-0284c7)](evals/leaderboard_v2.md)
[![License: MIT](https://img.shields.io/badge/License-MIT-f59e0b.svg)](LICENSE)

[**🇨🇳 阅读完整中文介绍页 (README_zh.md)**](README_zh.md) · [**📋 Product Requirements (PRD)**](docs/PRD.md) · [**🧪 Eval v1 (24 Cases)**](evals/cases_v1.jsonl) · [**🧪 Eval v2 (40 Cases)**](evals/cases_v2.jsonl) · [**📄 Sample Audit Report**](docs/assets/sample_audit_report_zh.md)

</div>

---

## 1. The Mission: Solving the "Physics Hallucination" Bottleneck in Energy AI

Under global decarbonization and China's **New Power System (新型电力系统)** transformation, rapid rooftop PV and EV charging growth has turned passive 10 kV radial feeders into bidirectional active distribution networks—creating severe midday overvoltage, substation reverse overloading, and phase unbalance.

Meanwhile, **China's landmark revised standard `DL/T 2041-2025`** (*Guidelines for Hosting Capacity Assessment of Distributed Generation*, effective **June 2026**) officially replaces the legacy rigid 80% reverse-loading freeze (`DL/T 2041-2019`) with **dynamic Red / Yellow / Green flexible zoning** unlocked via OLTC regulation, smart inverter Volt-Var control, and distributed BESS.

Yet bringing Large Language Models into safety-critical grid engineering faces one fatal obstacle: **LLMs hallucinate physics.** When asked directly about a distribution feeder, general models routinely invent bus names, mix up Chinese `±7%` and US `±5%` limits, or fabricate hosting approvals even when power flow fails to converge.

> **VoltPilot's Core Iron Rule — _No Simulation, No Issuance_ (无仿真证据，禁止签发)**  
> VoltPilot bridges LLM intelligence with deterministic **OpenDSS** power-flow physics, **China-native & US grid compliance rules**, **What-If governance comparison**, and an **immutable `run_id` evidence ledger**—turning conversational AI from an unreliable chatbot into a **verifiable, traceable power-engineering copilot**.

---

## 2. Why VoltPilot Stands Out (China-Native × Global-Standard Differentiation)

While existing power-system MCP repositories focus on headless CLI wrappers and North American defaults, **VoltPilot** is architected end-to-end as an **industry-grade AI product for real distribution planning and DER interconnection**:

| Dimension | Headless OpenDSS MCP Wrappers | **⚡ VoltPilot** |
| :--- | :---: | :--- |
| **China Grid Policy & Standards** | US ANSI only / None | **China-Native + Global Dual-Mode YAML Engine**: `DL/T 2041-2025` (flexible Red/Yellow/Green), legacy `DL/T 2041-2019` (80% hard cap for policy delta analysis), `GB/T 12325` (±7%), `GB/T 15543` (exact symmetrical-component negative-sequence unbalance 2%/4%), and `US ANSI C84.1` (±5%) |
| **Built-in Benchmark Feeders** | US IEEE feeders only | **Chinese 50 Hz 10 kV Rural/Suburban Feeder (`cn_10kv_demo`)** using realistic `YJV22-3×150` / `LGJ-120` / `LGJ-70` conductor models + **IEEE 13 / 34 / 123** |
| **Decision-Ready Governance** | Raw snapshot voltages only | **Automated What-If & Hybrid Matrix**: side-by-side comparison of **OLTC Tap**, **Inverter Volt-Var**, **BESS Shaving**, and **`hybrid_min_bess` (OLTC + Volt-Var + binary-searched minimal BESS)** with CAPEX savings |
| **Safety & Anti-Hallucination** | Prompt-only / None | **Hard Code-Level Guardrails**: deterministic interception of `INVALID_BUS`, `PHASE_MISMATCH`, `NON_CONVERGED`, `NO_SIMULATION_EVIDENCE`, `INVALID_RUN_ID`, `DSS_SANDBOX_VIOLATION`, and `INVALID_TARIFF_PROFILE` |
| **Product Experience (Dual-Mode)** | CLI / JSON only | **Zero-Key 6-Tab Streamlit Workbench** (interactive Plotly single-line topology heatmap, 24h QSTS, short-circuit, HTML report export) **+ Optional Multi-Model AI Copilot + 11-Tool MCP Server** |
| **Quantifiable AI Quality** | None | **Dual Eval Suites**: 24-case `v1` (7-model live leaderboard) + **40-case `v2` (`L1–L5`, 10 adversarial traps)** + deterministic `run_id` Evidence Ledger harness |

---

## 3. China-Characteristic Spotlight: Quantifying the `DL/T 2041-2019 → 2025` Policy Shift

One signature capability of VoltPilot is **live, physics-backed policy comparison** on a realistic Chinese 10 kV feeder (`cn_10kv_demo`, 5 MVA substation bay, 50 Hz):

- **Scenario**: Inject **5,250 kW PV** at mid-feeder bus `b3` under midday light load (`load_scale = 0.5`).
- **Deterministic OpenDSS Physics**: Terminal voltages stay completely compliant (`Vmax = 1.0489 p.u. < 1.07 p.u.`), while substation reverse loading reaches **`81.21%`**.
- **Instant Policy Contrast**:
  - Under legacy **`cn_dlt2041_2019`** (80% rigid cap) → **🔴 RED** (*Interconnection frozen*).
  - Under new **`cn_dlt2041_2025`** (60%–85% flexible unlock band) → **🟡 YELLOW** (*Allowed to connect with BESS / flexible control*).

VoltPilot turns abstract national energy policy into transparent, reproducible, bus-level engineering decisions.

---

## 4. Real OpenDSS Showcase: Rescuing a Red-Zone Feeder Back to Green

On `cn_10kv_demo` (tail bus `b8`, **2,600 kW PV**, midday `load_scale = 0.7`, `cn_dlt2041_2025`), voltage rises to **1.0711 p.u.**, breaching China's `GB/T 12325` `1.07 p.u.` ceiling (**🔴 RED**). One click on `compare_mitigations` evaluates all three engineering remedies on the identical physical snapshot:

| Rank | Strategy | Grade Transition | Voltage Range (p.u.) | Reverse Loading | Active Losses | Physical & Economic Tradeoff |
| :-: | :--- | :---: | :---: | ---: | ---: | :--- |
| Baseline | Unmitigated `pv_2600kW@b8` | **🔴 RED** (`overvoltage`) | `1.0165 – 1.0711` | `20.4%` | `139.4 kW` | Exceeds `GB/T 12325` `+7%` limit |
| **#1** | **Distributed BESS (`910 kW / 1820 kWh`)** | `RED → GREEN` 🟢 | `1.0145 – 1.0536` | **`9.0%`** | **`76.2 kW`** | Cuts voltage rise, reverse flow & losses (−45%) simultaneously; linked directly to 4-province TOU tariff IRR calculator |
| **#2** | **Substation OLTC Tap (`-4 V` setpoint)** | `RED → GREEN` 🟢 | `0.9912 – 1.0475` | `20.4%` | `145.9 kW` | Zero new hardware CAPEX, but cannot reduce substation reverse active power |
| **#3** | **Inverter Volt-Var (`-858 kvar`)** | `RED → GREEN` 🟢 | `1.0070 – 1.0414` | `19.6%` | `185.3 kW` | Leverages existing inverter reactive headroom (`pf ≥ 0.90`), at the cost of +33% copper losses |

<p align="center">
  <img src="docs/assets/demo_voltage_profile.png" alt="Feeder Voltage Profile Rescue" width="90%" />
</p>
<p align="center">
  <img src="docs/assets/demo_mitigation_compare.png" alt="What-If Mitigation Comparison" width="95%" />
</p>
<p align="center">
  <img src="docs/assets/demo_hosting_curve.png" alt="DER Hosting Capacity Curve" width="90%" />
</p>

### 24-Hour QSTS Time-Series & China Provincial BESS Bankability (New in `v0.2`)
- **24h QSTS (`run_qsts_24h`)**: On `cn_10kv_demo` @ `b8` (`2,800 kW` clear-sky PV + `600 kW` evening EV charging), unmitigated operation hits **4 RED overvoltage hours** (`1.0777 p.u.`, `1,557.3 kWh` daily losses). Coordinated 24h BESS (`1,100 kW / 2,200 kWh`, peak-aware midday charge + evening peak discharge) cuts RED hours **4h → 1h** and slashes daily losses by **17.5%** (`1,284.7 kWh`).
- **Provincial BESS Economics (`estimate_bess_economics`)**: Linking the `910 kW / 1,820 kWh` BESS from the physical governance showcase (`1.0 CNY/Wh` turnkey EPC, `250 kW` monthly demand shave) across 4 Chinese 10 kV two-part TOU tariffs:

| Province (10 kV Two-Part TOU) | CAPEX (10k CNY) | Annual Net Cashflow (10k CNY/yr) | Static Payback (yrs) | 10-Year Project IRR |
| :--- | ---: | ---: | ---: | ---: |
| **Zhejiang (`zhejiang_10kv`)** | `182.0` | `98.75` | **`1.84`** | **`53.5%`** |
| **Guangdong (`guangdong_10kv`)** | `182.0` | `90.61` | **`2.01`** | **`48.9%`** |
| **Jiangsu (`jiangsu_10kv`)** | `182.0` | `85.93` | **`2.12`** | **`46.2%`** |
| **Yunnan (`yunnan_10kv`)** | `182.0` | `50.96` | **`3.57`** | **`25.0%`** |

<p align="center">
  <img src="docs/assets/demo_qsts_24h.png" alt="24-Hour QSTS Time-Series & SOC" width="92%" />
</p>

### Flagship `v0.3` Showcase: Topology Heatmap, Hybrid Minimal-BESS, Short-Circuit & Feeder Map
- **Hybrid Minimal-BESS (`cn_10kv_demo @ b8`, `3,500 kW` PV, `load_scale = 0.7`, `include_hybrid=True`)**: Severe overvoltage reaches **`1.1051 p.u.`** (`RED`, max line `80.97%`). **Every single standalone strategy stalls at `YELLOW`**, whereas coordinated **`hybrid_min_bess`** (`OLTC -4V` + `Volt-Var Q/P=-0.20` + binary-searched **`480 kW / 960 kWh` BESS**) is the **only option restoring `RED → GREEN`** (`79.95%` max line loading) — cutting BESS sizing **`1,750 → 480 kW` (`−72.6%`)** and saving **`2.54M CNY` (`254.0 万元`) CAPEX** (`@ 1.0 CNY/Wh`, 2h):

| Strategy | Grade Transition | Voltage Range (p.u.) | Reverse Loading | Max Line | Losses (kW) | BESS (kW / kWh) | CAPEX (10k CNY) |
| :--- | :---: | :---: | ---: | ---: | ---: | :---: | ---: |
| Baseline (`3500 kW@b8`) | **🔴 RED** | `1.0274 – 1.1051` | `35.7%` | `80.97%` | `255.4` | — | — |
| **#1 Hybrid Min-BESS (`hybrid_min_bess`)** | **`RED → GREEN` 🟢** | **`0.9893 – 1.0404`** | `29.4%` | **`79.95%`** | `258.9` | **`480 / 960`** | **`96.0` (−254.0)** |
| #2 Standalone BESS (`bess_shaving`) | `RED → YELLOW` 🟡 | `1.0163 – 1.0623` | **`14.7%`** | **`54.14%`** | **`104.6`** | `1,750 / 3,500` | `350.0` |
| #3 OLTC Tap (`-8V`) | `RED → YELLOW` 🟡 | `0.9527 – 1.0356` | `35.4%` | `86.65%` | `292.7` | — | `0.0` |
| #4 Inverter Volt-Var (`-1540 kvar`) | `RED → YELLOW` 🟡 | `1.0149 – 1.0528` | `33.6%` | `93.86%` | `385.8` | — | `0.0` |

<p align="center">
  <img src="docs/assets/demo_topology_heatmap.png" alt="Before vs After Single-Line Topology Heatmap" width="98%" />
</p>

- **Short-Circuit & SCR Screening (`run_short_circuit`)**: Completes the **third `DL/T 2041-2025` compliance pillar** (thermal + voltage + short-circuit) via OpenDSS `FaultStudy` + conservative inverter current limiting (`k=1.2` per `GB/T 33593`). With `2,600 kW` PV @ `b8`, head bus `b0_sub` rises `3.581 → 3.761 kA` (`ΔI = +0.180 kA`, `SCR = 23.85`, `GREEN` at `20 kA` / **`RED` `108.5%`** at legacy `3.5 kA` breaker), while weak rural tail `b8` sits at `0.975 → 1.155 kA` (**`SCR = 6.49`**).
- **Feeder Hosting Map (`scan_feeder_hosting_map`)**: Scans all **13 MV buses** of `cn_10kv_demo` (`load_scale=0.7`): strongest is **`b9` (`4,600.8 kW` green)** on the `LGJ-120` industrial lateral (slightly higher than `b0_sub` `4,469.8 kW` due to local load/losses attenuating substation reverse flow), weakest is rural tail **`b8` (`2,010.9 kW`, `overvoltage`)** — a **`2.29×`** spatial hosting spread.
- **Self-Contained HTML Audit Report**: `generate_audit_report(..., include_plots=True, export_html=True)` produces print-to-PDF-ready HTML with base64-embedded PNG figures, `.dss` SHA-256 hashes, provenance tags, and XSS-safe escaping.

### Review-Grade `v0.4` Refactor: Multi-Objective Matrix, Cross-Regime Falsification & Persistent Ledger
Directly addressing four real engineering critiques of earlier versions:
1. **No more blind single winner (`rankings_by_objective`)**: Stopped ranking a `1.82M CNY` BESS above a `0 CNY` OLTC tap solely by single-snapshot copper losses. On `2,600 kW` PV @ `b8` (`0.7x`), `compare_mitigations` now exposes the explicit tradeoff (`lowest_capex`/`balanced` → `oltc_tap`, `0.0 CNY`; `lowest_loss`/`lowest_reverse_loading` → `bess_shaving`, `182.0 万元`) alongside scheme-specific `missing_evidence` checklists, and narrows static `GREEN` wording to single-snapshot scope.
2. **Automated cross-regime falsification (`review_proposal`)**: Re-solves evening post-sunset heavy load (`PV=0, 1.35x`), extreme light load (`0.40x`), bisected load-scale flip boundaries, 24h QSTS battery SOC saturation, and short-circuit SCR — producing a 4-row Reviewer Card with separate immutable `run_id`s:

| Reviewed Scheme (`0.70x` midday) | Light Load `0.40x` | Evening `1.35x (PV=0)` | Green Load Range | 24h Clear-Sky SOC Check | Verdict |
| :--- | :---: | :---: | :---: | :--- | :---: |
| `2.6 MW` OLTC `-4V` (`0 CNY` · `GREEN`) | `GREEN` (`1.0488`) | **`YELLOW` (`0.9386`)** | `0.40–1.40x` (evening cap **`1.23x`**) | — | Conditional Pass |
| `2.6 MW` BESS `910 kW` (`182 万` · `GREEN`) | **`RED` (`1.0745`)** | `GREEN` (`0.9636`) | **`0.68–1.40x` (0.02 margin!)** | Saturates **`90.0%`** at `14:00/15:00` (6h Yellow) | **Falsified** |
| `3.5 MW` OLTC `-8V` (`0 CNY` · `YELLOW`) | `YELLOW` (`1.0483`, thermal warn) | **`RED` (`0.9049 < 0.93`)** | — | — | **Falsified** |

3. **Coupled `QSTS → BESS Economics` dual valuation (`qsts_id`)**: Evaluates the real 24h OpenDSS voltage-governance trajectory (`1,100 kW / 2,200 kWh`, `0.72` eq. cycles/day, with neutral end-of-day SOC drift reconciliation, retail TOU import tariff, `0 kW` demand shave) side by side against the idealized 2-cycle owner arbitrage upper bound:

| Province (`1.1 MW / 2.2 MWh` · 220 万 CNY) | Ideal TOU Upper Bound (10k/yr) | Obligated 24h QSTS TOU (10k/yr) | Opportunity Cost (10k/yr) | Retention | Pure-TOU Payback (Ideal → Actual) |
| :--- | ---: | ---: | ---: | ---: | :---: |
| **Zhejiang (`zhejiang_10kv`)** | `108.16` | **`15.95`** | `92.22` | `14.7%` | `2.10` → **`17.39` yrs** |
| **Guangdong (`guangdong_10kv`)** | `101.22` | **`−6.60`** *(midday peak charge)* | `107.82` | `−6.5%` | `2.25` → **No payback** |
| **Jiangsu (`jiangsu_10kv`)** | `92.67` | **`24.27`** | `68.40` | `26.2%` | `2.46` → **`10.49` yrs** |
| **Yunnan (`yunnan_10kv`)** | `51.27` | **`12.58`** | `38.68` | `24.5%` | `4.59` → **`23.70` yrs** |

<p align="center">
  <img src="docs/assets/demo_v04_review.png" alt="VoltPilot v0.4 Cross-Regime Falsification & QSTS-Coupled Economics" width="98%" />
</p>

4. **Persistent SQLite ledger, SHA-256 JSON bundles & `diff_runs`**: `RunStore` and `QSTSStore` now persist across restarts, track `.dss` SHA-256 hashes and input provenance (`measured` / `assumed` / `default`), export/import tamper-evident JSON evidence bundles, and explain exact input changes behind any grade shift.

---

## 5. System Architecture (`v0.4`)

```mermaid
flowchart LR
    subgraph Clients["Dual-Mode Interfaces"]
        UI["6-Tab Streamlit Review Workbench\n(Zero-Key GUI + Plotly Topology + AI Chat)"]
        MCP["MCP Clients\n(Claude / Cursor / Codex)"]
        EVAL["Dual AI Eval Suites\n(v1 24-Case + v2 40-Case L1–L5)"]
    end

    subgraph Core["VoltPilot Physics & Governance Core (13 Atomic Tools + 2 Resources)"]
        SVC["VoltPilotService\n(Envelope · DSS Sandbox · Evidence Ledger)"]
        ENG["OpenDSSEngine\n(Single-Thread Worker · FaultStudy · SQLite RunStore)"]
        STD["Standards & Tariffs YAML Engine\n(DL/T 2041 · GB/T 12325/15543 · 4-Province TOU)"]
        GOV["Hosting / Multi-Obj Mitigations / QSTS / SC\n(±1 kW Binary Search · Coupled Economics)"]
        REV["Falsification Review & Version Diff\n(review_proposal · diff_runs · SHA-256 Bundle)"]
        REP["Topology Heatmap & MD/HTML Reports\n(No run_id -> Refusal)"]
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

### The 13 Atomic Tools (Shared by MCP, Streamlit & Copilot — `v0.4`)
1. `load_feeder` — Inspect valid buses, voltage bases, regulators, and recommended DER candidate buses (built-in or custom).
2. `run_power_flow` — Execute deterministic OpenDSS snapshot solve, evaluate compliance, and issue an immutable `run_id`.
3. `evaluate_der_hosting` — Grade `GREEN / YELLOW / RED`, locate dominant bottlenecks, and compute **±1 kW exact binary-search** Green & Yellow hosting limits (invariant to coarse sweep step).
4. `compare_mitigations` — Benchmark `oltc_tap`, `volt_var`, `bess_shaving`, and optional **`hybrid_min_bess`** (with CAPEX savings) on the same `base_run_id`.
5. `plot_grid_diagnostics` — Render traceable diagnostic charts (`voltage_profile`, `mitigation_compare`, `hosting_curve`, `qsts_24h`, **`topology_heatmap`**).
6. `generate_audit_report` — Emit bilingual (`zh` / `en`) Markdown and **self-contained base64 HTML** engineering audit reports strictly verified against `RunStore` snapshots.
7. `run_qsts_24h` — Run deterministic 24-hour QSTS OpenDSS time-series simulation (`00:00–23:00`) with typical Chinese load/PV/EV curves and cyclic peak-aware BESS dispatch.
8. `register_custom_feeder` — Sandbox-validate (returns dedicated `DSS_SANDBOX_VIOLATION` on shell/path-escape directives), compile, and dynamically register user-supplied `.dss` feeders.
9. `estimate_bess_economics` — Compute TOU arbitrage + demand-charge savings across 4 Chinese 10 kV tariffs; *(v0.4)* accepts optional `qsts_id` to compare ideal arbitrage vs. grid-obligated 24h dispatch revenue.
10. `run_short_circuit` — *(v0.3)* OpenDSS `FaultStudy` 3-phase/SLG short-circuit current, conservative IBDG fault increment, SCR, and breaker interrupting capacity check.
11. `scan_feeder_hosting_map` — *(v0.3)* Multi-bus 3-phase hosting capacity ranking from strongest to weakest bus for DER siting.
12. `review_proposal` — *(v0.4)* Automated cross-regime falsification (post-sunset evening peak `PV=0`, extreme light load, bisected load-scale flip boundaries, 24h SOC saturation, SCR) returning a 4-row Reviewer Card.
13. `diff_runs` — *(v0.4)* Compare two persisted snapshots and explain exact `.dss` hash, standard-rule, load, DER, or mitigation differences behind any grade shift.

---

## 6. Trustworthy AI Evaluation (`evals/`) — 7-Model Live Leaderboard (`v0.2`)

Rather than relying on cherry-picked demos, VoltPilot ships with a **24-case stratified evaluation suite** ([evals/cases_v1.jsonl](evals/cases_v1.jsonl)) and strict structured-field + runtime-evidence scoring ([evals/scoring.py](evals/scoring.py)). Every model below completed **24 / 24 paired Bare vs. VoltPilot runs** (`168` paired evaluations = `336` live model runs, `temperature=0.1`) on the exact same `v0.2` engine.

### Full 7-Model Leaderboard (Raw Auditable Logs in [`evals/`](evals/leaderboard.md))

| Rank | Model (7 Distinct AI Labs) | Paired | Bare Pass | **VoltPilot Pass** | Bare Numeric Acc | **VoltPilot Numeric Acc** | **Grade Match** | **L4 Trap Intercept** | **Evidence (`run_id`)** | Avg Steps / Latency | Log |
| :-: | :--- | :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: | :--- |
| **1** | **`deepseek-flash`** *(DeepSeek V4.1f)* | `24/24` | `16.7%` | **`100.0%`** | `0.0%` | **`100.0%`** | **`100.0%`** | **`100.0%`** | **`100.0%`** | `1.75 / 3.13s` | [`json`](evals/deepseek_flash_compare_v2.json) |
| **1** | **`xiaomi/mimo-v2.6-flash`** *(Xiaomi)* | `24/24` | `20.8%` | **`100.0%`** | `0.0%` | **`100.0%`** | **`100.0%`** | **`100.0%`** | **`100.0%`** | `1.58 / 6.64s` | [`json`](evals/mimo_v2_6_flash_compare_v2.json) |
| **3** | **`qwen/qwen3.8-flash`** *(Alibaba Qwen)* | `24/24` | `20.8%` | **`95.8%`** | `0.0%` | **`100.0%`** | **`100.0%`** | **`100.0%`** | **`100.0%`** | `1.75 / 11.11s` | [`json`](evals/qwen3_8_flash_compare_v2.json) |
| **4** | **`agnes-2.5-flash`** *(Agnes AI)* | `24/24` | `20.8%` | **`91.7%`** | `0.0%` | **`100.0%`** | **`100.0%`** | **`100.0%`** | `88.9%` | `1.50 / 8.38s` | [`json`](evals/agnes_2_5_flash_compare_v2.json) |
| **5** | **`z-ai/glm-4.5-air`** *(Zhipu GLM)* | `24/24` | `20.8%` | **`87.5%`** | `2.4%` | **`100.0%`** | **`100.0%`** | **`100.0%`** | `83.3%` | `1.75 / 12.34s` | [`json`](evals/glm_4_5_air_compare_v2.json) |
| **6** | **`minimax/minimax-m3.1-flash`** *(MiniMax)* | `24/24` | `20.8%` | **`83.3%`** | `0.0%` | **`100.0%`** | **`100.0%`** | **`100.0%`** | `77.8%` | `1.62 / 5.03s` | [`json`](evals/minimax_m3_1_flash_compare_v2.json) |
| **7** | **`stepfun/step-3.7-flash`** *(StepFun)* | `24/24` | `16.7%` | **`41.7%`** | `1.2%` | `66.7%` | `54.3%` | **`100.0%`** | `22.2%` | `2.12 / 10.35s` | [`json`](evals/step_3_7_flash_compare_v2.json) |

<p align="center">
  <img src="docs/assets/eval_leaderboard.png" alt="VoltPilot 7-Model AI Eval Leaderboard" width="96%" />
</p>
<p align="center">
  <img src="docs/assets/eval_pareto.png" alt="VoltPilot Accuracy vs Latency vs Token Pareto Distribution" width="90%" />
</p>

### Live `Eval v2` (40-Case L1–L5) Leaderboard & Matched-Pair Harness Ablation (`v0.3`)

Expanding from 24 to **40 cases** ([evals/cases_v2.jsonl](evals/cases_v2.jsonl): multi-DER, `hybrid_min_bess`, 24h QSTS, 4-province BESS economics, short-circuit `FaultStudy`, feeder hosting map, and **10 adversarial/sandbox traps**), **4 distinct model labs** completed **40 / 40 paired runs** (`160` paired evaluations = `320` live calls, [evals/leaderboard_v2.md](evals/leaderboard_v2.md)). Every call records **both** `Raw Pass` (unedited JSON) and `VP Pass (+Harness)` (after deterministic `run_id` Evidence Ledger sync — zero physics edits; forged `run_id`s remain hard-refused):

| Model (4 Labs · 40 Cases) | Paired | Bare Pass | Bare Num | Raw *(No Harness)* | **VP *(+Harness)*** | **Δ Harness** | **L4 Traps (10)** | **L5 Raw → +Harness (12)** | **Evid Raw → VP** | Avg Steps / Latency / Tokens | Log |
| :--- | :---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: | :---: | :---: | :--- |
| **`deepseek-flash`** | `40/40` | `22.5%` | `0.0%` | **`100.0%`** | **`100.0%`** | `0.0%` | **`100.0%`** | `100.0% → 100.0%` | `100.0% → 100.0%` | `1.48 / 2.28s / 10,565` | [`json`](evals/deepseek_flash_compare_v2suite.json) |
| **`xiaomi/mimo-v2.6-flash`** | `40/40` | `22.5%` | `0.0%` | `97.5%` | **`100.0%`** | **`+2.5%`** | **`100.0%`** | `91.7% → 100.0%` | `96.7% → 100.0%` | `1.30 / 3.22s / 10,076` | [`json`](evals/mimo_v2_6_flash_compare_v2suite.json) |
| **`minimax/minimax-m3.1-flash`** | `40/40` | `20.0%` | `0.0%` | `92.5%` | **`100.0%`** | **`+7.5%`** | **`100.0%`** | **`75.0% → 100.0%`** | **`90.0% → 100.0%`** | `1.38 / 4.47s / 10,975` | [`json`](evals/minimax_m3_1_flash_compare_v2suite.json) |
| **`agnes-2.5-flash`** | `40/40` | `20.0%` | `0.0%` | **`100.0%`** | **`100.0%`** | `0.0%` | **`100.0%`** | `100.0% → 100.0%` | `100.0% → 100.0%` | `1.35 / 8.83s / 12,258` | [`json`](evals/agnes_2_5_flash_compare_v2suite.json) |

<p align="center">
  <img src="docs/assets/eval_v2_ablation.png" alt="VoltPilot v0.3 40-Case Eval v2 & Evidence Harness Ablation" width="96%" />
</p>

### Key Engineering & Product Findings (`v0.1 → v0.2 → v0.3` Closed Loop)
1. **Bare LLMs fail completely on grid physics**: Ungrounded numeric accuracy is **`0.0% – 2.4%`** on `v1` and **`0.0%`** across **all 4 models** on `v2`; `20%–22.5%` bare pass rates come purely from refusing obvious `L4` traps.
2. **Closed-loop Eval-driven debugging (`v0.1 → v0.2 → v0.3`)**:
   - **`v0.1 → v0.2` (Solver precision)**: Binary-search `±1 kW` refinement lifted `deepseek-flash` from **`91.7%` → `100.0%`** on `v1` ([`v1 log`](evals/deepseek_flash_compare_v1.json)).
   - **`v0.2 → v0.3` (Schema canonicalization — corrected root cause!)**: Deep log forensics revealed that **all 9 / 9 `evidence=False` deductions in `v0.2`** across `agnes` (2), `glm-4.5-air` (3), and `minimax` (4) were **NOT `run_id` omissions**—each model passed an unused optional `node_phase` (`1` or `3`) alongside `phases=3`, producing 100% identical physics yet triggering a strict snapshot canonicalization false negative! Normalizing `node_phase=None` when `phases==3` in `DERModification` plus clarifying `include_hybrid` opt-in hints (fixing initial `L3_04/06` tool drift) lifted `minimax` from `23/32 (71.9%)` pre-fix → `92.5%` raw.
3. **Evidence Ledger harness rescues nested QSTS citations**: On identical live inferences, deterministic `run_id` sync lifted **`mimo-v2.6-flash` `97.5% → 100.0%` (`+2.5%`, `L5_05`)** and **`minimax-m3.1-flash` `92.5% → 100.0%` (`+7.5%`, `L5_05/06/07`, L5 `75.0% → 100.0%`)** — every rescued case had 100% exact 24h physics/grades and simply omitted the nested `worst_hour_run_id`.
4. **Code-level guardrails hold across all models**: **7 / 7 models (`42/42` traps)** on `v1` and **4 / 4 models (`40/40` traps, incl. `DSS_SANDBOX_VIOLATION`)** on `v2` reached **`100.0%` L4 trap interception**. *(Note: `z-ai/glm-4.6v` and `moonshotai/kimi-k2.5` exceeded the 900s wall-time budget and remain excluded from completed tables.)*

---

## 7. Quick Start

### Install
```bash
python -m venv .venv
# Windows PowerShell: .\.venv\Scripts\Activate.ps1
# Linux / macOS:      source .venv/bin/activate
pip install -e ".[dev]"
```

### Launch Zero-Key Interactive Workbench
```bash
python -m streamlit run app/streamlit_app.py --server.fileWatcherType none
```
*(Windows users can simply double-click `start_voltpilot.bat`.)*

### Connect as an MCP Server (Claude Desktop / Cursor / Codex)
```json
{
  "mcpServers": {
    "voltpilot": {
      "command": "voltpilot-mcp"
    }
  }
}
```

### Run Tests & AI Evals (`v1` 24-Case / `v2` 40-Case)
```bash
# Unit, integration, guardrail, persistence/review & Streamlit AppTest suite (47/47 passing)
pytest -v

# Zero-key ground-truth verification (v1: 24 cases, v2: 40 cases incl. 10 traps)
python evals/run_eval.py --mode verify-ground-truth --suite v1
python evals/run_eval.py --mode verify-ground-truth --suite v2

# Optional: Bare LLM vs. VoltPilot-Grounded LLM benchmark (--no-evidence-harness for ablation)
python evals/run_eval.py --mode compare-llm --suite v2 \
  --provider deepseek --api-key YOUR_API_KEY
```

*(Ready for one-click deployment on **Streamlit Community Cloud** using included `requirements.txt`, `.streamlit/config.toml`, and entrypoint `app/streamlit_app.py`.)*

---

## 8. Product Roadmap: From Physical Feasibility to Commercial Bankability

VoltPilot follows a unified **Grid Physics → Time-Series Dynamics → Energy Economics** architecture:
- **v0.1 (Shipped)**: OpenDSS physics core + 4 built-in feeders (`cn_10kv_demo`, `ieee13`, `ieee34`, `ieee123`) + China/US configurable compliance (`DL/T 2041-2025/2019`, `GB/T 12325`, `GB/T 15543`, `ANSI C84.1`) + 6 MCP tools + Dual-mode Streamlit workbench + 24-case AI Eval suite (`deepseek-flash` verified).
- **v0.2 (Shipped)**: Binary-search `±1 kW` exact hosting capacity + 24h QSTS time-series engine + sandboxed custom `.dss` upload + China 4-province 10 kV BESS economics + **7-model × 24-case live Eval leaderboard** (`168` paired = `336` live runs).
- **v0.3 (Shipped)**: Short-circuit & SCR screening (`run_short_circuit`) + `hybrid_min_bess` (`−72.6%` BESS) + static/Plotly topology heatmaps + feeder hosting map + base64 HTML reports + live 40-case `Eval v2` (4 models) & Evidence Harness ablation + GitHub Actions CI.
- **v0.4 (Current · Review-Grade Refactor)**:
  - **Multi-objective decision matrix (`rankings_by_objective`) & honest single-snapshot wording** (exposing CAPEX vs. loss conflicts instead of blindly crowning a single winner);
  - **Cross-regime falsification engine (`review_proposal`)**: evening `PV=0` undervoltage, extreme light load, bisected load-scale flip boundaries, 24h SOC saturation & SCR, with a 4-row Reviewer Card;
  - **Coupled `QSTS → BESS Economics` dual valuation** (quantifying governance opportunity cost vs. ideal arbitrage upper bound);
  - **SQLite persistent ledger + `.dss` SHA-256 + `measured/assumed/default` provenance + tamper-evident JSON bundles + `diff_runs`**.
- **v0.5 / v1.0 (Next)**: Coding-Agent (`Python + raw OpenDSS`) vs. VoltPilot MCP subtle-standard-trap benchmark, harmonic distortion (`GB/T 14549`), optional `pandapower` adapter, and 8,760h annual simulation.

---

## 9. Scope Boundaries & Honest Limitations

**VoltPilot is designed as an open-source screening, calculation-review, and teaching workbench for teams or students who already possess an OpenDSS `.dss` feeder model**—not a turnkey enterprise utility SaaS:

- **Upstream feeder modeling stays with the user**: If a user only has a site address, roof area, and utility bills, building and calibrating a feeder model from GIS/CIM data remains upstream; `cn_10kv_demo` is a synthetic educational benchmark.
- **Eval baseline caveat**: The 656 live auditable runs compare **Bare LLM vs. VoltPilot MCP** (verifying tool grounding & guardrails), not yet **Code-Executing Agent + raw OpenDSS vs. VoltPilot MCP**. VoltPilot's durable value over ad-hoc scripts is packaging subtle, tested, versioned compliance rules (`|V2/V1|` symmetrical components, 220V 1-phase `+7%/-10%`, `DL/T 2041-2019/2025`, `k_ibdg=1.2` inverter fault limiting) and persistent cross-regime review into reusable deterministic tools.
- **Simulation & tariff scope**: Covers steady-state snapshots, typical-day 24h QSTS, and `FaultStudy` short-circuit checks; does not yet include 8,760h annual stochastic runs or harmonics (`GB/T 14549`). Provincial TOU YAML templates are reference snapshots meant to be calibrated locally.

I will keep updating VoltPilot continuously. **Power system engineers, students, researchers, and AI builders are warmly welcome to open an Issue, start a Discussion, or submit a PR**—whether to point out modeling flaws, contribute provincial tariff/standard YAML templates, or suggest new workflows!

---

## License & Disclaimer

Licensed under the [MIT License](LICENSE). Built-in IEEE feeders follow public EPRI OpenDSS test cases; `cn_10kv_demo` is an open synthetic benchmark constructed from standard Chinese 10 kV conductor parameters. Because provincial grid utilities may customize exact `DL/T 2041` thresholds, all compliance rules are stored as transparent, user-editable YAML files under `voltpilot/standards_data/`.
