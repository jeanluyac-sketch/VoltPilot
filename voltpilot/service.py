"""Unified 6-tool VoltPilotService facade shared by MCP Server, Streamlit UI, Copilot, and AI Evals."""

from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from threading import RLock
from typing import Any

from voltpilot.engine import OpenDSSEngine, RunStore, SimulationError
from voltpilot.governance import compare_mitigations, evaluate_der_hosting
from voltpilot.plotting import plot_grid_diagnostics
from voltpilot.reporting import generate_audit_report
from voltpilot.schemas import DERModification, MitigationStrategy, ToolEnvelope
from voltpilot.standards import list_standard_profiles, load_standard_profile, snapshot_standard


class VoltPilotService:
    """High-level deterministic façade implementing the 6 PRD tool contracts."""

    def __init__(self, output_dir: Path | None = None) -> None:
        self.store = RunStore()
        self.engine = OpenDSSEngine(store=self.store)
        self.output_dir = (output_dir or Path("outputs")).resolve()
        self._evidence_lock = RLock()
        self._hosting_results: dict[str, dict[str, Any]] = {}
        self._last_hosting_run_id: str | None = None
        self._plot_sources: dict[str, frozenset[str]] = {}

    def _error_envelope(self, tool: str, err: Exception, feeder_id: str | None = None, standard_profile: str | None = None) -> dict[str, Any]:
        if isinstance(err, SimulationError):
            env = ToolEnvelope(
                ok=False,
                tool=tool,
                feeder_id=feeder_id,
                standard_profile=standard_profile,
                error_code=err.code,
                error_message=err.message,
                data=err.details,
            )
        else:
            env = ToolEnvelope(
                ok=False,
                tool=tool,
                feeder_id=feeder_id,
                standard_profile=standard_profile,
                error_code="VALIDATION_ERROR",
                error_message=str(err),
                data={},
            )
        return env.model_dump()

    # Tool 1: load_feeder
    def load_feeder(self, feeder_id: str = "cn_10kv_demo") -> dict[str, Any]:
        try:
            meta = self.engine.inspect_feeder(feeder_id)
            meta["available_standards"] = list_standard_profiles()
            return ToolEnvelope(
                ok=True,
                tool="load_feeder",
                feeder_id=meta["feeder"]["id"],
                standard_profile=meta["feeder"]["default_standard"],
                data=meta,
            ).model_dump()
        except Exception as exc:
            return self._error_envelope("load_feeder", exc, feeder_id=feeder_id)

    # Tool 2: run_power_flow
    def run_power_flow(
        self,
        feeder_id: str = "cn_10kv_demo",
        standard_profile: str = "cn_dlt2041_2025",
        load_scale: float = 1.0,
        modifications: list[dict[str, Any]] | None = None,
        label: str = "power_flow",
    ) -> dict[str, Any]:
        try:
            parsed_mods = [
                m if isinstance(m, DERModification) else DERModification(**m)
                for m in (modifications or [])
            ]
            snap = self.engine.run_power_flow(
                feeder_id=feeder_id,
                standard_profile=standard_profile,
                load_scale=load_scale,
                modifications=parsed_mods,
                label=label,
                save_snapshot=True,
            )
            warnings: list[str] = []
            if not snap.converged:
                warnings.append("潮流计算未收敛或发生电压崩溃，按安全护栏拒绝签发电压指标与承载力评级。")
            return ToolEnvelope(
                ok=snap.converged,
                tool="run_power_flow",
                run_id=snap.run_id,
                feeder_id=snap.feeder_id,
                standard_profile=snap.standard_profile,
                error_code=None if snap.converged else "NON_CONVERGED",
                error_message=None if snap.converged else "潮流计算未收敛或出现严重电压崩溃，请检查注入容量/负荷倍率。",
                warnings=warnings,
                data={
                    "run_id": snap.run_id,
                    "label": snap.label,
                    "converged": snap.converged,
                    "metrics": snap.metrics.model_dump(),
                    "compliance": snap.compliance.model_dump() if snap.compliance else None,
                    "assumptions": snap.assumptions,
                    "bus_count": len(snap.bus_voltages),
                },
            ).model_dump()
        except Exception as exc:
            return self._error_envelope("run_power_flow", exc, feeder_id=feeder_id, standard_profile=standard_profile)

    # Tool 3: evaluate_der_hosting
    def evaluate_der_hosting(
        self,
        feeder_id: str = "cn_10kv_demo",
        bus_name: str = "b8",
        der_type: str = "pv",
        target_kw: float | None = 2500.0,
        scan_max_kw: float | None = None,
        step_kw: float | None = None,
        phases: int = 3,
        node_phase: int | None = None,
        load_scale: float = 1.0,
        standard_profile: str = "cn_dlt2041_2025",
    ) -> dict[str, Any]:
        try:
            res = evaluate_der_hosting(
                engine=self.engine,
                feeder_id=feeder_id,
                bus_name=bus_name,
                der_type=der_type,
                target_kw=target_kw,
                scan_max_kw=scan_max_kw,
                step_kw=step_kw,
                phases=phases,
                node_phase=node_phase,
                load_scale=load_scale,
                standard_profile=standard_profile,
            )
            stored_result = deepcopy(res)
            with self._evidence_lock:
                for rid in (res["baseline_run_id"], res["primary_run_id"]):
                    self._hosting_results[rid] = stored_result
                self._last_hosting_run_id = res["primary_run_id"]
            primary_converged = bool(res["target_metrics"].get("converged", False))
            warnings = []
            if not primary_converged:
                warnings.append("目标容量工况潮流未收敛，已拦截签发并保留最大安全扫描上限。")
            return ToolEnvelope(
                ok=primary_converged,
                tool="evaluate_der_hosting",
                run_id=res["primary_run_id"],
                feeder_id=res["feeder_id"],
                standard_profile=res["standard_profile"],
                error_code=None if primary_converged else "NON_CONVERGED",
                error_message=None if primary_converged else f"目标接入容量 {target_kw} kW 导致潮流未收敛或崩溃。",
                warnings=warnings,
                data=res,
            ).model_dump()
        except Exception as exc:
            return self._error_envelope("evaluate_der_hosting", exc, feeder_id=feeder_id, standard_profile=standard_profile)

    # Tool 4: compare_mitigations
    def compare_mitigations(
        self,
        base_run_id: str,
        strategies: list[MitigationStrategy] | None = None,
        bess_kw: float | None = None,
    ) -> dict[str, Any]:
        try:
            res = compare_mitigations(
                engine=self.engine,
                base_run_id=base_run_id,
                strategies=strategies,
                bess_kw=bess_kw,
            )
            return ToolEnvelope(
                ok=True,
                tool="compare_mitigations",
                run_id=res["recommended_run_id"],
                feeder_id=res["feeder_id"],
                standard_profile=res["standard_profile"],
                warnings=res.get("warnings", []),
                data=res,
            ).model_dump()
        except Exception as exc:
            return self._error_envelope("compare_mitigations", exc)

    # Tool 5: plot_grid_diagnostics
    def plot_grid_diagnostics(
        self,
        run_ids: list[str] | None = None,
        plot_type: str = "voltage_profile",
    ) -> dict[str, Any]:
        try:
            hosting_result = None
            if plot_type == "hosting_curve":
                with self._evidence_lock:
                    requested_id = run_ids[0] if run_ids else self._last_hosting_run_id
                    hosting_result = self._hosting_results.get(requested_id) if requested_id else None
            res = plot_grid_diagnostics(
                engine=self.engine,
                run_ids=run_ids or [],
                plot_type=plot_type,
                output_dir=self.output_dir / "plots",
                hosting_result=hosting_result,
            )
            with self._evidence_lock:
                self._plot_sources[res["path"]] = frozenset(res["run_ids"])
            return ToolEnvelope(
                ok=True,
                tool="plot_grid_diagnostics",
                run_id=res.get("run_id") or res["run_ids"][0],
                feeder_id=res.get("feeder_id"),
                standard_profile=res.get("standard_profile"),
                data=res,
            ).model_dump()
        except Exception as exc:
            return self._error_envelope("plot_grid_diagnostics", exc)

    # Tool 6: generate_audit_report
    def generate_audit_report(
        self,
        run_ids: list[str],
        language: str = "zh",
        plot_paths: list[str] | None = None,
        save_file: bool = True,
        include_plots: bool = False,
    ) -> dict[str, Any]:
        try:
            if not run_ids:
                raise SimulationError(code="NO_SIMULATION_EVIDENCE", message="未提供仿真快照，拒绝签发报告。")
            snaps = [self.store.require(rid) for rid in run_ids]
            if language not in ("zh", "en"):
                raise SimulationError(code="INVALID_REPORT_LANGUAGE", message="language must be 'zh' or 'en'.")
            paths = []
            with self._evidence_lock:
                for value in plot_paths or []:
                    path = str(Path(value).resolve())
                    sources = self._plot_sources.get(path)
                    if not sources or not sources.issubset(run_ids) or not Path(path).is_file():
                        raise SimulationError(
                            code="INVALID_PLOT_EVIDENCE",
                            message="报告附图须由本会话生成，并对应报告中包含的快照。",
                        )
                    paths.append(path)
            if include_plots:
                groups: dict[tuple[str, str], list[str]] = {}
                for snap in snaps:
                    if snap.converged:
                        key = (snap.feeder_id, json.dumps(snapshot_standard(snap).raw, sort_keys=True, default=str))
                        groups.setdefault(key, []).append(snap.run_id)
                for group in groups.values():
                    plot = self.plot_grid_diagnostics(group)
                    if not plot["ok"]:
                        raise SimulationError(plot["error_code"], plot["error_message"], plot["data"])
                    paths.append(plot["data"]["path"])
            paths = list(dict.fromkeys(paths))
            save_path = None
            if save_file:
                tag = sha256("|".join([*run_ids, *paths]).encode("utf-8")).hexdigest()[:16]
                save_path = self.output_dir / "reports" / f"audit_{run_ids[0]}_{language}_{tag}.md"
            res = generate_audit_report(
                engine=self.engine,
                run_ids=run_ids,
                language=language,
                plot_paths=paths,
                save_path=save_path,
            )
            return ToolEnvelope(
                ok=True,
                tool="generate_audit_report",
                run_id=run_ids[0] if run_ids else None,
                feeder_id=res["feeder_id"],
                standard_profile=res["standard_profile"],
                data=res,
            ).model_dump()
        except Exception as exc:
            return self._error_envelope("generate_audit_report", exc)

    def get_standard_info(self, profile_id: str) -> dict[str, Any]:
        return load_standard_profile(profile_id).to_summary_dict()
