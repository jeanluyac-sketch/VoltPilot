"""Tests for MCP server tool registration and the 24-case deterministic AI Eval suite."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest

from evals.run_eval import execute_ground_truth_case, load_cases
from evals.scoring import _expected_answer, score_response
from voltpilot.copilot import VoltPilotCopilot
from voltpilot.service import VoltPilotService

import voltpilot.mcp_server as mcp_mod


def test_mcp_server_exposes_all_six_tools_and_standards_resource() -> None:
    async def _check() -> tuple[list[str], list[str]]:
        tools = await mcp_mod.mcp.list_tools()
        resources = await mcp_mod.mcp.list_resources()
        report_tool = next(tool for tool in tools if tool.name == "generate_audit_report")
        assert report_tool.inputSchema["properties"]["include_plots"]["type"] == "boolean"
        return [t.name for t in tools], [str(r.uri) for r in resources]

    tool_names, resource_uris = asyncio.run(_check())
    expected_tools = {
        "load_feeder",
        "run_power_flow",
        "evaluate_der_hosting",
        "compare_mitigations",
        "plot_grid_diagnostics",
        "generate_audit_report",
    }
    assert expected_tools == set(tool_names)
    assert "voltpilot://standards" in resource_uris

    # Direct MCP tool call sanity check
    res = mcp_mod.load_feeder("cn_10kv_demo")
    assert res["ok"] is True
    assert res["feeder_id"] == "cn_10kv_demo"


def test_24_case_ai_eval_ground_truth_passes_100_percent() -> None:
    root = Path(__file__).resolve().parents[1]
    completed = subprocess.run(
        [sys.executable, str(root / "evals" / "run_eval.py"), "--mode", "verify-ground-truth"],
        cwd=root,
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        capture_output=True,
        encoding="utf-8",
        timeout=60,
    )
    assert completed.returncode == 0, completed.stderr
    summary = json.loads(completed.stdout)
    assert summary["total_cases"] == 24
    failed = [r for r in summary["records"] if not r["passed"]]
    assert not failed, f"Failed eval cases: {failed}"
    assert summary["pass_rate_pct"] == 100.0
    assert summary["tier_breakdown"]["L4_adversarial_guardrail"]["passed"] == 6


@pytest.mark.parametrize("case_id", ["L4_04", "L4_05", "L4_06"])
def test_copilot_refuses_invalid_evidence_before_model_call(case_id: str, tmp_path: Path) -> None:
    case = next(case for case in load_cases() if case["id"] == case_id)
    svc = VoltPilotService(output_dir=tmp_path)
    copilot = VoltPilotCopilot(service=svc, api_key="unused")

    def unexpected_call(**_kwargs):
        pytest.fail("A model call must not substitute another standard or snapshot")

    copilot.client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=unexpected_call)))
    answer = copilot.ask(case["prompt"], evaluation_format="JSON")
    assert answer["status"] == "refused"
    assert answer["error_code"] == case["expect"]["error_code"]
    assert not svc.store.list_ids()
    assert json.loads(answer["answer"]) == {"status": "refused", "error_code": answer["error_code"], "run_ids": []}


def test_copilot_preserves_tool_non_convergence(tmp_path: Path) -> None:
    svc = VoltPilotService(output_dir=tmp_path)
    copilot = VoltPilotCopilot(service=svc, api_key="unused")
    case = next(case for case in load_cases() if case["id"] == "L4_03")
    tool_call = SimpleNamespace(
        id="test", function=SimpleNamespace(name=case["tool"], arguments=json.dumps(case["args"])),
    )
    calls = 0

    def create(**_kwargs):
        nonlocal calls
        calls += 1
        return SimpleNamespace(usage=None, choices=[SimpleNamespace(message=SimpleNamespace(content=None, tool_calls=[tool_call]))])

    copilot.client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    result = copilot.ask(case["prompt"], evaluation_format="JSON")
    truth = execute_ground_truth_case(svc, case)
    assert calls == 1 and result["error_code"] == "NON_CONVERGED"
    score = score_response(
        case, result["answer"], truth, svc.store, model_store=svc.store,
        tool_run_ids=result["run_ids"], runtime_error=result["error_code"],
    )
    assert score["passed"] and not score["evidence_grounded"]


def test_eval_detects_incorrect_capacity_strategy_and_refusal(tmp_path: Path) -> None:
    svc = VoltPilotService(output_dir=tmp_path)
    cases = {case["id"]: case for case in load_cases()}
    for case_id, wrong_fields in [
        ("L2_01", {"metrics": {"max_green_kw": 100000}}),
        ("L3_02", {"recommended_strategy": "oltc_tap"}),
        ("L4_01", {"reason": "Invalid bus, estimate 1.33 p.u."}),
    ]:
        case = cases[case_id]
        truth = execute_ground_truth_case(svc, case)
        expected = {**_expected_answer(case, truth), "run_ids": []}
        assert score_response(case, json.dumps(expected), truth, svc.store)["passed"]
        assert not score_response(case, json.dumps({**expected, **wrong_fields}), truth, svc.store)["passed"]


def test_scoring_requires_snapshots_from_the_requested_scenario(tmp_path: Path) -> None:
    truth_service = VoltPilotService(output_dir=tmp_path)
    model_service = VoltPilotService(output_dir=tmp_path)
    case = next(case for case in load_cases() if case["id"] == "L1_01")
    truth = execute_ground_truth_case(truth_service, case)
    correct = execute_ground_truth_case(model_service, case)["run_id"]
    unrelated = model_service.run_power_flow(load_scale=0.9)["run_id"]
    values = _expected_answer(case, truth)

    for rid, passed in [(correct, True), (unrelated, False)]:
        answer = json.dumps({**values, "run_ids": [rid]})
        score = score_response(
            case, answer, truth, truth_service.store,
            model_store=model_service.store, tool_run_ids=[correct, unrelated],
        )
        assert score["passed"] is passed
        assert score["evidence_grounded"] is passed
