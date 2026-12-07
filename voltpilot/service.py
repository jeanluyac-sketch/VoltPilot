"""Unified VoltPilotService facade shared by MCP Server, Streamlit UI, Copilot, and AI Evals."""

from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from threading import RLock
from typing import Any

from voltpilot.economics import (
    compare_provinces_bess_economics,
    estimate_bess_economics,
    list_tariff_profiles,
    load_tariff_profile,
)
from voltpilot.engine import OpenDSSEngine, RunStore, SimulationError
from voltpilot.feeders.registry import (
    DSSSandboxError,
    LocalPathNotAllowedError,
    collect_local_dss_files,
    derive_feeder_id_from_path,
    get_feeder_spec,
    list_feeders,
    register_custom_feeder,
    unregister_custom_feeder,
)
from voltpilot.governance import compare_mitigations, evaluate_der_hosting, scan_feeder_hosting_map
from voltpilot.reporting import generate_audit_report
from voltpilot.review import diff_runs, review_proposal
from voltpilot.schemas import DERModification, MitigationObjective, MitigationStrategy, ToolEnvelope
from voltpilot.short_circuit import ShortCircuitStore, run_short_circuit_study
from voltpilot.standards import list_standard_profiles, load_standard_profile, snapshot_standard
from voltpilot.timeseries import QSTSStore, run_qsts_24h


_NEXT_ACTION_HINTS: dict[str, str] = {
    "INVALID_BUS": (
        "Call load_feeder(feeder_id=...) first to inspect verified bus names and phase counts, "
        "then retry with a valid bus name."
    ),
    "PHASE_MISMATCH": (
        "Inspect the bus's available phases via load_feeder(feeder_id=...) and either pass "
        "phases=1 with an existing node_phase or select a 3-phase bus."
    ),
    "NON_CONVERGED": (
        "Reduce target_kw or extreme load_scale, or call hosting_capacity(feeder_id=..., bus_name=...) "
        "to locate the maximum convergent boundary."
    ),
    "INVALID_RUN_ID": (
        "Call get_evidence(action='list') to inspect stored run_ids, or run run_power_flow / "
        "hosting_capacity first to create a verified snapshot."
    ),
    "NO_SIMULATION_EVIDENCE": (
        "Run at least one physics simulation (run_power_flow, hosting_capacity, or compare_mitigations) "
        "and pass its returned run_id(s)."
    ),
    "DSS_SANDBOX_VIOLATION": (
        "Remove forbidden OpenDSS shell/export directives or parent-directory ('..') references from "
        "the .dss script and retry."
    ),
    "LOCAL_PATH_NOT_ALLOWED": (
        "Start VoltPilot with --allow-dir <directory> (or set VOLTPILOT_ALLOW_DIRS) to authorize "
        "reading local .dss files from that folder, or pass master_dss_content inline."
    ),
    "OPTIONAL_DEPENDENCY_MISSING": (
        "Install optional plotting dependencies with: pip install \"voltpilot[plot]\""
    ),
    "INVALID_STANDARD_PROFILE": (
        "Read resource voltpilot://standards or pass one of: us_ansi_c84_1, cn_dlt2041_2025, cn_dlt2041_2019."
    ),
    "INVALID_TARIFF_PROFILE": (
        "Read resource voltpilot://tariffs or pass one of: zhejiang_10kv, guangdong_10kv, jiangsu_10kv, yunnan_10kv."
    ),
    "INVALID_PROVENANCE": (
        "Each param_provenance value must be one of: 'measured', 'assumed', or 'default'."
    ),
    "VALIDATION_ERROR": (
        "Check error_message for invalid argument names or ranges; call load_feeder() to inspect available feeders."
    ),
}


class VoltPilotService:
    """High-level deterministic facade implementing VoltPilot v0.5 tool contracts."""

    def __init__(
        self,
        output_dir: Path | None = None,
        *,
        persist_ledger: bool = True,
        allowed_dirs: list[Path] | tuple[Path, ...] | None = None,
    ) -> None:
        self.output_dir = (output_dir or Path("outputs")).resolve()
        self.allowed_dirs: tuple[Path, ...] = tuple(Path(d).expanduser().resolve() for d in (allowed_dirs or ()))
        ledger_dir = self.output_dir / "ledger" if persist_ledger else None
        self.store = RunStore(persist_path=ledger_dir / "voltpilot_runs.sqlite" if ledger_dir else None)
        self.qsts_store = QSTSStore(persist_path=ledger_dir / "voltpilot_qsts.sqlite" if ledger_dir else None)
        self.sc_store = ShortCircuitStore()
        self.engine = OpenDSSEngine(store=self.store)
        self._evidence_lock = RLock()
        self._hosting_results: dict[str, dict[str, Any]] = {}
        self._last_hosting_run_id: str | None = None
        self._last_qsts_id: str | None = None
        self._plot_sources: dict[str, frozenset[str]] = {}

    def _error_envelope(
        self,
        tool: str,
        err: Exception,
        feeder_id: str | None = None,
        standard_profile: str | None = None,
    ) -> dict[str, Any]:
        if isinstance(err, SimulationError):
            code = err.code
            env = ToolEnvelope(
                ok=False,
                tool=tool,
                feeder_id=feeder_id,
                standard_profile=standard_profile,
                error_code=code,
                error_message=err.message,
                next_action=_NEXT_ACTION_HINTS.get(code),
                data=err.details,
            )
        elif isinstance(err, LocalPathNotAllowedError):
            code = "LOCAL_PATH_NOT_ALLOWED"
            env = ToolEnvelope(
                ok=False,
                tool=tool,
                feeder_id=feeder_id,
                standard_profile=standard_profile,
                error_code=code,
                error_message=str(err),
                next_action=_NEXT_ACTION_HINTS[code],
                data={},
            )
        elif isinstance(err, DSSSandboxError):
            code = "DSS_SANDBOX_VIOLATION"
            env = ToolEnvelope(
                ok=False,
                tool=tool,
                feeder_id=feeder_id,
                standard_profile=standard_profile,
                error_code=code,
                error_message=str(err),
                next_action=_NEXT_ACTION_HINTS[code],
                data={},
            )
        else:
            code = "VALIDATION_ERROR"
            env = ToolEnvelope(
                ok=False,
                tool=tool,
                feeder_id=feeder_id,
                standard_profile=standard_profile,
                error_code=code,
                error_message=str(err),
                next_action=_NEXT_ACTION_HINTS[code],
                data={},
            )
        return env.model_dump()

    def list_feeders_catalog(self) -> dict[str, Any]:
        """Return metadata for all built-in and custom feeders plus available standards."""
        feeders = [get_feeder_spec(fid).to_dict() for fid in list_feeders()]
        return ToolEnvelope(
            ok=True,
            tool="load_feeder",
            data={
                "feeders": feeders,
                "available_standards": list_standard_profiles(),
                "local_dss_allowed_dirs": [str(d) for d in self.allowed_dirs],
            },
        ).model_dump()

    def get_feeder_default_standard(self, feeder_id: str, fallback: str = "us_ansi_c84_1") -> str:
        try:
            return get_feeder_spec(feeder_id).default_standard
        except Exception:
            return fallback

    def load_local_feeder(
        self,
        dss_path: str,
        *,
        feeder_id: str | None = None,
        name: str | None = None,
        nominal_kv: float = 12.47,
        frequency_hz: float = 60.0,
        substation_rated_kva: float = 5000.0,
        default_standard: str = "us_ansi_c84_1",
    ) -> dict[str, Any]:
        """Load, sandbox-validate, register, and solve a local `.dss` feeder inside allowed_dirs."""
        try:
            master, master_content, extra_files = collect_local_dss_files(dss_path, self.allowed_dirs)
            fid = (feeder_id or derive_feeder_id_from_path(master)).strip().lower()
            res = self.register_custom_feeder(
                feeder_id=fid,
                master_dss_content=master_content,
                name=name or f"Local Feeder ({master.name})",
                nominal_kv=nominal_kv,
                frequency_hz=frequency_hz,
                substation_rated_kva=substation_rated_kva,
                default_standard=default_standard,
                extra_files=extra_files,
            )
            if res["ok"]:
                res["tool"] = "load_feeder"
                res["data"]["source_path"] = str(master)
                res["data"]["companion_files"] = sorted(extra_files.keys())
            return res
        except Exception as exc:
            return self._error_envelope("load_feeder", exc, feeder_id=feeder_id, standard_profile=default_standard)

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
        param_provenance: dict[str, str] | None = None,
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
                param_provenance=param_provenance,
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
                next_action=None if snap.converged else _NEXT_ACTION_HINTS["NON_CONVERGED"],
                warnings=warnings,
                data={
                    "run_id": snap.run_id,
                    "label": snap.label,
                    "feeder_sha256": snap.feeder_sha256,
                    "param_provenance": snap.param_provenance,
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
        param_provenance: dict[str, str] | None = None,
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
                param_provenance=param_provenance,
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
                next_action=None if primary_converged else _NEXT_ACTION_HINTS["NON_CONVERGED"],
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
        include_hybrid: bool = False,
        capex_cny_per_wh: float = 1.0,
        objective: MitigationObjective = "lowest_loss",
    ) -> dict[str, Any]:
        try:
            res = compare_mitigations(
                engine=self.engine,
                base_run_id=base_run_id,
                strategies=strategies,
                bess_kw=bess_kw,
                include_hybrid=include_hybrid,
                capex_cny_per_wh=capex_cny_per_wh,
                objective=objective,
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
        qsts_id: str | None = None,
    ) -> dict[str, Any]:
        try:
            try:
                from voltpilot.plotting import plot_grid_diagnostics as _render_plot
            except ImportError as exc:
                raise SimulationError(
                    code="OPTIONAL_DEPENDENCY_MISSING",
                    message=(
                        "Diagnostic plotting requires optional plotting packages (matplotlib/plotly). "
                        'Install them with: pip install "voltpilot[plot]"'
                    ),
                ) from exc

            hosting_result = None
            qsts_record = None
            if plot_type == "hosting_curve":
                with self._evidence_lock:
                    requested_id = run_ids[0] if run_ids else self._last_hosting_run_id
                    hosting_result = self._hosting_results.get(requested_id) if requested_id else None
            elif plot_type == "qsts_24h":
                with self._evidence_lock:
                    target_qid = qsts_id or self._last_qsts_id
                qsts_record = self.qsts_store.require(target_qid) if target_qid else None

            res = _render_plot(
                engine=self.engine,
                run_ids=run_ids or [],
                plot_type=plot_type,
                output_dir=self.output_dir / "plots",
                hosting_result=hosting_result,
                qsts_record=qsts_record,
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
        export_html: bool = False,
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
                export_html=export_html,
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

    # Tool 7: run_qsts_24h (v0.2)
    def run_qsts_24h(
        self,
        feeder_id: str = "cn_10kv_demo",
        standard_profile: str = "cn_dlt2041_2025",
        load_profile: str = "cn_mixed_typical",
        pv_bus: str | None = None,
        pv_kw: float = 0.0,
        pv_profile: str = "clear_sky",
        ev_bus: str | None = None,
        ev_kw: float = 0.0,
        ev_profile: str = "commuter_evening",
        bess_bus: str | None = None,
        bess_kw: float = 0.0,
        bess_kwh: float | None = None,
        pv_volt_var_ratio: float = 0.0,
    ) -> dict[str, Any]:
        try:
            rec = run_qsts_24h(
                engine=self.engine,
                qsts_store=self.qsts_store,
                feeder_id=feeder_id,
                standard_profile=standard_profile,
                load_profile=load_profile,
                pv_bus=pv_bus,
                pv_kw=pv_kw,
                pv_profile=pv_profile,
                ev_bus=ev_bus,
                ev_kw=ev_kw,
                ev_profile=ev_profile,
                bess_bus=bess_bus,
                bess_kw=bess_kw,
                bess_kwh=bess_kwh,
                pv_volt_var_ratio=pv_volt_var_ratio,
            )
            with self._evidence_lock:
                self._last_qsts_id = rec["qsts_id"]
            non_conv = rec["summary"]["non_converged_hours_count"]
            warnings = (
                [f"24 小时仿真中共有 {non_conv} 个时段未收敛，最严峻时段已拦截签发。"]
                if non_conv > 0
                else []
            )
            return ToolEnvelope(
                ok=non_conv == 0,
                tool="run_qsts_24h",
                run_id=rec["worst_hour_run_id"],
                feeder_id=rec["feeder_id"],
                standard_profile=rec["standard_profile"],
                error_code=None if non_conv == 0 else "PARTIAL_NON_CONVERGED",
                error_message=None if non_conv == 0 else f"24 小时仿真中有 {non_conv} 个时段未收敛。",
                warnings=warnings,
                data=rec,
            ).model_dump()
        except Exception as exc:
            return self._error_envelope("run_qsts_24h", exc, feeder_id=feeder_id, standard_profile=standard_profile)

    # Tool 8: register_custom_feeder (v0.2)
    def register_custom_feeder(
        self,
        feeder_id: str,
        master_dss_content: str,
        name: str | None = None,
        nominal_kv: float = 10.0,
        frequency_hz: float = 50.0,
        substation_rated_kva: float = 5000.0,
        default_standard: str = "cn_dlt2041_2025",
        extra_files: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        registered_id: str | None = None
        try:
            spec = register_custom_feeder(
                feeder_id=feeder_id,
                master_dss_content=master_dss_content,
                staging_root=self.output_dir / "custom_feeders",
                name=name,
                nominal_kv=nominal_kv,
                frequency_hz=frequency_hz,
                substation_rated_kva=substation_rated_kva,
                default_standard=default_standard,
                extra_files=extra_files,
            )
            registered_id = spec.id
            # Immediately compile & solve via OpenDSS to guarantee the uploaded circuit is valid
            meta = self.engine.inspect_feeder(spec.id)
            pf = self.engine.run_power_flow(
                feeder_id=spec.id,
                standard_profile=default_standard,
                label=f"custom_verify_{spec.id}",
                save_snapshot=True,
            )
            if not pf.converged:
                unregister_custom_feeder(spec.id)
                raise SimulationError(
                    code="CUSTOM_FEEDER_NON_CONVERGED",
                    message=f"自定义馈线 '{spec.id}' 编译通过但初始潮流未收敛，已拒绝注册。",
                )
            return ToolEnvelope(
                ok=True,
                tool="register_custom_feeder",
                run_id=pf.run_id,
                feeder_id=spec.id,
                standard_profile=default_standard,
                data={
                    "feeder": spec.to_dict(),
                    "bus_count": meta["bus_count"],
                    "line_count": meta["line_count"],
                    "baseline_nominal_load_kw": meta["baseline_nominal_load_kw"],
                    "baseline_grade": pf.compliance.grade if pf.compliance else "UNKNOWN",
                    "all_bus_names": meta["all_bus_names"],
                },
            ).model_dump()
        except Exception as exc:
            if registered_id is not None:
                unregister_custom_feeder(registered_id)
            return self._error_envelope("register_custom_feeder", exc, feeder_id=feeder_id, standard_profile=default_standard)

    # Tool 9: estimate_bess_economics (v0.2 + v0.4 QSTS coupled dual valuation)
    def estimate_bess_economics(
        self,
        bess_kw: float,
        bess_kwh: float | None = None,
        tariff_profile: str = "zhejiang_10kv",
        cycles_per_day: int | None = None,
        capex_cny_per_wh: float = 1.0,
        demand_shave_kw: float = 0.0,
        compare_all_provinces: bool = False,
        qsts_id: str | None = None,
    ) -> dict[str, Any]:
        try:
            qsts_record = self.qsts_store.require(qsts_id) if qsts_id else None
            est = estimate_bess_economics(
                bess_kw=bess_kw,
                bess_kwh=bess_kwh,
                tariff_profile=tariff_profile,
                cycles_per_day=cycles_per_day,
                capex_cny_per_wh=capex_cny_per_wh,
                demand_shave_kw=demand_shave_kw,
                qsts_record=qsts_record,
            )
            data = dict(est)
            if compare_all_provinces:
                data["province_comparison"] = compare_provinces_bess_economics(
                    bess_kw=bess_kw,
                    bess_kwh=bess_kwh,
                    capex_cny_per_wh=capex_cny_per_wh,
                    demand_shave_kw=demand_shave_kw,
                )
            return ToolEnvelope(
                ok=True,
                tool="estimate_bess_economics",
                data=data,
            ).model_dump()
        except Exception as exc:
            return self._error_envelope("estimate_bess_economics", exc)

    # Tool 10: run_short_circuit (v0.3)
    def run_short_circuit(
        self,
        feeder_id: str = "cn_10kv_demo",
        target_bus: str | None = None,
        modifications: list[dict[str, Any]] | None = None,
        breaker_rating_ka: float = 20.0,
        inverter_fault_factor: float = 1.2,
        standard_profile: str = "cn_dlt2041_2025",
    ) -> dict[str, Any]:
        try:
            parsed_mods = [
                m if isinstance(m, DERModification) else DERModification(**m)
                for m in (modifications or [])
            ]
            rec = run_short_circuit_study(
                engine=self.engine,
                sc_store=self.sc_store,
                feeder_id=feeder_id,
                target_bus=target_bus,
                modifications=parsed_mods,
                breaker_rating_ka=breaker_rating_ka,
                inverter_fault_factor=inverter_fault_factor,
                standard_profile=standard_profile,
            )
            return ToolEnvelope(
                ok=True,
                tool="run_short_circuit",
                run_id=rec["run_id"],
                feeder_id=rec["feeder_id"],
                standard_profile=rec["standard_profile"],
                warnings=rec.get("warnings", []),
                data=rec,
            ).model_dump()
        except Exception as exc:
            return self._error_envelope("run_short_circuit", exc, feeder_id=feeder_id, standard_profile=standard_profile)

    # Tool 11: scan_feeder_hosting_map (v0.3)
    def scan_feeder_hosting_map(
        self,
        feeder_id: str = "cn_10kv_demo",
        der_type: str = "pv",
        load_scale: float = 0.7,
        standard_profile: str = "cn_dlt2041_2025",
        buses: list[str] | None = None,
        max_buses: int = 12,
        tol_kw: float = 5.0,
    ) -> dict[str, Any]:
        try:
            res = scan_feeder_hosting_map(
                engine=self.engine,
                feeder_id=feeder_id,
                der_type=der_type,
                load_scale=load_scale,
                standard_profile=standard_profile,
                buses=buses,
                max_buses=max_buses,
                tol_kw=tol_kw,
            )
            return ToolEnvelope(
                ok=True,
                tool="scan_feeder_hosting_map",
                run_id=res["baseline_run_id"],
                feeder_id=res["feeder_id"],
                standard_profile=res["standard_profile"],
                data=res,
            ).model_dump()
        except Exception as exc:
            return self._error_envelope("scan_feeder_hosting_map", exc, feeder_id=feeder_id, standard_profile=standard_profile)

    # Tool 12: review_proposal (v0.4 cross-regime falsification & Reviewer Card)
    def review_proposal(
        self,
        run_id: str,
        load_scale_min: float = 0.4,
        load_scale_max: float = 1.4,
        evening_load_scale: float = 1.3,
        check_qsts_soc: bool = True,
        check_short_circuit: bool = True,
        breaker_rating_ka: float = 20.0,
    ) -> dict[str, Any]:
        try:
            res = review_proposal(
                engine=self.engine,
                qsts_store=self.qsts_store,
                sc_store=self.sc_store,
                run_id=run_id,
                load_scale_min=load_scale_min,
                load_scale_max=load_scale_max,
                evening_load_scale=evening_load_scale,
                check_qsts_soc=check_qsts_soc,
                check_short_circuit=check_short_circuit,
                breaker_rating_ka=breaker_rating_ka,
            )
            return ToolEnvelope(
                ok=True,
                tool="review_proposal",
                run_id=res["reviewed_run_id"],
                feeder_id=res["feeder_id"],
                standard_profile=res["standard_profile"],
                warnings=[f["detail"] for f in res["flip_conditions"]],
                data=res,
            ).model_dump()
        except Exception as exc:
            return self._error_envelope("review_proposal", exc)

    # Tool 13: diff_runs (v0.4 reproducible snapshot version diff)
    def diff_runs(self, run_id_a: str, run_id_b: str) -> dict[str, Any]:
        try:
            res = diff_runs(engine=self.engine, run_id_a=run_id_a, run_id_b=run_id_b)
            return ToolEnvelope(
                ok=True,
                tool="diff_runs",
                run_id=run_id_b,
                feeder_id=res["feeder_id_b"] if res["feeder_id_a"] == res["feeder_id_b"] else None,
                data=res,
            ).model_dump()
        except Exception as exc:
            return self._error_envelope("diff_runs", exc)

    def export_evidence_bundle(self, run_ids: list[str]) -> dict[str, Any]:
        try:
            if not run_ids:
                raise SimulationError(code="NO_SIMULATION_EVIDENCE", message="Provide at least one run_id to export.")
            bundle = self.store.export_bundle(run_ids)
            return ToolEnvelope(ok=True, tool="export_evidence_bundle", run_id=run_ids[0], data=bundle).model_dump()
        except Exception as exc:
            return self._error_envelope("export_evidence_bundle", exc)

    def import_evidence_bundle(self, bundle: dict[str, Any]) -> dict[str, Any]:
        try:
            res = self.store.import_bundle(bundle)
            return ToolEnvelope(ok=True, tool="import_evidence_bundle", data=res).model_dump()
        except Exception as exc:
            return self._error_envelope("import_evidence_bundle", exc)

    def get_evidence(
        self,
        action: str = "list",
        run_ids: list[str] | None = None,
        language: str = "en",
        export_html: bool = False,
        include_plots: bool = False,
    ) -> dict[str, Any]:
        """Inspect the SQLite evidence ledger, generate an audit report, or export a SHA-256 bundle."""
        try:
            act = action.strip().lower()
            if act == "list":
                snaps = self.store.list_snapshots()
                rows = [
                    {
                        "run_id": s.run_id,
                        "timestamp_utc": s.timestamp_utc,
                        "feeder_id": s.feeder_id,
                        "feeder_sha256": s.feeder_sha256,
                        "standard_profile": s.standard_profile,
                        "label": s.label,
                        "load_scale": s.load_scale,
                        "converged": s.converged,
                        "grade": s.compliance.grade if s.compliance else "UNKNOWN",
                        "v_min_pu": s.metrics.v_min_pu,
                        "v_max_pu": s.metrics.v_max_pu,
                        "losses_kw": s.metrics.losses_kw,
                    }
                    for s in snaps
                ]
                return ToolEnvelope(
                    ok=True,
                    tool="get_evidence",
                    data={
                        "action": "list",
                        "count": len(rows),
                        "persist_path": str(self.store.persist_path) if self.store.persist_path else None,
                        "snapshots": rows,
                        "qsts_ids": self.qsts_store.list_ids(),
                    },
                ).model_dump()

            if act == "inspect":
                if not run_ids:
                    raise SimulationError(
                        code="NO_SIMULATION_EVIDENCE",
                        message="Provide run_ids=[...] to inspect stored snapshots.",
                    )
                snaps = [self.store.require(rid) for rid in run_ids]
                return ToolEnvelope(
                    ok=True,
                    tool="get_evidence",
                    run_id=snaps[0].run_id,
                    feeder_id=snaps[0].feeder_id,
                    standard_profile=snaps[0].standard_profile,
                    data={
                        "action": "inspect",
                        "snapshots": [
                            {
                                "run_id": s.run_id,
                                "timestamp_utc": s.timestamp_utc,
                                "feeder_id": s.feeder_id,
                                "feeder_sha256": s.feeder_sha256,
                                "standard_profile": s.standard_profile,
                                "label": s.label,
                                "load_scale": s.load_scale,
                                "modifications": [m.model_dump() for m in s.modifications],
                                "mitigation_applied": s.mitigation_applied,
                                "mitigation_params": s.mitigation_params,
                                "param_provenance": s.param_provenance,
                                "converged": s.converged,
                                "metrics": s.metrics.model_dump(),
                                "compliance": s.compliance.model_dump() if s.compliance else None,
                                "assumptions": s.assumptions,
                            }
                            for s in snaps
                        ],
                    },
                ).model_dump()

            if act == "report":
                res = self.generate_audit_report(
                    run_ids=run_ids or [],
                    language=language,
                    include_plots=include_plots,
                    export_html=export_html,
                )
                res["tool"] = "get_evidence"
                return res

            if act == "export_bundle":
                res = self.export_evidence_bundle(run_ids or [])
                res["tool"] = "get_evidence"
                return res

            raise SimulationError(
                code="VALIDATION_ERROR",
                message=f"Unsupported action '{action}'. Use one of: list, inspect, report, export_bundle.",
            )
        except Exception as exc:
            return self._error_envelope("get_evidence", exc)

    def get_standard_info(self, profile_id: str) -> dict[str, Any]:
        return load_standard_profile(profile_id).to_summary_dict()

    def get_tariff_info(self, tariff_id: str) -> dict[str, Any]:
        return load_tariff_profile(tariff_id)

    def list_tariffs(self) -> list[str]:
        return list_tariff_profiles()
