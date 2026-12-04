"""Standard Model Context Protocol (MCP) server exposing VoltPilot's 6 deterministic tools."""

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
        "VoltPilot is a physics-grounded OpenDSS distribution grid analysis and governance server. "
        "CRITICAL RULE (No Simulation, No Issuance): Never guess or fabricate bus voltages, power losses, "
        "hosting capacities, or DL/T 2041 Red/Yellow/Green grades. Always call VoltPilot tools first, "
        "cite the verified run_id returned by each simulation, and honestly abstain if a bus is invalid "
        "or power flow does not converge."
    ),
)

_service = VoltPilotService()


@mcp.resource("voltpilot://standards")
def list_standards_resource() -> str:
    """List all available grid compliance standard profiles (CN DL/T 2041-2025/2019, US ANSI C84.1)."""
    profiles = [_service.get_standard_info(pid) for pid in list_standard_profiles()]
    return json.dumps(profiles, ensure_ascii=False, indent=2)


@mcp.tool()
def load_feeder(feeder_id: str = "cn_10kv_demo") -> dict[str, Any]:
    """Load and inspect a built-in OpenDSS feeder (cn_10kv_demo, ieee13, ieee34, ieee123).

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

    Args:
        feeder_id: Feeder identifier ('cn_10kv_demo', 'ieee13', 'ieee34', 'ieee123').
        standard_profile: Compliance rule set ('cn_dlt2041_2025', 'cn_dlt2041_2019', 'us_ansi_c84_1').
        load_scale: Global load multiplier (default 1.0, valid range (0, 10]).
        modifications: Optional list of DER injections, each dict with keys:
            bus (str), der_type ('pv'|'ev'|'bess'), kw (float), kvar (float, default 0),
            phases (int, 1 or 3, default 3), node_phase (int|None).
        label: Human-readable scenario tag.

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

    Returns the Red/Yellow/Green grade for target_kw, dominant physical bottleneck, maximum Green-zone
    capacity (kW), maximum Yellow flexible capacity (kW), and full sweep curve.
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
) -> dict[str, Any]:
    """Run What-If governance comparison on an existing run_id snapshot.

    Compares up to 3 engineering strategies on the identical baseline:
      - 'oltc_tap': Substation OLTC / regulator voltage setpoint optimization
      - 'volt_var': Smart inverter reactive absorption/injection (up to pf=0.90)
      - 'bess_shaving': Distributed BESS absorption/discharge (DL/T 2041-2025 unlock)

    Returns ranked comparison table with new run_ids, grade transitions (e.g. RED -> GREEN), and tradeoffs.
    """
    return _service.compare_mitigations(
        base_run_id=base_run_id,
        strategies=strategies,  # type: ignore[arg-type]
        bess_kw=bess_kw,
    )


@mcp.tool()
def plot_grid_diagnostics(
    run_ids: list[str] | None = None,
    plot_type: str = "voltage_profile",
) -> dict[str, Any]:
    """Render diagnostic PNG plots strictly from verified run_id snapshots.

    Args:
        run_ids: List of verified run_ids (required for 'voltage_profile' and 'mitigation_compare').
        plot_type: One of 'voltage_profile', 'mitigation_compare', or 'hosting_curve'.
    """
    return _service.plot_grid_diagnostics(run_ids=run_ids, plot_type=plot_type)


@mcp.tool()
def generate_audit_report(
    run_ids: list[str],
    language: str = "zh",
    plot_paths: list[str] | None = None,
    include_plots: bool = False,
) -> dict[str, Any]:
    """Generate a traceable Markdown engineering audit report strictly from verified run_ids.

    Enforces No-Simulation-No-Issuance and validates the evidence behind attached plots.
    Set include_plots to generate voltage profiles for the report's converged runs.
    """
    return _service.generate_audit_report(
        run_ids=run_ids,
        language=language,
        plot_paths=plot_paths,
        save_file=True,
        include_plots=include_plots,
    )


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
