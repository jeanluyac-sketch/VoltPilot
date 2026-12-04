"""DER hosting capacity assessment (DL/T 2041 Red/Yellow/Green) and What-If mitigation comparison."""

from __future__ import annotations

from typing import Any

from voltpilot.engine import OpenDSSEngine, SimulationError
from voltpilot.schemas import DERModification, GradeLevel, MitigationStrategy, RunSnapshot
from voltpilot.standards import load_standard_profile, snapshot_standard


GRADE_RANK: dict[GradeLevel, int] = {
    "GREEN": 3,
    "YELLOW": 2,
    "RED": 1,
    "UNKNOWN": 0,
}


def _eval_single_der_point(
    engine: OpenDSSEngine,
    feeder_id: str,
    standard: Any,
    bus_name: str,
    der_type: str,
    kw_val: float,
    phases: int,
    node_phase: int | None,
    load_scale: float,
) -> RunSnapshot:
    mods = (
        [
            DERModification(
                bus=bus_name,
                der_type=der_type,  # type: ignore[arg-type]
                kw=kw_val,
                phases=phases,
                node_phase=node_phase,
            )
        ]
        if kw_val > 0
        else []
    )
    return engine.run_power_flow(
        feeder_id=feeder_id,
        standard_profile=standard,
        load_scale=load_scale,
        modifications=mods,
        label=f"scan_{der_type}_{kw_val:.0f}kW@{bus_name}",
        save_snapshot=False,
    )


def _binary_search_limit(
    engine: OpenDSSEngine,
    feeder_id: str,
    standard: Any,
    bus_name: str,
    der_type: str,
    phases: int,
    node_phase: int | None,
    load_scale: float,
    lo_kw: float,
    hi_kw: float,
    allowed_grades: set[GradeLevel],
    tol_kw: float = 1.0,
    max_iter: int = 12,
) -> tuple[float, str | None]:
    """Refine hosting limit inside [lo_kw, hi_kw] to within tol_kw deterministically."""
    best_ok = lo_kw
    upper = hi_kw
    bottleneck: str | None = None
    for _ in range(max_iter):
        if upper - best_ok <= tol_kw:
            break
        mid = round((best_ok + upper) / 2.0, 2)
        snap = _eval_single_der_point(
            engine, feeder_id, standard, bus_name, der_type, mid, phases, node_phase, load_scale
        )
        grade: GradeLevel = snap.compliance.grade if snap.compliance else "UNKNOWN"
        if snap.converged and grade in allowed_grades:
            best_ok = mid
        else:
            upper = mid
            bottleneck = snap.compliance.dominant_bottleneck if snap.compliance else "non_converged"
    return round(best_ok, 1), bottleneck


def evaluate_der_hosting(
    engine: OpenDSSEngine,
    feeder_id: str,
    bus_name: str,
    der_type: str = "pv",
    target_kw: float | None = None,
    scan_max_kw: float | None = None,
    step_kw: float | None = None,
    phases: int = 3,
    node_phase: int | None = None,
    load_scale: float = 1.0,
    standard_profile: str = "cn_dlt2041_2025",
    refine_boundary: bool = True,
) -> dict[str, Any]:
    """Evaluate DER hosting capacity at a target bus: grade target_kw and find exact Green/Yellow limits."""
    if der_type not in ("pv", "ev"):
        raise SimulationError(
            code="INVALID_DER_TYPE",
            message=f"der_type 必须为 'pv' 或 'ev'，收到 '{der_type}'。",
        )

    standard = load_standard_profile(standard_profile)
    feeder_meta = engine.inspect_feeder(feeder_id)
    rated_kva = float(feeder_meta["feeder"]["substation_rated_kva"])

    if scan_max_kw is None:
        base_scan = max(rated_kva * 1.1, (target_kw or 0.0) * 1.25)
        scan_max_kw = round(base_scan, -2)
    if step_kw is None:
        step_kw = max(100.0, round(scan_max_kw / 12.0, -1))
    if step_kw <= 0 or scan_max_kw <= 0:
        raise SimulationError(code="INVALID_SCAN_PARAMS", message="scan_max_kw 和 step_kw 必须大于 0。")

    # 1. Baseline snapshot (0 kW)
    baseline = engine.run_power_flow(
        feeder_id=feeder_id,
        standard_profile=standard,
        load_scale=load_scale,
        modifications=[],
        label=f"baseline_{feeder_id}",
        save_snapshot=True,
    )

    # 2. Target capacity evaluation (if requested)
    target_snap: RunSnapshot | None = None
    if target_kw is not None:
        target_mod = DERModification(
            bus=bus_name,
            der_type=der_type,  # type: ignore[arg-type]
            kw=float(target_kw),
            phases=phases,
            node_phase=node_phase,
        )
        target_snap = engine.run_power_flow(
            feeder_id=feeder_id,
            standard_profile=standard,
            load_scale=load_scale,
            modifications=[target_mod],
            label=f"{der_type}_{int(target_kw)}kW@{bus_name}",
            save_snapshot=True,
        )

    # 3. Hosting capacity coarse sweep (for smooth curve plotting & bracket discovery)
    curve_points: list[dict[str, Any]] = []
    max_green_kw = 0.0
    max_yellow_kw = 0.0
    first_non_green_kw: float | None = None
    first_red_kw: float | None = None
    first_yellow_bottleneck: str | None = None
    first_red_bottleneck: str | None = None

    kw_grid: list[float] = [0.0]
    cur = step_kw
    while cur <= scan_max_kw + 1e-6:
        kw_grid.append(round(cur, 2))
        cur += step_kw
    if target_kw is not None and all(abs(target_kw - x) > 1e-3 for x in kw_grid):
        kw_grid.append(round(float(target_kw), 2))
        kw_grid.sort()

    baseline_grade: GradeLevel = baseline.compliance.grade if baseline.compliance else "UNKNOWN"

    for kw_val in kw_grid:
        snap = _eval_single_der_point(
            engine, feeder_id, standard, bus_name, der_type, kw_val, phases, node_phase, load_scale
        )
        grade: GradeLevel = snap.compliance.grade if snap.compliance else "UNKNOWN"
        dom = snap.compliance.dominant_bottleneck if snap.compliance else "non_converged"

        curve_points.append(
            {
                "kw": kw_val,
                "converged": snap.converged,
                "grade": grade,
                "dominant_bottleneck": dom,
                "v_min_pu": snap.metrics.v_min_pu,
                "v_max_pu": snap.metrics.v_max_pu,
                "reverse_loading_pct": snap.metrics.reverse_loading_pct,
                "max_line_loading_pct": snap.metrics.max_line_loading_pct,
                "losses_kw": snap.metrics.losses_kw,
            }
        )

        if grade == "GREEN":
            if first_non_green_kw is None:
                max_green_kw = max(max_green_kw, kw_val)
            if first_red_kw is None:
                max_yellow_kw = max(max_yellow_kw, kw_val)
        elif grade == "YELLOW":
            if first_non_green_kw is None and kw_val > 0:
                first_non_green_kw = kw_val
            if first_red_kw is None:
                max_yellow_kw = max(max_yellow_kw, kw_val)
            if first_yellow_bottleneck is None:
                first_yellow_bottleneck = dom
        elif grade in ("RED", "UNKNOWN"):
            if first_non_green_kw is None and kw_val > 0:
                first_non_green_kw = kw_val
            if first_red_kw is None and kw_val > 0:
                first_red_kw = kw_val
            if first_red_bottleneck is None:
                first_red_bottleneck = dom
            if not snap.converged:
                break

    # 4. Deterministic binary-search refinement (eliminates coarse step_kw dependence!)
    if refine_boundary:
        if baseline_grade == "GREEN" and first_non_green_kw is not None and first_non_green_kw > max_green_kw:
            refined_green, b_yel = _binary_search_limit(
                engine,
                feeder_id,
                standard,
                bus_name,
                der_type,
                phases,
                node_phase,
                load_scale,
                lo_kw=max_green_kw,
                hi_kw=first_non_green_kw,
                allowed_grades={"GREEN"},
                tol_kw=1.0,
            )
            max_green_kw = refined_green
            if first_yellow_bottleneck is None and b_yel:
                first_yellow_bottleneck = b_yel

        if baseline_grade in ("GREEN", "YELLOW") and first_red_kw is not None and first_red_kw > max_yellow_kw:
            refined_yellow, b_red = _binary_search_limit(
                engine,
                feeder_id,
                standard,
                bus_name,
                der_type,
                phases,
                node_phase,
                load_scale,
                lo_kw=max(max_yellow_kw, max_green_kw),
                hi_kw=first_red_kw,
                allowed_grades={"GREEN", "YELLOW"},
                tol_kw=1.0,
            )
            max_yellow_kw = max(refined_yellow, max_green_kw)
            if first_red_bottleneck is None and b_red:
                first_red_bottleneck = b_red

    primary_snap = target_snap or baseline
    primary_grade = primary_snap.compliance.grade if primary_snap.compliance else "UNKNOWN"

    return {
        "primary_run_id": primary_snap.run_id,
        "baseline_run_id": baseline.run_id,
        "target_run_id": target_snap.run_id if target_snap else None,
        "feeder_id": feeder_id,
        "bus_name": bus_name,
        "der_type": der_type,
        "target_kw": target_kw,
        "standard_profile": standard.id,
        "grade": primary_grade,
        "grade_zh": primary_snap.compliance.grade_zh if primary_snap.compliance else "",
        "dominant_bottleneck": (
            primary_snap.compliance.dominant_bottleneck if primary_snap.compliance else None
        ),
        "max_green_kw": round(max_green_kw, 1),
        "max_yellow_flexible_kw": round(max(max_yellow_kw, max_green_kw), 1),
        "boundary_method": "binary_search_refined" if refine_boundary else "coarse_sweep",
        "boundary_tolerance_kw": 1.0 if refine_boundary else step_kw,
        "first_yellow_bottleneck": first_yellow_bottleneck,
        "first_red_bottleneck": first_red_bottleneck,
        "target_metrics": primary_snap.metrics.model_dump(),
        "target_compliance": primary_snap.compliance.model_dump() if primary_snap.compliance else None,
        "hosting_curve": curve_points,
    }


def _score_mitigation(snap: RunSnapshot, base_loss_kw: float) -> tuple[int, float, float]:
    """Higher tuple is better: (grade_rank, -violation_count, -losses_kw)."""
    if not snap.converged or snap.compliance is None:
        return (0, -999.0, -999999.0)
    rank = GRADE_RANK[snap.compliance.grade]
    red_cnt = sum(1 for v in snap.compliance.violations if v.severity == "RED")
    yel_cnt = sum(1 for v in snap.compliance.violations if v.severity == "YELLOW")
    loss = snap.metrics.losses_kw if snap.metrics.losses_kw is not None else base_loss_kw
    return (rank, -(red_cnt * 10 + yel_cnt), -loss)


def compare_mitigations(
    engine: OpenDSSEngine,
    base_run_id: str,
    strategies: list[MitigationStrategy] | None = None,
    bess_kw: float | None = None,
) -> dict[str, Any]:
    """Compare OLTC tap adjustment, inverter Volt-Var control, and BESS shaving on an identical base snapshot."""
    base_snap = engine.store.require(base_run_id)
    if not base_snap.converged or base_snap.compliance is None:
        raise SimulationError(
            code="BASE_NOT_CONVERGED",
            message=f"基线快照 {base_run_id} 潮流未收敛，无法在其上执行治理方案比选，请先降低过载水平或检查网架。",
        )

    standard = snapshot_standard(base_snap)
    selected: list[MitigationStrategy] = list(
        strategies or ["oltc_tap", "volt_var", "bess_shaving"]
    )
    base_grade = base_snap.compliance.grade
    base_bottleneck = base_snap.compliance.dominant_bottleneck
    base_loss = base_snap.metrics.losses_kw or 0.0
    is_overvoltage_regime = (
        base_bottleneck in ("overvoltage", "reverse_loading")
        or (base_snap.metrics.v_max_pu or 1.0) >= 1.035
    )

    warnings: list[str] = []
    if base_grade == "GREEN":
        warnings.append(
            f"基线快照 {base_run_id} 已处于绿区（无越限），仍为您输出治理对比供裕度分析，但工程上无需过度投资。"
        )

    comparisons: list[dict[str, Any]] = []

    # 1. OLTC / Regulator Tap Adjustment
    if "oltc_tap" in selected:
        deltas = [-2.0, -4.0, -6.0, -8.0] if is_overvoltage_regime else [2.0, 4.0, 6.0, 8.0]
        best_snap: RunSnapshot | None = None
        best_delta = 0.0
        for d_vreg in deltas:
            cand = engine.run_power_flow(
                feeder_id=base_snap.feeder_id,
                standard_profile=standard,
                load_scale=base_snap.load_scale,
                modifications=base_snap.modifications,
                label=f"mit_oltc_{d_vreg:+.0f}V",
                reg_vreg_delta=d_vreg,
                mitigation_applied="oltc_tap",
                mitigation_params={"vreg_delta_120v_base": d_vreg},
                save_snapshot=False,
            )
            if best_snap is None or _score_mitigation(cand, base_loss) > _score_mitigation(best_snap, base_loss):
                best_snap = cand
                best_delta = d_vreg
            if cand.compliance and cand.compliance.grade == "GREEN":
                best_snap = cand
                best_delta = d_vreg
                break

        assert best_snap is not None
        best_snap.label = f"OLTC调档 ({best_delta:+.0f}V)"
        engine.store.save(best_snap)
        comparisons.append(_format_mitigation_row("oltc_tap", "调压器/OLTC 分接头调节", base_snap, best_snap, {
            "vreg_delta_120v_base": best_delta,
            "regulator_taps": best_snap.metrics.regulator_taps,
            "engineering_tradeoff": "零新增硬件成本，但整体抬压/降压受限于末端最低电压裕度，且无法降低主变反向有功负载率。",
        }))

    # 2. Smart Inverter Volt-Var Control (IEEE 1547 Cat B / GB/T 19964 up to |Q| = 0.44 * P)
    if "volt_var" in selected:
        pv_mods = [m for m in base_snap.modifications if m.der_type == "pv" and m.kw > 0]
        q_ratios = [-0.20, -0.33, -0.44] if is_overvoltage_regime else [0.20, 0.33, 0.44]
        best_snap = None
        best_ratio = 0.0
        total_q_kvar = 0.0

        for ratio in q_ratios:
            new_mods: list[DERModification] = []
            q_sum = 0.0
            if pv_mods:
                for m in base_snap.modifications:
                    if m.der_type == "pv" and m.kw > 0:
                        q_inj = round(m.kw * ratio, 2)
                        q_sum += q_inj
                        new_mods.append(m.model_copy(update={"kvar": q_inj}))
                    else:
                        new_mods.append(m)
            else:
                # No PV present -> place reactive compensator (SVG/STATCOM) at worst voltage bus
                target_bus = (
                    base_snap.metrics.v_max_bus if is_overvoltage_regime else base_snap.metrics.v_min_bus
                ) or base_snap.bus_voltages[-1].bus
                q_inj = round(ratio * max(base_snap.metrics.total_load_kw or 1000.0, 500.0), 2)
                q_sum = q_inj
                new_mods = list(base_snap.modifications) + [
                    DERModification(
                        bus=target_bus,
                        der_type="pv",
                        kw=0.0,
                        kvar=q_inj,
                        phases=3,
                        name="vp_volt_var_svg",
                    )
                ]

            cand = engine.run_power_flow(
                feeder_id=base_snap.feeder_id,
                standard_profile=standard,
                load_scale=base_snap.load_scale,
                modifications=new_mods,
                label=f"mit_volt_var_q{ratio:+.2f}",
                mitigation_applied="volt_var",
                mitigation_params={"q_to_p_ratio": ratio, "total_q_kvar": round(q_sum, 2)},
                save_snapshot=False,
            )
            if best_snap is None or _score_mitigation(cand, base_loss) > _score_mitigation(best_snap, base_loss):
                best_snap = cand
                best_ratio = ratio
                total_q_kvar = q_sum
            if cand.compliance and cand.compliance.grade == "GREEN":
                best_snap = cand
                best_ratio = ratio
                total_q_kvar = q_sum
                break

        assert best_snap is not None
        best_snap.label = f"逆变器 Volt-Var ({total_q_kvar:+.0f} kvar)"
        engine.store.save(best_snap)
        comparisons.append(_format_mitigation_row("volt_var", "光伏逆变器 Volt-Var 无功调节", base_snap, best_snap, {
            "q_to_p_ratio": best_ratio,
            "total_q_kvar": round(total_q_kvar, 2),
            "engineering_tradeoff": "利用现有逆变器无功裕度（pf≥0.90），无需新增储能投资，但吸收无功会略微增大线路电流与网损，且不直接削减反向有功。",
        }))

    # 3. Distributed BESS Shaving / Absorption (DL/T 2041-2025 Unlock + V2 Economics Hook)
    if "bess_shaving" in selected:
        der_mods = [m for m in base_snap.modifications if m.der_type in ("pv", "ev") and m.kw > 0]
        if der_mods:
            target_mod = max(der_mods, key=lambda m: m.kw)
            bess_bus = target_mod.bus
            bess_phases = target_mod.phases
            bess_node_phase = target_mod.node_phase
            ref_kw = sum(m.kw for m in der_mods)
        else:
            bess_bus = (
                base_snap.metrics.v_max_bus if is_overvoltage_regime else base_snap.metrics.v_min_bus
            ) or base_snap.bus_voltages[-1].bus
            bess_phases = 3
            bess_node_phase = None
            ref_kw = max(base_snap.metrics.total_load_kw or 1000.0, 500.0)

        if bess_kw is not None and bess_kw > 0:
            candidate_kws = [float(bess_kw)]
        else:
            candidate_kws = [round(ref_kw * f, -1) for f in (0.15, 0.25, 0.35, 0.50)]
            candidate_kws = [max(50.0, x) for x in candidate_kws]

        best_snap = None
        chosen_kw = candidate_kws[0]
        sign = -1.0 if is_overvoltage_regime else 1.0  # negative = charge/absorb excess PV

        for kw_mag in candidate_kws:
            bess_mod = DERModification(
                bus=bess_bus,
                der_type="bess",
                kw=sign * kw_mag,
                phases=bess_phases,
                node_phase=bess_node_phase,
                name="vp_mitigation_bess",
            )
            cand = engine.run_power_flow(
                feeder_id=base_snap.feeder_id,
                standard_profile=standard,
                load_scale=base_snap.load_scale,
                modifications=list(base_snap.modifications) + [bess_mod],
                label=f"mit_bess_{int(kw_mag)}kW",
                mitigation_applied="bess_shaving",
                mitigation_params={
                    "bess_bus": bess_bus,
                    "bess_kw": kw_mag,
                    "bess_mode": "charge_absorb" if sign < 0 else "discharge_support",
                    "recommended_bess_kwh_2h": round(kw_mag * 2.0, 1),
                    "v2_economics_hook_ready": True,
                },
                save_snapshot=False,
            )
            if best_snap is None or _score_mitigation(cand, base_loss) > _score_mitigation(best_snap, base_loss):
                best_snap = cand
                chosen_kw = kw_mag
            if cand.compliance and cand.compliance.grade == "GREEN":
                best_snap = cand
                chosen_kw = kw_mag
                break

        assert best_snap is not None
        mode_zh = "午间吸纳" if sign < 0 else "峰时支撑"
        best_snap.label = f"配建储能 {mode_zh} ({chosen_kw:.0f} kW / {chosen_kw * 2:.0f} kWh)"
        engine.store.save(best_snap)
        comparisons.append(_format_mitigation_row("bess_shaving", "配建储能削峰/吸纳 (BESS)", base_snap, best_snap, {
            "bess_bus": bess_bus,
            "bess_kw": chosen_kw,
            "recommended_bess_kwh_2h": round(chosen_kw * 2.0, 1),
            "bess_mode": "charge_absorb" if sign < 0 else "discharge_support",
            "v2_economics_hook_ready": True,
            "engineering_tradeoff": "同时缓解末端过电压与主变反向负载率，且直接满足 DL/T 2041-2025 柔性解锁要求；缺点是 CAPEX 较高（后续可对接二期分省电价插件测算回本周期）。",
        }))

    # Rank strategies deterministically
    comparisons.sort(
        key=lambda row: (
            GRADE_RANK.get(row["after_grade"], 0),
            -row["red_violations"],
            -row["yellow_violations"],
            -(row["losses_kw"] or 0.0),
        ),
        reverse=True,
    )
    for rank_idx, row in enumerate(comparisons, start=1):
        row["rank"] = rank_idx

    return {
        "base_run_id": base_snap.run_id,
        "feeder_id": base_snap.feeder_id,
        "standard_profile": base_snap.standard_profile,
        "base_grade": base_grade,
        "base_dominant_bottleneck": base_bottleneck,
        "base_metrics": base_snap.metrics.model_dump(),
        "warnings": warnings,
        "comparisons": comparisons,
        "recommended_strategy": comparisons[0]["strategy"] if comparisons else None,
        "recommended_run_id": comparisons[0]["run_id"] if comparisons else None,
    }


def _format_mitigation_row(
    strategy: str,
    strategy_zh: str,
    base: RunSnapshot,
    after: RunSnapshot,
    extra: dict[str, Any],
) -> dict[str, Any]:
    b_grade = base.compliance.grade if base.compliance else "UNKNOWN"
    a_grade = after.compliance.grade if after.compliance else "UNKNOWN"
    red_v = sum(1 for v in (after.compliance.violations if after.compliance else []) if v.severity == "RED")
    yel_v = sum(1 for v in (after.compliance.violations if after.compliance else []) if v.severity == "YELLOW")
    loss_delta = (
        round((after.metrics.losses_kw or 0.0) - (base.metrics.losses_kw or 0.0), 2)
        if after.converged
        else None
    )
    return {
        "strategy": strategy,
        "strategy_zh": strategy_zh,
        "run_id": after.run_id,
        "converged": after.converged,
        "before_grade": b_grade,
        "after_grade": a_grade,
        "grade_transition": f"{b_grade} -> {a_grade}",
        "restored_to_green": a_grade == "GREEN",
        "v_min_pu": after.metrics.v_min_pu,
        "v_max_pu": after.metrics.v_max_pu,
        "reverse_loading_pct": after.metrics.reverse_loading_pct,
        "max_line_loading_pct": after.metrics.max_line_loading_pct,
        "losses_kw": after.metrics.losses_kw,
        "loss_delta_kw": loss_delta,
        "red_violations": red_v,
        "yellow_violations": yel_v,
        "dominant_bottleneck_after": after.compliance.dominant_bottleneck if after.compliance else None,
        "params": extra,
    }
