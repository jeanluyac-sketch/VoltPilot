"""Structured Pydantic schemas and evidence envelopes for VoltPilot."""

from __future__ import annotations

from typing import Any, Literal
from pydantic import BaseModel, Field, model_validator


GradeLevel = Literal["GREEN", "YELLOW", "RED", "UNKNOWN"]
DERType = Literal["pv", "ev", "bess"]
MitigationStrategy = Literal["oltc_tap", "volt_var", "bess_shaving", "hybrid_min_bess"]
MitigationObjective = Literal["lowest_loss", "lowest_capex", "lowest_reverse_loading", "balanced"]
ProvenanceLevel = Literal["measured", "assumed", "default"]


class DERModification(BaseModel):
    """Single distributed energy resource injection or load addition on a bus."""

    bus: str = Field(..., description="Target bus name (case-insensitive, validated against feeder)")
    der_type: DERType = Field("pv", description="Resource type: pv (generation), ev (charging load), or bess (net injection; negative = charging/absorbing)")
    kw: float = Field(..., description="Active power magnitude in kW (positive for pv/ev; for bess negative absorbs power, positive injects)")
    kvar: float = Field(0.0, description="Reactive power in kvar (negative absorbs reactive power to lower voltage)")
    phases: int = Field(3, ge=1, le=3, description="Number of phases (1 or 3; defaults to 3 if bus is 3-phase)")
    node_phase: int | None = Field(None, ge=1, le=3, description="Optional single-phase terminal (1, 2, or 3) when phases=1")
    name: str | None = Field(None, description="Optional custom OpenDSS element name")

    @model_validator(mode="before")
    @classmethod
    def _clear_unused_node_phase_for_three_phase(cls, data: Any) -> Any:
        if isinstance(data, dict) and data.get("phases", 3) == 3:
            if "node_phase" in data and data["node_phase"] is not None:
                cleaned = dict(data)
                cleaned["node_phase"] = None
                return cleaned
        return data


class ViolationItem(BaseModel):
    """Single standard compliance violation or warning."""

    category: Literal["overvoltage", "undervoltage", "thermal_overload", "reverse_loading", "voltage_unbalance"]
    severity: Literal["YELLOW", "RED"]
    element: str
    value: float
    limit: float
    unit: str
    detail: str


class BusVoltageSummary(BaseModel):
    """Per-bus voltage summary in per-unit."""

    bus: str
    distance_km: float
    kv_base_ll: float
    phases: list[int]
    v_min_pu: float
    v_max_pu: float
    v_mean_pu: float
    unbalance_pct: float | None = None


class BranchFlowSummary(BaseModel):
    """Per-branch (line or transformer) topology edge and thermal loading summary."""

    name: str
    kind: Literal["line", "transformer"] = "line"
    bus1: str
    bus2: str
    phases: int = 3
    loading_pct: float = 0.0
    current_amps: float | None = None
    norm_amps: float | None = None
    length_km: float | None = None


class ComplianceResult(BaseModel):
    """Deterministic compliance evaluation against a selected standard profile."""

    standard_profile: str
    standard_name: str
    grade: GradeLevel
    grade_zh: str
    dominant_bottleneck: str | None = None
    bottlenecks: list[str] = Field(default_factory=list)
    violations: list[ViolationItem] = Field(default_factory=list)
    summary: str


class PowerFlowMetrics(BaseModel):
    """Key physical metrics from a converged OpenDSS power flow solve."""

    converged: bool
    v_min_pu: float | None = None
    v_min_bus: str | None = None
    v_max_pu: float | None = None
    v_max_bus: str | None = None
    total_load_kw: float | None = None
    total_gen_kw: float | None = None
    substation_p_kw: float | None = None
    substation_q_kvar: float | None = None
    substation_s_kva: float | None = None
    substation_rated_kva: float | None = None
    substation_loading_pct: float | None = None
    reverse_power_kw: float | None = None
    reverse_loading_pct: float | None = None
    losses_kw: float | None = None
    loss_pct: float | None = None
    max_line_loading_pct: float | None = None
    max_line_name: str | None = None
    max_unbalance_pct: float | None = None
    max_unbalance_bus: str | None = None
    regulator_taps: dict[str, float] = Field(default_factory=dict)


class RunSnapshot(BaseModel):
    """Evidence record copied by RunStore when saved."""

    run_id: str
    timestamp_utc: str
    feeder_id: str
    feeder_sha256: str | None = None
    standard_profile: str
    standard_settings: dict[str, Any] | None = None
    label: str
    load_scale: float = 1.0
    modifications: list[DERModification] = Field(default_factory=list)
    mitigation_applied: str | None = None
    mitigation_params: dict[str, Any] = Field(default_factory=dict)
    param_provenance: dict[str, ProvenanceLevel] = Field(default_factory=dict)
    converged: bool
    metrics: PowerFlowMetrics
    compliance: ComplianceResult | None = None
    bus_voltages: list[BusVoltageSummary] = Field(default_factory=list)
    branches: list[BranchFlowSummary] = Field(default_factory=list)
    bus_coords: dict[str, tuple[float, float]] = Field(default_factory=dict)
    assumptions: list[str] = Field(default_factory=list)


class ToolEnvelope(BaseModel):
    """Unified deterministic response envelope across MCP, CLI, Web UI, and Evals."""

    ok: bool
    tool: str
    run_id: str | None = None
    feeder_id: str | None = None
    standard_profile: str | None = None
    error_code: str | None = None
    error_message: str | None = None
    next_action: str | None = None
    warnings: list[str] = Field(default_factory=list)
    data: dict[str, Any] = Field(default_factory=dict)
