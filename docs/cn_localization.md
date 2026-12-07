# China Distribution Grid Pack (`--cn`) & Provincial BESS Tariffs

VoltPilot ships with built-in Chinese distribution grid compliance profiles and four provincial 10 kV C&I two-part Time-of-Use (TOU) tariff templates as an **opt-in localization pack**, keeping the default global MCP surface lean and IEEE/ANSI-first.

## Enable the China Pack in MCP

```json
{
  "mcpServers": {
    "voltpilot": {
      "command": "uvx",
      "args": ["voltpilot", "--cn", "--standard", "cn_dlt2041_2025"]
    }
  }
}
```

Passing `--cn` (or setting `VOLTPILOT_ENABLE_CN=1`) adds:
- MCP Tool **`estimate_bess_economics`** (ideal owner arbitrage vs. QSTS-coupled voltage-governance dispatch)
- MCP Resource **`voltpilot://tariffs`** (Zhejiang, Guangdong, Jiangsu, Yunnan 10 kV templates)

## Built-in Chinese Grid Standards & Feeder

| Artifact | ID | Key Parameters |
| --- | --- | --- |
| Feeder | `cn_10kv_demo` | 50 Hz, 110/10.5 kV 5 MVA OLTC substation, 12-bus radial feeder (YJV150 / LGJ120 / LGJ70), 9.5 km main trunk |
| Standard | `cn_dlt2041_2025` | DL/T 2041-2025 & GB/T 12325: 10 kV ±7% (`0.93–1.07 p.u.`), reverse loading Green `≤ 80%` / Red `> 100%`, short-circuit `k_ibdg = 1.2` |
| Standard | `cn_dlt2041_2019` | Legacy DL/T 2041-2019 reference for policy-diff testing (`diff_runs`) |

## Verified Case Study: When Voltage Governance Destroys BESS Arbitrage

On `cn_10kv_demo` (`b8`: `2,800 kW` clear-sky PV + `600 kW` evening EV + `1,100 kW / 2,200 kWh` BESS, CAPEX `220 万元`, `0.72` eq. cycles/day, `0 kW` demand shave, cyclic SOC drift `-330.0 kWh` neutralized at lower-quartile tariff):

| Province Template | Ideal Owner Arbitrage (10k CNY/yr) | Grid-Obligated Governance Dispatch (10k CNY/yr) | Governance Opportunity Cost (10k CNY/yr) | Revenue Retained | Static Payback |
| --- | ---: | ---: | ---: | ---: | --- |
| `zhejiang_10kv` | `108.16` | **`15.95`** | `92.22` | `14.7%` | `2.10 → 17.39 yr` |
| `guangdong_10kv` | `101.22` | **`-6.60`** | `107.82` | `-6.5%` | **No payback** (forced midday charge at `1.14–1.38` peak/sharp vs. `0.68` evening flat discharge) |
| `jiangsu_10kv` | `92.67` | **`24.27`** | `68.40` | `26.2%` | `2.46 → 10.49 yr` |
| `yunnan_10kv` | `51.27` | **`12.58`** | `38.68` | `24.5%` | `4.59 → 23.70 yr` |

## Cross-Regime Falsification on `cn_10kv_demo` (`b8`)

| Proposal (`0.70x` midday) | Light Load (`0.40x`) | Evening Peak (`1.35x, PV=0`) | 24h QSTS SOC | Verdict |
| --- | --- | --- | --- | --- |
| `2.6 MW` `oltc_tap (-4 V)` (`GREEN`) | `GREEN` (`1.0488 p.u.`) | **`YELLOW` (`0.9386 p.u. @ b8`)**, green cap `1.23x` | N/A | `CONDITIONAL_PASS_NEEDS_CHECK` |
| `2.6 MW` `bess_shaving` (`182 万`, `GREEN`) | **`RED` (`1.0745 p.u. @ b8`)**, green floor `0.68x` | `GREEN` (`0.9636 p.u.`) | Saturates `90.0%` at `14:00/15:00` | **`FALSIFIED_IN_COUNTER_REGIME`** |
| `3.5 MW` `oltc_tap (-8 V)` (`YELLOW`) | `YELLOW` (`1.0483 p.u.`) | **`RED` (`0.90485 p.u. @ b8`)** | N/A | **`FALSIFIED_IN_COUNTER_REGIME`** |

![VoltPilot v0.4 Cross-Regime Review & QSTS Coupled Economics](assets/demo_v04_review.png)

## Optional Visual Review Workbench (Streamlit)

```bash
pip install "voltpilot[app]"
streamlit run app/streamlit_app.py
```

For the full Chinese overview and multi-model evaluation tables, see [README_zh.md](../README_zh.md).
