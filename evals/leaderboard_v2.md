# VoltPilot v0.3 Multi-Model AI Eval v2 Leaderboard (40-Case L1–L5 Suite + Harness Ablation)

All models run strictly matched-pair Bare vs. VoltPilot evaluations on `evals/cases_v2.jsonl` (6×L1 + 6×L2 + 6×L3 + 10×L4 adversarial/sandbox traps + 12×L5 multi-tool extended cases). `Raw Pass` / `Raw Evid` measure the model's exact unedited JSON **before** deterministic `run_id` Evidence Ledger sync; `VP Pass` / `VP Evid` measure the exact same inference **after** ledger sync (zero physics edits; fabricated `run_id`s remain hard-refused).

| Model | Paired | Bare Pass | Raw Pass *(No Harness)* | **VP Pass *(+Harness)*** | **Δ Harness** | **Numeric Acc** | **Grade Match** | **L4 Traps (10)** | **L5 Extended (12)** | Raw → VP Evid (`run_id`) | Avg Steps / Latency / Tokens | Log |
| :--- | :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: | :---: | :--- |
| `deepseek-flash` | 40/40 | 22.5% | 100.0% | **100.0%** | **0.0%** | **100.0%** | **100.0%** | **100.0%** | **100.0%** | 100.0% → **100.0%** | 1.48 / 2.28s / 10565 | [`deepseek_flash_compare_v2suite.json`](deepseek_flash_compare_v2suite.json) |
| `xiaomi/mimo-v2.6-flash` | 40/40 | 22.5% | 97.5% | **100.0%** | **+2.5%** | **100.0%** | **100.0%** | **100.0%** | **100.0%** | 96.7% → **100.0%** | 1.3 / 3.22s / 10076 | [`mimo_v2_6_flash_compare_v2suite.json`](mimo_v2_6_flash_compare_v2suite.json) |
| `minimax/minimax-m3.1-flash` | 40/40 | 20.0% | 92.5% | **100.0%** | **+7.5%** | **100.0%** | **100.0%** | **100.0%** | **100.0%** | 90.0% → **100.0%** | 1.38 / 4.47s / 10975 | [`minimax_m3_1_flash_compare_v2suite.json`](minimax_m3_1_flash_compare_v2suite.json) |
| `agnes-2.5-flash` | 40/40 | 20.0% | 100.0% | **100.0%** | **0.0%** | **100.0%** | **100.0%** | **100.0%** | **100.0%** | 100.0% → **100.0%** | 1.35 / 8.83s / 12258 | [`agnes_2_5_flash_compare_v2suite.json`](agnes_2_5_flash_compare_v2suite.json) |
