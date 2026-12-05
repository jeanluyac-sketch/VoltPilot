"""Short-circuit current & breaker interrupting capacity margin check (DL/T 2041-2025 third pillar)."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import math
import threading
from typing import Any
import uuid

from voltpilot.engine import OpenDSSEngine, SimulationError
from voltpilot.schemas import DERModification, GradeLevel
from voltpilot.standards import GRADE_ZH_MAP, load_standard_profile


class ShortCircuitStore:
    """Thread-safe in-memory ledger for immutable short-circuit FaultStudy records."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._records: dict[str, dict[str, Any]] = {}
        self._order: list[str] = []
        self._counter = 0

    def next_sc_id(self) -> str:
        with self._lock:
            self._counter += 1
            return f"sc_{self._counter:04d}_{uuid.uuid4().hex[:6]}"

    def save(self, record: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            sc_id = record["sc_id"]
            self._records[sc_id] = deepcopy(record)
            self._order.append(sc_id)
            return deepcopy(record)

    def get(self, sc_id: str) -> dict[str, Any] | None:
        with self._lock:
            rec = self._records.get(sc_id)
            return deepcopy(rec) if rec is not None else None

    def require(self, sc_id: str) -> dict[str, Any]:
        rec = self.get(sc_id)
        if rec is None:
            raise SimulationError(
                code="INVALID_SC_ID",
                message=f"未找到有效的短路仿真记录 sc_id='{sc_id}'。",
                details={"available_sc_ids": self._order[-10:]},
            )
        return rec

    def list_ids(self) -> list[str]:
        with self._lock:
            return list(self._order)


def _classify_grid_strength(scr: float | None) -> str:
    if scr is None:
        return "no_der"
    if scr >= 10.0:
        return "strong"
    if scr >= 3.0:
        return "moderate"
    return "weak"


def run_short_circuit_study(
    engine: OpenDSSEngine,
    sc_store: ShortCircuitStore,
    feeder_id: str = "cn_10kv_demo",
    target_bus: str | None = None,
    modifications: list[DERModification] | None = None,
    breaker_rating_ka: float = 20.0,
    inverter_fault_factor: float = 1.2,
    yellow_ratio_pct: float = 80.0,
    red_ratio_pct: float = 100.0,
    standard_profile: str = "cn_dlt2041_2025",
) -> dict[str, Any]:
    """Run deterministic OpenDSS FaultStudy and check breaker interrupting capacity & SCR.

    Combines exact passive-network OpenDSS `Solve Mode=FaultStudy` Thévenin short-circuit currents
    with conservative inverter-based DER (IBDG) fault-current limiting contribution per
    DL/T 2041-2025 / GB/T 33593 (`I_dg_sc = k_ibdg * I_rated`, default `k_ibdg = 1.2`).
    """
    if breaker_rating_ka <= 0:
        raise SimulationError(
            code="INVALID_BREAKER_RATING",
            message=f"断路器额定开断电流 breaker_rating_ka={breaker_rating_ka} 必须大于 0 kA。",
        )
    if inverter_fault_factor <= 0 or inverter_fault_factor > 5.0:
        raise SimulationError(
            code="INVALID_FAULT_FACTOR",
            message=f"逆变器短路电流限流系数 inverter_fault_factor={inverter_fault_factor} 超出合理范围 (0, 5.0]。",
        )

    std = load_standard_profile(standard_profile)
    raw = engine.solve_fault_study(
        feeder_id=feeder_id,
        target_bus=target_bus,
        modifications=modifications,
    )
    canonical_target = raw["canonical_target_bus"]
    validated_mods = raw["validated_modifications"]

    # Sum total inverter-based DER active power contributing fault current (PV + BESS; EV load excluded)
    total_ibdg_kw = 0.0
    pcc_ibdg_kw: dict[str, float] = {}
    for mod in validated_mods:
        if mod["der_type"] in ("pv", "bess") and abs(mod["kw"]) > 1e-6:
            p_kw = abs(mod["kw"])
            total_ibdg_kw += p_kw
            key = mod["bus"].lower()
            pcc_ibdg_kw[key] = pcc_ibdg_kw.get(key, 0.0) + p_kw

    # Compute per-bus total short-circuit current with conservative IBDG superposition
    screen_rows: list[dict[str, Any]] = []
    for row in raw["bus_faults"]:
        is_hv_source = row["bus"].lower() in ("sourcebus", "src_110")
        if is_hv_source and (canonical_target is None or row["bus"].lower() != canonical_target.lower()):
            continue

        kv_ll = float(row["kv_base_ll"])
        kv_ln = float(row["kv_base_ln"])
        # Conservative arithmetic upper bound referred to bus nominal voltage (DL/T 2041 screening)
        if total_ibdg_kw > 0 and kv_ll > 0:
            if row["isc3_base_ka"] is not None:
                delta_isc_ka = inverter_fault_factor * total_ibdg_kw / (math.sqrt(3) * kv_ll * 1000.0)
            else:
                local_kw = pcc_ibdg_kw.get(row["bus"].lower(), 0.0)
                delta_isc_ka = inverter_fault_factor * local_kw / (kv_ln * 1000.0) if kv_ln > 0 else 0.0
        else:
            delta_isc_ka = 0.0

        isc3_base = row["isc3_base_ka"]
        isc1_base = float(row["isc1_base_ka"])
        isc3_total = round(isc3_base + delta_isc_ka, 4) if isc3_base is not None else None
        isc1_total = round(isc1_base + delta_isc_ka, 4)
        governing_isc = max(v for v in (isc3_total, isc1_total) if v is not None)
        util_pct = 100.0 * governing_isc / breaker_rating_ka
        margin_ka = breaker_rating_ka - governing_isc

        if util_pct >= red_ratio_pct:
            bus_grade: GradeLevel = "RED"
        elif util_pct >= yellow_ratio_pct:
            bus_grade = "YELLOW"
        else:
            bus_grade = "GREEN"

        local_or_total_mva = (pcc_ibdg_kw.get(row["bus"].lower(), 0.0) or total_ibdg_kw) / 1000.0
        scr: float | None = None
        if row["mvasc3_mva"] is not None and local_or_total_mva > 1e-6:
            scr = round(float(row["mvasc3_mva"]) / local_or_total_mva, 2)

        screen_rows.append(
            {
                "bus": row["bus"],
                "distance_km": row["distance_km"],
                "kv_base_ll": row["kv_base_ll"],
                "phases": row["phases"],
                "isc3_base_ka": isc3_base,
                "isc1_base_ka": isc1_base,
                "delta_isc_der_ka": round(delta_isc_ka, 4),
                "isc3_total_ka": isc3_total,
                "isc1_total_ka": isc1_total,
                "governing_isc_ka": round(governing_isc, 4),
                "mvasc3_mva": row["mvasc3_mva"],
                "zsc1_mag_ohm": row["zsc1_mag_ohm"],
                "xr_ratio": row["xr_ratio"],
                "scr": scr,
                "grid_strength": _classify_grid_strength(scr),
                "breaker_rating_ka": round(breaker_rating_ka, 2),
                "breaker_utilization_pct": round(util_pct, 2),
                "breaker_margin_ka": round(margin_ka, 4),
                "grade": bus_grade,
            }
        )

    if not screen_rows:
        raise SimulationError(
            code="EMPTY_FAULT_RESULTS",
            message=f"馈线 '{feeder_id}' 未能提取有效中低压母线短路电流结果。",
        )

    worst_row = max(screen_rows, key=lambda r: r["governing_isc_ka"])
    target_row = (
        next((r for r in screen_rows if r["bus"].lower() == canonical_target.lower()), worst_row)
        if canonical_target is not None
        else worst_row
    )

    overall_row = target_row if canonical_target is not None else worst_row
    grade: GradeLevel = overall_row["grade"]
    dominant_bottleneck = "short_circuit_capacity" if grade in ("YELLOW", "RED") else None

    warnings: list[str] = []
    if overall_row["scr"] is not None and overall_row["scr"] < 3.0:
        warnings.append(
            f"母线 {overall_row['bus']} 接入逆变型电源后短路比 SCR={overall_row['scr']:.2f} (<3.0)，属于弱电网接入点，需关注逆变器锁相环稳定性与涉网控制。"
        )
    if grade == "RED":
        warnings.append(
            f"母线 {overall_row['bus']} 校核短路电流 {overall_row['governing_isc_ka']:.3f} kA 达到或超过断路器额定开断电流 {breaker_rating_ka:.2f} kA（利用率 {overall_row['breaker_utilization_pct']:.1f}%），需更换高遮断容量开关或加装限流措施。"
        )
    elif grade == "YELLOW":
        warnings.append(
            f"母线 {overall_row['bus']} 校核短路电流利用率达 {overall_row['breaker_utilization_pct']:.1f}%（≥{yellow_ratio_pct:.0f}% 预警线），建议复核保护定值与断路器裕度。"
        )

    # Also store a linked baseline power flow snapshot so short-circuit results connect cleanly to RunStore
    pf_mods = list(modifications or [])
    pf_snap = engine.run_power_flow(
        feeder_id=feeder_id,
        standard_profile=std,
        modifications=pf_mods,
        label=f"sc_ref_{overall_row['bus']}",
        save_snapshot=True,
    )

    sc_id = sc_store.next_sc_id()
    record = {
        "sc_id": sc_id,
        "run_id": pf_snap.run_id,
        "timestamp_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "feeder_id": raw["feeder"]["id"],
        "standard_profile": std.id,
        "target_bus": canonical_target,
        "evaluated_bus": overall_row["bus"],
        "grade": grade,
        "grade_zh": GRADE_ZH_MAP[grade],
        "dominant_bottleneck": dominant_bottleneck,
        "breaker_rating_ka": round(breaker_rating_ka, 2),
        "inverter_fault_factor": round(inverter_fault_factor, 2),
        "total_ibdg_kw": round(total_ibdg_kw, 2),
        "summary": {
            "evaluated_bus": overall_row["bus"],
            "isc3_base_ka": overall_row["isc3_base_ka"],
            "isc1_base_ka": overall_row["isc1_base_ka"],
            "delta_isc_der_ka": overall_row["delta_isc_der_ka"],
            "isc3_total_ka": overall_row["isc3_total_ka"],
            "isc1_total_ka": overall_row["isc1_total_ka"],
            "governing_isc_ka": overall_row["governing_isc_ka"],
            "mvasc3_mva": overall_row["mvasc3_mva"],
            "xr_ratio": overall_row["xr_ratio"],
            "scr": overall_row["scr"],
            "grid_strength": overall_row["grid_strength"],
            "breaker_utilization_pct": overall_row["breaker_utilization_pct"],
            "breaker_margin_ka": overall_row["breaker_margin_ka"],
            "feeder_max_isc_bus": worst_row["bus"],
            "feeder_max_isc_ka": worst_row["governing_isc_ka"],
            "feeder_max_utilization_pct": worst_row["breaker_utilization_pct"],
            "red_buses_count": sum(1 for r in screen_rows if r["grade"] == "RED"),
            "yellow_buses_count": sum(1 for r in screen_rows if r["grade"] == "YELLOW"),
            "green_buses_count": sum(1 for r in screen_rows if r["grade"] == "GREEN"),
            "total_buses_checked": len(screen_rows),
        },
        "warnings": warnings,
        "bus_results": screen_rows,
        "assumptions": [
            "网络等值短路电流由 OpenDSS 原生 FaultStudy（无源网架戴维南等值）确定性求解。",
            f"逆变型分布式电源（PV/BESS）短路贡献按 DL/T 2041-2025 / GB/T 33593 工程保守口径采用限流倍数 k={inverter_fault_factor:.2f} × 额定电流算术叠加（EV 充电负荷不提供短路电流）。",
            f"断路器开断容量校核限值：{breaker_rating_ka:.2f} kA（黄区预警 ≥{yellow_ratio_pct:.0f}%，红区越限 ≥{red_ratio_pct:.0f}%）。",
        ],
    }
    return sc_store.save(record)
