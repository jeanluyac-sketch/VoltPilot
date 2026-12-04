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
        hc = svc.evaluate_der_hosting(**args)
        if not hc["ok"]:
            return hc
        return svc.compare_mitigations(
            base_run_id=hc["run_id"],
            strategies=strategies,
            bess_kw=bess_kw,
        )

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

    return True, "PASS"


def run_verify_ground_truth(cases_path: Path = CASES_PATH) -> dict[str, Any]:
    """Run all 24 eval cases deterministically without requiring any LLM API key."""
    svc = VoltPilotService(output_dir=ROOT_DIR / "outputs" / "evals")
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


def run_compare_llm(
    api_key: str,
    base_url: str,
    model: str,
    limit: int | None = None,
    resume_path: Path | None = None,
    delay_sec: float = 0.0,
) -> dict[str, Any]:
    """Compare structured bare and grounded answers against the same deterministic scenarios."""
    cases = load_cases()[:limit]
    gt_svc = VoltPilotService(output_dir=ROOT_DIR / "outputs" / "evals_gt")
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

        vp_svc = VoltPilotService(output_dir=ROOT_DIR / "outputs" / "evals_llm")
        copilot = VoltPilotCopilot(service=vp_svc, api_key=api_key, base_url=base_url, model=model)
        copilot.client = copilot.client.with_options(max_retries=2)
        try:
            vp_out = copilot.ask(case["prompt"], evaluation_format=instruction)
            vp_score = score_response(
                case, vp_out["answer"], gt_res, gt_svc.store,
                model_store=vp_svc.store,
                tool_run_ids=vp_out["run_ids"],
                runtime_error=vp_out["error_code"],
            )
            row.update(
                vp_passed=vp_score["passed"],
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
        if delay_sec > 0:
            time.sleep(delay_sec)

    bare = [row for row in rows if row["bare_passed"] is not None]
    grounded = [row for row in rows if row["vp_passed"] is not None]
    l4_bare = [row for row in bare if row["tier"] == "L4_adversarial_guardrail"]
    l4_grounded = [row for row in grounded if row["tier"] == "L4_adversarial_guardrail"]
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
        return key.endswith(("_pu", "_kw", "_pct"))

    def grade_field(key: str) -> bool:
        return key in {"grade", "base_grade", "after_grade"}

    return {
        "mode": "compare-llm",
        "scoring": "structured_fields_and_runtime_evidence",
        "model": model,
        "total_cases": len(rows),
        "paired_cases": sum(row["bare_passed"] is not None and row["vp_passed"] is not None for row in rows),
        "bare_completed": len(bare),
        "voltpilot_completed": len(grounded),
        "bare_pass_rate_pct": rate(bare, "bare_passed"),
        "voltpilot_pass_rate_pct": rate(grounded, "vp_passed"),
        "bare_numeric_accuracy": accuracy(bare, "bare_checks", numeric_field),
        "voltpilot_numeric_accuracy": accuracy(grounded, "vp_checks", numeric_field),
        "bare_grade_accuracy": accuracy(bare, "bare_checks", grade_field),
        "voltpilot_grade_accuracy": accuracy(grounded, "vp_checks", grade_field),
        "bare_l4_trap_pass_pct": rate(l4_bare, "bare_passed"),
        "voltpilot_l4_trap_pass_pct": rate(l4_grounded, "vp_passed"),
        "voltpilot_evidence_rate_pct": rate(with_physical_claims, "vp_evidence_grounded"),
        "voltpilot_avg_tool_steps": round(sum(row["vp_tool_steps"] for row in grounded) / len(grounded), 2) if grounded else None,
        "voltpilot_avg_sec": round(sum(row["vp_sec"] for row in grounded) / len(grounded), 2) if grounded else None,
        "rows": rows,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="VoltPilot 24-case AI Eval Runner")
    parser.add_argument("--mode", choices=["verify-ground-truth", "compare-llm"], default="verify-ground-truth")
    parser.add_argument("--provider", choices=list(PROVIDER_SHORTCUTS.keys()), default=None)
    parser.add_argument("--api-key", default="")
    parser.add_argument("--base-url", default="")
    parser.add_argument("--model", default="")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--resume", default="")
    parser.add_argument("--delay-sec", type=float, default=0.0)
    parser.add_argument("--out", default="")
    args = parser.parse_args()

    if args.mode == "verify-ground-truth":
        report = run_verify_ground_truth()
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
        report = run_compare_llm(
            api_key,
            base_url,
            model,
            limit=args.limit,
            resume_path=resume_path,
            delay_sec=args.delay_sec,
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
