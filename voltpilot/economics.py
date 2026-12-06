"""China provincial C&I BESS economics estimator (TOU arbitrage + demand charge + CAPEX payback / IRR).

Bridges VoltPilot's physical governance BESS sizing (`recommended_bess_kw / kwh_2h`) to commercial bankability.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
import yaml

from voltpilot.engine import SimulationError


TARIFFS_DIR = Path(__file__).parent / "tariffs_data"


def list_tariff_profiles() -> list[str]:
    return sorted(p.stem for p in TARIFFS_DIR.glob("*.yaml"))


def load_tariff_profile(tariff_id: str = "zhejiang_10kv") -> dict[str, Any]:
    path = Path(tariff_id)
    if not path.exists():
        path = TARIFFS_DIR / f"{tariff_id}.yaml"
    if not path.exists():
        raise SimulationError(
            code="INVALID_TARIFF_PROFILE",
            message=f"未知省级电价配置 '{tariff_id}'，可选：{list_tariff_profiles()}",
            details={"available_tariffs": list_tariff_profiles()},
        )
    with path.open("r", encoding="utf-8") as f:
        data = yaml.safe_load(f)
    prices = data.get("hourly_prices_cny_per_kwh", [])
    if len(prices) != 24:
        raise SimulationError(code="INVALID_TARIFF_DATA", message=f"电价配置 {tariff_id} 必须包含 24 小时单价。")
    return data


def _compute_irr(capex: float, annual_cashflow: float, years: int) -> float | None:
    """Deterministic bisection IRR solver for constant annual cashflow over `years`."""
    if capex <= 0 or annual_cashflow <= 0 or years <= 0:
        return None
    if annual_cashflow * years <= capex:
        # Negative IRR; compute down to -50%
        lo, hi = -0.50, 0.0
    else:
        lo, hi = 0.0, 2.0

    def npv(rate: float) -> float:
        if abs(rate) < 1e-9:
            return annual_cashflow * years - capex
        return sum(annual_cashflow / ((1.0 + rate) ** t) for t in range(1, years + 1)) - capex

    if npv(lo) * npv(hi) > 0:
        return None
    for _ in range(60):
        mid = (lo + hi) / 2.0
        if npv(mid) > 0:
            lo = mid
        else:
            hi = mid
    return round(((lo + hi) / 2.0) * 100.0, 2)


def _daily_tou_arbitrage_spreads(
    prices_24h: list[float],
    duration_h: float,
    cycles_per_day: int,
    rte: float,
) -> list[dict[str, Any]]:
    """Estimate realistic daily TOU charge/discharge spreads from a province's 24-hour price curve."""
    hours_per_cycle = max(1, min(4, int(round(duration_h))))
    sorted_asc = sorted(prices_24h)
    sorted_desc = sorted(prices_24h, reverse=True)

    cycles: list[dict[str, Any]] = []
    # Cycle 1: lowest overnight/valley hours -> highest peak/critical-peak hours
    c1_chg = sum(sorted_asc[:hours_per_cycle]) / hours_per_cycle
    c1_dis = sum(sorted_desc[:hours_per_cycle]) / hours_per_cycle
    c1_net = max(0.0, c1_dis - c1_chg / rte)
    cycles.append(
        {
            "cycle": 1,
            "avg_charge_price": round(c1_chg, 4),
            "avg_discharge_price": round(c1_dis, 4),
            "effective_spread_cny_per_kwh": round(c1_net, 4),
        }
    )

    if cycles_per_day >= 2:
        # Cycle 2: midday low/flat window (11:00-14:00) -> secondary peak window (14:00-21:00)
        midday = sorted(prices_24h[11:15])[:hours_per_cycle]
        second_peaks = sorted_desc[hours_per_cycle : 2 * hours_per_cycle] or sorted_desc[:hours_per_cycle]
        c2_chg = sum(midday) / len(midday)
        c2_dis = sum(second_peaks) / len(second_peaks)
        c2_net = max(0.0, c2_dis - c2_chg / rte)
        cycles.append(
            {
                "cycle": 2,
                "avg_charge_price": round(c2_chg, 4),
                "avg_discharge_price": round(c2_dis, 4),
                "effective_spread_cny_per_kwh": round(c2_net, 4),
            }
        )

    return cycles


def _evaluate_qsts_coupled_revenue(
    qsts_record: dict[str, Any],
    prices: list[float],
    bess_kw: float,
    bess_kwh: float,
    operating_days_per_year: int,
    total_capex_cny: float,
    annual_om_cny: float,
    annual_demand_saving: float,
    project_years: int,
    ideal_annual_tou_rev: float,
    ideal_payback_years: float | None,
) -> dict[str, Any]:
    """Compute realistic TOU economics directly from an OpenDSS-verified 24h QSTS BESS dispatch trace.

    Convention in `qsts_record["hourly"]`:
      bess_kw < 0 -> charging from grid (cash outflow = |p| * price[h])
      bess_kw > 0 -> discharging to offset load (cash inflow = p * price[h])
    Round-trip efficiency loss is already accounted for inside the QSTS SOC energy balance.
    End-of-day cyclic SOC drift is priced neutrally at mean overnight/flat price to prevent
    artificial cashflow distortion.
    """
    hourly = qsts_record.get("hourly", [])
    if len(hourly) != 24:
        raise SimulationError(code="INVALID_QSTS_DATA", message="耦合经济性测算要求 qsts_record 包含完整 24 小时记录。")

    raw_daily_rev = 0.0
    daily_chg_kwh = 0.0
    daily_dis_kwh = 0.0
    evening_dis_kw_max = 0.0
    hourly_cashflow: list[dict[str, Any]] = []
    for r in hourly:
        h = int(r["hour"])
        p = float(r.get("bess_kw", 0.0))
        price = float(prices[h])
        cf = p * price  # negative when charging, positive when discharging
        raw_daily_rev += cf
        if p < 0:
            daily_chg_kwh += abs(p)
        elif p > 0:
            daily_dis_kwh += p
            if 17 <= h <= 22:
                evening_dis_kw_max = max(evening_dis_kw_max, p)
        hourly_cashflow.append({
            "hour": h,
            "bess_kw": round(p, 2),
            "price_cny_per_kwh": round(price, 4),
            "cashflow_cny": round(cf, 2),
            "bess_soc": r.get("bess_soc"),
            "grade": r.get("grade"),
        })

    # Reconcile cyclic start-vs-end SOC drift at conservative valley/median reference price
    has_pv = any(float(r.get("pv_kw", 0.0)) > 1.0 for r in hourly)
    cfg_kwh = float(qsts_record.get("config", {}).get("bess_kwh") or bess_kwh)
    start_soc = 0.25 if has_pv else 0.50
    end_soc = float(hourly[-1].get("bess_soc", start_soc))
    soc_drift_kwh = (end_soc - start_soc) * cfg_kwh
    ref_price = sorted(prices)[6]  # lower-quartile overnight/flat price
    cyclic_adj_cny = soc_drift_kwh * ref_price
    adj_daily_rev = raw_daily_rev + cyclic_adj_cny

    annual_tou_rev = adj_daily_rev * operating_days_per_year
    annual_net_no_demand = annual_tou_rev - annual_om_cny
    annual_net_with_demand = annual_tou_rev + annual_demand_saving - annual_om_cny

    pb_tou_only = round(total_capex_cny / annual_net_no_demand, 2) if annual_net_no_demand > 0 else None
    pb_with_demand = round(total_capex_cny / annual_net_with_demand, 2) if annual_net_with_demand > 0 else None
    irr_with_demand = _compute_irr(total_capex_cny, annual_net_with_demand, project_years)
    irr_tou_only = _compute_irr(total_capex_cny, annual_net_no_demand, project_years)

    opp_cost_cny = ideal_annual_tou_rev - annual_tou_rev
    retention_pct = round(100.0 * annual_tou_rev / ideal_annual_tou_rev, 1) if ideal_annual_tou_rev > 1e-6 else None
    pb_ext = (
        round(pb_with_demand - ideal_payback_years, 2)
        if (pb_with_demand is not None and ideal_payback_years is not None)
        else None
    )

    qs = qsts_record.get("summary", {})
    if daily_chg_kwh < 1.0 and daily_dis_kwh < 1.0:
        conflict_note = "该 24h QSTS 记录中储能未参与充放电（bess_kw=0），耦合套利收益为 0；请先运行带储能的 run_qsts_24h。"
    elif opp_cost_cny > 0:
        conflict_note = (
            f"履行 24h 午间过电压治理义务后，年分时套利收益由理想上限 {ideal_annual_tou_rev / 10000:.2f} 万元"
            f"降至 {annual_tou_rev / 10000:.2f} 万元（保留 {retention_pct:.1f}%）；"
            f"差额 {opp_cost_cny / 10000:.2f} 万元/年 即为“并网治压义务的机会成本”，"
            "在电网规划方与工商业出资方谈调度权/补贴时应显式列明。"
        )
    else:
        conflict_note = "在当前电价曲线下，午间光伏吸纳与晚峰放电与分时峰谷窗口高度吻合，治压与套利协同良好。"

    return {
        "qsts_id": qsts_record["qsts_id"],
        "qsts_config_bess_kw": qsts_record.get("config", {}).get("bess_kw"),
        "qsts_config_bess_kwh": cfg_kwh,
        "red_hours_remaining": qs.get("red_hours_count"),
        "yellow_hours_remaining": qs.get("yellow_hours_count"),
        "daily_charge_kwh": round(daily_chg_kwh, 2),
        "daily_discharge_kwh": round(daily_dis_kwh, 2),
        "equivalent_cycles_per_day": qs.get("bess_equivalent_cycles"),
        "evening_peak_max_discharge_kw": round(evening_dis_kw_max, 2),
        "soc_drift_kwh": round(soc_drift_kwh, 2),
        "cyclic_adjustment_cny_per_day": round(cyclic_adj_cny, 2),
        "daily_tou_revenue_raw_cny": round(raw_daily_rev, 2),
        "daily_tou_revenue_adjusted_cny": round(adj_daily_rev, 2),
        "annual_tou_revenue_cny": round(annual_tou_rev, 2),
        "annual_tou_revenue_wan_cny": round(annual_tou_rev / 10000.0, 2),
        "annual_net_cashflow_tou_only_wan_cny": round(annual_net_no_demand / 10000.0, 2),
        "annual_net_cashflow_with_demand_wan_cny": round(annual_net_with_demand / 10000.0, 2),
        "static_payback_tou_only_years": pb_tou_only,
        "static_payback_with_demand_years": pb_with_demand,
        "project_irr_tou_only_pct": irr_tou_only,
        "project_irr_with_demand_pct": irr_with_demand,
        "ideal_vs_obligated": {
            "ideal_annual_tou_wan_cny": round(ideal_annual_tou_rev / 10000.0, 2),
            "obligated_annual_tou_wan_cny": round(annual_tou_rev / 10000.0, 2),
            "governance_opportunity_cost_wan_cny_per_yr": round(opp_cost_cny / 10000.0, 2),
            "tou_revenue_retention_pct": retention_pct,
            "ideal_payback_years": ideal_payback_years,
            "obligated_payback_years": pb_with_demand,
            "payback_extension_years": pb_ext,
        },
        "stakeholder_conflict_note": conflict_note,
        "hourly_cashflow": hourly_cashflow,
    }


def estimate_bess_economics(
    bess_kw: float,
    bess_kwh: float | None = None,
    tariff_profile: str = "zhejiang_10kv",
    cycles_per_day: int | None = None,
    operating_days_per_year: int = 330,
    round_trip_efficiency: float = 0.88,
    dod: float = 0.90,
    capex_cny_per_wh: float = 1.0,
    om_rate_pct: float = 1.5,
    project_years: int = 10,
    demand_shave_kw: float = 0.0,
    qsts_record: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Estimate Chinese C&I BESS TOU arbitrage + demand-charge revenue, payback period, and IRR."""
    if bess_kw <= 0:
        raise SimulationError(code="INVALID_POWER", message="bess_kw 必须大于 0。")
    eff_kwh = float(bess_kwh) if (bess_kwh is not None and bess_kwh > 0) else round(bess_kw * 2.0, 2)
    if not (0.5 <= round_trip_efficiency <= 1.0):
        raise SimulationError(code="INVALID_PARAMETER", message="round_trip_efficiency 须在 [0.5, 1.0] 范围内。")
    if not (0.2 <= dod <= 1.0):
        raise SimulationError(code="INVALID_PARAMETER", message="dod 须在 [0.2, 1.0] 范围内。")
    if capex_cny_per_wh <= 0:
        raise SimulationError(code="INVALID_PARAMETER", message="capex_cny_per_wh 必须大于 0。")

    tariff = load_tariff_profile(tariff_profile)
    prices = [float(x) for x in tariff["hourly_prices_cny_per_kwh"]]
    eff_cycles = int(cycles_per_day or tariff.get("recommended_cycles_per_day", 2))
    eff_cycles = max(1, min(2, eff_cycles))

    duration_h = eff_kwh / bess_kw
    usable_discharge_kwh = eff_kwh * dod
    cycle_details = _daily_tou_arbitrage_spreads(prices, duration_h, eff_cycles, round_trip_efficiency)

    daily_tou_rev = sum(c["effective_spread_cny_per_kwh"] * usable_discharge_kwh for c in cycle_details)
    annual_tou_rev = daily_tou_rev * operating_days_per_year

    demand_price = float(tariff["demand_charge_cny_per_kw_month"])
    eff_demand_shave = max(0.0, min(float(demand_shave_kw), bess_kw))
    annual_demand_saving = eff_demand_shave * demand_price * 12.0

    total_capex_cny = eff_kwh * 1000.0 * capex_cny_per_wh
    annual_om_cny = total_capex_cny * (om_rate_pct / 100.0)
    annual_gross_rev = annual_tou_rev + annual_demand_saving
    annual_net_cashflow = annual_gross_rev - annual_om_cny

    payback_years = round(total_capex_cny / annual_net_cashflow, 2) if annual_net_cashflow > 0 else None
    irr_pct = _compute_irr(total_capex_cny, annual_net_cashflow, project_years)
    ten_year_net_profit = round(annual_net_cashflow * project_years - total_capex_cny, 2)

    result: dict[str, Any] = {
        "valuation_mode": "dual_coupled_qsts" if qsts_record is not None else "ideal_arbitrage_upper_bound",
        "tariff_profile": tariff["id"],
        "tariff_name": tariff["name"],
        "province": tariff["province"],
        "voltage_level": tariff["voltage_level"],
        "bess_kw": round(bess_kw, 2),
        "bess_kwh": round(eff_kwh, 2),
        "duration_h": round(duration_h, 2),
        "cycles_per_day": eff_cycles,
        "operating_days_per_year": operating_days_per_year,
        "round_trip_efficiency": round_trip_efficiency,
        "dod": dod,
        "capex_cny_per_wh": capex_cny_per_wh,
        "total_capex_cny": round(total_capex_cny, 2),
        "total_capex_wan_cny": round(total_capex_cny / 10000.0, 2),
        "daily_tou_revenue_cny": round(daily_tou_rev, 2),
        "annual_tou_revenue_cny": round(annual_tou_rev, 2),
        "annual_demand_saving_cny": round(annual_demand_saving, 2),
        "annual_om_cny": round(annual_om_cny, 2),
        "annual_net_cashflow_cny": round(annual_net_cashflow, 2),
        "annual_net_cashflow_wan_cny": round(annual_net_cashflow / 10000.0, 2),
        "static_payback_years": payback_years,
        "project_years": project_years,
        "project_irr_pct": irr_pct,
        "project_net_profit_wan_cny": round(ten_year_net_profit / 10000.0, 2),
        "cycle_breakdown": cycle_details,
        "upper_bound_note": (
            "主口径为理想两充两放/单充单放纯套利上限（未扣减电网并网治压调度约束）；"
            "传入 qsts_id 可同步核算履行 24h 治压义务后的真实逐时收益。"
        ),
        "disclaimer": tariff.get("disclaimer", ""),
    }
    if qsts_record is not None:
        result["qsts_coupled"] = _evaluate_qsts_coupled_revenue(
            qsts_record=qsts_record,
            prices=prices,
            bess_kw=bess_kw,
            bess_kwh=eff_kwh,
            operating_days_per_year=operating_days_per_year,
            total_capex_cny=total_capex_cny,
            annual_om_cny=annual_om_cny,
            annual_demand_saving=annual_demand_saving,
            project_years=project_years,
            ideal_annual_tou_rev=annual_tou_rev,
            ideal_payback_years=payback_years,
        )
    return result


def compare_provinces_bess_economics(
    bess_kw: float,
    bess_kwh: float | None = None,
    capex_cny_per_wh: float = 1.0,
    demand_shave_kw: float = 0.0,
) -> list[dict[str, Any]]:
    """Compare BESS economics across all built-in Chinese provincial tariff templates."""
    rows = [
        estimate_bess_economics(
            bess_kw=bess_kw,
            bess_kwh=bess_kwh,
            tariff_profile=tid,
            capex_cny_per_wh=capex_cny_per_wh,
            demand_shave_kw=demand_shave_kw,
        )
        for tid in list_tariff_profiles()
    ]
    rows.sort(key=lambda r: (r["static_payback_years"] is None, r["static_payback_years"] or 999.0))
    return rows
