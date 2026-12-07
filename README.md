# VoltPilot

**Let any AI agent run real power-grid calculations — zero commercial license, zero hallucinated numbers.**

[![CI](https://github.com/zcsnrgkh8c-ux/VoltPilot/actions/workflows/ci.yml/badge.svg)](https://github.com/zcsnrgkh8c-ux/VoltPilot/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.10-3.13](https://img.shields.io/badge/Python-3.10--3.13-3776AB.svg)](pyproject.toml)
[![MCP Server](https://img.shields.io/badge/MCP-9_Core_Tools-0f766e.svg)](server.json)
[![PyPI Package](https://img.shields.io/badge/PyPI-voltpilot_v0.5.0-3775A9.svg)](pyproject.toml)
[![Tests](https://img.shields.io/badge/pytest-52%2F52_passing-16a34a.svg)](tests/)

English | [简体中文](README_zh.md) | [7 Colab Tutorials](examples/) | [China Grid & Provincial BESS Pack (`--cn`)](docs/cn_localization.md)

---

![VoltPilot MCP Workflow: IEEE 13 Hosting Capacity & Post-Sunset Falsification](docs/assets/demo_mcp_workflow.gif)

VoltPilot is an open-source **Model Context Protocol (MCP) server** backed by [OpenDSS (`dss-python`)](https://github.com/dss-extensions/dss_python). It gives Claude Desktop, Cursor, VS Code, Antigravity, or any MCP-compatible agent **9 deterministic distribution-grid tools** — AC power flow, binary-search DER hosting capacity, short-circuit/SCR screening, 24h QSTS time-series, multi-objective mitigation, and **automated cross-regime falsification (`review_proposal`)** — all backed by an immutable SQLite `run_id` + `.dss` SHA-256 ledger.

**Core rule: *No Simulation, No Issuance.*** Every voltage, loss, fault current, and compliance grade comes directly from OpenDSS with a verifiable `run_id`.

---

## Quickstart (30 Seconds)

Verify OpenDSS + VoltPilot locally in one command (only 5 lightweight core dependencies — no `matplotlib`, `streamlit`, or commercial licenses required):

```bash
uvx voltpilot --check
```

Or install from source / wheel:

```bash
pip install git+https://github.com/zcsnrgkh8c-ux/VoltPilot.git
voltpilot --check
```

### Add to Your MCP Client

<details open>
<summary><b>Claude Desktop</b> (<code>claude_desktop_config.json</code>)</summary>

```json
{
  "mcpServers": {
    "voltpilot": {
      "command": "uvx",
      "args": ["voltpilot"]
    }
  }
}
```

</details>

<details>
<summary><b>Cursor</b> (<code>.cursor/mcp.json</code>) &amp; <b>VS Code</b> (<code>.vscode/mcp.json</code>)</summary>

```json
{
  "mcpServers": {
    "voltpilot": {
      "command": "uvx",
      "args": ["voltpilot", "--allow-dir", "./my-dss-models"]
    }
  }
}
```

</details>

<details>
<summary><b>Antigravity</b> &amp; <b>Optional Flags</b> (Local <code>.dss</code> Models / China <code>--cn</code> Pack / Docker)</summary>

```bash
# Authorize reading your own local OpenDSS .dss feeder files (sandbox-validated)
uvx voltpilot --allow-dir ./feeders

# Enable China DL/T 2041-2025 + 4-province 10 kV BESS economics tool
uvx voltpilot --cn --standard cn_dlt2041_2025

# Expose v0.4 legacy tool aliases alongside v0.5 core tools
uvx voltpilot --legacy-tools

# Run via Docker (stdio transport)
docker build -t voltpilot .
docker run -i --rm voltpilot
```

</details>

### Try These Prompts Immediately

1. *"List the available IEEE feeders, then check if IEEE 13 bus 671 can host 2 MW of solar PV under ANSI C84.1."*
2. *"Compare OLTC tap adjustment, Volt-Var, and BESS shaving for that snapshot — then run `review_proposal` to see if the cheapest fix survives after sunset."*
3. *"Scan PV hosting capacity across IEEE 123 buses `[67, 76, 97, 108, 47, 60]` and check short-circuit SCR at bus 67."*

---

## Why Not Just Ask an LLM?

LLMs sound fluent on power-systems terminology, yet they cannot solve nonlinear AC power flow in their weights. Across **656 live paired evaluations** (`Eval v1` 7 models × 24 cases + `Eval v2` 4 models × 40 cases, deterministic OpenDSS ground truth):

| Mode | Numerical Accuracy (`V`, `loss`, `HC`, `Isc`) | Adversarial Trap Interception (L4) | Overall Pass Rate | Traceable `run_id` |
| --- | ---: | ---: | ---: | --- |
| **Bare LLM** (4 frontier flash models, Eval v2) | **`0.0%`** | Partial / guesses invalid buses | `20.0% – 22.5%` | None |
| **VoltPilot Tool-Grounded** (same 4 models) | **`100.0%`** | **`100.0%`** (`42/42` v1 + `40/40` v2) | **`100.0%`** | **100% SQLite ledger** |

Reproduce the deterministic OpenDSS ground-truth suites offline (zero API keys needed):

```bash
python evals/run_eval.py --mode verify-ground-truth --suite v1   # 24 core cases
python evals/run_eval.py --mode verify-ground-truth --suite v2   # 40 extended multi-tool cases
python evals/run_eval.py --mode verify-ground-truth --suite v3   # 15 hard IEEE-123 & multi-step falsification cases
```

> **De-saturating our own benchmark (`Eval v3`):** Because `v1/v2` saturated at `100%` across 4 models, `v0.5` introduces [`evals/cases_v3_hard.jsonl`](evals/cases_v3_hard.jsonl) — 15 harder cases testing large unbalanced **IEEE 123-node** feeders, multi-step `review_proposal` counter-regime falsification, `diff_runs` attribution, coupled QSTS negative-margin economics, and path/phase guardrails.

---

## 9 Core MCP Tools

VoltPilot `v0.5` keeps the default tool surface tight so agents pick the right tool reliably:

| # | MCP Tool | What It Solves via OpenDSS |
| --- | --- | --- |
| 1 | `load_feeder` | List built-in feeders (`ieee13`, `ieee34`, `ieee123`, `cn_10kv_demo`), inspect verified bus/phase catalogs, or load a sandboxed local (`--allow-dir`) / inline `.dss` model |
| 2 | `run_power_flow` | Snapshot unbalanced AC power flow returning immutable `run_id`, `.dss` SHA-256, bus voltages, losses, line loading, and compliance grade |
| 3 | `hosting_capacity` | Exact `±1 kW` binary-search hosting capacity at a target bus, or feeder-wide bus ranking map when `bus_name` is omitted |
| 4 | `short_circuit` | OpenDSS `FaultStudy` 3-phase/1-phase fault currents, conservative inverter contribution (`k_ibdg = 1.2`), breaker utilization, and `SCR` |
| 5 | `run_timeseries` | 24-hour QSTS simulation (`00:00–23:00`) with hourly PV, EV, and SOC-conserving BESS dispatch (`qsts_id` + `worst_hour_run_id`) |
| 6 | `compare_mitigations` | Multi-objective What-If matrix (`oltc_tap`, `volt_var`, `bess_shaving`, optional `hybrid_min_bess`) ranked by CAPEX, losses, reverse loading, and balanced score |
| 7 | `review_proposal` | **Flagship falsification engine:** stress-tests a `GREEN` snapshot under evening peak (`PV=0`), light load, bisected `load_scale` flip boundaries, 24h SOC saturation, and `SCR` |
| 8 | `diff_runs` | Pinpoints exact input deltas (`.dss` SHA-256, standard rules, `load_scale`, DERs, mitigations) between two snapshots |
| 9 | `get_evidence` | List/inspect SQLite ledger snapshots, generate Markdown/HTML audit reports, or export tamper-evident SHA-256 JSON evidence bundles |

- **MCP Resources:** `voltpilot://feeders`, `voltpilot://standards` (plus `voltpilot://tariffs` when `--cn` is enabled).
- **Opt-in Packs:** `--cn` adds `estimate_bess_economics` (China provincial 10 kV TOU + QSTS-coupled opportunity cost); `--legacy-tools` exposes v0.4 alias names.
- **Agent-Friendly Errors:** Every refusal (`INVALID_BUS`, `PHASE_MISMATCH`, `NON_CONVERGED`, `DSS_SANDBOX_VIOLATION`, `LOCAL_PATH_NOT_ALLOWED`) includes a `next_action` hint telling the agent what tool to call next.

---

## Built-in Feeders & Compliance Standards

| Built-in Feeder | Voltage / Freq | Topology | Default Standard |
| --- | --- | --- | --- |
| `ieee13` | `4.16 kV` / `60 Hz` | Heavily unbalanced 13-node feeder with per-phase regulators & shunt caps | `us_ansi_c84_1` |
| `ieee34` | `24.9 kV` / `60 Hz` | Long rural feeder with 2 in-line regulators, voltage-rise sensitive | `us_ansi_c84_1` |
| `ieee123` | `4.16 kV` / `60 Hz` | Large multi-branch unbalanced feeder with 4 regulator groups | `us_ansi_c84_1` |
| `cn_10kv_demo` | `10 kV` / `50 Hz` | Synthetic Chinese rural/suburban 12-bus radial benchmark (5 MVA OLTC) | `cn_dlt2041_2025` |
| *Your `.dss` model* | Any | Loaded via `load_feeder(dss_path=...)` with `--allow-dir` sandbox | Configurable |

**Standards:** `us_ansi_c84_1` (ANSI C84.1 Range A `0.95–1.05 p.u.` / IEEE 1547 screening, default), `cn_dlt2041_2025` (DL/T 2041-2025 & GB/T 12325 ±7%), and `cn_dlt2041_2019`.

---

## How VoltPilot Compares

| Aspect | **VoltPilot** | **PowerMCP** | **Raw OpenDSS Python Scripts** |
| --- | --- | --- | --- |
| Commercial license needed? | **None** (100% open-source `dss-python`) | Often required (PowerWorld, PSS/E) alongside OpenDSS | None |
| Install & boot | **`uvx voltpilot`** (5 core deps, ~300 ms cached) | Multi-engine setup | Manual scripting per study |
| Built-in cross-regime falsification | **Yes (`review_proposal` + bisected flip bounds)** | Engine wrappers | Write yourself |
| Tamper-evident audit ledger | **SQLite `run_id` + `.dss` SHA-256 + JSON bundle** | Session output | Write yourself |
| Best suited for | Fast zero-license AI screening, calculation review, & teaching | Teams already licensed on PSS/E / PowerWorld | Custom large-scale research pipelines |

*VoltPilot and [Power-Agent/PowerMCP](https://github.com/Power-Agent/PowerMCP) complement each other: use PowerMCP when automating existing commercial PSS/E or PowerWorld workflows; use VoltPilot when you want a zero-license OpenDSS MCP server with built-in counter-regime falsification and auditable `run_id` provenance.*

---

## Interactive Tutorials (`examples/`, Open in Colab)

New to OpenDSS or power-system AI grounding? Seven bilingual notebooks run directly in Google Colab:

- [01. AC Power Flow Basics](examples/01_power_flow_basics.ipynb) · [02. Binary-Search PV Hosting Capacity](examples/02_pv_hosting_capacity.ipynb) · [03. Multi-Objective Overvoltage Governance](examples/03_overvoltage_mitigation.ipynb)
- [04. 24-Hour QSTS Simulation](examples/04_qsts_24h_timeseries.ipynb) · [05. Short-Circuit & SCR](examples/05_short_circuit_and_scr.ipynb) · [06. Coupled QSTS → BESS Economics](examples/06_bess_economics_coupled_qsts.ipynb) · [07. AI Agent Falsification & Evidence Ledger](examples/07_ai_agent_falsification_and_evidence.ipynb)

Browse all notebooks with one-click Colab links in [examples/README.md](examples/README.md).

## Optional Extras

Keep `voltpilot` lean for MCP, or add extras when needed:

```bash
pip install "voltpilot[plot]"     # Static Matplotlib & interactive Plotly topology/voltage charts
pip install "voltpilot[app]"      # 6-tab Streamlit review workbench (`streamlit run app/streamlit_app.py`)
pip install "voltpilot[copilot]"  # Standalone OpenAI-compatible CLI/UI Copilot wrapper
pip install "voltpilot[all]"      # Everything above
```

## Scope & Honest Boundaries

VoltPilot is an **open-source screening, calculation-review, and teaching workbench** for users running built-in IEEE/CN benchmarks or their own OpenDSS `.dss` feeder models. It does **not** perform EMT electromagnetic transients, protection relay coordination curves, dynamic stability, or utility SCADA/GIS import — every single-snapshot `GREEN` grade explicitly flags the cross-regime checks still required before engineering sign-off.

## License

MIT License — see [LICENSE](LICENSE). Built by Zhang Yicheng (`zcsnrgkh8c-ux`).
