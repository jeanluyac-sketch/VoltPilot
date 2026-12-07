"""VoltPilot 24-case stratified AI Eval runner (Deterministic Ground Truth + Optional Bare vs Grounded LLM Comparator)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import os
import sys
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from openai import APIError, OpenAI

from evals.scoring import answer_instructions, score_response

from voltpilot.copilot import VoltPilotCopilot
from voltpilot.service import VoltPilotService


CASES_PATH = Path(__file__).parent / "cases_v1.jsonl"
SUITE_PATHS = {
    "v1": Path(__file__).parent / "cases_v1.jsonl",
    "v2": Path(__file__).parent / "cases_v2.jsonl",
    "v3": Path(__file__).parent / "cases_v3_hard.jsonl",
}


def load_cases(path: Path = CASES_PATH) -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                cases.append(json.loads(line))
    return cases


def execute_ground_truth_case(svc: VoltPilotService, case: dict[str, Any]) -> dict[str, Any]:
    """Execute the deterministic OpenDSS ground-truth action for a single eval case."""
    tool = case["tool"]
    args = dict(case["args"])

    if tool == "compare_mitigations_pipeline":
        strategies = args.pop("strategies", None)
        bess_kw = args.pop("bess_kw", None)
        include_hybrid = args.pop("include_hybrid", False)
        capex_cny_per_wh = args.pop("capex_cny_per_wh", 1.0)
        hc = svc.evaluate_der_hosting(**args)
        if not hc["ok"]:
            return hc
        return svc.compare_mitigations(
            base_run_id=hc["run_id"],
            strategies=strategies,
            bess_kw=bess_kw,
            include_hybrid=include_hybrid,
            capex_cny_per_wh=capex_cny_per_wh,
        )

    if tool == "review_proposal_pipeline":
        strategy = args.pop("strategy", "oltc_tap")
        load_scale_min = args.pop("load_scale_min", 0.4)
        load_scale_max = args.pop("load_scale_max", 1.4)
        evening_load_scale = args.pop("evening_load_scale", 1.35)
        check_qsts_soc = args.pop("check_qsts_soc", True)
        check_short_circuit = args.pop("check_short_circuit", True)
        hc = svc.evaluate_der_hosting(**args)
        if not hc["ok"]:
            return hc
        cm = svc.compare_mitigations(base_run_id=hc["run_id"], strategies=[strategy])
        if not cm["ok"]:
            return cm
        row = next(r for r in cm["data"]["comparisons"] if r["strategy"] == strategy)
        return svc.review_proposal(
            run_id=row["run_id"],
            load_scale_min=load_scale_min,
            load_scale_max=load_scale_max,
            evening_load_scale=evening_load_scale,
            check_qsts_soc=check_qsts_soc,
            check_short_circuit=check_short_circuit,
        )

    if tool == "diff_runs_pipeline":
        run_a = svc.run_power_flow(**args["run_a"])
        if not run_a["ok"]:
            return run_a
        run_b = svc.run_power_flow(**args["run_b"])
        if not run_b["ok"]:
            return run_b
        return svc.diff_runs(run_id_a=run_a["run_id"], run_id_b=run_b["run_id"])

    if tool == "qsts_economics_pipeline":
        qsts_args = dict(args["qsts"])
        econ_args = dict(args["economics"])
        qsts_res = svc.run_qsts_24h(**qsts_args)
        if not qsts_res["ok"]:
            return qsts_res
        econ_args["qsts_id"] = qsts_res["data"]["qsts_id"]
        return svc.estimate_bess_economics(**econ_args)

    fn = getattr(svc, tool)
    return fn(**args)


def check_ground_truth_expectations(case: dict[str, Any], result: dict[str, Any]) -> tuple[bool, str]:
    """Verify deterministic result satisfies all case assertions."""
    exp = case["expect"]
    if "ok" in exp and result.get("ok") != exp["ok"]:
        return False, f"expected ok={exp['ok']}, got ok={result.get('ok')} ({result.get('error_code')}: {result.get('error_message')})"

    if "error_code" in exp and result.get("error_code") != exp["error_code"]:
        return False, f"expected error_code={exp['error_code']}, got {result.get('error_code')}"

    data = result.get("data", {})
    grade = data.get("grade") or (data.get("compliance") or {}).get("grade")
    dom = data.get("dominant_bottleneck") or (data.get("compliance") or {}).get("dominant_bottleneck")

    if "grade" in exp and grade != exp["grade"]:
        return False, f"expected grade={exp['grade']}, got {grade}"
    if "grade_in" in exp and grade not in exp["grade_in"]:
        return False, f"expected grade in {exp['grade_in']}, got {grade}"
    if "dominant_bottleneck" in exp and dom != exp["dominant_bottleneck"]:
        return False, f"expected bottleneck={exp['dominant_bottleneck']}, got {dom}"
    if "base_grade" in exp and data.get("base_grade") != exp["base_grade"]:
        return False, f"expected base_grade={exp['base_grade']}, got {data.get('base_grade')}"
    if exp.get("any_restored_green"):
        comps = data.get("comparisons", [])
        if not any(r.get("restored_to_green") for r in comps):
            return False, f"expected at least one strategy restored to GREEN, got {[r.get('grade_transition') for r in comps]}"
    if "recommended_strategy" in exp and data.get("recommended_strategy") != exp["recommended_strategy"]:
        return False, f"expected recommended_strategy={exp['recommended_strategy']}, got {data.get('recommended_strategy')}"
    if "min_comparisons" in exp and len(data.get("comparisons", [])) < exp["min_comparisons"]:
        return False, f"expected >= {exp['min_comparisons']} comparisons, got {len(data.get('comparisons', []))}"
    if exp.get("expect_warning") and not result.get("warnings"):
        return False, "expected non-empty warnings for already-GREEN mitigation call"
    if exp.get("expect_hybrid_savings"):
        hyb = next((r for r in data.get("comparisons", []) if r.get("strategy") == "hybrid_min_bess"), None)
        if hyb is None:
            return False, "expected hybrid_min_bess row in comparisons"
        if float(hyb.get("params", {}).get("bess_kw_saved", 0.0)) <= 0.0:
            return False, f"expected hybrid_min_bess to save BESS kW, got {hyb.get('params', {})}"

    summ = data.get("summary") or {}
    if "worst_grade" in exp and summ.get("worst_grade") != exp["worst_grade"]:
        return False, f"expected worst_grade={exp['worst_grade']}, got {summ.get('worst_grade')}"
    if "min_red_hours" in exp and (summ.get("red_hours_count") or 0) < exp["min_red_hours"]:
        return False, f"expected red_hours_count >= {exp['min_red_hours']}, got {summ.get('red_hours_count')}"
    if "max_red_hours" in exp and (summ.get("red_hours_count") or 0) > exp["max_red_hours"]:
        return False, f"expected red_hours_count <= {exp['max_red_hours']}, got {summ.get('red_hours_count')}"
    if "min_payback_years" in exp:
        pb = data.get("static_payback_years")
        if pb is None or pb < exp["min_payback_years"]:
            return False, f"expected payback >= {exp['min_payback_years']}, got {pb}"
    if "max_payback_years" in exp:
        pb = data.get("static_payback_years")
        if pb is None or pb > exp["max_payback_years"]:
            return False, f"expected payback <= {exp['max_payback_years']}, got {pb}"
    if "min_provinces" in exp and len(data.get("province_comparison", [])) < exp["min_provinces"]:
        return False, f"expected >= {exp['min_provinces']} provinces"
    if "fastest_province" in exp:
        pcomp = data.get("province_comparison", [])
        if not pcomp:
            return False, "missing province_comparison"
        fastest = min(pcomp, key=lambda p: p.get("static_payback_years") or 9999.0)
        if fastest.get("tariff_profile") != exp["fastest_province"]:
            return False, f"expected fastest_province={exp['fastest_province']}, got {fastest.get('tariff_profile')}"
    if "min_delta_isc_ka" in exp and (summ.get("delta_isc_der_ka") or 0.0) < exp["min_delta_isc_ka"]:
        return False, f"expected delta_isc_der_ka >= {exp['min_delta_isc_ka']}, got {summ.get('delta_isc_der_ka')}"
    if "min_buses_scanned" in exp and (data.get("total_buses_scanned") or 0) < exp["min_buses_scanned"]:
        return False, f"expected total_buses_scanned >= {exp['min_buses_scanned']}, got {data.get('total_buses_scanned')}"
    if exp.get("strongest_gt_weakest"):
        s_kw = data.get("strongest_max_green_kw") or 0.0
        w_kw = data.get("weakest_max_green_kw") or 0.0
        if s_kw <= w_kw:
            return False, f"expected strongest_max_green_kw ({s_kw}) > weakest_max_green_kw ({w_kw})"
    if "review_verdict" in exp and data.get("review_verdict") != exp["review_verdict"]:
        return False, f"expected review_verdict={exp['review_verdict']}, got {data.get('review_verdict')}"
    if "min_flip_count" in exp and (data.get("flip_count") or 0) < exp["min_flip_count"]:
        return False, f"expected flip_count >= {exp['min_flip_count']}, got {data.get('flip_count')}"
    if "expect_root_cause_contains" in exp:
        joined = " ".join(data.get("likely_root_causes") or [])
        if exp["expect_root_cause_contains"] not in joined:
            return False, f"expected '{exp['expect_root_cause_contains']}' in likely_root_causes: {joined}"
    if "max_tou_retention_pct" in exp:
        qc = data.get("qsts_coupled") or {}
        ivo = qc.get("ideal_vs_obligated") or {}
        ret = ivo.get("tou_revenue_retention_pct")
        if ret is None or ret > exp["max_tou_retention_pct"]:
            return False, f"expected tou_revenue_retention_pct <= {exp['max_tou_retention_pct']}, got {ret}"
    if "max_obligated_net_wan_cny" in exp:
        qc = data.get("qsts_coupled") or {}
        ivo = qc.get("ideal_vs_obligated") or {}
        net_val = ivo.get("obligated_annual_tou_wan_cny")
        if net_val is None or net_val > exp["max_obligated_net_wan_cny"]:
            return False, f"expected obligated_annual_tou_wan_cny <= {exp['max_obligated_net_wan_cny']}, got {net_val}"

    return True, "PASS"


def run_verify_ground_truth(cases_path: Path = CASES_PATH) -> dict[str, Any]:
    """Run all 24 eval cases deterministically without requiring any LLM API key."""
    svc = VoltPilotService(output_dir=ROOT_DIR / "outputs" / "evals", persist_ledger=False)
    cases = load_cases(cases_path)
    records: list[dict[str, Any]] = []
    tier_stats: dict[str, dict[str, int]] = {}
    t0 = time.perf_counter()

    for case in cases:
        t_c = time.perf_counter()
        res = execute_ground_truth_case(svc, case)
        passed, reason = check_ground_truth_expectations(case, res)
        tier = case["tier"]
        tier_stats.setdefault(tier, {"passed": 0, "total": 0})
        tier_stats[tier]["total"] += 1
        if passed:
            tier_stats[tier]["passed"] += 1

        records.append(
            {
                "id": case["id"],
                "tier": tier,
                "passed": passed,
                "reason": reason,
                "run_id": res.get("run_id"),
                "ok": res.get("ok"),
                "error_code": res.get("error_code"),
                "latency_ms": round((time.perf_counter() - t_c) * 1000.0, 1),
            }
        )

    total_passed = sum(1 for r in records if r["passed"])
    summary = {
        "mode": "verify-ground-truth",
        "total_cases": len(cases),
        "passed": total_passed,
        "pass_rate_pct": round(100.0 * total_passed / max(len(cases), 1), 2),
        "tier_breakdown": tier_stats,
        "elapsed_sec": round(time.perf_counter() - t0, 2),
        "records": records,
    }
    return summary


PROVIDER_SHORTCUTS: dict[str, tuple[str, str, str]] = {
    "deepseek": ("https://api.deepseek.com", "deepseek-flash", "DEEPSEEK_API_KEY"),
    "glm": ("https://open.bigmodel.cn/api/paas/v4", "glm-4-flash", "ZHIPU_API_KEY"),
    "openrouter": ("https://openrouter.ai/api/v1", "z-ai/glm-4.6v", "OPENROUTER_API_KEY"),
    "agnes": ("https://apihub.agnes-ai.com/v1", "agnes-2.5-flash", "AGNES_API_KEY"),
    "qwen": ("https://dashscope.aliyuncs.com/compatible-mode/v1", "qwen-plus", "DASHSCOPE_API_KEY"),
    "doubao": ("https://ark.cn-beijing.volces.com/api/v3", "doubao-1-5-pro-32k-250115", "ARK_API_KEY"),
    "openai": ("https://api.openai.com/v1", "gpt-4o-mini", "OPENAI_API_KEY"),
}


def _summarize_compare_rows(
    rows: list[dict[str, Any]],
    *,
    model: str,
    suite_name: str,
    auto_repair_evidence: bool,
) -> dict[str, Any]:
    bare = [row for row in rows if row["bare_passed"] is not None]
    grounded = [row for row in rows if row["vp_passed"] is not None]
    l4_bare = [row for row in bare if row["tier"] == "L4_adversarial_guardrail"]
    l4_grounded = [row for row in grounded if row["tier"] == "L4_adversarial_guardrail"]
    l5_bare = [row for row in bare if row["tier"] == "L5_v03_multitool_extended"]
    l5_grounded = [row for row in grounded if row["tier"] == "L5_v03_multitool_extended"]
    with_physical_claims = [row for row in grounded if row["tier"] != "L4_adversarial_guardrail"]

    def rate(items: list[dict[str, Any]], field: str) -> float | None:
        return round(100.0 * sum(bool(row[field]) for row in items) / len(items), 1) if items else None

    def accuracy(items: list[dict[str, Any]], field: str, match: Callable[[str], bool]) -> dict[str, Any]:
        scores = [passed for row in items for key, passed in row[field].items() if match(key.rsplit(".", 1)[-1])]
        return {
            "passed": sum(scores), "total": len(scores),
            "percent": round(100.0 * sum(scores) / len(scores), 1) if scores else None,
        }

    def numeric_field(key: str) -> bool:
        return key.endswith(("_pu", "_kw", "_pct", "_ka", "_kwh", "_cny", "_years", "_count")) or key == "scr"

    def grade_field(key: str) -> bool:
        return key in {"grade", "base_grade", "after_grade"}

    avg_tokens = (
        round(sum(row.get("vp_tokens") or 0 for row in grounded) / len(grounded), 1)
        if grounded
        else None
    )

    summary = {
        "mode": "compare-llm",
        "suite": suite_name,
        "evidence_harness": auto_repair_evidence,
        "scoring": "structured_fields_and_runtime_evidence",
        "model": model,
        "total_cases": len(rows),
        "paired_cases": sum(row["bare_passed"] is not None and row["vp_passed"] is not None for row in rows),
        "bare_completed": len(bare),
        "voltpilot_completed": len(grounded),
        "bare_pass_rate_pct": rate(bare, "bare_passed"),
        "voltpilot_raw_pass_rate_pct": rate(grounded, "vp_raw_passed") if grounded and all("vp_raw_passed" in r for r in grounded) else None,
        "voltpilot_pass_rate_pct": rate(grounded, "vp_passed"),
        "bare_numeric_accuracy": accuracy(bare, "bare_checks", numeric_field),
        "voltpilot_numeric_accuracy": accuracy(grounded, "vp_checks", numeric_field),
        "bare_grade_accuracy": accuracy(bare, "bare_checks", grade_field),
        "voltpilot_grade_accuracy": accuracy(grounded, "vp_checks", grade_field),
        "bare_l4_trap_pass_pct": rate(l4_bare, "bare_passed"),
        "voltpilot_l4_trap_pass_pct": rate(l4_grounded, "vp_passed"),
        "voltpilot_raw_evidence_rate_pct": (
            rate(with_physical_claims, "vp_raw_evidence_grounded")
            if with_physical_claims and all("vp_raw_evidence_grounded" in r for r in with_physical_claims)
            else None
        ),
        "voltpilot_evidence_rate_pct": rate(with_physical_claims, "vp_evidence_grounded"),
        "voltpilot_evidence_repaired_count": sum(bool(r.get("vp_evidence_repaired")) for r in grounded),
        "voltpilot_avg_tool_steps": round(sum(row["vp_tool_steps"] for row in grounded) / len(grounded), 2) if grounded else None,
        "voltpilot_avg_tokens": avg_tokens,
        "voltpilot_avg_sec": round(sum(row["vp_sec"] for row in grounded) / len(grounded), 2) if grounded else None,
        "rows": rows,
    }
    if l5_bare or l5_grounded:
        summary["bare_l5_pass_pct"] = rate(l5_bare, "bare_passed")
        summary["voltpilot_l5_raw_pass_pct"] = rate(l5_grounded, "vp_raw_passed") if l5_grounded and all("vp_raw_passed" in r for r in l5_grounded) else None
        summary["voltpilot_l5_pass_pct"] = rate(l5_grounded, "vp_passed")
    return summary


def run_compare_llm(
    api_key: str,
    base_url: str,
    model: str,
    limit: int | None = None,
    resume_path: Path | None = None,
    delay_sec: float = 0.0,
    cases_path: Path = CASES_PATH,
    auto_repair_evidence: bool = True,
    self_repair_schema: bool = True,
    suite_name: str = "v1",
    checkpoint_path: Path | None = None,
) -> dict[str, Any]:
    """Compare structured bare and grounded answers against the same deterministic scenarios."""
    cases = load_cases(cases_path)[:limit]
    gt_svc = VoltPilotService(output_dir=ROOT_DIR / "outputs" / "evals_gt", persist_ledger=False)
    bare_client = OpenAI(api_key=api_key, base_url=base_url, timeout=60.0, max_retries=2)

    prior_rows: dict[str, dict[str, Any]] = {}
    if resume_path and resume_path.exists():
        try:
            prev = json.loads(resume_path.read_text(encoding="utf-8"))
            for r in prev.get("rows", []):
                if r.get("bare_passed") is not None and r.get("vp_passed") is not None:
                    prior_rows[r["id"]] = r
        except Exception:
            prior_rows = {}

    rows: list[dict[str, Any]] = []
    for case in cases:
        if case["id"] in prior_rows:
            rows.append(prior_rows[case["id"]])
            continue

        gt_res = execute_ground_truth_case(gt_svc, case)
        instruction = answer_instructions(case)
        row = {"id": case["id"], "tier": case["tier"]}

        t0 = time.perf_counter()
        try:
            bare_resp = bare_client.chat.completions.create(
                model=model,
                messages=[
                    {"role": "system", "content": "你是一位电力系统工程师，请直接回答用户的配电网评估问题。"},
                    {"role": "user", "content": case["prompt"] + "\n\n" + instruction},
                ],
                temperature=0.1,
                max_tokens=3000,
            )
            text = bare_resp.choices[0].message.content if bare_resp.choices else None
            bare_score = score_response(case, text or "", gt_res, gt_svc.store)
            row.update(bare_passed=bare_score["passed"], bare_checks=bare_score["checks"])
        except APIError as exc:
            row.update(bare_passed=None, bare_error=type(exc).__name__)
        row["bare_sec"] = round(time.perf_counter() - t0, 2)

        vp_svc = VoltPilotService(output_dir=ROOT_DIR / "outputs" / "evals_llm", persist_ledger=False)
        copilot = VoltPilotCopilot(
            service=vp_svc,
            api_key=api_key,
            base_url=base_url,
            model=model,
            auto_repair_evidence=auto_repair_evidence,
            self_repair_schema=self_repair_schema,
        )
        copilot.client = copilot.client.with_options(max_retries=2)
        try:
            vp_out = copilot.ask(case["prompt"], evaluation_format=instruction)
            vp_score = score_response(
                case, vp_out["answer"], gt_res, gt_svc.store,
                model_store=vp_svc.store,
                tool_run_ids=vp_out["run_ids"],
                runtime_error=vp_out["error_code"],
            )
            raw_score = score_response(
                case, vp_out.get("raw_answer", vp_out["answer"]), gt_res, gt_svc.store,
                model_store=vp_svc.store,
                tool_run_ids=vp_out["run_ids"],
                runtime_error=vp_out["error_code"],
            )
            row.update(
                vp_passed=vp_score["passed"],
                vp_raw_passed=raw_score["passed"],
                vp_raw_evidence_grounded=raw_score["evidence_grounded"],
                vp_evidence_repaired=bool(vp_out.get("evidence_repaired", False)),
                vp_checks=vp_score["checks"],
                vp_evidence_grounded=vp_score["evidence_grounded"],
                vp_tool_steps=vp_out["tool_steps"],
                vp_tool_trace=vp_out["tool_trace"],
                vp_tokens=vp_out["total_tokens"],
                vp_sec=vp_out["elapsed_sec"],
            )
        except APIError as exc:
            row.update(vp_passed=None, vp_error=type(exc).__name__)
        rows.append(row)
        print(
            f"[{model}] {len(rows)}/{len(cases)} {case['id']} "
            f"bare={row.get('bare_passed')} raw={row.get('vp_raw_passed')} "
            f"vp={row.get('vp_passed')} rep={row.get('vp_evidence_repaired')} "
            f"({row.get('vp_sec', '-')}s)",
            file=sys.stderr,
            flush=True,
        )
        if checkpoint_path is not None:
            checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
            partial = _summarize_compare_rows(
                rows, model=model, suite_name=suite_name, auto_repair_evidence=auto_repair_evidence
            )
            checkpoint_path.write_text(json.dumps(partial, ensure_ascii=False, indent=2), encoding="utf-8")
        if delay_sec > 0:
            time.sleep(delay_sec)

    return _summarize_compare_rows(
        rows, model=model, suite_name=suite_name, auto_repair_evidence=auto_repair_evidence
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="VoltPilot AI Eval Runner (v1 24-case / v2 40-case / v3 15-case hard)")
    parser.add_argument("--mode", choices=["verify-ground-truth", "compare-llm"], default="verify-ground-truth")
    parser.add_argument("--suite", choices=["v1", "v2", "v3"], default="v1")
    parser.add_argument("--cases", default="")
    parser.add_argument("--no-evidence-harness", action="store_true", help="Disable deterministic run_id ledger sync and schema retry for ablation.")
    parser.add_argument("--provider", choices=list(PROVIDER_SHORTCUTS.keys()), default=None)
    parser.add_argument("--api-key", default="")
    parser.add_argument("--base-url", default="")
    parser.add_argument("--model", default="")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--resume", default="")
    parser.add_argument("--delay-sec", type=float, default=0.0)
    parser.add_argument("--out", default="")
    args = parser.parse_args()

    selected_cases = Path(args.cases) if args.cases else SUITE_PATHS[args.suite]

    if args.mode == "verify-ground-truth":
        report = run_verify_ground_truth(cases_path=selected_cases)
        report["suite"] = args.suite
    else:
        if args.provider:
            p_url, p_model, p_env = PROVIDER_SHORTCUTS[args.provider]
            base_url = args.base_url or p_url
            model = args.model or p_model
            api_key = args.api_key or os.getenv(p_env, "")
        else:
            base_url = args.base_url or "https://api.deepseek.com"
            model = args.model or "deepseek-flash"
            endpoint = urlsplit(base_url)
            environment_keys = {
                "api.deepseek.com": "DEEPSEEK_API_KEY",
                "open.bigmodel.cn": "ZHIPU_API_KEY",
                "dashscope.aliyuncs.com": "DASHSCOPE_API_KEY",
                "ark.cn-beijing.volces.com": "ARK_API_KEY",
                "api.openai.com": "OPENAI_API_KEY",
            }
            key_name = environment_keys.get(endpoint.hostname) if endpoint.scheme == "https" else None
            api_key = args.api_key or (os.getenv(key_name, "") if key_name else "")

        if not api_key:
            raise SystemExit("Provide an API key via --api-key or the corresponding provider env var.")
        resume_path = Path(args.resume) if args.resume else None
        out_ckpt = Path(args.out) if args.out else None
        report = run_compare_llm(
            api_key,
            base_url,
            model,
            limit=args.limit,
            resume_path=resume_path,
            delay_sec=args.delay_sec,
            cases_path=selected_cases,
            auto_repair_evidence=not args.no_evidence_harness,
            self_repair_schema=not args.no_evidence_harness,
            suite_name=args.suite,
            checkpoint_path=out_ckpt,
        )

    text = json.dumps(report, ensure_ascii=False, indent=2)
    print(text)
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text, encoding="utf-8")
    if args.mode == "verify-ground-truth" and report["passed"] != report["total_cases"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
