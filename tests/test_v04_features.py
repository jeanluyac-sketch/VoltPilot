"""Tests for VoltPilot v0.4 review-grade upgrades: persistent SQLite ledger, provenance, multi-objective matrix, cross-regime falsification, diff_runs, and QSTS-coupled economics."""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path

from voltpilot.service import VoltPilotService
from voltpilot.standards import GRADE_ZH_MAP


def test_honest_green_wording_avoids_unconditional_approval() -> None:
    assert "即报即接" not in GRADE_ZH_MAP["GREEN"]
    assert "复核" in GRADE_ZH_MAP["GREEN"]


def test_sqlite_persistent_ledger_survives_restart_and_bundle_integrity(tmp_path: Path) -> None:
    ledger_root = tmp_path / "office_a"
    svc1 = VoltPilotService(output_dir=ledger_root)
    pf = svc1.run_power_flow(
        feeder_id="cn_10kv_demo",
        load_scale=0.7,
        modifications=[{"bus": "b8", "der_type": "pv", "kw": 2600.0}],
        label="v1_midday",
        param_provenance={"feeder_model": "measured", "load_scale": "assumed"},
    )
    assert pf["ok"] is True
    rid1 = pf["run_id"]
    assert pf["data"]["feeder_sha256"] and len(pf["data"]["feeder_sha256"]) == 16
    assert pf["data"]["param_provenance"]["feeder_model"] == "measured"
    assert pf["data"]["param_provenance"]["load_scale"] == "assumed"

    q1 = svc1.run_qsts_24h(feeder_id="cn_10kv_demo", pv_bus="b8", pv_kw=2200.0, bess_bus="b8", bess_kw=500.0)
    assert q1["ok"] is True
    qid = q1["data"]["qsts_id"]

    # Simulate process restart with a brand new service pointing to the same directory
    svc2 = VoltPilotService(output_dir=ledger_root)
    recovered = svc2.store.get(rid1)
    assert recovered is not None
    assert recovered.label == "v1_midday"
    assert recovered.feeder_sha256 == pf["data"]["feeder_sha256"]
    assert recovered.param_provenance["feeder_model"] == "measured"
    assert svc2.qsts_store.get(qid) is not None

    # Creating a new snapshot after restart must advance counter cleanly without DUPLICATE_RUN_ID
    pf2 = svc2.run_power_flow(feeder_id="cn_10kv_demo", label="after_restart")
    assert pf2["ok"] is True and pf2["run_id"] != rid1

    # Export reproducible JSON bundle, verify tamper detection, and import into colleague's fresh workspace
    bundle_env = svc2.export_evidence_bundle([rid1, pf2["run_id"]])
    assert bundle_env["ok"] is True
    bundle = bundle_env["data"]
    assert bundle["snapshot_count"] == 2 and len(bundle["integrity_sha256"]) == 64

    tampered = deepcopy(bundle)
    tampered["snapshots"][0]["metrics"]["v_max_pu"] = 1.0001
    svc_colleague = VoltPilotService(output_dir=tmp_path / "office_b")
    bad_imp = svc_colleague.import_evidence_bundle(tampered)
    assert bad_imp["ok"] is False and bad_imp["error_code"] == "BUNDLE_INTEGRITY_MISMATCH"

    good_imp = svc_colleague.import_evidence_bundle(bundle)
    assert good_imp["ok"] is True
    assert set(good_imp["data"]["imported_run_ids"]) == {rid1, pf2["run_id"]}
    assert svc_colleague.store.require(rid1).label == "v1_midday"


def test_multi_objective_matrix_exposes_capex_vs_loss_conflict(tmp_path: Path) -> None:
    svc = VoltPilotService(output_dir=tmp_path)
    hc = svc.evaluate_der_hosting(
        feeder_id="cn_10kv_demo",
        bus_name="b8",
        der_type="pv",
        target_kw=2600.0,
        load_scale=0.7,
        standard_profile="cn_dlt2041_2025",
    )
    assert hc["ok"] is True

    # Default objective keeps lowest_loss for Eval v1/v2 backward compatibility
    mit_loss = svc.compare_mitigations(base_run_id=hc["run_id"], capex_cny_per_wh=1.0)
    assert mit_loss["ok"] is True
    d = mit_loss["data"]
    assert d["objective"] == "lowest_loss"
    assert d["recommended_strategy"] == "bess_shaving"
    assert d["objective_conflict"] is True
    assert d["rankings_by_objective"]["lowest_capex"]["strategy"] == "oltc_tap"
    assert d["rankings_by_objective"]["lowest_capex"]["estimated_capex_wan_cny"] == 0.0
    assert d["rankings_by_objective"]["lowest_loss"]["strategy"] == "bess_shaving"
    assert d["rankings_by_objective"]["lowest_loss"]["estimated_capex_wan_cny"] == 182.0
    assert all(row["params"].get("missing_evidence") for row in d["comparisons"])

    # Explicitly choosing lowest_capex promotes zero-CAPEX OLTC to rank #1
    mit_capex = svc.compare_mitigations(base_run_id=hc["run_id"], objective="lowest_capex")
    assert mit_capex["ok"] is True
    assert mit_capex["data"]["recommended_strategy"] == "oltc_tap"
    assert mit_capex["data"]["comparisons"][0]["strategy"] == "oltc_tap"


def test_review_proposal_catches_evening_undervoltage_and_load_flip(tmp_path: Path) -> None:
    svc = VoltPilotService(output_dir=tmp_path)
    hc = svc.evaluate_der_hosting(
        feeder_id="cn_10kv_demo",
        bus_name="b8",
        der_type="pv",
        target_kw=3500.0,
        load_scale=0.7,
    )
    mit = svc.compare_mitigations(base_run_id=hc["run_id"], strategies=["oltc_tap"])
    oltc_rid = mit["data"]["comparisons"][0]["run_id"]

    # Aggressive -8V OLTC setpoint tested under post-sunset evening heavy load (1.4x, PV=0)
    rev = svc.review_proposal(
        run_id=oltc_rid,
        load_scale_min=0.4,
        load_scale_max=1.4,
        evening_load_scale=1.4,
        check_qsts_soc=True,
        check_short_circuit=True,
    )
    assert rev["ok"] is True
    rd = rev["data"]
    assert rd["evening_peak_check"]["flipped_worse"] is True
    assert rd["evening_peak_check"]["grade"] in ("YELLOW", "RED")
    assert rd["flip_count"] >= 1
    assert rd["review_verdict"] in ("FALSIFIED_IN_COUNTER_REGIME", "CONDITIONAL_PASS_NEEDS_CHECK")
    assert len(rd["counter_run_ids"]) >= 2
    assert all(svc.store.get(cid) is not None for cid in rd["counter_run_ids"])
    card = rd["reviewer_card"]
    for key in ("verified_on_snapshot", "evidence_gaps", "flip_conditions_summary", "highest_leverage_next_step", "reproducibility"):
        assert key in card and card[key]


def test_diff_runs_pinpoints_policy_and_load_changes(tmp_path: Path) -> None:
    svc = VoltPilotService(output_dir=tmp_path)
    r19 = svc.run_power_flow(
        "cn_10kv_demo",
        standard_profile="cn_dlt2041_2019",
        load_scale=0.5,
        modifications=[{"bus": "b3", "der_type": "pv", "kw": 5250.0}],
        label="old_2019",
    )
    r25 = svc.run_power_flow(
        "cn_10kv_demo",
        standard_profile="cn_dlt2041_2025",
        load_scale=0.5,
        modifications=[{"bus": "b3", "der_type": "pv", "kw": 5250.0}],
        label="new_2025",
    )
    diff = svc.diff_runs(r19["run_id"], r25["run_id"])
    assert diff["ok"] is True
    dd = diff["data"]
    assert dd["grade_changed"] is True
    assert dd["grade_transition"] == "RED -> YELLOW"
    assert any(ch["field"] == "standard_profile" for ch in dd["input_changes"])
    assert dd["metric_deltas"]["v_max_pu"]["delta"] == 0.0
    assert any("判定标准" in c for c in dd["likely_root_causes"])


def test_qsts_coupled_economics_quantifies_governance_opportunity_cost(tmp_path: Path) -> None:
    svc = VoltPilotService(output_dir=tmp_path)
    q = svc.run_qsts_24h(
        feeder_id="cn_10kv_demo",
        pv_bus="b8",
        pv_kw=2800.0,
        ev_bus="b8",
        ev_kw=600.0,
        bess_bus="b8",
        bess_kw=1100.0,
        bess_kwh=2200.0,
    )
    assert q["ok"] is True
    qid = q["data"]["qsts_id"]

    eco = svc.estimate_bess_economics(
        bess_kw=1100.0,
        bess_kwh=2200.0,
        tariff_profile="zhejiang_10kv",
        capex_cny_per_wh=1.0,
        demand_shave_kw=250.0,
        qsts_id=qid,
    )
    assert eco["ok"] is True
    ed = eco["data"]
    assert ed["valuation_mode"] == "dual_coupled_qsts"
    qc = ed["qsts_coupled"]
    assert qc["qsts_id"] == qid
    assert len(qc["hourly_cashflow"]) == 24
    assert qc["daily_charge_kwh"] > 0 and qc["daily_discharge_kwh"] > 0
    comp = qc["ideal_vs_obligated"]
    assert comp["ideal_annual_tou_wan_cny"] > comp["obligated_annual_tou_wan_cny"]
    assert comp["governance_opportunity_cost_wan_cny_per_yr"] > 0
    assert qc["stakeholder_conflict_note"]


def test_reports_render_feeder_sha256_and_provenance(tmp_path: Path) -> None:
    svc = VoltPilotService(output_dir=tmp_path)
    pf = svc.run_power_flow(
        "cn_10kv_demo",
        load_scale=0.75,
        param_provenance={"feeder_model": "measured", "load_scale": "measured"},
    )
    rep = svc.generate_audit_report([pf["run_id"]], language="zh", export_html=True)
    assert rep["ok"] is True
    sha = pf["data"]["feeder_sha256"]
    assert sha in rep["data"]["markdown"]
    assert "feeder_model=measured" in rep["data"]["markdown"]
    assert sha in rep["data"]["html"]
    assert "VoltPilot v0.4" in rep["data"]["html"]
