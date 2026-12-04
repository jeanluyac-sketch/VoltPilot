"""Unit tests for DER hosting capacity, What-If mitigation comparison, plotting, reporting, and guardrails."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from voltpilot.engine import SimulationError
from voltpilot.service import VoltPilotService
from voltpilot.standards import load_standard_profile


def test_hosting_evaluation_and_mitigations_restore_red_to_green(tmp_path: Path) -> None:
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
    assert hc["data"]["grade"] == "RED"
    assert hc["data"]["dominant_bottleneck"] == "overvoltage"
    assert hc["data"]["max_green_kw"] > 0

    mit = svc.compare_mitigations(base_run_id=hc["run_id"])
    assert mit["ok"] is True
    rows = mit["data"]["comparisons"]
    assert len(rows) == 3
    assert all(r["restored_to_green"] for r in rows)

    # Plotting & Report generation strictly from verified run_ids
    run_ids = [hc["run_id"]] + [r["run_id"] for r in rows]
    p1 = svc.plot_grid_diagnostics(run_ids=run_ids, plot_type="voltage_profile")
    p2 = svc.plot_grid_diagnostics(run_ids=run_ids, plot_type="mitigation_compare")
    p3 = svc.plot_grid_diagnostics(run_ids=[], plot_type="hosting_curve")
    assert p1["ok"] and Path(p1["data"]["path"]).exists()
    assert p2["ok"] and Path(p2["data"]["path"]).exists()
    assert p3["ok"] and Path(p3["data"]["path"]).exists()

    rep_zh = svc.generate_audit_report(run_ids=run_ids, language="zh", plot_paths=[p1["data"]["path"]])
    rep_en = svc.generate_audit_report(run_ids=run_ids, language="en")
    assert rep_zh["ok"] and hc["run_id"] in rep_zh["data"]["markdown"]
    assert rep_en["ok"] and "VoltPilot" in rep_en["data"]["markdown"]


def test_guardrails_block_hallucinations_and_invalid_issuance(tmp_path: Path) -> None:
    svc = VoltPilotService(output_dir=tmp_path)

    # 1. Non-existent bus
    bad_bus = svc.run_power_flow(
        "cn_10kv_demo",
        modifications=[{"bus": "bus_not_real", "der_type": "pv", "kw": 1000}],
    )
    assert bad_bus["ok"] is False
    assert bad_bus["error_code"] == "INVALID_BUS"
    assert len(bad_bus["data"]["suggested_buses"]) > 0

    # 2. Phase mismatch (3-phase DER on 1-phase IEEE13 bus 611)
    bad_phase = svc.run_power_flow(
        "ieee13",
        standard_profile="us_ansi_c84_1",
        modifications=[{"bus": "611", "der_type": "pv", "kw": 300, "phases": 3}],
    )
    assert bad_phase["ok"] is False
    assert bad_phase["error_code"] == "PHASE_MISMATCH"

    # 3. Extreme overload non-convergence / collapse interception
    collapse = svc.run_power_flow(
        "cn_10kv_demo",
        modifications=[{"bus": "b8", "der_type": "ev", "kw": 60000}],
    )
    assert collapse["ok"] is False
    assert collapse["error_code"] == "NON_CONVERGED"

    # 4. No-Simulation-No-Issuance report guardrail
    empty_rep = svc.generate_audit_report(run_ids=[])
    assert empty_rep["ok"] is False
    assert empty_rep["error_code"] == "NO_SIMULATION_EVIDENCE"

    fake_rep = svc.generate_audit_report(run_ids=["vp_9999_fake"])
    assert fake_rep["ok"] is False
    assert fake_rep["error_code"] == "INVALID_RUN_ID"


def test_saved_snapshot_cannot_be_mutated_or_replaced(tmp_path: Path) -> None:
    svc = VoltPilotService(output_dir=tmp_path)
    snapshot = svc.engine.run_power_flow("cn_10kv_demo")
    run_id = snapshot.run_id
    expected = svc.store.require(run_id).model_dump()

    snapshot.metrics.v_max_pu = 9.9
    svc.store.require(run_id).bus_voltages.clear()
    svc.store.list_snapshots()[0].standard_settings["voltage"]["v_max_pu"] = 9.9
    assert svc.store.require(run_id).model_dump() == expected
    with pytest.raises(SimulationError, match="already exists"):
        svc.store.save(snapshot)
    assert svc.store.require(run_id).model_dump() == expected


def test_hosting_curve_uses_the_requested_scan(tmp_path: Path) -> None:
    svc = VoltPilotService(output_dir=tmp_path)
    first = svc.evaluate_der_hosting(bus_name="b8", target_kw=1000)
    second = svc.evaluate_der_hosting(bus_name="b6", target_kw=1000)
    assert first["ok"] and second["ok"]

    first_plot = svc.plot_grid_diagnostics([first["run_id"]], "hosting_curve")
    latest = svc.plot_grid_diagnostics(plot_type="hosting_curve")
    assert first_plot["data"]["bus_name"] == "b8"
    assert first_plot["data"]["run_ids"] == [first["data"]["baseline_run_id"], first["run_id"]]
    assert latest["run_id"] == second["run_id"]
    assert latest["data"]["bus_name"] == "b6"
    assert first_plot["data"]["path"] != latest["data"]["path"]
    invalid = svc.plot_grid_diagnostics(["vp_invalid"], "hosting_curve")
    mixed = svc.plot_grid_diagnostics([first["run_id"], second["run_id"]], "hosting_curve")
    assert invalid["error_code"] == "INVALID_RUN_ID"
    assert mixed["error_code"] == "HOSTING_RUN_MISMATCH"

    report = svc.generate_audit_report([second["run_id"]], plot_paths=[first_plot["data"]["path"]])
    assert report["error_code"] == "INVALID_PLOT_EVIDENCE"


def test_report_records_rules_used_per_run(tmp_path: Path) -> None:
    svc = VoltPilotService(output_dir=tmp_path)
    profile_file = tmp_path / "custom.yaml"
    raw = load_standard_profile().raw
    raw["id"] = "cn_local"
    raw["voltage"]["v_max_pu"] = 1.08
    profile_file.write_text(yaml.safe_dump(raw), encoding="utf-8")
    first = svc.run_power_flow(standard_profile=str(profile_file))
    second = svc.run_power_flow(standard_profile="cn_dlt2041_2019")
    assert first["ok"] and second["ok"]
    profile_file.unlink()

    run_ids = [first["run_id"], second["run_id"]]
    en = svc.generate_audit_report(run_ids, language="en", include_plots=True)
    zh = svc.generate_audit_report(run_ids, language="zh")
    assert en["ok"] and zh["ok"]
    assert en["standard_profile"] is None
    assert en["data"]["standard_profiles"] == ["cn_local", "cn_dlt2041_2019"]
    for rid, profile in zip(run_ids, en["data"]["standard_profiles"]):
        assert any(rid in line and profile in line for line in en["data"]["markdown"].splitlines())
    assert en["data"]["report_path"] != zh["data"]["report_path"]
    assert all(Path(path).is_file() for path in en["data"]["plot_paths"])
    assert len(en["data"]["plot_paths"]) == 2

    chart = svc.plot_grid_diagnostics([first["run_id"]])
    assert chart["data"]["v_limits_pu"] == [0.93, 1.08]
    incompatible = svc.plot_grid_diagnostics(run_ids)
    assert incompatible["error_code"] == "INCOMPATIBLE_RUNS"
