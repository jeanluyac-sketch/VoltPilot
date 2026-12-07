"""Standard Model Context Protocol (MCP) server exposing VoltPilot's deterministic OpenDSS tools.

Default v0.5 server exposes 9 focused, global-first power-grid tools:
  1. load_feeder          - List/inspect built-in IEEE/CN feeders or load a sandboxed local/inline .dss model
  2. run_power_flow       - Snapshot AC power flow with immutable run_id evidence & compliance grading
  3. hosting_capacity     - Exact binary-search hosting capacity at one bus or feeder-wide bus ranking
  4. short_circuit        - OpenDSS FaultStudy 3-phase/1-phase fault current, breaker margin, and SCR
  5. run_timeseries       - 24-hour QSTS simulation with PV/EV/BESS dispatch and SOC conservation
  6. compare_mitigations  - Multi-objective governance comparison (CAPEX, loss, reverse loading, balanced)
  7. review_proposal      - Cross-regime falsification (evening peak PV=0, light load, bisection, SOC, SCR)
  8. diff_runs            - Reproducible diff between two run_id snapshots
  9. get_evidence         - Inspect SQLite ledger, generate audit reports, or export SHA-256 bundles

Optional flags / environment variables:
  --cn / VOLTPILOT_ENABLE_CN=1         Register China provincial 10 kV BESS economics tool & tariffs resource
  --legacy-tools / VOLTPILOT_LEGACY_TOOLS=1  Also register v0.4 legacy alias tool names
  --allow-dir PATH / VOLTPILOT_ALLOW_DIRS    Authorize loading local .dss models from specific folder(s)
  --standard PROFILE / VOLTPILOT_STANDARD    Override fallback compliance standard (default: us_ansi_c84_1)
  --check                                    Run a 1-second OpenDSS self-test and exit
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
from pathlib import Path
import platform
import sys
from typing import Any

try:
    # mcp >= 2.0 renamed FastMCP to MCPServer
    from mcp.server.mcpserver import MCPServer as _MCPServer
except ImportError:  # pragma: no cover - fallback for mcp 1.x
    from mcp.server.fastmcp import FastMCP as _MCPServer  # type: ignore[no-redef]

from voltpilot import __version__
from voltpilot.feeders.registry import get_feeder_spec, list_feeders
from voltpilot.service import VoltPilotService
from voltpilot.standards import list_standard_profiles


_MCP_INSTRUCTIONS = (
    "VoltPilot is a physics-grounded OpenDSS distribution grid MCP server (zero commercial license). "
    "CRITICAL RULE (No Simulation, No Issuance): Never guess or fabricate bus voltages, power losses, "
    "hosting capacities, short-circuit currents, or compliance grades. Always run VoltPilot tools first, "
    "cite the verified run_id returned by each simulation, and run review_proposal before recommending "
    "any single-snapshot mitigation scheme. If a tool returns ok=false, follow its next_action guidance "
    "or honestly abstain without inventing numbers."
)


def _env_truthy(name: str) -> bool:
    return os.getenv(name, "").strip().lower() in {"1", "true", "yes", "on"}


def _parse_env_dirs(name: str = "VOLTPILOT_ALLOW_DIRS") -> list[Path]:
    raw = os.getenv(name, "").strip()
    if not raw:
        return []
    return [Path(p.strip()) for p in raw.split(os.pathsep) if p.strip()]


def _default_output_dir() -> Path:
    env_dir = os.getenv("VOLTPILOT_OUTPUT_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    return (Path.home() / ".voltpilot").resolve()


def build_mcp_server(
    *,
    service: VoltPilotService | None = None,
    default_standard: str | None = None,
    include_cn: bool = False,
    include_legacy_tools: bool = False,
    allowed_dirs: list[Path] | tuple[Path, ...] | None = None,
    output_dir: Path | None = None,
    persist_ledger: bool = True,
) -> tuple[Any, VoltPilotService]:
    """Construct a configured VoltPilot MCP server instance and its backing service."""
    svc = service or VoltPilotService(
        output_dir=output_dir or _default_output_dir(),
        persist_ledger=persist_ledger,
        allowed_dirs=allowed_dirs,
    )
    fallback_std = default_standard or ("cn_dlt2041_2025" if include_cn else "us_ansi_c84_1")

    def _resolve_standard(feeder_id: str, requested: str | None) -> str:
        if requested:
            return requested
        if default_standard:
            return default_standard
        return svc.get_feeder_default_standard(feeder_id, fallback=fallback_std)

    server = _MCPServer("VoltPilot", instructions=_MCP_INSTRUCTIONS)

    # ---- Resources ----
    @server.resource("voltpilot://standards")
    def list_standards_resource() -> str:
        """List all available grid compliance standard profiles (US ANSI C84.1, CN DL/T 2041-2025/2019)."""
        profiles = [svc.get_standard_info(pid) for pid in list_standard_profiles()]
        return json.dumps(profiles, ensure_ascii=False, indent=2)

    @server.resource("voltpilot://feeders")
    def list_feeders_resource() -> str:
        """List all built-in IEEE/CN feeders and registered custom feeders."""
        feeders = [get_feeder_spec(fid).to_dict() for fid in list_feeders()]
        return json.dumps(feeders, ensure_ascii=False, indent=2)

    if include_cn or include_legacy_tools:

        @server.resource("voltpilot://tariffs")
        def list_tariffs_resource() -> str:
            """List all available Chinese provincial 10 kV C&I two-part TOU tariff templates."""
            tariffs = [svc.get_tariff_info(tid) for tid in svc.list_tariffs()]
            return json.dumps(tariffs, ensure_ascii=False, indent=2)

    # ---- Core Tool 1: load_feeder ----
    @server.tool()
    def load_feeder(
        feeder_id: str | None = None,
        dss_path: str | None = None,
        master_dss_content: str | None = None,
        name: str | None = None,
        nominal_kv: float = 12.47,
        frequency_hz: float = 60.0,
        substation_rated_kva: float = 5000.0,
        default_standard: str | None = None,
        extra_files: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """List built-in feeders, inspect a feeder's verified bus catalog, or load a custom OpenDSS `.dss` model.

        Usage modes:
        - Call with no arguments (or feeder_id='list') to list all available feeders (ieee13, ieee34, ieee123, cn_10kv_demo) and standards.
        - Pass feeder_id (e.g. 'ieee34') to inspect verified bus names, base kV, regulators, and recommended DER buses.
        - Pass dss_path to load a local `.dss` model (requires server launch with --allow-dir <folder>).
        - Pass feeder_id + master_dss_content to sandbox-validate, compile, and register an inline `.dss` circuit.
        """
        std = default_standard or fallback_std
        if dss_path:
            return svc.load_local_feeder(
                dss_path=dss_path,
                feeder_id=feeder_id,
                name=name,
                nominal_kv=nominal_kv,
                frequency_hz=frequency_hz,
                substation_rated_kva=substation_rated_kva,
                default_standard=std,
            )
        if master_dss_content is not None:
            if not feeder_id:
                return {
                    "ok": False,
                    "tool": "load_feeder",
                    "error_code": "VALIDATION_ERROR",
                    "error_message": "Provide feeder_id (3-40 alphanumeric chars) when registering inline master_dss_content.",
                    "next_action": "Retry load_feeder(feeder_id='my_feeder', master_dss_content='...').",
                    "warnings": [],
                    "data": {},
                }
            res = svc.register_custom_feeder(
                feeder_id=feeder_id,
                master_dss_content=master_dss_content,
                name=name,
                nominal_kv=nominal_kv,
                frequency_hz=frequency_hz,
                substation_rated_kva=substation_rated_kva,
                default_standard=std,
                extra_files=extra_files,
            )
            res["tool"] = "load_feeder"
            return res
        if not feeder_id or feeder_id.strip().lower() == "list":
            return svc.list_feeders_catalog()
        return svc.load_feeder(feeder_id=feeder_id)

    # ---- Core Tool 2: run_power_flow ----
    @server.tool()
    def run_power_flow(
        feeder_id: str = "ieee34",
        standard_profile: str | None = None,
        load_scale: float = 1.0,
        modifications: list[dict[str, Any]] | None = None,
        label: str = "power_flow",
        param_provenance: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """Run a deterministic OpenDSS snapshot AC power flow and evaluate grid compliance.

        Returns an immutable run_id snapshot, feeder SHA-256 hash, convergence status, bus voltage
        extremes, losses, line/transformer loading, and Red/Yellow/Green compliance grading.
        """
        return svc.run_power_flow(
            feeder_id=feeder_id,
            standard_profile=_resolve_standard(feeder_id, standard_profile),
            load_scale=load_scale,
            modifications=modifications,
            label=label,
            param_provenance=param_provenance,
        )

    # ---- Core Tool 3: hosting_capacity ----
    @server.tool()
    def hosting_capacity(
        feeder_id: str = "ieee34",
        bus_name: str | None = None,
        der_type: str = "pv",
        target_kw: float | None = None,
        scan_max_kw: float | None = None,
        step_kw: float | None = None,
        phases: int = 3,
        node_phase: int | None = None,
        load_scale: float = 0.7,
        standard_profile: str | None = None,
        buses: list[str] | None = None,
        max_buses: int = 12,
        tol_kw: float = 5.0,
        param_provenance: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """Compute deterministic DER (PV or EV) hosting capacity via binary-search OpenDSS power flow.

        - When `bus_name` is provided: runs coarse sweep + 1 kW binary-search refinement at that bus
          (and evaluates `target_kw` if given), returning exact max_green_kw, max_yellow_flexible_kw,
          and an immutable primary run_id.
        - When `bus_name` is omitted: scans 3-phase buses across the feeder and ranks them from
          strongest to weakest hosting capacity.
        """
        std = _resolve_standard(feeder_id, standard_profile)
        if bus_name:
            res = svc.evaluate_der_hosting(
                feeder_id=feeder_id,
                bus_name=bus_name,
                der_type=der_type,
                target_kw=target_kw,
                scan_max_kw=scan_max_kw,
                step_kw=step_kw,
                phases=phases,
                node_phase=node_phase,
                load_scale=load_scale,
                standard_profile=std,
                param_provenance=param_provenance,
            )
            res["tool"] = "hosting_capacity"
            return res
        res = svc.scan_feeder_hosting_map(
            feeder_id=feeder_id,
            der_type=der_type,
            load_scale=load_scale,
            standard_profile=std,
            buses=buses,
            max_buses=max_buses,
            tol_kw=tol_kw,
        )
        res["tool"] = "hosting_capacity"
        return res

    # ---- Core Tool 4: short_circuit ----
    @server.tool()
    def short_circuit(
        feeder_id: str = "ieee34",
        target_bus: str | None = None,
        modifications: list[dict[str, Any]] | None = None,
        breaker_rating_ka: float = 20.0,
        inverter_fault_factor: float = 1.2,
        standard_profile: str | None = None,
    ) -> dict[str, Any]:
        """Run deterministic OpenDSS FaultStudy short-circuit current, breaker margin, and SCR screening.

        Models inverter-based DER fault contribution conservatively via k_ibdg (default 1.2x rated current).
        """
        res = svc.run_short_circuit(
            feeder_id=feeder_id,
            target_bus=target_bus,
            modifications=modifications,
            breaker_rating_ka=breaker_rating_ka,
            inverter_fault_factor=inverter_fault_factor,
            standard_profile=_resolve_standard(feeder_id, standard_profile),
        )
        res["tool"] = "short_circuit"
        return res

    # ---- Core Tool 5: run_timeseries ----
    @server.tool()
    def run_timeseries(
        feeder_id: str = "ieee34",
        standard_profile: str | None = None,
        load_profile: str = "cn_mixed_typical",
        pv_bus: str | None = None,
        pv_kw: float = 1500.0,
        pv_profile: str = "clear_sky",
        ev_bus: str | None = None,
        ev_kw: float = 0.0,
        ev_profile: str = "commuter_evening",
        bess_bus: str | None = None,
        bess_kw: float = 0.0,
        bess_kwh: float | None = None,
        pv_volt_var_ratio: float = 0.0,
    ) -> dict[str, Any]:
        """Run deterministic 24-hour Quasi-Static Time-Series (QSTS) OpenDSS simulation (00:00-23:00).

        Models hourly load, PV irradiance, EV charging, and SOC-conserving BESS dispatch. Returns
        qsts_id, worst_hour_run_id, hourly voltage/SOC traces, and Red/Yellow/Green hour counts.
        """
        res = svc.run_qsts_24h(
            feeder_id=feeder_id,
            standard_profile=_resolve_standard(feeder_id, standard_profile),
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
        res["tool"] = "run_timeseries"
        return res

    # ---- Core Tool 6: compare_mitigations ----
    @server.tool()
    def compare_mitigations(
        base_run_id: str,
        strategies: list[str] | None = None,
        bess_kw: float | None = None,
        include_hybrid: bool = False,
        capex_cny_per_wh: float = 1.0,
        objective: str = "balanced",
    ) -> dict[str, Any]:
        """Run multi-objective What-If governance comparison on an existing run_id snapshot.

        Compares oltc_tap, volt_var, bess_shaving (and optional hybrid_min_bess), returning
        rankings_by_objective (lowest_capex, lowest_loss, lowest_reverse_loading, balanced),
        stakeholder conflict flags, and scheme-specific missing_evidence checklists.
        """
        return svc.compare_mitigations(
            base_run_id=base_run_id,
            strategies=strategies,  # type: ignore[arg-type]
            bess_kw=bess_kw,
            include_hybrid=include_hybrid,
            capex_cny_per_wh=capex_cny_per_wh,
            objective=objective,  # type: ignore[arg-type]
        )

    # ---- Core Tool 7: review_proposal (Flagship) ----
    @server.tool()
    def review_proposal(
        run_id: str,
        load_scale_min: float = 0.4,
        load_scale_max: float = 1.4,
        evening_load_scale: float = 1.3,
        check_qsts_soc: bool = True,
        check_short_circuit: bool = True,
        breaker_rating_ka: float = 20.0,
    ) -> dict[str, Any]:
        """Falsify a single-snapshot grid proposal across adversarial operating regimes and return a 4-part Reviewer Card.

        Automatically stress-tests post-sunset evening heavy load (PV=0, catching OLTC undervoltage),
        extreme light load, bisected load_scale flip boundaries, 24h QSTS battery SOC saturation,
        and short-circuit SCR — saving each counter-check under its own verifiable run_id.
        """
        return svc.review_proposal(
            run_id=run_id,
            load_scale_min=load_scale_min,
            load_scale_max=load_scale_max,
            evening_load_scale=evening_load_scale,
            check_qsts_soc=check_qsts_soc,
            check_short_circuit=check_short_circuit,
            breaker_rating_ka=breaker_rating_ka,
        )

    # ---- Core Tool 8: diff_runs ----
    @server.tool()
    def diff_runs(run_id_a: str, run_id_b: str) -> dict[str, Any]:
        """Compare two persisted or in-memory RunSnapshots and pinpoint input changes behind grade/metric shifts."""
        return svc.diff_runs(run_id_a=run_id_a, run_id_b=run_id_b)

    # ---- Core Tool 9: get_evidence ----
    @server.tool()
    def get_evidence(
        action: str = "list",
        run_ids: list[str] | None = None,
        language: str = "en",
        export_html: bool = False,
        include_plots: bool = False,
    ) -> dict[str, Any]:
        """Inspect the SQLite evidence ledger, generate traceable audit reports, or export SHA-256 bundles.

        Args:
            action: One of 'list' (all run_ids), 'inspect' (full snapshot details),
                'report' (Markdown + optional self-contained HTML audit report), or
                'export_bundle' (tamper-evident SHA-256 JSON bundle).
            run_ids: Required for 'inspect', 'report', and 'export_bundle'.
            language: Report language ('en' or 'zh').
            export_html: When action='report', also export a self-contained HTML file.
            include_plots: When action='report', attach voltage plots (requires `voltpilot[plot]`).
        """
        return svc.get_evidence(
            action=action,
            run_ids=run_ids,
            language=language,
            export_html=export_html,
            include_plots=include_plots,
        )

    # ---- Optional CN Pack Tool ----
    if include_cn or include_legacy_tools:

        @server.tool()
        def estimate_bess_economics(
            bess_kw: float,
            bess_kwh: float | None = None,
            tariff_profile: str = "zhejiang_10kv",
            cycles_per_day: int | None = None,
            capex_cny_per_wh: float = 1.0,
            demand_shave_kw: float = 0.0,
            compare_all_provinces: bool = False,
            qsts_id: str | None = None,
        ) -> dict[str, Any]:
            """Estimate Chinese provincial 10 kV C&I BESS TOU arbitrage + demand-charge revenue and IRR.

            Pass `qsts_id` to couple economics directly to an OpenDSS 24h QSTS governance dispatch trace,
            quantifying the opportunity cost of grid voltage-regulation obligations.
            """
            return svc.estimate_bess_economics(
                bess_kw=bess_kw,
                bess_kwh=bess_kwh,
                tariff_profile=tariff_profile,
                cycles_per_day=cycles_per_day,
                capex_cny_per_wh=capex_cny_per_wh,
                demand_shave_kw=demand_shave_kw,
                compare_all_provinces=compare_all_provinces,
                qsts_id=qsts_id,
            )

    # ---- Optional v0.4 Legacy Tool Aliases ----
    if include_legacy_tools:

        @server.tool()
        def evaluate_der_hosting(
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
            """[v0.4 alias] Evaluate single-bus DER hosting capacity (use `hosting_capacity` in v0.5+)."""
            return svc.evaluate_der_hosting(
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

        @server.tool()
        def scan_feeder_hosting_map(
            feeder_id: str = "cn_10kv_demo",
            der_type: str = "pv",
            load_scale: float = 0.7,
            standard_profile: str = "cn_dlt2041_2025",
            buses: list[str] | None = None,
            max_buses: int = 12,
            tol_kw: float = 5.0,
        ) -> dict[str, Any]:
            """[v0.4 alias] Scan hosting capacity across feeder buses (use `hosting_capacity` without bus_name)."""
            return svc.scan_feeder_hosting_map(
                feeder_id=feeder_id,
                der_type=der_type,
                load_scale=load_scale,
                standard_profile=standard_profile,
                buses=buses,
                max_buses=max_buses,
                tol_kw=tol_kw,
            )

        @server.tool()
        def run_qsts_24h(
            feeder_id: str = "cn_10kv_demo",
            standard_profile: str = "cn_dlt2041_2025",
            load_profile: str = "cn_mixed_typical",
            pv_bus: str | None = None,
            pv_kw: float = 2600.0,
            pv_profile: str = "clear_sky",
            ev_bus: str | None = None,
            ev_kw: float = 0.0,
            ev_profile: str = "commuter_evening",
            bess_bus: str | None = None,
            bess_kw: float = 0.0,
            bess_kwh: float | None = None,
            pv_volt_var_ratio: float = 0.0,
        ) -> dict[str, Any]:
            """[v0.4 alias] Run 24-hour QSTS simulation (use `run_timeseries` in v0.5+)."""
            return svc.run_qsts_24h(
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

        @server.tool()
        def run_short_circuit(
            feeder_id: str = "cn_10kv_demo",
            target_bus: str | None = None,
            modifications: list[dict[str, Any]] | None = None,
            breaker_rating_ka: float = 20.0,
            inverter_fault_factor: float = 1.2,
            standard_profile: str = "cn_dlt2041_2025",
        ) -> dict[str, Any]:
            """[v0.4 alias] Run OpenDSS FaultStudy short-circuit screening (use `short_circuit` in v0.5+)."""
            return svc.run_short_circuit(
                feeder_id=feeder_id,
                target_bus=target_bus,
                modifications=modifications,
                breaker_rating_ka=breaker_rating_ka,
                inverter_fault_factor=inverter_fault_factor,
                standard_profile=standard_profile,
            )

        @server.tool()
        def register_custom_feeder(
            feeder_id: str,
            master_dss_content: str,
            name: str | None = None,
            nominal_kv: float = 10.0,
            frequency_hz: float = 50.0,
            substation_rated_kva: float = 5000.0,
            default_standard: str = "cn_dlt2041_2025",
            extra_files: dict[str, str] | None = None,
        ) -> dict[str, Any]:
            """[v0.4 alias] Register an inline custom OpenDSS feeder (use `load_feeder` in v0.5+)."""
            return svc.register_custom_feeder(
                feeder_id=feeder_id,
                master_dss_content=master_dss_content,
                name=name,
                nominal_kv=nominal_kv,
                frequency_hz=frequency_hz,
                substation_rated_kva=substation_rated_kva,
                default_standard=default_standard,
                extra_files=extra_files,
            )

        @server.tool()
        def plot_grid_diagnostics(
            run_ids: list[str] | None = None,
            plot_type: str = "voltage_profile",
            qsts_id: str | None = None,
        ) -> dict[str, Any]:
            """[v0.4 alias] Render diagnostic PNG plots (requires `pip install "voltpilot[plot]"`)."""
            return svc.plot_grid_diagnostics(run_ids=run_ids, plot_type=plot_type, qsts_id=qsts_id)

        @server.tool()
        def generate_audit_report(
            run_ids: list[str],
            language: str = "zh",
            plot_paths: list[str] | None = None,
            include_plots: bool = False,
            export_html: bool = False,
        ) -> dict[str, Any]:
            """[v0.4 alias] Generate a traceable audit report (use `get_evidence(action='report')`)."""
            return svc.generate_audit_report(
                run_ids=run_ids,
                language=language,
                plot_paths=plot_paths,
                save_file=True,
                include_plots=include_plots,
                export_html=export_html,
            )

    return server, svc


# Default module-level server for direct programmatic inspection & imports
mcp, _service = build_mcp_server(
    default_standard=os.getenv("VOLTPILOT_STANDARD") or None,
    include_cn=_env_truthy("VOLTPILOT_ENABLE_CN"),
    include_legacy_tools=_env_truthy("VOLTPILOT_LEGACY_TOOLS"),
    allowed_dirs=_parse_env_dirs(),
)


def load_feeder(feeder_id: str = "ieee34") -> dict[str, Any]:
    """Convenience helper mirroring the primary `load_feeder` tool."""
    return _service.load_feeder(feeder_id=feeder_id)


def run_self_check(*, include_cn: bool = False, include_legacy_tools: bool = False) -> dict[str, Any]:
    """Run an offline 1-second OpenDSS + MCP self-test (no API key, no writes to disk)."""
    svc = VoltPilotService(persist_ledger=False)
    pf = svc.run_power_flow(feeder_id="ieee34", standard_profile="us_ansi_c84_1", load_scale=1.0, label="self_check")
    if not pf["ok"]:
        raise RuntimeError(f"OpenDSS self-check failed: {pf.get('error_code')} - {pf.get('error_message')}")
    metrics = pf["data"]["metrics"]
    extras = {
        "plot": importlib.util.find_spec("matplotlib") is not None and importlib.util.find_spec("plotly") is not None,
        "app": importlib.util.find_spec("streamlit") is not None and importlib.util.find_spec("pandas") is not None,
        "copilot": importlib.util.find_spec("openai") is not None,
    }
    return {
        "ok": True,
        "version": __version__,
        "python": platform.python_version(),
        "platform": platform.platform(),
        "default_tools": 9 + (1 if include_cn else 0) + (7 if include_legacy_tools else 0) + (1 if include_legacy_tools and not include_cn else 0),
        "builtin_feeders": list_feeders(),
        "standards": list_standard_profiles(),
        "optional_extras_installed": extras,
        "opendss_check": {
            "feeder_id": "ieee34",
            "standard_profile": "us_ansi_c84_1",
            "run_id": pf["run_id"],
            "converged": pf["data"]["converged"],
            "v_min_pu": metrics["v_min_pu"],
            "v_max_pu": metrics["v_max_pu"],
            "losses_kw": metrics["losses_kw"],
            "grade": pf["data"]["compliance"]["grade"],
        },
    }


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="voltpilot",
        description="VoltPilot — Physics-grounded OpenDSS MCP server for AI agents (zero license).",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"voltpilot {__version__}",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Run a fast OpenDSS & packaging self-test and exit.",
    )
    parser.add_argument(
        "--transport",
        choices=["stdio", "streamable-http", "sse"],
        default="stdio",
        help="MCP transport protocol (default: stdio).",
    )
    parser.add_argument(
        "--standard",
        choices=list_standard_profiles(),
        default=os.getenv("VOLTPILOT_STANDARD") or None,
        help="Override default grid compliance standard (auto-selects per feeder if omitted).",
    )
    parser.add_argument(
        "--cn",
        action="store_true",
        default=_env_truthy("VOLTPILOT_ENABLE_CN"),
        help="Enable China provincial 10 kV TOU BESS economics tool and tariffs resource.",
    )
    parser.add_argument(
        "--legacy-tools",
        action="store_true",
        default=_env_truthy("VOLTPILOT_LEGACY_TOOLS"),
        help="Also expose v0.4 legacy alias tool names for backward compatibility.",
    )
    parser.add_argument(
        "--allow-dir",
        action="append",
        default=[],
        metavar="PATH",
        help="Authorize loading local .dss models from PATH (repeatable).",
    )
    parser.add_argument(
        "--output-dir",
        default=None,
        metavar="PATH",
        help="Directory for SQLite evidence ledger and reports (default: ~/.voltpilot).",
    )
    parser.add_argument(
        "--no-persist",
        action="store_true",
        help="Use in-memory run ledger instead of persisting SQLite snapshots to disk.",
    )
    args = parser.parse_args(argv)

    if args.check:
        report = run_self_check(include_cn=args.cn, include_legacy_tools=args.legacy_tools)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return

    allowed = [*_parse_env_dirs(), *(Path(p) for p in args.allow_dir)]
    out_dir = Path(args.output_dir).expanduser().resolve() if args.output_dir else _default_output_dir()
    server, _ = build_mcp_server(
        default_standard=args.standard,
        include_cn=args.cn,
        include_legacy_tools=args.legacy_tools,
        allowed_dirs=allowed,
        output_dir=out_dir,
        persist_ledger=not args.no_persist,
    )
    server.run(transport=args.transport)


if __name__ == "__main__":
    main()
