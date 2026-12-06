"""Engineering review & falsification engine: cross-regime counter-checks, flip boundaries, and snapshot diff."""

from __future__ import annotations

import json
from typing import Any

from voltpilot.engine import OpenDSSEngine, SimulationError
from voltpilot.schemas import DERModification, GradeLevel, RunSnapshot
from voltpilot.short_circuit import ShortCircuitStore, run_short_circuit_study
from voltpilot.standards import snapshot_standard
from voltpilot.timeseries import QSTSStore, run_qsts_24h


def _canonical_mods(mods: list[DERModification]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for idx, m in enumerate(mods):
        key = f"{m.der_type}@{m.bus.lower()}#{m.phases}p"
        if m.node_phase is not None:
            key += f".{m.node_phase}"
        if key in out:
            key = f"{key}_{idx}"
        out[key] = {
            "bus": m.bus,
            "der_type": m.der_type,
            "kw": m.kw,
            "kvar": m.kvar,
            "phases": m.phases,
            "node_phase": m.node_phase,
        }
    return out


def diff_runs(engine: OpenDSSEngine, run_id_a: str, run_id_b: str) -> dict[str, Any]:
    """Compare two verified RunSnapshots and pinpoint exact input changes behind any grade/metric shift."""
    snap_a = engine.store.require(run_id_a)
    snap_b = engine.store.require(run_id_b)

    input_changes: list[dict[str, Any]] = []
    likely_causes: list[str] = []

    if snap_a.feeder_id != snap_b.feeder_id:
        input_changes.append({"field": "feeder_id", "before": snap_a.feeder_id, "after": snap_b.feeder_id})
        likely_causes.append(f"馈线模型变更：{snap_a.feeder_id} -> {snap_b.feeder_id}")
    elif snap_a.feeder_sha256 and snap_b.feeder_sha256 and snap_a.feeder_sha256 != snap_b.feeder_sha256:
        input_changes.append({"field": "feeder_sha256", "before": snap_a.feeder_sha256, "after": snap_b.feeder_sha256})
        likely_causes.append(f"同馈线 .dss 文件内容已改动（SHA-256: {snap_a.feeder_sha256} -> {snap_b.feeder_sha256}）")

    std_a = snapshot_standard(snap_a)
    std_b = snapshot_standard(snap_b)
    if snap_a.standard_profile != snap_b.standard_profile:
        input_changes.append({"field": "standard_profile", "before": snap_a.standard_profile, "after": snap_b.standard_profile})
        likely_causes.append(f"判定标准切换：{snap_a.standard_profile} -> {snap_b.standard_profile}")
    elif json.dumps(std_a.raw, sort_keys=True, default=str) != json.dumps(std_b.raw, sort_keys=True, default=str):
        input_changes.append({"field": "standard_settings", "before": std_a.to_summary_dict(), "after": std_b.to_summary_dict()})
        likely_causes.append("同标准 ID 下的阈值规则（YAML）发生了修改")

    if abs(snap_a.load_scale - snap_b.load_scale) > 1e-6:
        input_changes.append({"field": "load_scale", "before": snap_a.load_scale, "after": snap_b.load_scale})
        likely_causes.append(f"背景负荷倍率变化：{snap_a.load_scale:.2f} -> {snap_b.load_scale:.2f}")

    mods_a = _canonical_mods(snap_a.modifications)
    mods_b = _canonical_mods(snap_b.modifications)
    for k in sorted(set(mods_a) | set(mods_b)):
        if k not in mods_a:
            input_changes.append({"field": f"der_added:{k}", "before": None, "after": mods_b[k]})
            likely_causes.append(f"新增元件 {k}（{mods_b[k]['kw']} kW, {mods_b[k]['kvar']} kvar）")
        elif k not in mods_b:
            input_changes.append({"field": f"der_removed:{k}", "before": mods_a[k], "after": None})
            likely_causes.append(f"移除元件 {k}")
        elif mods_a[k] != mods_b[k]:
            input_changes.append({"field": f"der_modified:{k}", "before": mods_a[k], "after": mods_b[k]})
            likely_causes.append(
                f"元件参数调整 {k}：P {mods_a[k]['kw']} -> {mods_b[k]['kw']} kW, "
                f"Q {mods_a[k]['kvar']} -> {mods_b[k]['kvar']} kvar"
            )

    if snap_a.mitigation_applied != snap_b.mitigation_applied or snap_a.mitigation_params != snap_b.mitigation_params:
        input_changes.append({
            "field": "mitigation",
            "before": {"strategy": snap_a.mitigation_applied, "params": snap_a.mitigation_params},
            "after": {"strategy": snap_b.mitigation_applied, "params": snap_b.mitigation_params},
        })
        likely_causes.append(f"治理策略变更：{snap_a.mitigation_applied or '无'} -> {snap_b.mitigation_applied or '无'}")

    if snap_a.param_provenance != snap_b.param_provenance:
        input_changes.append({
            "field": "param_provenance",
            "before": snap_a.param_provenance,
            "after": snap_b.param_provenance,
        })

    def _delta(va: float | None, vb: float | None, digits: int = 4) -> float | None:
        if va is None or vb is None:
            return None
        return round(vb - va, digits)

    grade_a = snap_a.compliance.grade if snap_a.compliance else "UNKNOWN"
    grade_b = snap_b.compliance.grade if snap_b.compliance else "UNKNOWN"
    bot_a = snap_a.compliance.dominant_bottleneck if snap_a.compliance else "non_converged"
    bot_b = snap_b.compliance.dominant_bottleneck if snap_b.compliance else "non_converged"

    vios_a = {f"[{v.severity}] {v.category}@{v.element}" for v in (snap_a.compliance.violations if snap_a.compliance else [])}
    vios_b = {f"[{v.severity}] {v.category}@{v.element}" for v in (snap_b.compliance.violations if snap_b.compliance else [])}

    metric_deltas = {
        "v_max_pu": {"before": snap_a.metrics.v_max_pu, "after": snap_b.metrics.v_max_pu, "delta": _delta(snap_a.metrics.v_max_pu, snap_b.metrics.v_max_pu, 5)},
        "v_min_pu": {"before": snap_a.metrics.v_min_pu, "after": snap_b.metrics.v_min_pu, "delta": _delta(snap_a.metrics.v_min_pu, snap_b.metrics.v_min_pu, 5)},
        "reverse_loading_pct": {"before": snap_a.metrics.reverse_loading_pct, "after": snap_b.metrics.reverse_loading_pct, "delta": _delta(snap_a.metrics.reverse_loading_pct, snap_b.metrics.reverse_loading_pct, 2)},
        "max_line_loading_pct": {"before": snap_a.metrics.max_line_loading_pct, "after": snap_b.metrics.max_line_loading_pct, "delta": _delta(snap_a.metrics.max_line_loading_pct, snap_b.metrics.max_line_loading_pct, 2)},
        "losses_kw": {"before": snap_a.metrics.losses_kw, "after": snap_b.metrics.losses_kw, "delta": _delta(snap_a.metrics.losses_kw, snap_b.metrics.losses_kw, 2)},
        "max_unbalance_pct": {"before": snap_a.metrics.max_unbalance_pct, "after": snap_b.metrics.max_unbalance_pct, "delta": _delta(snap_a.metrics.max_unbalance_pct, snap_b.metrics.max_unbalance_pct, 3)},
    }

    if not likely_causes:
        likely_causes.append("两版快照核心输入完全一致，结果无实质性参数漂移。")

    return {
        "run_id_a": snap_a.run_id,
        "run_id_b": snap_b.run_id,
        "label_a": snap_a.label,
        "label_b": snap_b.label,
        "feeder_id_a": snap_a.feeder_id,
        "feeder_id_b": snap_b.feeder_id,
        "grade_transition": f"{grade_a} -> {grade_b}",
        "grade_changed": grade_a != grade_b,
        "bottleneck_before": bot_a,
        "bottleneck_after": bot_b,
        "input_change_count": len(input_changes),
        "input_changes": input_changes,
        "likely_root_causes": likely_causes,
        "metric_deltas": metric_deltas,
        "violations_added": sorted(vios_b - vios_a),
        "violations_resolved": sorted(vios_a - vios_b),
    }


def _extract_reg_delta(snap: RunSnapshot) -> float | None:
    raw = snap.mitigation_params.get("vreg_delta_120v_base")
    if isinstance(raw, (int, float)) and abs(float(raw)) > 1e-6:
        return float(raw)
    return None


def _bisect_load_boundary(
    eval_fn,
    ok_scale: float,
    bad_scale: float,
    allowed_grades: set[GradeLevel],
    tol: float = 0.01,
) -> float:
    lo_ok = ok_scale
    hi_bad = bad_scale
    for _ in range(9):
        if abs(hi_bad - lo_ok) <= tol:
            break
        mid = round((lo_ok + hi_bad) / 2.0, 4)
        snap = eval_fn(mid)
        g = snap.compliance.grade if snap.compliance else "UNKNOWN"
        if snap.converged and g in allowed_grades:
            lo_ok = mid
        else:
            hi_bad = mid
    return round(lo_ok, 2)


def review_proposal(
    engine: OpenDSSEngine,
    qsts_store: QSTSStore,
    sc_store: ShortCircuitStore,
    run_id: str,
    load_scale_min: float = 0.4,
    load_scale_max: float = 1.4,
    evening_load_scale: float = 1.3,
    check_qsts_soc: bool = True,
    check_short_circuit: bool = True,
    breaker_rating_ka: float = 20.0,
) -> dict[str, Any]:
    """Run cross-regime falsification checks on a snapshot and output a 4-part Reviewer Card.

    Answers the exact reviewer questions:
      1. What has actually been verified on the current snapshot?
      2. What evidence is still missing or relies on default/assumed parameters?
      3. Under what realistic condition (evening peak without PV, extreme light load, SOC saturation,
         short-circuit) does the conclusion flip?
      4. What is the single highest-leverage next verification step?
    """
    if load_scale_min <= 0 or load_scale_max <= load_scale_min or load_scale_max > 5.0:
        raise SimulationError(
            code="INVALID_LOAD_RANGE",
            message=f"负荷复核区间 [{load_scale_min}, {load_scale_max}] 无效，需满足 0 < min < max <= 5.0。",
        )
    if evening_load_scale <= 0 or evening_load_scale > 5.0:
        raise SimulationError(code="INVALID_LOAD_SCALE", message="evening_load_scale 须在 (0, 5.0] 范围内。")

    snap = engine.store.require(run_id)
    if not snap.converged or snap.compliance is None:
        raise SimulationError(
            code="BASE_NOT_CONVERGED",
            message=f"快照 {run_id} 潮流未收敛，已直接拦截，无法开展跨工况复核。",
        )

    standard = snapshot_standard(snap)
    base_grade: GradeLevel = snap.compliance.grade
    reg_delta = _extract_reg_delta(snap)

    pv_mods = [m for m in snap.modifications if m.der_type == "pv" and m.kw > 0]
    ev_mods = [m for m in snap.modifications if m.der_type == "ev" and m.kw > 0]
    bess_mods = [m for m in snap.modifications if m.der_type == "bess" and abs(m.kw) > 1e-3]
    total_pv_kw = sum(m.kw for m in pv_mods)
    total_ev_kw = sum(m.kw for m in ev_mods)
    total_bess_kw = sum(abs(m.kw) for m in bess_mods)

    flip_conditions: list[dict[str, Any]] = []
    counter_run_ids: list[str] = []

    # 1. Counter-regime A: Post-sunset evening heavy load (PV=0, keep OLTC setpoint shift & EV load; passive BESS=0)
    evening_mods = [m for m in snap.modifications if m.der_type == "ev" and m.kw > 0]
    evening_snap = engine.run_power_flow(
        feeder_id=snap.feeder_id,
        standard_profile=standard,
        load_scale=evening_load_scale,
        modifications=evening_mods,
        label=f"rev_evening_{evening_load_scale:.2f}x@{snap.run_id}",
        reg_vreg_delta=reg_delta,
        mitigation_applied=snap.mitigation_applied,
        mitigation_params={"review_check": "evening_no_pv", "parent_run_id": snap.run_id, **({"vreg_delta_120v_base": reg_delta} if reg_delta is not None else {})},
        param_provenance={"feeder_model": snap.param_provenance.get("feeder_model", "default"), "load_scale": "assumed", "der_modifications": "assumed", "standard_profile": "default"},
        save_snapshot=True,
    )
    counter_run_ids.append(evening_snap.run_id)
    ev_grade: GradeLevel = evening_snap.compliance.grade if evening_snap.compliance else "UNKNOWN"
    evening_check = {
        "run_id": evening_snap.run_id,
        "load_scale": evening_load_scale,
        "pv_active_kw": 0.0,
        "reg_vreg_delta": reg_delta or 0.0,
        "converged": evening_snap.converged,
        "grade": ev_grade,
        "v_min_pu": evening_snap.metrics.v_min_pu,
        "v_min_bus": evening_snap.metrics.v_min_bus,
        "v_max_pu": evening_snap.metrics.v_max_pu,
        "dominant_bottleneck": evening_snap.compliance.dominant_bottleneck if evening_snap.compliance else "non_converged",
        "flipped_worse": (not evening_snap.converged) or (base_grade == "GREEN" and ev_grade in ("YELLOW", "RED")) or (base_grade == "YELLOW" and ev_grade == "RED"),
    }
    if evening_check["flipped_worse"]:
        tap_hint = f"（当前 OLTC 设定点偏移 {reg_delta:+.0f} V）" if reg_delta else ""
        flip_conditions.append({
            "check": "evening_no_pv_heavy_load",
            "severity": "RED" if ev_grade in ("RED", "UNKNOWN") else "YELLOW",
            "run_id": evening_snap.run_id,
            "detail": (
                f"日落后晚峰工况（load_scale={evening_load_scale:.2f}, PV=0）{tap_hint}下，评级从 {base_grade} 翻转为 {ev_grade}："
                f"最低电压 {evening_snap.metrics.v_min_pu} p.u. @ {evening_snap.metrics.v_min_bus}，"
                f"瓶颈 `{evening_check['dominant_bottleneck']}`。"
            ),
        })

    # 2. Counter-regime B: Extreme light load with active DER & mitigation
    light_snap = engine.run_power_flow(
        feeder_id=snap.feeder_id,
        standard_profile=standard,
        load_scale=load_scale_min,
        modifications=snap.modifications,
        label=f"rev_light_{load_scale_min:.2f}x@{snap.run_id}",
        reg_vreg_delta=reg_delta,
        mitigation_applied=snap.mitigation_applied,
        mitigation_params={"review_check": "extreme_light_load", "parent_run_id": snap.run_id, **({"vreg_delta_120v_base": reg_delta} if reg_delta is not None else {})},
        param_provenance={"feeder_model": snap.param_provenance.get("feeder_model", "default"), "load_scale": "assumed", "der_modifications": snap.param_provenance.get("der_modifications", "assumed"), "standard_profile": "default"},
        save_snapshot=True,
    )
    counter_run_ids.append(light_snap.run_id)
    lt_grade: GradeLevel = light_snap.compliance.grade if light_snap.compliance else "UNKNOWN"
    light_check = {
        "run_id": light_snap.run_id,
        "load_scale": load_scale_min,
        "converged": light_snap.converged,
        "grade": lt_grade,
        "v_max_pu": light_snap.metrics.v_max_pu,
        "v_max_bus": light_snap.metrics.v_max_bus,
        "reverse_loading_pct": light_snap.metrics.reverse_loading_pct,
        "dominant_bottleneck": light_snap.compliance.dominant_bottleneck if light_snap.compliance else "non_converged",
        "flipped_worse": (not light_snap.converged) or (base_grade == "GREEN" and lt_grade in ("YELLOW", "RED")) or (base_grade == "YELLOW" and lt_grade == "RED"),
    }
    if light_check["flipped_worse"]:
        flip_conditions.append({
            "check": "extreme_light_load",
            "severity": "RED" if lt_grade in ("RED", "UNKNOWN") else "YELLOW",
            "run_id": light_snap.run_id,
            "detail": (
                f"极端轻载工况（load_scale={load_scale_min:.2f}）下，评级从 {base_grade} 翻转为 {lt_grade}："
                f"最高电压 {light_snap.metrics.v_max_pu} p.u. @ {light_snap.metrics.v_max_bus}，"
                f"反向负载率 {light_snap.metrics.reverse_loading_pct}%。"
            ),
        })

    # 3. Exact load_scale flip boundary sweep + bisection (with active snapshot config)
    def _eval_scale(ls: float) -> RunSnapshot:
        return engine.run_power_flow(
            feeder_id=snap.feeder_id,
            standard_profile=standard,
            load_scale=ls,
            modifications=snap.modifications,
            label="rev_sweep",
            reg_vreg_delta=reg_delta,
            save_snapshot=False,
        )

    n_grid = 11
    grid = [round(load_scale_min + i * (load_scale_max - load_scale_min) / (n_grid - 1), 3) for i in range(n_grid)]
    if load_scale_min <= snap.load_scale <= load_scale_max and all(abs(x - snap.load_scale) > 1e-3 for x in grid):
        grid.append(round(snap.load_scale, 3))
        grid.sort()
    sweep_grades: list[tuple[float, GradeLevel, float | None, float | None]] = []
    for ls in grid:
        s_pt = _eval_scale(ls)
        g_pt: GradeLevel = s_pt.compliance.grade if s_pt.compliance else "UNKNOWN"
        sweep_grades.append((ls, g_pt, s_pt.metrics.v_min_pu, s_pt.metrics.v_max_pu))

    green_scales = [ls for ls, g, _, _ in sweep_grades if g == "GREEN"]
    min_green_ls: float | None = None
    max_green_ls: float | None = None
    if green_scales:
        first_g_idx = next(i for i, (_, g, _, _) in enumerate(sweep_grades) if g == "GREEN")
        last_g_idx = len(sweep_grades) - 1 - next(i for i, (_, g, _, _) in enumerate(reversed(sweep_grades)) if g == "GREEN")
        if first_g_idx == 0:
            min_green_ls = sweep_grades[0][0]
        else:
            min_green_ls = _bisect_load_boundary(
                _eval_scale, sweep_grades[first_g_idx][0], sweep_grades[first_g_idx - 1][0], {"GREEN"}, tol=0.01
            )
        if last_g_idx == len(sweep_grades) - 1:
            max_green_ls = sweep_grades[-1][0]
        else:
            max_green_ls = _bisect_load_boundary(
                _eval_scale, sweep_grades[last_g_idx][0], sweep_grades[last_g_idx + 1][0], {"GREEN"}, tol=0.01
            )

    load_sensitivity = {
        "range_checked": [round(load_scale_min, 2), round(load_scale_max, 2)],
        "snapshot_load_scale": round(snap.load_scale, 2),
        "all_green_in_range": all(g == "GREEN" for _, g, _, _ in sweep_grades),
        "any_red_in_range": any(g in ("RED", "UNKNOWN") for _, g, _, _ in sweep_grades),
        "min_green_load_scale": min_green_ls,
        "max_green_load_scale": max_green_ls,
        "sweep_preview": [
            {"load_scale": round(ls, 2), "grade": g, "v_min_pu": vn, "v_max_pu": vm}
            for ls, g, vn, vm in sweep_grades
        ],
    }

    # Also find evening post-sunset undervoltage flip threshold when OLTC is shifted downward
    if reg_delta is not None and reg_delta < 0 and ev_grade in ("YELLOW", "RED", "UNKNOWN"):
        def _eval_evening(ls: float) -> RunSnapshot:
            return engine.run_power_flow(
                feeder_id=snap.feeder_id,
                standard_profile=standard,
                load_scale=ls,
                modifications=evening_mods,
                label="rev_ev_sweep",
                reg_vreg_delta=reg_delta,
                save_snapshot=False,
            )
        ref_ok = _eval_evening(0.6)
        if ref_ok.converged and ref_ok.compliance and ref_ok.compliance.grade == "GREEN":
            ev_flip = _bisect_load_boundary(_eval_evening, 0.6, evening_load_scale, {"GREEN"}, tol=0.01)
            evening_check["max_green_evening_load_scale"] = ev_flip

    # 4. 24h QSTS SOC Saturation Check (only when PV or BESS is present)
    qsts_check: dict[str, Any] | None = None
    if check_qsts_soc and (total_pv_kw > 0 or total_bess_kw > 0):
        pv_bus = max(pv_mods, key=lambda m: m.kw).bus if pv_mods else None
        ev_bus = max(ev_mods, key=lambda m: m.kw).bus if ev_mods else None
        bess_bus = max(bess_mods, key=lambda m: abs(m.kw)).bus if bess_mods else (pv_bus or ev_bus)
        vv_ratio = 0.0
        if pv_mods and total_pv_kw > 0:
            vv_ratio = round(sum(m.kvar for m in pv_mods) / total_pv_kw, 3)
        q_rec = run_qsts_24h(
            engine=engine,
            qsts_store=qsts_store,
            feeder_id=snap.feeder_id,
            standard_profile=standard.id,
            pv_bus=pv_bus,
            pv_kw=total_pv_kw,
            ev_bus=ev_bus,
            ev_kw=total_ev_kw,
            bess_bus=bess_bus,
            bess_kw=total_bess_kw,
            bess_kwh=total_bess_kw * 2.0 if total_bess_kw > 0 else None,
            pv_volt_var_ratio=vv_ratio,
        )
        counter_run_ids.append(q_rec["worst_hour_run_id"])
        hourly = q_rec["hourly"]
        peak_soc = max((r["bess_soc"] for r in hourly), default=0.0)
        sat_vio_hours = [
            r["hour"] for r in hourly
            if total_bess_kw > 0 and r["bess_soc"] >= 0.895 and r["grade"] in ("YELLOW", "RED")
        ]
        qs = q_rec["summary"]
        qsts_check = {
            "qsts_id": q_rec["qsts_id"],
            "worst_hour_run_id": q_rec["worst_hour_run_id"],
            "worst_grade": qs["worst_grade"],
            "red_hours_count": qs["red_hours_count"],
            "yellow_hours_count": qs["yellow_hours_count"],
            "peak_vmax_pu": qs["peak_vmax_pu"],
            "min_vmin_pu": qs["min_vmin_pu"],
            "peak_soc_pct": round(peak_soc * 100.0, 1) if total_bess_kw > 0 else None,
            "saturated_violation_hours": sat_vio_hours,
            "note": "OLTC 设定点偏移未纳入 24h QSTS 基线（若快照含调压偏移，请结合晚峰检查联合研判）。" if reg_delta else "",
        }
        if sat_vio_hours:
            flip_conditions.append({
                "check": "bess_soc_saturation",
                "severity": "RED" if qs["red_hours_count"] > 0 else "YELLOW",
                "run_id": q_rec["worst_hour_run_id"],
                "detail": (
                    f"24h 晴天时序下，储能 {total_bess_kw:.0f} kW / {total_bess_kw * 2:.0f} kWh 在 "
                    f"{[f'{h:02d}:00' for h in sat_vio_hours]} 时段已接近满电 (SOC≥89.5%)，"
                    f"仍有 {qs['red_hours_count']}h 红区 / {qs['yellow_hours_count']}h 黄区越限。"
                ),
            })
        elif total_bess_kw > 0 and qs["red_hours_count"] > 0 and base_grade == "GREEN":
            flip_conditions.append({
                "check": "qsts_residual_red_hours",
                "severity": "RED",
                "run_id": q_rec["worst_hour_run_id"],
                "detail": (
                    f"单断面虽然为 GREEN，但 24h 晴天时序（cn_mixed_typical）下因日内 SOC 分配受限，"
                    f"仍存在 {qs['red_hours_count']}h 红区越限（峰值 {qs['peak_vmax_pu']:.4f} p.u.）。"
                ),
            })

    # 5. Short-circuit & SCR check
    sc_check: dict[str, Any] | None = None
    if check_short_circuit:
        focus_bus = pv_mods[0].bus if pv_mods else (bess_mods[0].bus if bess_mods else None)
        sc_rec = run_short_circuit_study(
            engine=engine,
            sc_store=sc_store,
            feeder_id=snap.feeder_id,
            target_bus=focus_bus,
            modifications=snap.modifications,
            breaker_rating_ka=breaker_rating_ka,
            standard_profile=standard.id,
        )
        ss = sc_rec["summary"]
        sc_check = {
            "sc_id": sc_rec["sc_id"],
            "evaluated_bus": ss["evaluated_bus"],
            "grade": sc_rec["grade"],
            "governing_isc_ka": ss["governing_isc_ka"],
            "breaker_utilization_pct": ss["breaker_utilization_pct"],
            "scr": ss["scr"],
            "grid_strength": ss["grid_strength"],
        }
        if sc_rec["grade"] in ("YELLOW", "RED"):
            flip_conditions.append({
                "check": "short_circuit_capacity",
                "severity": sc_rec["grade"],
                "run_id": sc_rec["run_id"],
                "detail": f"母线 {ss['evaluated_bus']} 短路电流 {ss['governing_isc_ka']:.3f} kA，断路器利用率 {ss['breaker_utilization_pct']:.1f}%（{sc_rec['grade']}）。",
            })
        elif ss["scr"] is not None and ss["scr"] < 3.0:
            flip_conditions.append({
                "check": "weak_grid_scr",
                "severity": "YELLOW",
                "run_id": sc_rec["run_id"],
                "detail": f"接入点 {ss['evaluated_bus']} 短路比 SCR={ss['scr']:.2f} (<3.0)，属弱电网接入点，需补做逆变器稳定性校核。",
            })

    # 6. Provenance audit (explicitly separate measured vs assumed vs default inputs)
    unmeasured_params = [
        f"{k} ({v})" for k, v in (snap.param_provenance or {}).items() if v != "measured"
    ]
    evidence_gaps: list[str] = []
    if unmeasured_params:
        evidence_gaps.append("以下关键输入尚未标注为实测值 (measured)：" + "、".join(unmeasured_params) + "。")
    if snap.mitigation_applied == "oltc_tap":
        evidence_gaps.append("OLTC 调档需核对现场主变可用挡位余度与日内分接头动作次数约束。")
    elif snap.mitigation_applied == "volt_var":
        evidence_gaps.append("逆变器无功调节需核对现场逆变器视在容量余度及并网点功率因数考核条款。")
    elif snap.mitigation_applied in ("bess_shaving", "hybrid_min_bess"):
        evidence_gaps.append("配储方案须明确调度归属（电网保压义务 vs 业主套利），并传入 qsts_id 核对耦合后实际剩余收益。")
    if not evidence_gaps:
        evidence_gaps.append("核心参数已标记实测，但仍建议在正式出图前补充极端季节实测负荷曲线。")

    # 7. Determine verdict & single highest-leverage next step
    has_red_flip = any(f["severity"] == "RED" for f in flip_conditions)
    has_any_flip = bool(flip_conditions)
    if base_grade == "RED" or has_red_flip:
        verdict = "FALSIFIED_IN_COUNTER_REGIME" if has_red_flip else "BASE_NON_COMPLIANT"
    elif has_any_flip or unmeasured_params:
        verdict = "CONDITIONAL_PASS_NEEDS_CHECK"
    else:
        verdict = "ROBUST_ACROSS_CHECKED_REGIMES"

    if any(f["check"] == "evening_no_pv_heavy_load" for f in flip_conditions):
        next_step = (
            f"优先复核晚峰实测最大负荷曲线：当前调档设定点在晚峰（{evening_load_scale:.2f}x, PV=0）下已翻转为 {ev_grade}，"
            "确认是否需改用分时段自动调压策略或补充少量储能/无功，而非直接锁定固定降压挡位。"
        )
    elif any(f["check"] in ("bess_soc_saturation", "qsts_residual_red_hours") for f in flip_conditions):
        next_step = (
            "优先校核储能时长（如 2h -> 3h/4h）或叠加大幅更便宜的 OLTC/Volt-Var 联合治理（hybrid_min_bess），"
            "同时用 estimate_bess_economics(qsts_id=...) 核对履行治压义务后的真实剩余收益。"
        )
    elif any(f["check"] == "extreme_light_load" for f in flip_conditions):
        next_step = (
            f"优先向供电局/厂区核实节假日午间最低实测负荷：当前方案在负荷倍率 {load_scale_min:.2f}x 下会翻转为 {lt_grade}"
            + (f"（绿区下限约 {min_green_ls:.2f}x）。" if min_green_ls is not None else "。")
        )
    elif unmeasured_params:
        next_step = "当前已检跨工况未见结论翻转；下一步最值钱的是将“假设/默认”的午间最低负荷与馈线参数替换为台区历史量测值后复跑。"
    else:
        next_step = "已核跨工况均稳健通过，可导出含 SHA-256 校验的 JSON 证据包交同事复核归档。"

    m = snap.metrics
    reviewer_card = {
        "verified_on_snapshot": (
            f"在馈线 `{snap.feeder_id}`（SHA-256: `{snap.feeder_sha256 or 'N/A'}`）、标准 `{standard.id}`、"
            f"负荷倍率 `{snap.load_scale:.2f}` 单断面下，评级为 **{base_grade}**"
            f"（V={m.v_min_pu:.4f}–{m.v_max_pu:.4f} p.u.，反向负载 {m.reverse_loading_pct:.1f}%，网损 {m.losses_kw:.1f} kW）。"
        ),
        "evidence_gaps": evidence_gaps,
        "flip_conditions_summary": (
            [f["detail"] for f in flip_conditions]
            if flip_conditions
            else [f"在负荷 [{load_scale_min:.2f}, {load_scale_max:.2f}]、晚峰 {evening_load_scale:.2f}x (PV=0) 及已检时序/短路工况内未发现结论翻转。"]
        ),
        "highest_leverage_next_step": next_step,
        "reproducibility": {
            "run_id": snap.run_id,
            "feeder_sha256": snap.feeder_sha256,
            "counter_run_ids": counter_run_ids,
            "persisted_in_ledger": engine.store.persist_path is not None,
        },
    }

    return {
        "reviewed_run_id": snap.run_id,
        "feeder_id": snap.feeder_id,
        "standard_profile": standard.id,
        "label": snap.label,
        "snapshot_grade": base_grade,
        "review_verdict": verdict,
        "flip_count": len(flip_conditions),
        "flip_conditions": flip_conditions,
        "param_provenance": snap.param_provenance,
        "evening_peak_check": evening_check,
        "light_load_check": light_check,
        "load_scale_sensitivity": load_sensitivity,
        "qsts_soc_check": qsts_check,
        "short_circuit_check": sc_check,
        "reviewer_card": reviewer_card,
        "counter_run_ids": counter_run_ids,
    }
