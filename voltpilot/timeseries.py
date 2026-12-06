"""24-hour Quasi-Static Time-Series (QSTS) OpenDSS simulation with typical Chinese load/PV/EV/BESS curves."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import math
from pathlib import Path
import re
import sqlite3
import threading
import uuid
from typing import Any

from voltpilot.engine import OpenDSSEngine, SimulationError
from voltpilot.schemas import DERModification, GradeLevel
from voltpilot.standards import load_standard_profile


LOAD_PROFILES: dict[str, list[float]] = {
    "cn_mixed_typical": [
        0.52, 0.46, 0.43, 0.41, 0.42, 0.48,
        0.60, 0.75, 0.84, 0.82, 0.74, 0.66,
        0.62, 0.65, 0.70, 0.76, 0.84, 0.96,
        1.08, 1.15, 1.12, 1.02, 0.84, 0.66,
    ],
    "cn_residential_summer": [
        0.58, 0.50, 0.45, 0.42, 0.42, 0.46,
        0.56, 0.68, 0.72, 0.68, 0.66, 0.72,
        0.78, 0.76, 0.72, 0.74, 0.82, 0.94,
        1.08, 1.18, 1.20, 1.10, 0.92, 0.74,
    ],
    "cn_commercial_industrial": [
        0.38, 0.36, 0.35, 0.35, 0.36, 0.42,
        0.55, 0.74, 0.92, 1.02, 1.06, 1.00,
        0.88, 0.96, 1.04, 1.05, 1.00, 0.88,
        0.74, 0.64, 0.56, 0.48, 0.44, 0.40,
    ],
}

PV_PROFILES: dict[str, list[float]] = {
    "clear_sky": [
        0.00, 0.00, 0.00, 0.00, 0.00, 0.00,
        0.05, 0.20, 0.42, 0.66, 0.84, 0.96,
        1.00, 0.97, 0.86, 0.68, 0.44, 0.20,
        0.04, 0.00, 0.00, 0.00, 0.00, 0.00,
    ],
    "partly_cloudy": [
        0.00, 0.00, 0.00, 0.00, 0.00, 0.00,
        0.04, 0.18, 0.38, 0.58, 0.76, 0.52,
        0.92, 0.88, 0.46, 0.62, 0.36, 0.15,
        0.02, 0.00, 0.00, 0.00, 0.00, 0.00,
    ],
}

EV_PROFILES: dict[str, list[float]] = {
    "commuter_evening": [
        0.22, 0.14, 0.08, 0.05, 0.05, 0.06,
        0.08, 0.12, 0.16, 0.15, 0.14, 0.14,
        0.16, 0.16, 0.15, 0.18, 0.28, 0.52,
        0.82, 0.98, 1.00, 0.88, 0.64, 0.38,
    ],
    "workday_daytime": [
        0.06, 0.05, 0.04, 0.04, 0.04, 0.06,
        0.12, 0.32, 0.72, 0.94, 1.00, 0.88,
        0.74, 0.82, 0.86, 0.76, 0.56, 0.34,
        0.22, 0.18, 0.14, 0.10, 0.08, 0.06,
    ],
}

GRADE_SEVERITY: dict[GradeLevel, int] = {
    "GREEN": 0,
    "YELLOW": 1,
    "RED": 2,
    "UNKNOWN": 3,
}


class QSTSStore:
    """Thread-safe store for immutable 24h QSTS simulation records (optional SQLite persistence)."""

    def __init__(self, persist_path: Path | None = None) -> None:
        self._lock = threading.RLock()
        self._records: dict[str, dict[str, Any]] = {}
        self._order: list[str] = []
        self._counter = 0
        self.persist_path: Path | None = Path(persist_path).resolve() if persist_path is not None else None
        if self.persist_path is not None:
            self._init_sqlite()
            self._load_from_sqlite()

    def _connect(self) -> sqlite3.Connection:
        assert self.persist_path is not None
        self.persist_path.parent.mkdir(parents=True, exist_ok=True)
        return sqlite3.connect(str(self.persist_path), timeout=10.0)

    def _init_sqlite(self) -> None:
        conn = self._connect()
        try:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS qsts_records (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    qsts_id TEXT UNIQUE NOT NULL,
                    payload_json TEXT NOT NULL
                )
                """
            )
            conn.commit()
        finally:
            conn.close()

    def _load_from_sqlite(self) -> None:
        conn = self._connect()
        try:
            rows = conn.execute("SELECT qsts_id, payload_json FROM qsts_records ORDER BY seq ASC").fetchall()
        finally:
            conn.close()
        max_num = 0
        for qid, payload in rows:
            try:
                rec = json.loads(payload)
            except Exception:
                continue
            self._records[qid] = rec
            self._order.append(qid)
            m = re.match(r"^qsts_(\d+)_", qid)
            if m:
                max_num = max(max_num, int(m.group(1)))
        self._counter = max(max_num, len(self._order))

    def next_id(self) -> str:
        with self._lock:
            self._counter += 1
            return f"qsts_{self._counter:04d}_{uuid.uuid4().hex[:6]}"

    def save(self, record: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            qid = record["qsts_id"]
            if self.persist_path is not None and qid not in self._records:
                conn = self._connect()
                try:
                    conn.execute(
                        "INSERT OR IGNORE INTO qsts_records (qsts_id, payload_json) VALUES (?, ?)",
                        (qid, json.dumps(record, ensure_ascii=False)),
                    )
                    conn.commit()
                finally:
                    conn.close()
            self._records[qid] = record
            if qid not in self._order:
                self._order.append(qid)
            return record

    def get(self, qsts_id: str) -> dict[str, Any] | None:
        with self._lock:
            return self._records.get(qsts_id)

    def require(self, qsts_id: str) -> dict[str, Any]:
        rec = self.get(qsts_id)
        if rec is None:
            raise SimulationError(
                code="INVALID_QSTS_ID",
                message=f"未找到有效的 24h 时序仿真记录 qsts_id='{qsts_id}'。",
                details={"available_qsts_ids": self._order[-10:]},
            )
        return rec

    def list_ids(self) -> list[str]:
        with self._lock:
            return list(self._order)


def _compute_bess_24h_dispatch(
    bess_kw: float,
    bess_kwh: float,
    pv_kw_24h: list[float],
    ev_kw_24h: list[float],
    load_mult_24h: list[float],
    eta_rt: float = 0.90,
) -> tuple[list[float], list[float], float]:
    """Deterministic peak-aware 24h BESS dispatch (cyclic daily SOC: charge midday PV peak, discharge evening peak).

    Distributes available charging headroom proportionally across peak PV hours so the battery
    does not saturate prematurely at 10:00 AM before solar noon (12:00–13:00).
    Returns (bess_net_kw_24h, soc_end_24h, total_throughput_kwh).
    Convention: bess_net_kw < 0 means charging (absorbing from grid), > 0 means discharging.
    """
    if bess_kw <= 0 or bess_kwh <= 0:
        return [0.0] * 24, [0.5] * 24, 0.0

    eta = math.sqrt(eta_rt)
    soc_min, soc_max = 0.10, 0.90
    e_min, e_max = soc_min * bess_kwh, soc_max * bess_kwh
    pv_peak = max(pv_kw_24h)
    has_pv = pv_peak > 1.0

    # Cyclic daily starting SOC: after previous evening peak discharge, morning starts near 25% SOC
    energy = (0.25 if has_pv else 0.50) * bess_kwh

    # Pre-plan midday PV peak charging weights so headroom covers solar noon (11:00–14:00) cleanly
    charge_plan: dict[int, float] = {}
    if has_pv:
        surplus_weights = {
            h: max(0.0, pv_kw_24h[h] - 0.60 * pv_peak)
            for h in range(9, 16)
            if pv_kw_24h[h] >= 0.70 * pv_peak
        }
        w_sum = sum(surplus_weights.values())
        avail_chg_grid_kwh = (e_max - energy) / eta
        if w_sum > 0:
            for h, w in surplus_weights.items():
                charge_plan[h] = min(bess_kw, avail_chg_grid_kwh * (w / w_sum))

    p_series: list[float] = []
    soc_series: list[float] = []
    throughput = 0.0

    for h in range(24):
        p_net = 0.0
        if has_pv and h in charge_plan:
            headroom_grid_kw = (e_max - energy) / eta
            actual_chg = max(0.0, min(charge_plan[h], bess_kw, headroom_grid_kw))
            p_net = -actual_chg
            energy += actual_chg * eta
            throughput += actual_chg
        elif (not has_pv) and 1 <= h <= 5:
            headroom_grid_kw = (e_max - energy) / eta
            actual_chg = max(0.0, min(bess_kw * 0.6, headroom_grid_kw))
            p_net = -actual_chg
            energy += actual_chg * eta
            throughput += actual_chg
        elif 18 <= h <= 22 and (load_mult_24h[h] >= 0.85 or ev_kw_24h[h] > 0):
            avail_grid_kw = (energy - e_min) * eta
            # Spread discharge smoothly across evening peak hours (18:00–22:00)
            desired_dis = min(bess_kw, max(bess_kw * 0.45, ev_kw_24h[h] * 0.60))
            actual_dis = max(0.0, min(desired_dis, avail_grid_kw))
            p_net = actual_dis
            energy -= actual_dis / eta
            throughput += actual_dis

        energy = max(e_min, min(e_max, energy))
        p_series.append(round(p_net, 2))
        soc_series.append(round(energy / bess_kwh, 4))

    return p_series, soc_series, round(throughput, 2)


def run_qsts_24h(
    engine: OpenDSSEngine,
    qsts_store: QSTSStore,
    feeder_id: str = "cn_10kv_demo",
    standard_profile: str = "cn_dlt2041_2025",
    load_profile: str = "cn_mixed_typical",
    pv_bus: str | None = None,
    pv_kw: float = 0.0,
    pv_profile: str = "clear_sky",
    ev_bus: str | None = None,
    ev_kw: float = 0.0,
    ev_profile: str = "commuter_evening",
    bess_bus: str | None = None,
    bess_kw: float = 0.0,
    bess_kwh: float | None = None,
    pv_volt_var_ratio: float = 0.0,
) -> dict[str, Any]:
    """Run deterministic 24-hour QSTS OpenDSS power flow across 00:00-23:00."""
    if load_profile not in LOAD_PROFILES:
        raise SimulationError(
            code="INVALID_PROFILE",
            message=f"未知负荷曲线 '{load_profile}'，可选：{list(LOAD_PROFILES)}",
        )
    if pv_profile not in PV_PROFILES:
        raise SimulationError(
            code="INVALID_PROFILE",
            message=f"未知光伏曲线 '{pv_profile}'，可选：{list(PV_PROFILES)}",
        )
    if ev_profile not in EV_PROFILES:
        raise SimulationError(
            code="INVALID_PROFILE",
            message=f"未知充电桩曲线 '{ev_profile}'，可选：{list(EV_PROFILES)}",
        )
    if pv_kw < 0 or ev_kw < 0 or bess_kw < 0:
        raise SimulationError(code="INVALID_POWER", message="pv_kw / ev_kw / bess_kw 不能为负数。")

    standard = load_standard_profile(standard_profile)
    meta = engine.inspect_feeder(feeder_id)
    default_bus = meta["recommended_der_buses"][0] if meta["recommended_der_buses"] else meta["all_bus_names"][-1]

    eff_pv_bus = pv_bus or (default_bus if pv_kw > 0 else None)
    eff_ev_bus = ev_bus or (default_bus if ev_kw > 0 else None)
    eff_bess_bus = bess_bus or eff_pv_bus or eff_ev_bus or (default_bus if bess_kw > 0 else None)
    eff_bess_kwh = float(bess_kwh) if (bess_kwh is not None and bess_kwh > 0) else round(bess_kw * 2.0, 2)

    load_mults = LOAD_PROFILES[load_profile]
    pv_hourly = [round(pv_kw * k, 2) for k in PV_PROFILES[pv_profile]]
    ev_hourly = [round(ev_kw * k, 2) for k in EV_PROFILES[ev_profile]]
    bess_hourly, soc_hourly, bess_throughput = _compute_bess_24h_dispatch(
        bess_kw=bess_kw,
        bess_kwh=eff_bess_kwh,
        pv_kw_24h=pv_hourly,
        ev_kw_24h=ev_hourly,
        load_mult_24h=load_mults,
    )

    hourly_rows: list[dict[str, Any]] = []
    worst_snap = None
    worst_hour = 0
    worst_severity = -1

    for h in range(24):
        mods: list[DERModification] = []
        if eff_pv_bus and pv_hourly[h] > 0:
            q_pv = round(pv_hourly[h] * pv_volt_var_ratio, 2) if pv_volt_var_ratio != 0 else 0.0
            mods.append(DERModification(bus=eff_pv_bus, der_type="pv", kw=pv_hourly[h], kvar=q_pv, phases=3))
        if eff_ev_bus and ev_hourly[h] > 0:
            mods.append(DERModification(bus=eff_ev_bus, der_type="ev", kw=ev_hourly[h], phases=3))
        if eff_bess_bus and abs(bess_hourly[h]) > 0.1:
            mods.append(DERModification(bus=eff_bess_bus, der_type="bess", kw=bess_hourly[h], phases=3))

        snap = engine.run_power_flow(
            feeder_id=feeder_id,
            standard_profile=standard,
            load_scale=load_mults[h],
            modifications=mods,
            label=f"qsts_h{h:02d}_{feeder_id}",
            save_snapshot=False,
        )
        grade: GradeLevel = snap.compliance.grade if snap.compliance else "UNKNOWN"
        dom = snap.compliance.dominant_bottleneck if snap.compliance else "non_converged"
        sev = GRADE_SEVERITY[grade]

        # Track the single worst hour to persist as a verified RunSnapshot in RunStore
        is_worse = (
            sev > worst_severity
            or (
                sev == worst_severity
                and worst_snap is not None
                and snap.converged
                and worst_snap.converged
                and abs((snap.metrics.v_max_pu or 1.0) - 1.0) > abs((worst_snap.metrics.v_max_pu or 1.0) - 1.0)
            )
        )
        if worst_snap is None or is_worse:
            worst_snap = snap
            worst_hour = h
            worst_severity = sev

        hourly_rows.append(
            {
                "hour": h,
                "time_label": f"{h:02d}:00",
                "load_scale": load_mults[h],
                "pv_kw": pv_hourly[h],
                "ev_kw": ev_hourly[h],
                "bess_kw": bess_hourly[h],
                "bess_soc": soc_hourly[h],
                "converged": snap.converged,
                "grade": grade,
                "dominant_bottleneck": dom,
                "v_min_pu": snap.metrics.v_min_pu,
                "v_max_pu": snap.metrics.v_max_pu,
                "substation_p_kw": snap.metrics.substation_p_kw,
                "reverse_loading_pct": snap.metrics.reverse_loading_pct,
                "max_line_loading_pct": snap.metrics.max_line_loading_pct,
                "losses_kw": snap.metrics.losses_kw,
            }
        )

    assert worst_snap is not None
    worst_snap.label = f"QSTS 最严峻时段 ({worst_hour:02d}:00) @ {feeder_id}"
    engine.store.save(worst_snap)

    conv_rows = [r for r in hourly_rows if r["converged"]]
    peak_vmax_row = max(conv_rows, key=lambda r: r["v_max_pu"]) if conv_rows else None
    min_vmin_row = min(conv_rows, key=lambda r: r["v_min_pu"]) if conv_rows else None
    peak_rev_row = max(conv_rows, key=lambda r: r["reverse_loading_pct"] or 0.0) if conv_rows else None

    red_hours = [r["hour"] for r in hourly_rows if r["grade"] == "RED"]
    yellow_hours = [r["hour"] for r in hourly_rows if r["grade"] == "YELLOW"]
    green_hours = [r["hour"] for r in hourly_rows if r["grade"] == "GREEN"]
    non_conv_hours = [r["hour"] for r in hourly_rows if not r["converged"]]

    worst_grade: GradeLevel = "UNKNOWN"
    if non_conv_hours:
        worst_grade = "UNKNOWN"
    elif red_hours:
        worst_grade = "RED"
    elif yellow_hours:
        worst_grade = "YELLOW"
    else:
        worst_grade = "GREEN"

    daily_losses_kwh = round(sum(r["losses_kw"] or 0.0 for r in conv_rows), 2)
    daily_pv_kwh = round(sum(pv_hourly), 2)
    daily_ev_kwh = round(sum(ev_hourly), 2)
    eq_cycles = round(bess_throughput / (2.0 * eff_bess_kwh), 3) if eff_bess_kwh > 0 else 0.0

    qsts_id = qsts_store.next_id()
    record: dict[str, Any] = {
        "qsts_id": qsts_id,
        "worst_hour_run_id": worst_snap.run_id,
        "timestamp_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "feeder_id": feeder_id,
        "standard_profile": standard.id,
        "standard_name": standard.name,
        "profiles": {
            "load_profile": load_profile,
            "pv_profile": pv_profile,
            "ev_profile": ev_profile,
        },
        "config": {
            "pv_bus": eff_pv_bus,
            "pv_kw": pv_kw,
            "ev_bus": eff_ev_bus,
            "ev_kw": ev_kw,
            "bess_bus": eff_bess_bus,
            "bess_kw": bess_kw,
            "bess_kwh": eff_bess_kwh,
            "pv_volt_var_ratio": pv_volt_var_ratio,
        },
        "summary": {
            "worst_grade": worst_grade,
            "worst_hour": worst_hour,
            "worst_hour_run_id": worst_snap.run_id,
            "red_hours_count": len(red_hours),
            "yellow_hours_count": len(yellow_hours),
            "green_hours_count": len(green_hours),
            "non_converged_hours_count": len(non_conv_hours),
            "red_hours": red_hours,
            "yellow_hours": yellow_hours,
            "peak_vmax_pu": peak_vmax_row["v_max_pu"] if peak_vmax_row else None,
            "peak_vmax_hour": peak_vmax_row["hour"] if peak_vmax_row else None,
            "min_vmin_pu": min_vmin_row["v_min_pu"] if min_vmin_row else None,
            "min_vmin_hour": min_vmin_row["hour"] if min_vmin_row else None,
            "peak_reverse_loading_pct": peak_rev_row["reverse_loading_pct"] if peak_rev_row else None,
            "peak_reverse_hour": peak_rev_row["hour"] if peak_rev_row else None,
            "daily_losses_kwh": daily_losses_kwh,
            "daily_pv_generation_kwh": daily_pv_kwh,
            "daily_ev_energy_kwh": daily_ev_kwh,
            "daily_bess_throughput_kwh": bess_throughput,
            "bess_equivalent_cycles": eq_cycles,
        },
        "hourly": hourly_rows,
    }
    qsts_store.save(record)
    return record
