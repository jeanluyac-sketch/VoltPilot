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

    return {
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
        "disclaimer": tariff.get("disclaimer", ""),
    }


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
