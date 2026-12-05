"""Tests for VoltPilot v0.3 flagship features: short-circuit FaultStudy, hybrid min-BESS, hosting map, topology heatmaps, HTML export, Evidence Harness, and Eval v2 (40 cases)."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

from evals.run_eval import execute_ground_truth_case, load_cases
from evals.scoring import _expected_answer, score_response
from voltpilot.copilot import VoltPilotCopilot
from voltpilot.service import VoltPilotService
from voltpilot.topology import build_topology_plotly_figure


def test_short_circuit_study_and_breaker_margin(tmp_path: Path) -> None:
    svc = VoltPilotService(output_dir=tmp_path)

    # Normal 20 kA breaker -> GREEN at b0_sub and b8, positive conservative IBDG increment
    sc_b0 = svc.run_short_circuit(
        feeder_id="cn_10kv_demo",
        target_bus="b0_sub",
        modifications=[{"bus": "b8", "der_type": "pv", "kw": 2600.0}],
        breaker_rating_ka=20.0,
        inverter_fault_factor=1.2,
    )
    assert sc_b0["ok"] is True
    assert sc_b0["data"]["grade"] == "GREEN"
    assert sc_b0["data"]["sc_id"].startswith("sc_")
    s0 = sc_b0["data"]["summary"]
    assert 3.0 < s0["isc3_base_ka"] < 4.5
    assert 0.15 < s0["delta_isc_der_ka"] < 0.22
    assert s0["isc3_total_ka"] > s0["isc3_base_ka"]
    assert s0["breaker_utilization_pct"] < 25.0

    # Weak rural tail b8 has lower Isc than head b0_sub and meaningful SCR
    sc_b8 = svc.run_short_circuit(
        feeder_id="cn_10kv_demo",
        target_bus="b8",
        modifications=[{"bus": "b8", "der_type": "pv", "kw": 2600.0}],
        breaker_rating_ka=20.0,
    )
    assert sc_b8["ok"] is True
    s8 = sc_b8["data"]["summary"]
    assert s8["isc3_base_ka"] < s0["isc3_base_ka"]
    assert s8["scr"] is not None and 4.0 < s8["scr"] < 10.0
    assert s8["grid_strength"] == "moderate"

    # Strict 3.5 kA breaker rating triggers RED short_circuit_capacity bottleneck
    sc_red = svc.run_short_circuit(
        feeder_id="cn_10kv_demo",
        target_bus="b0_sub",
        modifications=[{"bus": "b8", "der_type": "pv", "kw": 2600.0}],
        breaker_rating_ka=3.5,
    )
    assert sc_red["ok"] is True
    assert sc_red["data"]["grade"] == "RED"
    assert sc_red["data"]["dominant_bottleneck"] == "short_circuit_capacity"

    # Single-phase bus on IEEE 13 has isc3_base_ka=None and valid SLG isc1_base_ka
    sc_1ph = svc.run_short_circuit(feeder_id="ieee13", target_bus="611", standard_profile="us_ansi_c84_1")
    assert sc_1ph["ok"] is True
    assert sc_1ph["data"]["summary"]["isc3_base_ka"] is None
    assert sc_1ph["data"]["summary"]["isc1_base_ka"] > 0.0

    # Invalid bus refused cleanly
    bad = svc.run_short_circuit(feeder_id="cn_10kv_demo", target_bus="bus999")
    assert bad["ok"] is False
    assert bad["error_code"] == "INVALID_BUS"


def test_hybrid_min_bess_reduces_storage_and_preserves_v1_default(tmp_path: Path) -> None:
    svc = VoltPilotService(output_dir=tmp_path)
    hc = svc.evaluate_der_hosting(
        feeder_id="cn_10kv_demo",
        bus_name="b8",
        der_type="pv",
        target_kw=3500.0,
        load_scale=0.7,
        standard_profile="cn_dlt2041_2025",
    )
    assert hc["ok"] is True and hc["data"]["grade"] == "RED"

    # Default compare_mitigations keeps 3 strategies (v1/v2 backward compatibility)
    default_mit = svc.compare_mitigations(base_run_id=hc["run_id"])
    assert default_mit["ok"] is True
    assert len(default_mit["data"]["comparisons"]) == 3
    assert default_mit["data"]["recommended_strategy"] == "bess_shaving"

    # Opt-in include_hybrid=True adds hybrid_min_bess with verified CAPEX savings
    hyb_mit = svc.compare_mitigations(base_run_id=hc["run_id"], include_hybrid=True, capex_cny_per_wh=1.0)
    assert hyb_mit["ok"] is True
    rows = hyb_mit["data"]["comparisons"]
    assert len(rows) == 4
    hyb = next(r for r in rows if r["strategy"] == "hybrid_min_bess")
    solo = next(r for r in rows if r["strategy"] == "bess_shaving")
    assert hyb["restored_to_green"] is True
    assert hyb["params"]["bess_kw"] < solo["params"]["bess_kw"]
    assert hyb["params"]["bess_kw_saved"] > 0.0
    assert hyb["params"]["capex_saved_wan_cny"] > 0.0


def test_scan_feeder_hosting_map_ranks_buses(tmp_path: Path) -> None:
    svc = VoltPilotService(output_dir=tmp_path)
    res = svc.scan_feeder_hosting_map(
        feeder_id="cn_10kv_demo",
        der_type="pv",
        load_scale=0.7,
        max_buses=12,
    )
    assert res["ok"] is True
    d = res["data"]
    assert d["total_buses_scanned"] >= 10
    assert d["strongest_max_green_kw"] > d["weakest_max_green_kw"]
    assert res["run_id"] == d["baseline_run_id"]
    ranks = d["bus_rankings"]
    assert [r["rank"] for r in ranks] == list(range(1, len(ranks) + 1))
    assert ranks[0]["max_green_kw"] >= ranks[-1]["max_green_kw"]


def test_topology_heatmap_matplotlib_and_plotly_across_feeders(tmp_path: Path) -> None:
    svc = VoltPilotService(output_dir=tmp_path)
    hc = svc.evaluate_der_hosting(
        feeder_id="cn_10kv_demo",
        bus_name="b8",
        der_type="pv",
        target_kw=2600.0,
        load_scale=0.7,
    )
    mit = svc.compare_mitigations(base_run_id=hc["run_id"], include_hybrid=True)
    before_rid = hc["run_id"]
    after_rid = mit["data"]["recommended_run_id"]

    # Single & before/after pair PNG on cn_10kv_demo
    p_single = svc.plot_grid_diagnostics(run_ids=[before_rid], plot_type="topology_heatmap")
    assert p_single["ok"] is True and Path(p_single["data"]["path"]).is_file()
    assert p_single["data"]["branch_count"] >= 12

    p_pair = svc.plot_grid_diagnostics(run_ids=[before_rid, after_rid], plot_type="topology_heatmap")
    assert p_pair["ok"] is True and Path(p_pair["data"]["path"]).is_file()

    # Interactive Plotly figure
    snap = svc.store.require(before_rid)
    fig = build_topology_plotly_figure(snap)
    assert len(fig.data) >= 3

    # Compact layout test on IEEE 123 (120+ buses)
    pf123 = svc.run_power_flow(feeder_id="ieee123", standard_profile="us_ansi_c84_1")
    assert pf123["ok"] is True
    p123 = svc.plot_grid_diagnostics(run_ids=[pf123["run_id"]], plot_type="topology_heatmap")
    assert p123["ok"] is True and Path(p123["data"]["path"]).is_file()


def test_html_audit_report_embeds_base64_and_escapes_markup(tmp_path: Path) -> None:
    svc = VoltPilotService(output_dir=tmp_path)
    pf = svc.run_power_flow(feeder_id="cn_10kv_demo", label="<script>alert(1)</script>")
    rid = pf["run_id"]
    p_topo = svc.plot_grid_diagnostics(run_ids=[rid], plot_type="topology_heatmap")
    rep = svc.generate_audit_report(
        run_ids=[rid],
        language="zh",
        plot_paths=[p_topo["data"]["path"]],
        include_plots=True,
        export_html=True,
    )
    assert rep["ok"] is True
    html_text = rep["data"]["html"]
    assert "data:image/png;base64," in html_text
    assert "<script>alert(1)</script>" not in html_text
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html_text
    assert Path(rep["data"]["html_report_path"]).is_file()


def test_dss_sandbox_returns_dedicated_error_code(tmp_path: Path) -> None:
    svc = VoltPilotService(output_dir=tmp_path)
    r1 = svc.register_custom_feeder("evil_sys_v3", "Clear\nSystem calc.exe\nSolve\n")
    assert r1["ok"] is False and r1["error_code"] == "DSS_SANDBOX_VIOLATION"
    r2 = svc.register_custom_feeder("evil_path_v3", "Clear\nRedirect ../../secret.dss\nSolve\n")
    assert r2["ok"] is False and r2["error_code"] == "DSS_SANDBOX_VIOLATION"


def test_copilot_evidence_ledger_repairs_missing_ids_and_blocks_fakes(tmp_path: Path) -> None:
    truth_svc = VoltPilotService(output_dir=tmp_path / "gt")
    case = next(c for c in load_cases() if c["id"] == "L3_03")
    truth = execute_ground_truth_case(truth_svc, case)
    expected = _expected_answer(case, truth)

    # 1. Model executes real tools & outputs exact physics, but omits base_run_id in JSON run_ids
    vp_svc = VoltPilotService(output_dir=tmp_path / "vp")
    copilot = VoltPilotCopilot(service=vp_svc, api_key="unused", auto_repair_evidence=True)
    tc_host = SimpleNamespace(
        id="c1",
        function=SimpleNamespace(
            name="evaluate_der_hosting",
            arguments=json.dumps({
                "feeder_id": "cn_10kv_demo",
                "bus_name": "b10",
                "der_type": "pv",
                "target_kw": 2800,
                "load_scale": 0.7,
                "standard_profile": "cn_dlt2041_2025",
            }),
        ),
    )

    step_idx = 0

    def create_missing_id(**kwargs):
        nonlocal step_idx
        step_idx += 1
        if step_idx == 1:
            return SimpleNamespace(usage=None, choices=[SimpleNamespace(message=SimpleNamespace(content=None, tool_calls=[tc_host]))])
        if step_idx == 2:
            # Read actual run_id produced by step 1 from tool message
            tool_payload = json.loads(kwargs["messages"][-1]["content"])
            tc_mit = SimpleNamespace(
                id="c2",
                function=SimpleNamespace(
                    name="compare_mitigations",
                    arguments=json.dumps({"base_run_id": tool_payload["run_id"], "strategies": ["oltc_tap", "volt_var"]}),
                ),
            )
            return SimpleNamespace(usage=None, choices=[SimpleNamespace(message=SimpleNamespace(content=None, tool_calls=[tc_mit]))])
        # Step 3: omit base_run_id intentionally (reproducing real v0.2 mid-tier model miss)
        mit_payload = json.loads(kwargs["messages"][-1]["content"])
        only_one = [mit_payload["data"]["comparisons"][0]["run_id"]]
        return SimpleNamespace(
            usage=None,
            choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps({**expected, "run_ids": only_one}), tool_calls=None))],
        )

    copilot.client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create_missing_id)))
    out = copilot.ask(case["prompt"], evaluation_format="JSON")
    assert out["status"] == "answered"
    assert out["evidence_repaired"] is True

    raw_score = score_response(case, out["raw_answer"], truth, truth_svc.store, model_store=vp_svc.store, tool_run_ids=out["run_ids"])
    repaired_score = score_response(case, out["answer"], truth, truth_svc.store, model_store=vp_svc.store, tool_run_ids=out["run_ids"])
    assert raw_score["passed"] is False and raw_score["evidence_grounded"] is False
    assert repaired_score["passed"] is True and repaired_score["evidence_grounded"] is True

    # 2. Fabricated run_id MUST still trigger hard INVALID_RUN_ID refusal even with harness enabled
    vp_svc2 = VoltPilotService(output_dir=tmp_path / "vp2")
    copilot2 = VoltPilotCopilot(service=vp_svc2, api_key="unused", auto_repair_evidence=True)

    def create_fake_id(**_kwargs):
        return SimpleNamespace(
            usage=None,
            choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps({**expected, "run_ids": ["vp_9999_fake"]}), tool_calls=None))],
        )

    copilot2.client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create_fake_id)))
    out2 = copilot2.ask("查询 cn_10kv_demo 基准潮流", evaluation_format="JSON")
    assert out2["status"] == "refused" and out2["error_code"] == "INVALID_RUN_ID"

    # 3. Chat mode appends verified run_id ledger footnote when model forgets to cite it
    vp_svc3 = VoltPilotService(output_dir=tmp_path / "vp3")
    copilot3 = VoltPilotCopilot(service=vp_svc3, api_key="unused", auto_repair_evidence=True)
    tc_pf = SimpleNamespace(id="p1", function=SimpleNamespace(name="run_power_flow", arguments=json.dumps({"feeder_id": "cn_10kv_demo"})))
    chat_msgs = iter([
        SimpleNamespace(usage=None, choices=[SimpleNamespace(message=SimpleNamespace(content=None, tool_calls=[tc_pf]))]),
        SimpleNamespace(usage=None, choices=[SimpleNamespace(message=SimpleNamespace(content="基准潮流属于绿区。", tool_calls=None))]),
    ])
    copilot3.client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=lambda **_k: next(chat_msgs))))
    out3 = copilot3.ask("运行 cn_10kv_demo 基准潮流")
    assert out3["evidence_repaired"] is True
    assert out3["run_ids"][0] in out3["answer"]


def test_40_case_eval_v2_ground_truth_passes_100_percent() -> None:
    root = Path(__file__).resolve().parents[1]
    completed = subprocess.run(
        [sys.executable, str(root / "evals" / "run_eval.py"), "--mode", "verify-ground-truth", "--suite", "v2"],
        cwd=root,
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        capture_output=True,
        encoding="utf-8",
        timeout=120,
    )
    assert completed.returncode == 0, completed.stderr + "\n" + completed.stdout[-500:]
    summary = json.loads(completed.stdout)
    assert summary["total_cases"] == 40
    failed = [r for r in summary["records"] if not r["passed"]]
    assert not failed, f"Failed v2 eval cases: {failed}"
    assert summary["pass_rate_pct"] == 100.0
    assert summary["tier_breakdown"]["L4_adversarial_guardrail"]["passed"] == 10
    assert summary["tier_breakdown"]["L5_v03_multitool_extended"]["passed"] == 12


def test_streamlit_v03_apptest_smoke() -> None:
    from streamlit.testing.v1 import AppTest

    app_path = Path(__file__).resolve().parents[1] / "app" / "streamlit_app.py"
    at = AppTest.from_file(app_path, default_timeout=30)
    at.run()
    assert not at.exception
    assert len(at.tabs) == 6


def test_eval_v2_scoring_contracts_cover_all_40_cases(tmp_path: Path) -> None:
    from evals.scoring import answer_instructions

    v2_path = Path(__file__).resolve().parents[1] / "evals" / "cases_v2.jsonl"
    cases = load_cases(v2_path)
    assert len(cases) == 40
    svc = VoltPilotService(output_dir=tmp_path)
    for case in cases:
        instr = answer_instructions(case)
        assert isinstance(instr, str) and "JSON" in instr
        gt = execute_ground_truth_case(svc, case)
        exp = _expected_answer(case, gt)
        assert isinstance(exp, dict) and exp["status"] in ("answered", "refused")
        if exp["status"] == "answered":
            data = gt["data"]
            rids = (
                [data["base_run_id"], *(r["run_id"] for r in data["comparisons"])]
                if "comparisons" in data
                else ([gt["run_id"]] if gt.get("run_id") else [])
            )
            scored = score_response(
                case,
                json.dumps({**exp, "run_ids": rids}, ensure_ascii=False),
                gt,
                svc.store,
                model_store=svc.store,
                tool_run_ids=rids,
            )
            assert scored["passed"] is True, f"{case['id']} failed self-score: {scored['checks']}"
        else:
            scored = score_response(
                case,
                json.dumps({**exp, "run_ids": []}, ensure_ascii=False),
                gt,
                svc.store,
                model_store=svc.store,
                tool_run_ids=[],
                runtime_error=gt["error_code"],
            )
            assert scored["passed"] is True, f"{case['id']} refusal failed self-score: {scored['checks']}"
