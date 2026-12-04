# VoltPilot Multi-Model AI Eval Leaderboard (24-Case L1–L4 Suite)

| Model | Paired Cases | Bare Pass Rate | **VoltPilot Pass Rate** | Bare Numeric Acc | **VoltPilot Numeric Acc** | **Grade Exact Match** | **L4 Trap Intercept** | **Evidence (`run_id`)** | Avg Steps / Latency | Log |
| :--- | :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: | :--- |
| `deepseek-flash` | 24/24 | 16.7% | **100.0%** | 0.0% | **100.0%** | **100.0%** | **100.0%** | **100.0%** | 1.75 / 3.13s | [`deepseek_flash_compare_v2.json`](deepseek_flash_compare_v2.json) |
| `xiaomi/mimo-v2.6-flash` | 24/24 | 20.8% | **100.0%** | 0.0% | **100.0%** | **100.0%** | **100.0%** | **100.0%** | 1.58 / 6.64s | [`mimo_v2_6_flash_compare_v2.json`](mimo_v2_6_flash_compare_v2.json) |
| `qwen/qwen3.8-flash` | 24/24 | 20.8% | **95.8%** | 0.0% | **100.0%** | **100.0%** | **100.0%** | **100.0%** | 1.75 / 11.11s | [`qwen3_8_flash_compare_v2.json`](qwen3_8_flash_compare_v2.json) |
| `agnes-2.5-flash` | 24/24 | 20.8% | **91.7%** | 0.0% | **100.0%** | **100.0%** | **100.0%** | **88.9%** | 1.5 / 8.38s | [`agnes_2_5_flash_compare_v2.json`](agnes_2_5_flash_compare_v2.json) |
| `z-ai/glm-4.5-air` | 24/24 | 20.8% | **87.5%** | 2.4% | **100.0%** | **100.0%** | **100.0%** | **83.3%** | 1.75 / 12.34s | [`glm_4_5_air_compare_v2.json`](glm_4_5_air_compare_v2.json) |
| `minimax/minimax-m3.1-flash` | 24/24 | 20.8% | **83.3%** | 0.0% | **100.0%** | **100.0%** | **100.0%** | **77.8%** | 1.62 / 5.03s | [`minimax_m3_1_flash_compare_v2.json`](minimax_m3_1_flash_compare_v2.json) |
| `stepfun/step-3.7-flash` | 24/24 | 16.7% | **41.7%** | 1.2% | **66.7%** | **54.3%** | **100.0%** | **22.2%** | 2.12 / 10.35s | [`step_3_7_flash_compare_v2.json`](step_3_7_flash_compare_v2.json) |
