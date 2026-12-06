"""DER hosting capacity assessment (DL/T 2041 Red/Yellow/Green) and What-If mitigation comparison."""

from __future__ import annotations

from typing import Any

from voltpilot.engine import OpenDSSEngine, SimulationError
from voltpilot.schemas import (
    DERModification,
    GradeLevel,
    MitigationObjective,
    MitigationStrategy,
    RunSnapshot,
)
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
    param_provenance: dict[str, str] | None = None,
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
        param_provenance=param_provenance,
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
            param_provenance=param_provenance,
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
    include_hybrid: bool = False,
    capex_cny_per_wh: float = 1.0,
    objective: MitigationObjective = "lowest_loss",
) -> dict[str, Any]:
    """Compare OLTC tap, inverter Volt-Var, BESS shaving, and optional hybrid minimal-BESS across objectives."""
    if objective not in ("lowest_loss", "lowest_capex", "lowest_reverse_loading", "balanced"):
        raise SimulationError(
            code="INVALID_OBJECTIVE",
            message=f"不支持的排序目标 objective='{objective}'，可选: lowest_loss, lowest_capex, lowest_reverse_loading, balanced。",
        )
    base_snap = engine.store.require(base_run_id)
    if not base_snap.converged or base_snap.compliance is None:
        raise SimulationError(
            code="BASE_NOT_CONVERGED",
            message=f"基线快照 {base_run_id} 潮流未收敛，无法在其上执行治理方案比选，请先降低过载水平或检查网架。",
        )

    standard = snapshot_standard(base_snap)
    if strategies is not None:
        selected: list[MitigationStrategy] = list(strategies)
    else:
        selected = ["oltc_tap", "volt_var", "bess_shaving"]
    if include_hybrid and "hybrid_min_bess" not in selected:
        selected.append("hybrid_min_bess")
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
            "estimated_capex_wan_cny": 0.0,
            "missing_evidence": [
                "须复核日落后晚高峰重载（如 load_scale=1.2–1.4, PV=0）末端是否因调压设定点下调而欠压；",
                "须确认主变分接头挡位余度与日内动作频次限制。",
            ] if best_delta < 0 else [
                "须复核午间轻载高光伏时段首末端是否因调压设定点上调而过电压。",
            ],
            "engineering_tradeoff": "零新增硬件投资（0 万元），但整体降压/抬压受限于反方向时段电压裕度，且无法降低主变反向有功负载率。",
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
            "estimated_capex_wan_cny": 0.0,
            "missing_evidence": [
                "须核对现场逆变器视在容量余度（pf≥0.90 时是否需额外有功降额）；",
                "须评估全年吸收无功带来的累计线路铜损增加及并网点功率因数考核。",
            ],
            "engineering_tradeoff": "利用现有逆变器无功裕度（pf≥0.90，新增硬件投资≈0 万元），但吸收无功会增大线路电流与网损，且不直接削减反向有功。",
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
        bess_capex_wan = round(chosen_kw * 2.0 * capex_cny_per_wh / 10.0, 2)
        comparisons.append(_format_mitigation_row("bess_shaving", "配建储能削峰/吸纳 (BESS)", base_snap, best_snap, {
            "bess_bus": bess_bus,
            "bess_kw": chosen_kw,
            "recommended_bess_kwh_2h": round(chosen_kw * 2.0, 1),
            "bess_mode": "charge_absorb" if sign < 0 else "discharge_support",
            "estimated_capex_wan_cny": bess_capex_wan,
            "capex_cny_per_wh": round(capex_cny_per_wh, 2),
            "v2_economics_hook_ready": True,
            "missing_evidence": [
                "须经 24h QSTS 验证连续多小时过电压时电池是否提前充满（SOC 饱和）；",
                "须明确调度归属（电网保压义务 vs 业主峰谷套利），建议传入 qsts_id 核对耦合后实际剩余收益。",
            ],
            "engineering_tradeoff": f"参考投资约 {bess_capex_wan:.1f} 万元（@ {capex_cny_per_wh:.1f} 元/Wh, 2h）；同时缓解末端过电压与主变反向负载率，满足 DL/T 2041-2025 柔性解锁要求。",
        }))

    # 4. Hybrid Coordinated Mitigation: OLTC + Smart Inverter Volt-Var + Binary-Searched Minimum BESS (v0.3)
    if "hybrid_min_bess" in selected:
        hyb_row = _solve_hybrid_min_bess(
            engine=engine,
            base_snap=base_snap,
            standard=standard,
            is_overvoltage_regime=is_overvoltage_regime,
            base_loss=base_loss,
            standalone_bess_row=next((r for r in comparisons if r["strategy"] == "bess_shaving"), None),
            capex_cny_per_wh=capex_cny_per_wh,
        )
        comparisons.append(hyb_row)

    def _row_capex(row: dict[str, Any]) -> float:
        return float(row.get("params", {}).get("estimated_capex_wan_cny", 0.0))

    def _sort_key(obj: str):
        def _key(row: dict[str, Any]) -> tuple:
            base_tuple = (
                GRADE_RANK.get(row["after_grade"], 0),
                -row["red_violations"],
                -row["yellow_violations"],
            )
            capex = _row_capex(row)
            loss = float(row["losses_kw"] or 0.0)
            rev = float(row["reverse_loading_pct"] or 0.0)
            if obj == "lowest_capex":
                return (*base_tuple, -capex, -loss)
            if obj == "lowest_reverse_loading":
                return (*base_tuple, -rev, -capex, -loss)
            if obj == "balanced":
                max_c = max([_row_capex(r) for r in comparisons] or [1.0]) or 1.0
                max_l = max([float(r["losses_kw"] or 0.0) for r in comparisons] or [1.0]) or 1.0
                max_r = max([float(r["reverse_loading_pct"] or 0.0) for r in comparisons] or [1.0]) or 1.0
                penalty = 0.50 * (capex / max_c) + 0.30 * (loss / max_l) + 0.20 * (rev / max_r)
                return (*base_tuple, -round(penalty, 6))
            # default: lowest_loss (preserves v0.1/v0.2/v0.3 Eval v1/v2 tie-breaker compatibility)
            return (*base_tuple, -loss)
        return _key

    # Build multi-objective ranking map so the caller ALWAYS sees how stakeholder goal changes the winner
    rankings_by_objective: dict[str, dict[str, Any]] = {}
    if comparisons:
        obj_rationales = {
            "lowest_capex": "优先满足合规前提下新增硬件投资（万元）最低，适合预算受限/纯消缺场景",
            "lowest_loss": "优先满足合规前提下当前断面有功网损（kW）最低，不计新增储能投资成本",
            "lowest_reverse_loading": "优先压降主变/首端反向负载率（%），适合反向重载受限台区",
            "balanced": "综合权衡合规等级、新增投资（50%）、网损（30%）与反向负载（20%）",
        }
        for obj_key, rationale in obj_rationales.items():
            best_row = sorted(comparisons, key=_sort_key(obj_key), reverse=True)[0]
            rankings_by_objective[obj_key] = {
                "strategy": best_row["strategy"],
                "strategy_zh": best_row["strategy_zh"],
                "run_id": best_row["run_id"],
                "after_grade": best_row["after_grade"],
                "estimated_capex_wan_cny": _row_capex(best_row),
                "losses_kw": best_row["losses_kw"],
                "reverse_loading_pct": best_row["reverse_loading_pct"],
                "rationale": rationale,
            }

    # Rank strategies deterministically using the explicitly chosen objective
    comparisons.sort(key=_sort_key(objective), reverse=True)
    for rank_idx, row in enumerate(comparisons, start=1):
        row["rank"] = rank_idx

    capex_win = rankings_by_objective.get("lowest_capex")
    loss_win = rankings_by_objective.get("lowest_loss")
    objective_conflict = bool(capex_win and loss_win and capex_win["strategy"] != loss_win["strategy"])
    if objective_conflict:
        assert capex_win and loss_win
        cap_diff = round(loss_win["estimated_capex_wan_cny"] - capex_win["estimated_capex_wan_cny"], 1)
        loss_diff = round((capex_win["losses_kw"] or 0.0) - (loss_win["losses_kw"] or 0.0), 1)
        decision_note = (
            f"不同决策目标给出不同首选（无唯一绝对最优）：若以最低新增投资消缺，首选 `{capex_win['strategy']}`"
            f"（评级 {capex_win['after_grade']}，参考投资 {capex_win['estimated_capex_wan_cny']:.1f} 万元）；"
            f"若仅按当前断面网损最低，首选 `{loss_win['strategy']}`（参考投资 {loss_win['estimated_capex_wan_cny']:.1f} 万元，"
            f"多投入约 {cap_diff:.1f} 万元、当前断面少损 {loss_diff:.1f} kW）。建议先调用 review_proposal 复核跨工况后再拍板。"
        )
    else:
        decision_note = (
            "在当前已比较的候选方案中，最低投资与最低网损指向同一方案；"
            "仍建议调用 review_proposal 复核晚峰/极轻载/24h SOC 饱和后再签发最终结论。"
        )

    return {
        "base_run_id": base_snap.run_id,
        "feeder_id": base_snap.feeder_id,
        "standard_profile": base_snap.standard_profile,
        "base_grade": base_grade,
        "base_dominant_bottleneck": base_bottleneck,
        "base_metrics": base_snap.metrics.model_dump(),
        "objective": objective,
        "objective_conflict": objective_conflict,
        "decision_note": decision_note,
        "rankings_by_objective": rankings_by_objective,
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


def _apply_volt_var_mods(
    base_snap: RunSnapshot, ratio: float, is_overvoltage_regime: bool
) -> tuple[list[DERModification], float]:
    """Return modified DER list with inverter reactive control at `ratio = Q/P`."""
    if abs(ratio) < 1e-6:
        return list(base_snap.modifications), 0.0
    pv_mods = [m for m in base_snap.modifications if m.der_type == "pv" and m.kw > 0]
    if pv_mods:
        new_mods: list[DERModification] = []
        q_sum = 0.0
        for m in base_snap.modifications:
            if m.der_type == "pv" and m.kw > 0:
                q_inj = round(m.kw * ratio, 2)
                q_sum += q_inj
                new_mods.append(m.model_copy(update={"kvar": q_inj}))
            else:
                new_mods.append(m)
        return new_mods, round(q_sum, 2)
    target_bus = (
        base_snap.metrics.v_max_bus if is_overvoltage_regime else base_snap.metrics.v_min_bus
    ) or base_snap.bus_voltages[-1].bus
    q_inj = round(ratio * max(base_snap.metrics.total_load_kw or 1000.0, 500.0), 2)
    return (
        list(base_snap.modifications)
        + [
            DERModification(
                bus=target_bus,
                der_type="pv",
                kw=0.0,
                kvar=q_inj,
                phases=3,
                name="vp_hybrid_volt_var_svg",
            )
        ],
        q_inj,
    )


def _solve_hybrid_min_bess(
    engine: OpenDSSEngine,
    base_snap: RunSnapshot,
    standard: Any,
    is_overvoltage_regime: bool,
    base_loss: float,
    standalone_bess_row: dict[str, Any] | None,
    capex_cny_per_wh: float = 1.0,
) -> dict[str, Any]:
    """Coordinate zero-CAPEX OLTC + inverter Volt-Var first, then binary-search minimal residual BESS."""
    der_mods = [m for m in base_snap.modifications if m.der_type in ("pv", "ev") and m.kw > 0]
    if der_mods:
        primary_mod = max(der_mods, key=lambda m: m.kw)
        bess_bus = primary_mod.bus
        bess_phases = primary_mod.phases
        bess_node_phase = primary_mod.node_phase
        ref_kw = sum(m.kw for m in der_mods)
    else:
        bess_bus = (
            base_snap.metrics.v_max_bus if is_overvoltage_regime else base_snap.metrics.v_min_bus
        ) or base_snap.bus_voltages[-1].bus
        bess_phases = 3
        bess_node_phase = None
        ref_kw = max(base_snap.metrics.total_load_kw or 1000.0, 500.0)

    sign = -1.0 if is_overvoltage_regime else 1.0
    deltas = [0.0, -2.0, -4.0, -6.0] if is_overvoltage_regime else [0.0, 2.0, 4.0, 6.0]
    ratios = [0.0, -0.20, -0.33] if is_overvoltage_regime else [0.0, 0.20, 0.33]

    def _zero_capex_score(snap: RunSnapshot) -> tuple[int, float, float, float]:
        if not snap.converged or snap.compliance is None:
            return (0, -999.0, -999.0, -999999.0)
        rank = GRADE_RANK[snap.compliance.grade]
        red_cnt = sum(1 for v in snap.compliance.violations if v.severity == "RED")
        yel_cnt = sum(1 for v in snap.compliance.violations if v.severity == "YELLOW")
        vmax = snap.metrics.v_max_pu or 1.0
        vmin = snap.metrics.v_min_pu or 1.0
        v_overshoot = max(0.0, vmax - standard.v_warn_max_pu) + max(0.0, standard.v_warn_min_pu - vmin)
        loss = snap.metrics.losses_kw if snap.metrics.losses_kw is not None else base_loss
        # If GREEN, minimize losses directly; otherwise maximize voltage headroom released before sizing BESS
        if snap.compliance.grade == "GREEN":
            return (rank, 0.0, 0.0, -loss)
        return (rank, -(red_cnt * 10 + yel_cnt), -round(v_overshoot, 4), -loss)

    # Step 1: Select best zero-CAPEX (OLTC, Volt-Var) pair releasing maximum voltage headroom without BESS
    best_zero_snap: RunSnapshot | None = None
    best_delta = 0.0
    best_ratio = 0.0
    best_q_kvar = 0.0
    for d_vreg in deltas:
        for ratio in ratios:
            mods_vv, q_sum = _apply_volt_var_mods(base_snap, ratio, is_overvoltage_regime)
            cand = engine.run_power_flow(
                feeder_id=base_snap.feeder_id,
                standard_profile=standard,
                load_scale=base_snap.load_scale,
                modifications=mods_vv,
                label="hyb_probe",
                reg_vreg_delta=d_vreg if abs(d_vreg) > 1e-6 else None,
                save_snapshot=False,
            )
            if best_zero_snap is None or _zero_capex_score(cand) > _zero_capex_score(best_zero_snap):
                best_zero_snap = cand
                best_delta = d_vreg
                best_ratio = ratio
                best_q_kvar = q_sum

    assert best_zero_snap is not None
    base_vv_mods, _ = _apply_volt_var_mods(base_snap, best_ratio, is_overvoltage_regime)

    def _eval_with_bess(kw_mag: float, save: bool = False) -> RunSnapshot:
        mods = list(base_vv_mods)
        if kw_mag > 1e-3:
            mods.append(
                DERModification(
                    bus=bess_bus,
                    der_type="bess",
                    kw=sign * kw_mag,
                    phases=bess_phases,
                    node_phase=bess_node_phase,
                    name="vp_hybrid_min_bess",
                )
            )
        return engine.run_power_flow(
            feeder_id=base_snap.feeder_id,
            standard_profile=standard,
            load_scale=base_snap.load_scale,
            modifications=mods,
            label=f"联合治理 (OLTC {best_delta:+.0f}V + Q/P {best_ratio:+.2f} + 储能 {kw_mag:.0f} kW)",
            reg_vreg_delta=best_delta if abs(best_delta) > 1e-6 else None,
            mitigation_applied="hybrid_min_bess",
            mitigation_params={
                "vreg_delta_120v_base": best_delta,
                "q_to_p_ratio": best_ratio,
                "total_q_kvar": best_q_kvar,
                "bess_bus": bess_bus,
                "bess_kw": round(kw_mag, 1),
                "recommended_bess_kwh_2h": round(kw_mag * 2.0, 1),
            },
            save_snapshot=save,
        )

    # Step 2: Binary-search minimum residual BESS (5 kW tolerance) to reach GREEN (or YELLOW fallback)
    chosen_kw = 0.0
    if not (best_zero_snap.converged and best_zero_snap.compliance and best_zero_snap.compliance.grade == "GREEN"):
        hi_cap = max(ref_kw, 100.0)
        hi_snap = _eval_with_bess(hi_cap, save=False)
        target_grades: set[GradeLevel] | None = None
        if hi_snap.converged and hi_snap.compliance:
            if hi_snap.compliance.grade == "GREEN":
                target_grades = {"GREEN"}
            elif hi_snap.compliance.grade == "YELLOW":
                target_grades = {"GREEN", "YELLOW"}

        if target_grades is not None:
            lo = 0.0
            hi = hi_cap
            for _ in range(11):
                if hi - lo <= 5.0:
                    break
                mid = round((lo + hi) / 2.0, 1)
                mid_snap = _eval_with_bess(mid, save=False)
                g = mid_snap.compliance.grade if mid_snap.compliance else "UNKNOWN"
                if mid_snap.converged and g in target_grades:
                    hi = mid
                else:
                    lo = mid
            chosen_kw = round(hi / 5.0) * 5.0
            # Verify rounded value still meets target grade; round up by 5 kW if not
            chk = _eval_with_bess(chosen_kw, save=False)
            if not (chk.converged and chk.compliance and chk.compliance.grade in target_grades):
                chosen_kw = round(hi + 0.4, 1)
        else:
            chosen_kw = round(hi_cap, 1)

    final_snap = _eval_with_bess(chosen_kw, save=True)

    # Step 3: Quantify exact BESS & CAPEX savings versus standalone BESS
    if standalone_bess_row is not None:
        standalone_kw = float(standalone_bess_row["params"].get("bess_kw", 0.0))
    else:
        # Compute deterministic standalone BESS minimum via quick binary search
        def _eval_solo(kw_mag: float) -> RunSnapshot:
            mods = list(base_snap.modifications)
            if kw_mag > 1e-3:
                mods.append(
                    DERModification(
                        bus=bess_bus,
                        der_type="bess",
                        kw=sign * kw_mag,
                        phases=bess_phases,
                        node_phase=bess_node_phase,
                        name="vp_solo_bess_ref",
                    )
                )
            return engine.run_power_flow(
                feeder_id=base_snap.feeder_id,
                standard_profile=standard,
                load_scale=base_snap.load_scale,
                modifications=mods,
                label="solo_ref",
                save_snapshot=False,
            )

        solo_hi = max(ref_kw, 100.0)
        solo_lo = 0.0
        for _ in range(10):
            if solo_hi - solo_lo <= 10.0:
                break
            mid = (solo_lo + solo_hi) / 2.0
            ms = _eval_solo(mid)
            if ms.converged and ms.compliance and ms.compliance.grade == "GREEN":
                solo_hi = mid
            else:
                solo_lo = mid
        standalone_kw = round(solo_hi, 1)

    saved_kw = round(max(0.0, standalone_kw - chosen_kw), 1)
    saved_kwh_2h = round(saved_kw * 2.0, 1)
    reduction_pct = round(100.0 * saved_kw / standalone_kw, 1) if standalone_kw > 1e-6 else 0.0
    # 1 kWh = 1000 Wh -> capex in 万元 = kWh * 1000 * (cny/Wh) / 10000 = kWh * capex_cny_per_wh / 10
    capex_saved_wan = round(saved_kwh_2h * capex_cny_per_wh / 10.0, 2)
    hybrid_capex_wan = round(chosen_kw * 2.0 * capex_cny_per_wh / 10.0, 2)

    return _format_mitigation_row(
        "hybrid_min_bess",
        "联合治理（OLTC + Volt-Var + 最小必需储能）",
        base_snap,
        final_snap,
        {
            "vreg_delta_120v_base": best_delta,
            "q_to_p_ratio": best_ratio,
            "total_q_kvar": best_q_kvar,
            "bess_bus": bess_bus,
            "bess_kw": round(chosen_kw, 1),
            "recommended_bess_kwh_2h": round(chosen_kw * 2.0, 1),
            "bess_mode": "charge_absorb" if sign < 0 else "discharge_support",
            "standalone_bess_ref_kw": round(standalone_kw, 1),
            "bess_kw_saved": saved_kw,
            "bess_kwh_saved_2h": saved_kwh_2h,
            "bess_reduction_pct": reduction_pct,
            "capex_cny_per_wh": round(capex_cny_per_wh, 2),
            "estimated_capex_wan_cny": hybrid_capex_wan,
            "hybrid_bess_capex_wan_cny": hybrid_capex_wan,
            "capex_saved_wan_cny": capex_saved_wan,
            "missing_evidence": [
                "须复核 OLTC 设定点偏移后晚峰（PV=0, 重载）末端是否欠压；",
                "须核对逆变器无功余度，并通过 24h QSTS 验证最小补缺储能是否提前充满。",
            ],
            "engineering_tradeoff": (
                f"先由零新增投资的 OLTC({best_delta:+.0f}V) 与逆变器无功(Q/P={best_ratio:+.2f})释放电压裕度，"
                f"再二分求解最小补缺储能 {chosen_kw:.0f} kW / {chosen_kw * 2:.0f} kWh；"
                f"较纯储能方案节省 {saved_kw:.0f} kW（-{reduction_pct:.1f}%，约省投资 {capex_saved_wan:.1f} 万元 @ {capex_cny_per_wh:.1f} 元/Wh）。"
            ),
        },
    )


def scan_feeder_hosting_map(
    engine: OpenDSSEngine,
    feeder_id: str = "cn_10kv_demo",
    der_type: str = "pv",
    load_scale: float = 0.7,
    standard_profile: str = "cn_dlt2041_2025",
    buses: list[str] | None = None,
    max_buses: int = 12,
    tol_kw: float = 5.0,
) -> dict[str, Any]:
    """Scan hosting capacity across multiple 3-phase MV buses on a feeder and rank strongest to weakest."""
    if der_type not in ("pv", "ev"):
        raise SimulationError(
            code="INVALID_DER_TYPE",
            message=f"der_type 必须为 'pv' 或 'ev'，收到 '{der_type}'。",
        )
    if max_buses < 1 or max_buses > 40:
        raise SimulationError(code="INVALID_PARAM", message="max_buses 须在 1–40 之间。")

    standard = load_standard_profile(standard_profile)
    meta = engine.inspect_feeder(feeder_id)
    rated_kva = float(meta["feeder"]["substation_rated_kva"])
    baseline = engine.run_power_flow(
        feeder_id=feeder_id,
        standard_profile=standard,
        load_scale=load_scale,
        modifications=[],
        label=f"hosting_map_base_{feeder_id}",
        save_snapshot=True,
    )
    if not baseline.converged:
        raise SimulationError(
            code="NON_CONVERGED",
            message=f"馈线 '{feeder_id}' 基准潮流未收敛，无法执行全网承载力扫描。",
        )

    three_phase_buses = [b for b in baseline.bus_voltages if len(b.phases) >= 3]
    bus_lookup = {b.bus.lower(): b for b in three_phase_buses}
    all_lookup = {b.bus.lower(): b for b in baseline.bus_voltages}

    if buses:
        selected_buses = []
        for req in buses:
            key = req.strip().lower()
            if key not in all_lookup:
                from voltpilot.engine import resolve_bus_name
                resolve_bus_name(req, meta["all_bus_names"])
            if key not in bus_lookup:
                raise SimulationError(
                    code="PHASE_MISMATCH",
                    message=f"母线 '{req}' 非三相母线，全网三相承载力排行仅支持三相节点。",
                )
            selected_buses.append(bus_lookup[key])
    else:
        if len(three_phase_buses) <= max_buses:
            selected_buses = list(three_phase_buses)
        else:
            rec_set = {b.lower() for b in meta["recommended_der_buses"]}
            picked: list[Any] = [b for b in three_phase_buses if b.bus.lower() in rec_set]
            remaining = [b for b in three_phase_buses if b.bus.lower() not in rec_set]
            need = max(0, max_buses - len(picked))
            if need > 0 and remaining:
                step = max(1, len(remaining) // need)
                picked.extend(remaining[::step][:need])
            selected_buses = picked[:max_buses]

    scan_max = round(rated_kva * 1.25, -2)
    coarse_step = max(250.0, round(scan_max / 8.0, -1))
    base_grade: GradeLevel = baseline.compliance.grade if baseline.compliance else "UNKNOWN"

    rankings: list[dict[str, Any]] = []
    for bv in selected_buses:
        lo_g, hi_g = 0.0, None
        lo_y, hi_y = 0.0, None
        red_bot: str | None = None

        cur = coarse_step
        while cur <= scan_max + 1e-6:
            snap = _eval_single_der_point(
                engine, feeder_id, standard, bv.bus, der_type, cur, 3, None, load_scale
            )
            g: GradeLevel = snap.compliance.grade if snap.compliance else "UNKNOWN"
            dom = snap.compliance.dominant_bottleneck if snap.compliance else "non_converged"
            if g == "GREEN":
                if hi_g is None:
                    lo_g = cur
                if hi_y is None:
                    lo_y = cur
            elif g == "YELLOW":
                if hi_g is None:
                    hi_g = cur
                if hi_y is None:
                    lo_y = cur
            else:
                if hi_g is None:
                    hi_g = cur
                if hi_y is None:
                    hi_y = cur
                    red_bot = dom
                break
            cur += coarse_step

        if base_grade == "GREEN" and hi_g is not None:
            max_g, _ = _binary_search_limit(
                engine, feeder_id, standard, bv.bus, der_type, 3, None, load_scale,
                lo_g, hi_g, {"GREEN"}, tol_kw=tol_kw, max_iter=10,
            )
        elif base_grade == "GREEN":
            max_g = lo_g
        else:
            max_g = 0.0

        if base_grade in ("GREEN", "YELLOW") and hi_y is not None:
            max_y, b_r = _binary_search_limit(
                engine, feeder_id, standard, bv.bus, der_type, 3, None, load_scale,
                max(lo_y, max_g), hi_y, {"GREEN", "YELLOW"}, tol_kw=tol_kw, max_iter=10,
            )
            red_bot = red_bot or b_r
        elif base_grade in ("GREEN", "YELLOW"):
            max_y = max(lo_y, max_g)
        else:
            max_y = 0.0

        rankings.append(
            {
                "bus": bv.bus,
                "distance_km": bv.distance_km,
                "kv_base_ll": bv.kv_base_ll,
                "baseline_v_mean_pu": bv.v_mean_pu,
                "max_green_kw": round(max_g, 1),
                "max_yellow_flexible_kw": round(max(max_y, max_g), 1),
                "first_red_bottleneck": red_bot,
            }
        )

    rankings.sort(key=lambda r: (r["max_green_kw"], r["max_yellow_flexible_kw"], -r["distance_km"]), reverse=True)
    for i, row in enumerate(rankings, start=1):
        row["rank"] = i

    return {
        "baseline_run_id": baseline.run_id,
        "feeder_id": feeder_id,
        "standard_profile": standard.id,
        "der_type": der_type,
        "load_scale": load_scale,
        "baseline_grade": base_grade,
        "tolerance_kw": tol_kw,
        "total_buses_scanned": len(rankings),
        "strongest_bus": rankings[0]["bus"] if rankings else None,
        "strongest_max_green_kw": rankings[0]["max_green_kw"] if rankings else None,
        "weakest_bus": rankings[-1]["bus"] if rankings else None,
        "weakest_max_green_kw": rankings[-1]["max_green_kw"] if rankings else None,
        "bus_rankings": rankings,
    }
