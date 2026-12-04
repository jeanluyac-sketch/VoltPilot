"""Tests for VoltPilot v0.2 pillars: binary-search hosting, 24h QSTS, custom DSS sandbox, and BESS economics."""

from __future__ import annotations

from pathlib import Path
import unicodedata

from voltpilot.economics import compare_provinces_bess_economics, list_tariff_profiles
from voltpilot.feeders.registry import unregister_custom_feeder
from voltpilot.service import VoltPilotService


def test_binary_search_hosting_capacity_is_step_invariant(tmp_path: Path) -> None:
    svc = VoltPilotService(output_dir=tmp_path)
    greens = []
    yellows = []
    for step in (50.0, 100.0, 500.0):
        res = svc.evaluate_der_hosting(
            feeder_id="cn_10kv_demo",
            bus_name="b8",
            der_type="pv",
            target_kw=2600.0,
            load_scale=0.7,
            step_kw=step,
            standard_profile="cn_dlt2041_2025",
        )
        assert res["ok"] is True
        assert res["data"]["boundary_method"] == "binary_search_refined"
        greens.append(res["data"]["max_green_kw"])
        yellows.append(res["data"]["max_yellow_flexible_kw"])
    assert max(greens) - min(greens) <= 1.5
    assert max(yellows) - min(yellows) <= 1.5


def test_qsts_24h_detects_midday_red_and_bess_mitigates(tmp_path: Path) -> None:
    svc = VoltPilotService(output_dir=tmp_path)
    no_bess = svc.run_qsts_24h(
        feeder_id="cn_10kv_demo",
        standard_profile="cn_dlt2041_2025",
        load_profile="cn_mixed_typical",
        pv_bus="b8",
        pv_kw=2800.0,
        pv_profile="clear_sky",
        ev_bus="b8",
        ev_kw=600.0,
        ev_profile="commuter_evening",
        bess_kw=0.0,
    )
    assert no_bess["ok"] is True
    assert no_bess["data"]["summary"]["red_hours_count"] >= 1
    assert no_bess["run_id"] is not None

    with_bess = svc.run_qsts_24h(
        feeder_id="cn_10kv_demo",
        standard_profile="cn_dlt2041_2025",
        load_profile="cn_mixed_typical",
        pv_bus="b8",
        pv_kw=2800.0,
        pv_profile="clear_sky",
        ev_bus="b8",
        ev_kw=600.0,
        ev_profile="commuter_evening",
        bess_bus="b8",
        bess_kw=1100.0,
        bess_kwh=2200.0,
    )
    assert with_bess["ok"] is True
    assert with_bess["data"]["summary"]["red_hours_count"] < no_bess["data"]["summary"]["red_hours_count"]
    assert with_bess["data"]["summary"]["peak_vmax_pu"] < no_bess["data"]["summary"]["peak_vmax_pu"]
    assert all(0.09 <= r["bess_soc"] <= 0.91 for r in with_bess["data"]["hourly"])

    plot_env = svc.plot_grid_diagnostics(plot_type="qsts_24h", qsts_id=with_bess["data"]["qsts_id"])
    assert plot_env["ok"] is True
    assert Path(plot_env["data"]["path"]).exists()


def test_custom_dss_feeder_sandbox_and_registration(tmp_path: Path) -> None:
    svc = VoltPilotService(output_dir=tmp_path)

    # 1. Malicious OpenDSS commands MUST be blocked by sandbox
    bad_sys = svc.register_custom_feeder("evil_sys", "Clear\nSystem calc.exe\nSolve\n")
    assert bad_sys["ok"] is False

    bad_path = svc.register_custom_feeder("evil_redir", "Clear\nRedirect ../../secret.dss\nSolve\n")
    assert bad_path["ok"] is False

    # 2. Valid minimal 10 kV custom feeder compiles, solves, and runs full workflow
    valid_dss = """
Clear
Set DefaultBaseFrequency=50
New Circuit.my_micro_10kv basekv=10.0 pu=1.02 phases=3 bus1=sub10
New Line.L1 phases=3 bus1=sub10 bus2=n1 r1=0.25 x1=0.35 length=2.0 units=km normamps=300
New Line.L2 phases=3 bus1=n1    bus2=n2 r1=0.40 x1=0.38 length=3.0 units=km normamps=220
New Load.D1 bus1=n1 phases=3 conn=wye model=1 kv=10.0 kw=400 pf=0.95
New Load.D2 bus1=n2 phases=3 conn=wye model=1 kv=10.0 kw=350 pf=0.95
Set VoltageBases=[10.0]
CalcVoltageBases
Solve
"""
    fid = "custom_test_10kv"
    try:
        reg = svc.register_custom_feeder(
            feeder_id=fid,
            master_dss_content=valid_dss,
            nominal_kv=10.0,
            substation_rated_kva=3000.0,
        )
        assert reg["ok"] is True
        assert reg["data"]["bus_count"] == 3
        assert reg["data"]["baseline_grade"] == "GREEN"

        hc = svc.evaluate_der_hosting(feeder_id=fid, bus_name="n2", der_type="pv", target_kw=1800.0)
        assert hc["ok"] is True
        assert hc["data"]["max_green_kw"] > 0
    finally:
        unregister_custom_feeder(fid)


def test_china_provincial_bess_economics(tmp_path: Path) -> None:
    svc = VoltPilotService(output_dir=tmp_path)
    tariffs = list_tariff_profiles()
    assert {"zhejiang_10kv", "guangdong_10kv", "jiangsu_10kv", "yunnan_10kv"}.issubset(set(tariffs))

    res = svc.estimate_bess_economics(
        bess_kw=910.0,
        bess_kwh=1820.0,
        tariff_profile="zhejiang_10kv",
        capex_cny_per_wh=1.0,
        demand_shave_kw=250.0,
        compare_all_provinces=True,
    )
    assert res["ok"] is True
    d = res["data"]
    assert d["total_capex_wan_cny"] == 182.0
    assert d["static_payback_years"] is not None and 1.0 < d["static_payback_years"] < 8.0
    assert d["project_irr_pct"] is not None and d["project_irr_pct"] > 5.0
    assert len(d["province_comparison"]) == len(tariffs)

    comp = compare_provinces_bess_economics(500.0, 1000.0)
    assert len(comp) >= 4


def test_streamlit_frontend_remains_emoji_free() -> None:
    text = Path("app/streamlit_app.py").read_text(encoding="utf-8")
    leftover = [
        (i, ch)
        for i, line in enumerate(text.splitlines(), 1)
        for ch in line
        if ord(ch) >= 0x2600 and (ord(ch) <= 0x27BF or ord(ch) >= 0x1F000 or ch == "\ufe0f")
    ]
    assert not leftover, f"Found unexpected emojis in frontend: {leftover}"
