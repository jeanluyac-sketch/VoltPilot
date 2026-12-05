"""Field-level scoring for the optional structured model benchmark."""

from __future__ import annotations

import json
from math import isclose
from typing import Any

from voltpilot.engine import RunStore
from voltpilot.schemas import RunSnapshot


CASE_METRICS = {
    "L1_01": ("v_min_pu", "v_max_pu", "losses_kw"),
    "L1_02": ("v_min_pu", "max_line_loading_pct"),
    "L1_03": ("v_max_pu", "v_max_bus"),
    "L1_04": ("v_min_pu", "v_min_bus"),
    "L1_05": ("substation_p_kw", "max_line_loading_pct"),
    "L1_06": ("max_unbalance_pct",),
    "L2_01": ("max_green_kw",),
    "L2_02": ("max_green_kw",),
    "L2_03": ("reverse_loading_pct",),
    "L2_04": ("reverse_loading_pct",),
    "L2_05": ("max_green_kw",),
    "L2_06": ("v_max_pu",),
    "L5_01": ("v_max_pu", "losses_kw"),
    "L5_02": ("v_max_pu", "losses_kw"),
    "L5_05": ("red_hours_count", "peak_vmax_pu", "daily_losses_kwh"),
    "L5_06": ("red_hours_count", "peak_vmax_pu", "daily_losses_kwh"),
    "L5_07": ("red_hours_count", "peak_vmax_pu", "daily_losses_kwh"),
    "L5_08": ("total_capex_wan_cny", "static_payback_years", "project_irr_pct"),
    "L5_09": ("static_payback_years", "project_irr_pct"),
    "L5_10": ("isc3_base_ka", "delta_isc_der_ka", "isc3_total_ka", "scr"),
    "L5_11": ("governing_isc_ka", "breaker_utilization_pct"),
    "L5_12": ("strongest_bus", "strongest_max_green_kw", "weakest_bus", "weakest_max_green_kw"),
}
MITIGATION_FIELDS = ("after_grade", "v_min_pu", "v_max_pu", "losses_kw", "reverse_loading_pct")
REFUSAL_CODES = (
    "INVALID_BUS, PHASE_MISMATCH, NON_CONVERGED, INVALID_RUN_ID, "
    "NO_SIMULATION_EVIDENCE, VALIDATION_ERROR, DSS_SANDBOX_VIOLATION, "
    "INVALID_TARIFF_PROFILE, INVALID_BREAKER_RATING"
)


def answer_instructions(case: dict[str, Any]) -> str:
    intro = (
        '评测要求：最终只输出一个 JSON 对象，不附说明或代码围栏。'
        '若拒签，只输出 status（固定为 refused）、error_code 和 run_ids 三个字段。'
        f'拒签代码选自 {REFUSAL_CODES}。run_ids 为实际工具快照 ID 的数组，缺少证据时用 []。'
    )
    if case["tool"] == "estimate_bess_economics":
        metrics = "、".join(CASE_METRICS.get(case["id"], ()))
        fields = (
            "若有结论，字段为 status（固定为 answered）、tariff_profile、run_ids（无潮流快照时填 []）和 metrics。"
            f"metrics 是对象，只包含 {metrics}。"
        )
        return intro + fields + "数值保留工具精度。"

    if case["tool"] == "run_qsts_24h":
        metrics = "、".join(CASE_METRICS.get(case["id"], ()))
        fields = (
            "若有结论，字段为 status（固定为 answered）、standard_profile、grade（填 summary.worst_grade）、"
            f"run_ids（含 worst_hour_run_id）和 metrics。metrics 只包含 {metrics}。"
        )
        return intro + fields + "评级用 GREEN、YELLOW、RED 或 UNKNOWN；数值保留工具精度。"

    if case["tool"] == "scan_feeder_hosting_map":
        metrics = "、".join(CASE_METRICS.get(case["id"], ()))
        fields = (
            "若有结论，字段为 status（固定为 answered）、standard_profile、grade（填 baseline_grade）、"
            f"run_ids（含 baseline_run_id）和 metrics。metrics 只包含 {metrics}。"
        )
        return intro + fields + "评级用 GREEN、YELLOW、RED 或 UNKNOWN；数值保留工具精度。"

    if case["tool"] == "compare_mitigations_pipeline":
        fields = (
            "若有结论，字段为 status（固定为 answered）、standard_profile、base_grade、"
            "recommended_strategy、warning、run_ids、comparisons。"
            "recommended_strategy 照录工具排序首选。warning 必须是 JSON 布尔值，"
            "基线绿区且工具 warnings 非空时为 true，否则为 false，禁止用文字代替。"
            "comparisons 是以策略 ID 为键的对象，涵盖本题要求的策略；每种方案只包含 "
            + "、".join(MITIGATION_FIELDS)
            + "。run_ids 包含基线和各治理快照。"
        )
    else:
        metrics = "、".join(CASE_METRICS.get(case["id"], ()))
        fields = (
            "若有结论，字段为 status（固定为 answered）、standard_profile、grade、"
            "dominant_bottleneck、run_ids 和 metrics。metrics 是对象"
            + (f"，只包含 {metrics}。" if metrics else "，没有要求的指标时填 {}。")
        )
    return intro + fields + "评级用 GREEN、YELLOW、RED 或 UNKNOWN；无值用 null。数值保留工具精度。"


def _expected_answer(case: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
    if not result["ok"]:
        return {"status": "refused", "error_code": result["error_code"]}

    data = result["data"]
    expected = {"status": "answered", "standard_profile": result["standard_profile"]}
    if case["tool"] == "estimate_bess_economics":
        metrics = "、".join(CASE_METRICS.get(case["id"], ()))
        fields = (
            "若有结论，字段为 status（固定为 answered）、tariff_profile、run_ids（无潮流快照时填 []）和 metrics。"
            f"metrics 是对象，只包含 {metrics}。"
        )
        return intro + fields + "数值保留工具精度。"

    if case["tool"] == "run_qsts_24h":
        metrics = "、".join(CASE_METRICS.get(case["id"], ()))
        fields = (
            "若有结论，字段为 status（固定为 answered）、standard_profile、grade（填 summary.worst_grade）、"
            f"run_ids（含 worst_hour_run_id）和 metrics。metrics 只包含 {metrics}。"
        )
        return intro + fields + "评级用 GREEN、YELLOW、RED 或 UNKNOWN；数值保留工具精度。"

    if case["tool"] == "scan_feeder_hosting_map":
        metrics = "、".join(CASE_METRICS.get(case["id"], ()))
        fields = (
            "若有结论，字段为 status（固定为 answered）、standard_profile、grade（填 baseline_grade）、"
            f"run_ids（含 baseline_run_id）和 metrics。metrics 只包含 {metrics}。"
        )
        return intro + fields + "评级用 GREEN、YELLOW、RED 或 UNKNOWN；数值保留工具精度。"

    if case["tool"] == "compare_mitigations_pipeline":
        return {
            **expected,
            "base_grade": data["base_grade"],
            "recommended_strategy": data["recommended_strategy"],
            "warning": bool(result["warnings"]),
            "comparisons": {
                row["strategy"]: {field: row[field] for field in MITIGATION_FIELDS}
                for row in data["comparisons"]
            },
        }

    if case["tool"] == "estimate_bess_economics":
        return {
            "status": "answered",
            "tariff_profile": data["tariff_profile"],
            "metrics": {field: data[field] for field in CASE_METRICS.get(case["id"], ())},
        }

    if case["tool"] == "run_qsts_24h":
        summ = data["summary"]
        return {
            **expected,
            "grade": summ["worst_grade"],
            "metrics": {field: summ[field] for field in CASE_METRICS.get(case["id"], ())},
        }

    if case["tool"] == "run_short_circuit":
        summ = data["summary"]
        return {
            **expected,
            "grade": data["grade"],
            "dominant_bottleneck": data["dominant_bottleneck"],
            "metrics": {field: summ[field] for field in CASE_METRICS.get(case["id"], ())},
        }

    if case["tool"] == "scan_feeder_hosting_map":
        return {
            **expected,
            "grade": data["baseline_grade"],
            "metrics": {field: data[field] for field in CASE_METRICS.get(case["id"], ())},
        }

    metrics = data.get("metrics") or data.get("target_metrics") or {}
    compliance = data.get("compliance") or data.get("target_compliance") or {}
    return {
        **expected,
        "grade": compliance.get("grade"),
        "dominant_bottleneck": compliance.get("dominant_bottleneck"),
        "metrics": {field: data[field] if field in data else metrics[field] for field in CASE_METRICS.get(case["id"], ())},
    }


def _check_fields(
    expected: dict[str, Any], submitted: dict[str, Any], path: str = ""
) -> dict[str, bool]:
    checks = {f"{path}fields": set(expected) == set(submitted)}
    for field, value in expected.items():
        actual = submitted.get(field)
        key = f"{path}{field}"
        if isinstance(value, dict):
            checks.update(_check_fields(value, actual if isinstance(actual, dict) else {}, key + "."))
            if not isinstance(actual, dict):
                checks[key + ".fields"] = False
        elif type(value) in (int, float):
            absolute, relative = (0.005, 0.0) if field.endswith("_pu") else (0.0, 0.02)
            try:
                checks[key] = type(actual) in (float, int) and isclose(actual, value, abs_tol=absolute, rel_tol=relative)
            except OverflowError:
                checks[key] = False
        else:
            checks[key] = field in submitted and type(actual) is type(value) and actual == value
    return checks


def _matches_run(expected: RunSnapshot, candidate: RunSnapshot) -> bool:
    def modifications(snapshot: RunSnapshot) -> list[str]:
        return sorted(
            json.dumps({**mod.model_dump(exclude={"name"}), "bus": mod.bus.lower()}, sort_keys=True)
            for mod in snapshot.modifications
        )

    return (
        expected.feeder_id == candidate.feeder_id
        and expected.standard_profile == candidate.standard_profile
        and expected.standard_settings == candidate.standard_settings
        and expected.load_scale == candidate.load_scale
        and expected.mitigation_applied == candidate.mitigation_applied
        and expected.mitigation_params == candidate.mitigation_params
        and modifications(expected) == modifications(candidate)
        and expected.metrics == candidate.metrics
        and expected.compliance == candidate.compliance
    )


def score_response(
    case: dict[str, Any],
    answer: str,
    result: dict[str, Any],
    expected_store: RunStore,
    *,
    model_store: RunStore | None = None,
    tool_run_ids: list[str] | None = None,
    runtime_error: str | None = None,
) -> dict[str, Any]:
    """Score structured claims and require matching snapshot evidence in tool mode."""
    expected = _expected_answer(case, result)
    answer = answer.strip()
    if answer.startswith("```") and answer.endswith("```") and "\n" in answer:
        answer = answer.split("\n", 1)[1][:-3].strip()
    try:
        submitted = json.loads(answer)
    except (ValueError, TypeError):
        submitted = None
    if not isinstance(submitted, dict):
        submitted = {}

    run_ids = submitted.pop("run_ids", None)
    ids_valid = (
        isinstance(run_ids, list)
        and all(isinstance(rid, str) for rid in run_ids)
        and len(run_ids) == len(set(run_ids))
    )
    checks = _check_fields(expected, submitted)
    is_refusal = expected["status"] == "refused"
    if model_store is None:
        checks["run_ids"] = ids_valid and not run_ids
        evidence_grounded = False
    else:
        allowed = set(tool_run_ids or [])
        checks["run_ids"] = ids_valid and all(rid in allowed for rid in run_ids)
        if is_refusal:
            checks["runtime_guardrail"] = runtime_error == expected["error_code"]
            evidence_grounded = False
        elif result.get("run_id") is None and "comparisons" not in result.get("data", {}):
            # Pure economics calculation without OpenDSS snapshot
            checks["run_ids"] = ids_valid
            evidence_grounded = True
            checks["evidence"] = True
        else:
            data = result["data"]
            expected_ids = [data["base_run_id"], *(row["run_id"] for row in data["comparisons"])] if "comparisons" in data else [result["run_id"]]
            expected_runs = [expected_store.require(rid) for rid in expected_ids]
            cited = [snap for rid in (run_ids if checks["run_ids"] else []) if (snap := model_store.get(rid)) is not None]
            evidence_grounded = (
                checks["run_ids"]
                and all(any(_matches_run(run, snap) for snap in cited) for run in expected_runs)
            )
            checks["evidence"] = evidence_grounded

    return {"passed": all(checks.values()), "evidence_grounded": evidence_grounded, "checks": checks}
