"""Standard Model Context Protocol (MCP) server exposing VoltPilot v0.4's 13 deterministic tools."""

from __future__ import annotations

import json
from typing import Any

try:
    # mcp >= 2.0 renamed FastMCP to MCPServer
    from mcp.server.mcpserver import MCPServer as _MCPServer
except ImportError:  # pragma: no cover - fallback for mcp 1.x
    from mcp.server.fastmcp import FastMCP as _MCPServer  # type: ignore[no-redef]

from voltpilot.service import VoltPilotService
from voltpilot.standards import list_standard_profiles


mcp = _MCPServer(
    "VoltPilot",
    instructions=(
        "VoltPilot is a physics-grounded OpenDSS distribution grid analysis, 24h QSTS, governance, "
        "and BESS economics server. CRITICAL RULE (No Simulation, No Issuance): Never guess or fabricate "
        "bus voltages, power losses, hosting capacities, or DL/T 2041 Red/Yellow/Green grades. Always call "
        "VoltPilot tools first, cite the verified run_id returned by each simulation, and honestly abstain "
        "if a bus is invalid or power flow does not converge."
    ),
)

_service = VoltPilotService()


@mcp.resource("voltpilot://standards")
def list_standards_resource() -> str:
    """List all available grid compliance standard profiles (CN DL/T 2041-2025/2019, US ANSI C84.1)."""
    profiles = [_service.get_standard_info(pid) for pid in list_standard_profiles()]
    return json.dumps(profiles, ensure_ascii=False, indent=2)


@mcp.resource("voltpilot://tariffs")
def list_tariffs_resource() -> str:
    """List all available Chinese provincial 10 kV C&I two-part TOU tariff templates."""
    tariffs = [_service.get_tariff_info(tid) for tid in _service.list_tariffs()]
    return json.dumps(tariffs, ensure_ascii=False, indent=2)


@mcp.tool()
def load_feeder(feeder_id: str = "cn_10kv_demo") -> dict[str, Any]:
    """Load and inspect a built-in or custom OpenDSS feeder (cn_10kv_demo, ieee13, ieee34, ieee123, or custom).

    Returns verified bus names, voltage levels, regulator list, baseline load, and recommended DER buses.
    Always call this first if you are unsure about valid bus names on a feeder.
    """
    return _service.load_feeder(feeder_id=feeder_id)


@mcp.tool()
def run_power_flow(
    feeder_id: str = "cn_10kv_demo",
    standard_profile: str = "cn_dlt2041_2025",
    load_scale: float = 1.0,
    modifications: list[dict[str, Any]] | None = None,
    label: str = "power_flow",
) -> dict[str, Any]:
    """Run a deterministic OpenDSS snapshot power flow and evaluate grid compliance.

    Returns an immutable run_id snapshot, convergence status, physical metrics, and Red/Yellow/Green compliance.
    """
    return _service.run_power_flow(
        feeder_id=feeder_id,
        standard_profile=standard_profile,
        load_scale=load_scale,
        modifications=modifications,
        label=label,
    )


@mcp.tool()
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
    """Evaluate DER (PV or EV) hosting capacity at a target bus under CN DL/T 2041 or US ANSI C84.1.

    Uses coarse sweep + deterministic binary-search refinement (1 kW tolerance) for exact max_green_kw
    and max_yellow_flexible_kw boundaries independent of coarse step_kw.
    """
    return _service.evaluate_der_hosting(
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


@mcp.tool()
def compare_mitigations(
    base_run_id: str,
    strategies: list[str] | None = None,
    bess_kw: float | None = None,
    include_hybrid: bool = False,
    capex_cny_per_wh: float = 1.0,
    objective: str = "lowest_loss",
) -> dict[str, Any]:
    """Run multi-objective What-If governance comparison on an existing run_id snapshot.

    Always returns `rankings_by_objective` (lowest_capex, lowest_loss, lowest_reverse_loading, balanced),
    `decision_note` flagging stakeholder tradeoffs, and scheme-specific `missing_evidence` checklists.
    """
    return _service.compare_mitigations(
        base_run_id=base_run_id,
        strategies=strategies,  # type: ignore[arg-type]
        bess_kw=bess_kw,
        include_hybrid=include_hybrid,
        capex_cny_per_wh=capex_cny_per_wh,
        objective=objective,  # type: ignore[arg-type]
    )


@mcp.tool()
def plot_grid_diagnostics(
    run_ids: list[str] | None = None,
    plot_type: str = "voltage_profile",
    qsts_id: str | None = None,
) -> dict[str, Any]:
    """Render diagnostic PNG plots strictly from verified run_id or qsts_id snapshots.

    Args:
        run_ids: List of verified run_ids (for 'voltage_profile', 'mitigation_compare', 'hosting_curve', 'topology_heatmap').
        plot_type: One of 'voltage_profile', 'mitigation_compare', 'hosting_curve', 'qsts_24h', or 'topology_heatmap'.
        qsts_id: Optional verified QSTS ID when plot_type='qsts_24h'.
    """
    return _service.plot_grid_diagnostics(run_ids=run_ids, plot_type=plot_type, qsts_id=qsts_id)


@mcp.tool()
def generate_audit_report(
    run_ids: list[str],
    language: str = "zh",
    plot_paths: list[str] | None = None,
    include_plots: bool = False,
    export_html: bool = False,
) -> dict[str, Any]:
    """Generate a traceable Markdown (and optional self-contained HTML) audit report from verified run_ids.

    Enforces No-Simulation-No-Issuance and validates the evidence behind attached plots.
    """
    return _service.generate_audit_report(
        run_ids=run_ids,
        language=language,
        plot_paths=plot_paths,
        save_file=True,
        include_plots=include_plots,
        export_html=export_html,
    )


@mcp.tool()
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
    """Run deterministic 24-hour Quasi-Static Time-Series (QSTS) OpenDSS simulation (00:00–23:00).

    Models typical Chinese daily load, PV irradiance, EV charging, and optional BESS midday-charge /
    evening-discharge dispatch with exact SOC conservation. Returns qsts_id, worst_hour_run_id,
    hourly metrics, and Red/Yellow/Green hour counts.
    """
    return _service.run_qsts_24h(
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


@mcp.tool()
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
    """Validate (sandbox check), compile, and register a user-supplied custom OpenDSS `.dss` feeder."""
    return _service.register_custom_feeder(
        feeder_id=feeder_id,
        master_dss_content=master_dss_content,
        name=name,
        nominal_kv=nominal_kv,
        frequency_hz=frequency_hz,
        substation_rated_kva=substation_rated_kva,
        default_standard=default_standard,
        extra_files=extra_files,
    )


@mcp.tool()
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
    """Estimate Chinese C&I BESS TOU arbitrage + demand-charge revenue, payback years, and 10-year IRR.

    Optionally pass `qsts_id` to couple economics directly to an OpenDSS 24h QSTS governance dispatch trace,
    comparing ideal owner arbitrage upper bound vs. grid-obligated dispatch revenue and opportunity cost.
    """
    return _service.estimate_bess_economics(
        bess_kw=bess_kw,
        bess_kwh=bess_kwh,
        tariff_profile=tariff_profile,
        cycles_per_day=cycles_per_day,
        capex_cny_per_wh=capex_cny_per_wh,
        demand_shave_kw=demand_shave_kw,
        compare_all_provinces=compare_all_provinces,
        qsts_id=qsts_id,
    )


@mcp.tool()
def run_short_circuit(
    feeder_id: str = "cn_10kv_demo",
    target_bus: str | None = None,
    modifications: list[dict[str, Any]] | None = None,
    breaker_rating_ka: float = 20.0,
    inverter_fault_factor: float = 1.2,
    standard_profile: str = "cn_dlt2041_2025",
) -> dict[str, Any]:
    """Run deterministic OpenDSS FaultStudy short-circuit current, breaker margin, and SCR screening.

    Completes the DL/T 2041-2025 third compliance pillar alongside voltage deviation and thermal loading,
    modeling inverter-based DER fault current conservatively with factor k_ibdg (default 1.2x rated current).
    """
    return _service.run_short_circuit(
        feeder_id=feeder_id,
        target_bus=target_bus,
        modifications=modifications,
        breaker_rating_ka=breaker_rating_ka,
        inverter_fault_factor=inverter_fault_factor,
        standard_profile=standard_profile,
    )


@mcp.tool()
def scan_feeder_hosting_map(
    feeder_id: str = "cn_10kv_demo",
    der_type: str = "pv",
    load_scale: float = 0.7,
    standard_profile: str = "cn_dlt2041_2025",
    buses: list[str] | None = None,
    max_buses: int = 12,
    tol_kw: float = 5.0,
) -> dict[str, Any]:
    """Scan 3-phase DER hosting capacity across feeder buses and rank from strongest to weakest."""
    return _service.scan_feeder_hosting_map(
        feeder_id=feeder_id,
        der_type=der_type,
        load_scale=load_scale,
        standard_profile=standard_profile,
        buses=buses,
        max_buses=max_buses,
        tol_kw=tol_kw,
    )


@mcp.tool()
def review_proposal(
    run_id: str,
    load_scale_min: float = 0.4,
    load_scale_max: float = 1.4,
    evening_load_scale: float = 1.3,
    check_qsts_soc: bool = True,
    check_short_circuit: bool = True,
    breaker_rating_ka: float = 20.0,
) -> dict[str, Any]:
    """Run cross-regime falsification checks on a verified snapshot and return a 4-part Reviewer Card.

    Checks post-sunset evening heavy load (PV=0, exposing OLTC undervoltage), extreme light load,
    exact load_scale flip boundaries via bisection, 24h QSTS battery SOC saturation, and short-circuit SCR.
    """
    return _service.review_proposal(
        run_id=run_id,
        load_scale_min=load_scale_min,
        load_scale_max=load_scale_max,
        evening_load_scale=evening_load_scale,
        check_qsts_soc=check_qsts_soc,
        check_short_circuit=check_short_circuit,
        breaker_rating_ka=breaker_rating_ka,
    )


@mcp.tool()
def diff_runs(run_id_a: str, run_id_b: str) -> dict[str, Any]:
    """Compare two persisted or in-memory RunSnapshots and pinpoint input changes behind grade/metric shifts."""
    return _service.diff_runs(run_id_a=run_id_a, run_id_b=run_id_b)


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
