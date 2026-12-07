"""Tests for VoltPilot v0.5 MCP-first packaging, local .dss sandboxing, CLI, and Eval v3 hard suite."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

from voltpilot import __version__
from voltpilot.feeders.registry import unregister_custom_feeder
from voltpilot.mcp_server import run_self_check
from voltpilot.service import VoltPilotService


_SIMPLE_LINES_DSS = """
New Line.L1 phases=3 bus1=sub bus2=n1 length=1.2 units=km r1=0.25 x1=0.35
New Line.L2 phases=3 bus1=n1 bus2=n2 length=1.5 units=km r1=0.30 x1=0.38
New Load.Ld1 phases=3 bus1=n1 kv=12.47 kw=400 pf=0.95 model=1
New Load.Ld2 phases=3 bus1=n2 kv=12.47 kw=500 pf=0.95 model=1
""".strip()

_SIMPLE_MASTER_DSS = """
Clear
New Circuit.LocalMini basekv=12.47 pu=1.01 phases=3 bus1=sub
Redirect lines.dss
Set Voltagebases=[12.47]
Calcvoltagebases
Solve
""".strip()


def test_cli_version_and_self_check() -> None:
    root = Path(__file__).resolve().parents[1]
    res = subprocess.run(
        [sys.executable, "-m", "voltpilot", "--check"],
        cwd=root,
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        capture_output=True,
        encoding="utf-8",
        timeout=30,
    )
    assert res.returncode == 0, res.stderr
    payload = json.loads(res.stdout)
    assert payload["ok"] is True
    assert payload["version"] == __version__
    assert payload["default_tools"] == 9
    assert payload["opendss_check"]["feeder_id"] == "ieee34"
    assert payload["opendss_check"]["converged"] is True

    direct = run_self_check(include_cn=True)
    assert direct["default_tools"] == 10


def test_local_dss_loading_allowlist_and_companion_sandbox(tmp_path: Path) -> None:
    allowed = tmp_path / "models"
    outside = tmp_path / "outside"
    allowed.mkdir()
    outside.mkdir()

    (allowed / "lines.dss").write_text(_SIMPLE_LINES_DSS, encoding="utf-8")
    master_ok = allowed / "demo_local.dss"
    master_ok.write_text(_SIMPLE_MASTER_DSS, encoding="utf-8")

    secret_file = outside / "secret.dss"
    secret_file.write_text(_SIMPLE_MASTER_DSS, encoding="utf-8")

    # 1. Default service (no allowed_dirs) must block local file paths with actionable next_action
    svc_locked = VoltPilotService(output_dir=tmp_path / "out_locked", persist_ledger=False)
    denied = svc_locked.load_local_feeder(str(master_ok))
    assert denied["ok"] is False
    assert denied["error_code"] == "LOCAL_PATH_NOT_ALLOWED"
    assert "--allow-dir" in (denied["next_action"] or "")

    # 2. Authorized service loads master + relative redirected companion file cleanly
    svc = VoltPilotService(
        output_dir=tmp_path / "out_ok",
        persist_ledger=False,
        allowed_dirs=[allowed],
    )
    try:
        loaded = svc.load_local_feeder(str(master_ok), feeder_id="local_mini_test")
        assert loaded["ok"] is True, loaded
        assert loaded["feeder_id"] == "local_mini_test"
        assert loaded["data"]["companion_files"] == ["lines.dss"]
        assert "n2" in [b.lower() for b in loaded["data"]["all_bus_names"]]

        # 3. Path outside allow-dir must still be rejected
        escaped = svc.load_local_feeder(str(secret_file), feeder_id="escaped_test")
        assert escaped["ok"] is False
        assert escaped["error_code"] == "LOCAL_PATH_NOT_ALLOWED"

        # 4. Forbidden command inside redirected companion file must be caught by sandbox
        evil_dir = allowed / "evil"
        evil_dir.mkdir()
        (evil_dir / "bad_lines.dss").write_text("System calc.exe\n", encoding="utf-8")
        evil_master = evil_dir / "evil_master.dss"
        evil_master.write_text(
            "Clear\nNew Circuit.Evil basekv=12.47 pu=1.0 phases=3 bus1=sub\nRedirect bad_lines.dss\nSolve\n",
            encoding="utf-8",
        )
        blocked = svc.load_local_feeder(str(evil_master), feeder_id="evil_local_test")
        assert blocked["ok"] is False
        assert blocked["error_code"] == "DSS_SANDBOX_VIOLATION"
    finally:
        unregister_custom_feeder("local_mini_test")
        unregister_custom_feeder("escaped_test")
        unregister_custom_feeder("evil_local_test")


def test_get_evidence_and_agent_next_action_and_sha256_on_mitigation(tmp_path: Path) -> None:
    svc = VoltPilotService(output_dir=tmp_path, persist_ledger=True)

    # Empty evidence refusal returns actionable next_action
    empty = svc.get_evidence(action="report", run_ids=[])
    assert empty["ok"] is False
    assert empty["error_code"] == "NO_SIMULATION_EVIDENCE"
    assert empty["next_action"] is not None

    # Invalid bus refusal returns actionable next_action
    bad_bus = svc.run_power_flow(
        feeder_id="ieee13",
        standard_profile="us_ansi_c84_1",
        modifications=[{"bus": "bus_9999", "der_type": "pv", "kw": 500}],
    )
    assert bad_bus["ok"] is False
    assert bad_bus["error_code"] == "INVALID_BUS"
    assert "load_feeder" in (bad_bus["next_action"] or "")

    # Mitigation snapshot must preserve feeder_sha256
    hc = svc.evaluate_der_hosting(
        feeder_id="ieee13",
        bus_name="671",
        der_type="pv",
        target_kw=2000,
        load_scale=0.7,
        standard_profile="us_ansi_c84_1",
    )
    cm = svc.compare_mitigations(base_run_id=hc["run_id"], strategies=["oltc_tap"])
    oltc_rid = cm["data"]["comparisons"][0]["run_id"]
    snap = svc.store.require(oltc_rid)
    assert snap.feeder_sha256 is not None and len(snap.feeder_sha256) == 16

    # get_evidence list, inspect, export_bundle, and report all work
    listed = svc.get_evidence(action="list")
    assert listed["ok"] is True and listed["data"]["count"] >= 2

    inspected = svc.get_evidence(action="inspect", run_ids=[oltc_rid])
    assert inspected["ok"] is True
    assert inspected["data"]["snapshots"][0]["feeder_sha256"] == snap.feeder_sha256

    bundle = svc.get_evidence(action="export_bundle", run_ids=[hc["run_id"], oltc_rid])
    assert bundle["ok"] is True
    assert len(bundle["data"]["integrity_sha256"]) == 64

    report = svc.get_evidence(action="report", run_ids=[hc["run_id"], oltc_rid], language="en")
    assert report["ok"] is True
    assert oltc_rid in report["data"]["markdown"]


def test_server_json_manifest_matches_version_and_schema_limits() -> None:
    root = Path(__file__).resolve().parents[1]
    manifest = json.loads((root / "server.json").read_text(encoding="utf-8"))
    assert manifest["version"] == __version__
    assert len(manifest["description"]) <= 100
    pkg = manifest["packages"][0]
    assert pkg["registryType"] == "pypi"
    assert pkg["identifier"] == "voltpilot"
    assert pkg["version"] == __version__
    assert pkg["transport"]["type"] == "stdio"


def test_15_case_eval_v3_hard_ground_truth_passes_100_percent() -> None:
    root = Path(__file__).resolve().parents[1]
    completed = subprocess.run(
        [sys.executable, str(root / "evals" / "run_eval.py"), "--mode", "verify-ground-truth", "--suite", "v3"],
        cwd=root,
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        capture_output=True,
        encoding="utf-8",
        timeout=90,
    )
    assert completed.returncode == 0, completed.stderr
    summary = json.loads(completed.stdout)
    assert summary["total_cases"] == 15
    assert summary["passed"] == 15
    assert summary["pass_rate_pct"] == 100.0
