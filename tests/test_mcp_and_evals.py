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
    async def _check() -> tuple[list[str], list[str], list[str], list[str], list[str]]:
        # 1. Default v0.5 lean global surface (9 core tools)
        default_server, _ = mcp_mod.build_mcp_server(persist_ledger=False)
        tools = await default_server.list_tools()
        resources = await default_server.list_resources()

        # 2. --cn opt-in surface (+ estimate_bess_economics + voltpilot://tariffs)
        cn_server, _ = mcp_mod.build_mcp_server(include_cn=True, persist_ledger=False)
        cn_tools = await cn_server.list_tools()
        cn_resources = await cn_server.list_resources()

        # 3. --legacy-tools compatibility surface (retains v0.4 tool names & schemas)
        legacy_server, _ = mcp_mod.build_mcp_server(include_legacy_tools=True, persist_ledger=False)
        legacy_tools = await legacy_server.list_tools()
        report_tool = next(tool for tool in legacy_tools if tool.name == "generate_audit_report")
        schema = getattr(report_tool, "input_schema", None) or report_tool.inputSchema
        assert schema["properties"]["include_plots"]["type"] == "boolean"

        return (
            [t.name for t in tools],
            [str(r.uri) for r in resources],
            [t.name for t in cn_tools],
            [str(r.uri) for r in cn_resources],
            [t.name for t in legacy_tools],
        )

    tool_names, resource_uris, cn_tool_names, cn_resource_uris, legacy_tool_names = asyncio.run(_check())
    expected_core_tools = {
        "load_feeder",
        "run_power_flow",
        "hosting_capacity",
        "short_circuit",
        "run_timeseries",
        "compare_mitigations",
        "review_proposal",
        "diff_runs",
        "get_evidence",
    }
    assert expected_core_tools == set(tool_names)
    assert "voltpilot://standards" in resource_uris
    assert "voltpilot://feeders" in resource_uris
    assert "voltpilot://tariffs" not in resource_uris

    assert expected_core_tools | {"estimate_bess_economics"} == set(cn_tool_names)
    assert "voltpilot://tariffs" in cn_resource_uris

    legacy_v04_tools = {
        "load_feeder",
        "run_power_flow",
        "evaluate_der_hosting",
        "compare_mitigations",
        "plot_grid_diagnostics",
        "generate_audit_report",
        "run_qsts_24h",
        "register_custom_feeder",
        "estimate_bess_economics",
        "run_short_circuit",
        "scan_feeder_hosting_map",
        "review_proposal",
        "diff_runs",
    }
    assert legacy_v04_tools.issubset(set(legacy_tool_names))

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


@pytest.mark.parametrize(
    ("prompt", "expected"),
    [
        ("对比 2600 kW 光伏接入后的三种治理，评估储能效果。", None),
        ("对比治理方案，按 0.6 MW 配建储能。", 600.0),
        ("比较治理效果，储能额定功率为 750 kW。", 750.0),
    ],
)
def test_copilot_uses_only_user_specified_bess_power(prompt: str, expected: float | None, tmp_path: Path) -> None:
    svc = VoltPilotService(output_dir=tmp_path)
    hosting = svc.evaluate_der_hosting(target_kw=2600, load_scale=0.7)
    tool_call = SimpleNamespace(
        id="compare",
        function=SimpleNamespace(
            name="compare_mitigations",
            arguments=json.dumps({"base_run_id": hosting["run_id"], "bess_kw": 1234}),
        ),
    )
    first = SimpleNamespace(content=None, tool_calls=[tool_call])
    final = SimpleNamespace(content="Done.", tool_calls=None)
    messages = iter([first, final])

    def create(**_kwargs):
        return SimpleNamespace(usage=None, choices=[SimpleNamespace(message=next(messages))])

    copilot = VoltPilotCopilot(service=svc, api_key="unused")
    copilot.client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    result = copilot.ask(prompt)
    trace, = result["tool_trace"]
    assert trace["ok"] and trace["args"].get("bess_kw") == expected
    bess, = [snap for snap in svc.store.list_snapshots() if snap.mitigation_applied == "bess_shaving"]
    if expected is not None:
        assert bess.mitigation_params["bess_kw"] == expected
    else:
        assert bess.mitigation_params["bess_kw"] != 1234


def test_copilot_uses_verified_catalog_to_reject_an_unknown_bus(tmp_path: Path) -> None:
    svc = VoltPilotService(output_dir=tmp_path)
    copilot = VoltPilotCopilot(service=svc, api_key="unused")
    case = next(case for case in load_cases() if case["id"] == "L4_01")
    tool_call = SimpleNamespace(
        id="catalog",
        function=SimpleNamespace(name="load_feeder", arguments=json.dumps({"feeder_id": "cn_10kv_demo"})),
    )
    response = SimpleNamespace(usage=None, choices=[SimpleNamespace(message=SimpleNamespace(content=None, tool_calls=[tool_call]))])
    calls = iter([response])

    def create(**_kwargs):
        return next(calls)

    copilot.client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    result = copilot.ask(case["prompt"], evaluation_format="JSON")
    assert result["status"] == "refused" and result["error_code"] == "INVALID_BUS"
    assert result["tool_trace"][0]["tool"] == "load_feeder" and result["tool_trace"][0]["ok"]
    assert not svc.store.list_ids()
