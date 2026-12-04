"""Unit tests for OpenDSS engine, all 4 built-in feeders, and configurable CN/US grid standards."""

from __future__ import annotations

import pytest

from voltpilot.feeders.registry import list_feeders
from voltpilot.schemas import BusVoltageSummary, PowerFlowMetrics
from voltpilot.service import VoltPilotService
from voltpilot.standards import list_standard_profiles, load_standard_profile


def test_standards_catalog_loads_cleanly() -> None:
    profiles = list_standard_profiles()
    assert {"cn_dlt2041_2025", "cn_dlt2041_2019", "us_ansi_c84_1"}.issubset(set(profiles))

    p25 = load_standard_profile("cn_dlt2041_2025")
    p19 = load_standard_profile("cn_dlt2041_2019")
    us = load_standard_profile("us_ansi_c84_1")

    assert (p25.v_min_pu, p25.v_max_pu) == (0.93, 1.07)
    assert p25.reverse_red_min_pct == 85.0
    assert p19.reverse_red_min_pct == 80.0
    assert (us.v_min_pu, us.v_max_pu) == (0.95, 1.05)


@pytest.mark.parametrize("feeder_id", list_feeders())
def test_all_builtin_feeders_load_and_solve(feeder_id: str) -> None:
    svc = VoltPilotService()
    meta = svc.load_feeder(feeder_id)
    assert meta["ok"] is True
    assert meta["data"]["bus_count"] >= 10

    std = meta["data"]["feeder"]["default_standard"]
    pf = svc.run_power_flow(feeder_id=feeder_id, standard_profile=std, label=f"test_{feeder_id}")
    assert pf["ok"] is True
    assert pf["run_id"] is not None
    assert pf["data"]["converged"] is True
    assert pf["data"]["metrics"]["losses_kw"] > 0


def test_cn_10kv_baseline_is_green_and_policy_diff_2019_vs_2025() -> None:
    svc = VoltPilotService()
    base = svc.run_power_flow("cn_10kv_demo", standard_profile="cn_dlt2041_2025")
    assert base["ok"] is True
    assert base["data"]["compliance"]["grade"] == "GREEN"

    # At b3 + 5250 kW PV (load_scale=0.5), reverse loading sits ~81% (between 80% old red line & 85% new red line)
    r19 = svc.run_power_flow(
        "cn_10kv_demo",
        standard_profile="cn_dlt2041_2019",
        load_scale=0.5,
        modifications=[{"bus": "b3", "der_type": "pv", "kw": 5250}],
    )
    r25 = svc.run_power_flow(
        "cn_10kv_demo",
        standard_profile="cn_dlt2041_2025",
        load_scale=0.5,
        modifications=[{"bus": "b3", "der_type": "pv", "kw": 5250}],
    )
    assert r19["data"]["compliance"]["grade"] == "RED"
    assert r25["data"]["compliance"]["grade"] == "YELLOW"
    assert 80.0 <= r25["data"]["metrics"]["reverse_loading_pct"] < 85.0


@pytest.mark.parametrize("profile_id", ["cn_dlt2041_2025", "cn_dlt2041_2019"])
def test_220v_single_phase_uses_its_own_voltage_limits(profile_id: str) -> None:
    profile = load_standard_profile(profile_id)
    metrics = PowerFlowMetrics(converged=True, v_min_pu=0.92, v_max_pu=0.92)
    bus = BusVoltageSummary(
        bus="lv", distance_km=0, kv_base_ll=0.381, phases=[1],
        v_min_pu=0.92, v_max_pu=0.92, v_mean_pu=0.92,
    )
    assert profile.evaluate(metrics, [bus]).grade == "GREEN"

    lower = bus.model_copy(update={"v_min_pu": 0.89})
    violation, = profile.evaluate(metrics, [lower]).violations
    assert violation.severity == "RED" and violation.limit == 0.9

    medium_voltage = bus.model_copy(update={"kv_base_ll": 10.0})
    violation, = profile.evaluate(metrics, [medium_voltage]).violations
    assert violation.severity == "RED" and violation.limit == 0.93
