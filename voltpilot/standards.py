"""Configurable grid compliance standards engine (CN DL/T 2041-2025/2019, GB/T 12325, GB/T 15543, US ANSI C84.1)."""

from __future__ import annotations

from math import isclose, sqrt
from pathlib import Path
from typing import Any
import yaml

from voltpilot.schemas import BusVoltageSummary, ComplianceResult, GradeLevel, PowerFlowMetrics, RunSnapshot, ViolationItem


STANDARDS_DIR = Path(__file__).parent / "standards_data"

GRADE_ZH_MAP: dict[GradeLevel, str] = {
    "GREEN": "绿区（当前断面合规，仍须结合晚峰/24h时序/短路复核）",
    "YELLOW": "黄区（当前断面预警/受限，需柔性调控、配储或进一步复核）",
    "RED": "红区（当前断面越限，需治理并复核跨工况后再接入）",
    "UNKNOWN": "无法判定（潮流未收敛或缺少物理证据）",
}


class StandardProfile:
    """Loaded grid standard profile with deterministic compliance checking."""

    def __init__(self, raw: dict[str, Any]) -> None:
        self.raw = raw
        self.id: str = raw["id"]
        self.name: str = raw["name"]
        self.name_en: str = raw.get("name_en", raw["name"])
        self.region: str = raw.get("region", "CN")
        self.effective_date: str = raw.get("effective_date", "")
        self.references: list[str] = list(raw.get("references", []))
        self.disclaimer: str = raw.get("disclaimer", "")

        v = raw["voltage"]
        self.v_min_pu = float(v["v_min_pu"])
        self.v_max_pu = float(v["v_max_pu"])
        self.v_warn_min_pu = float(v["v_warn_min_pu"])
        self.v_warn_max_pu = float(v["v_warn_max_pu"])
        self.lv_1ph_min_pu = float(v.get("lv_1ph_min_pu", self.v_min_pu))
        self.lv_1ph_max_pu = float(v.get("lv_1ph_max_pu", self.v_max_pu))

        u = raw["unbalance"]
        self.unbalance_normal_max_pct = float(u["normal_max_pct"])
        self.unbalance_short_max_pct = float(u["short_term_max_pct"])

        t = raw["thermal"]
        self.thermal_yellow_pct = float(t["yellow_loading_pct"])
        self.thermal_red_pct = float(t["red_loading_pct"])

        r = raw["reverse_loading"]
        self.reverse_green_max_pct = float(r["green_max_pct"])
        self.reverse_yellow_max_pct = float(r["yellow_max_pct"])
        self.reverse_red_min_pct = float(r["red_min_pct"])
        self.flexible_unlock_note = str(r.get("flexible_unlock_note", ""))

    def to_summary_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "name_en": self.name_en,
            "region": self.region,
            "effective_date": self.effective_date,
            "v_min_pu": self.v_min_pu,
            "v_max_pu": self.v_max_pu,
            "lv_1ph_min_pu": self.lv_1ph_min_pu,
            "lv_1ph_max_pu": self.lv_1ph_max_pu,
            "unbalance_normal_max_pct": self.unbalance_normal_max_pct,
            "unbalance_short_max_pct": self.unbalance_short_max_pct,
            "thermal_yellow_pct": self.thermal_yellow_pct,
            "thermal_red_pct": self.thermal_red_pct,
            "reverse_green_max_pct": self.reverse_green_max_pct,
            "reverse_red_min_pct": self.reverse_red_min_pct,
            "references": self.references,
            "disclaimer": self.disclaimer,
        }

    def evaluate(
        self,
        metrics: PowerFlowMetrics,
        bus_voltages: list[BusVoltageSummary],
    ) -> ComplianceResult:
        """Deterministically evaluate power flow metrics against this standard profile."""
        if not metrics.converged:
            return ComplianceResult(
                standard_profile=self.id,
                standard_name=self.name,
                grade="UNKNOWN",
                grade_zh=GRADE_ZH_MAP["UNKNOWN"],
                dominant_bottleneck="non_converged",
                bottlenecks=["non_converged"],
                violations=[],
                summary="潮流计算未收敛，按安全护栏拒绝签发承载力等级。",
            )

        violations: list[ViolationItem] = []

        # 1. Voltage deviation check (GB/T 12325 / ANSI C84.1)
        for bv in bus_voltages:
            # OpenDSS bus summaries store the equivalent line-to-line base for every bus.
            single_phase_220v = len(bv.phases) == 1 and isclose(bv.kv_base_ll, 0.22 * sqrt(3), abs_tol=0.001)
            v_min = self.lv_1ph_min_pu if single_phase_220v else self.v_min_pu
            v_max = self.lv_1ph_max_pu if single_phase_220v else self.v_max_pu
            warn_min = v_min + (self.v_warn_min_pu - self.v_min_pu)
            warn_max = v_max - (self.v_max_pu - self.v_warn_max_pu)

            if bv.v_max_pu > v_max:
                violations.append(
                    ViolationItem(
                        category="overvoltage",
                        severity="RED",
                        element=bv.bus,
                        value=round(bv.v_max_pu, 4),
                        limit=v_max,
                        unit="p.u.",
                        detail=f"母线 {bv.bus} 最高电压 {bv.v_max_pu:.4f} p.u. 超过上限 {v_max:.3f} p.u.",
                    )
                )
            elif bv.v_max_pu > warn_max:
                violations.append(
                    ViolationItem(
                        category="overvoltage",
                        severity="YELLOW",
                        element=bv.bus,
                        value=round(bv.v_max_pu, 4),
                        limit=warn_max,
                        unit="p.u.",
                        detail=f"母线 {bv.bus} 最高电压 {bv.v_max_pu:.4f} p.u. 进入预警区间 (>{warn_max:.3f} p.u.)",
                    )
                )

            if bv.v_min_pu < v_min:
                violations.append(
                    ViolationItem(
                        category="undervoltage",
                        severity="RED",
                        element=bv.bus,
                        value=round(bv.v_min_pu, 4),
                        limit=v_min,
                        unit="p.u.",
                        detail=f"母线 {bv.bus} 最低电压 {bv.v_min_pu:.4f} p.u. 低于下限 {v_min:.3f} p.u.",
                    )
                )
            elif bv.v_min_pu < warn_min:
                violations.append(
                    ViolationItem(
                        category="undervoltage",
                        severity="YELLOW",
                        element=bv.bus,
                        value=round(bv.v_min_pu, 4),
                        limit=warn_min,
                        unit="p.u.",
                        detail=f"母线 {bv.bus} 最低电压 {bv.v_min_pu:.4f} p.u. 进入低电压预警 (<{warn_min:.3f} p.u.)",
                    )
                )

            # 2. Three-phase voltage unbalance (GB/T 15543)
            if bv.unbalance_pct is not None:
                if bv.unbalance_pct >= self.unbalance_short_max_pct:
                    violations.append(
                        ViolationItem(
                            category="voltage_unbalance",
                            severity="RED",
                            element=bv.bus,
                            value=round(bv.unbalance_pct, 2),
                            limit=self.unbalance_short_max_pct,
                            unit="%",
                            detail=f"母线 {bv.bus} 三相电压不平衡度 {bv.unbalance_pct:.2f}% 超过短时红线 {self.unbalance_short_max_pct:.1f}%",
                        )
                    )
                elif bv.unbalance_pct > self.unbalance_normal_max_pct:
                    violations.append(
                        ViolationItem(
                            category="voltage_unbalance",
                            severity="YELLOW",
                            element=bv.bus,
                            value=round(bv.unbalance_pct, 2),
                            limit=self.unbalance_normal_max_pct,
                            unit="%",
                            detail=f"母线 {bv.bus} 三相电压不平衡度 {bv.unbalance_pct:.2f}% 超过正常允许值 {self.unbalance_normal_max_pct:.1f}%",
                        )
                    )

        # 3. Reverse power flow loading ratio (DL/T 2041-2025 / 2019)
        rev_pct = metrics.reverse_loading_pct or 0.0
        if rev_pct >= self.reverse_red_min_pct:
            violations.append(
                ViolationItem(
                    category="reverse_loading",
                    severity="RED",
                    element="substation_head",
                    value=round(rev_pct, 2),
                    limit=self.reverse_red_min_pct,
                    unit="%",
                    detail=f"主变/首端反向负载率 {rev_pct:.2f}% 达到或超过红区阈值 {self.reverse_red_min_pct:.1f}%",
                )
            )
        elif rev_pct >= self.reverse_green_max_pct:
            violations.append(
                ViolationItem(
                    category="reverse_loading",
                    severity="YELLOW",
                    element="substation_head",
                    value=round(rev_pct, 2),
                    limit=self.reverse_green_max_pct,
                    unit="%",
                    detail=f"主变/首端反向负载率 {rev_pct:.2f}% 进入黄区区间 ({self.reverse_green_max_pct:.1f}%–{self.reverse_red_min_pct:.1f}%)",
                )
            )

        # 4. Thermal loading (line & substation transformer)
        sub_load = metrics.substation_loading_pct or 0.0
        is_reverse_export = (metrics.reverse_power_kw or 0.0) > 1e-3
        if sub_load >= self.thermal_red_pct:
            violations.append(
                ViolationItem(
                    category="thermal_overload",
                    severity="RED",
                    element="substation_transformer",
                    value=round(sub_load, 2),
                    limit=self.thermal_red_pct,
                    unit="%",
                    detail=f"主变视在负载率 {sub_load:.2f}% 超过额定容量 {self.thermal_red_pct:.0f}%",
                )
            )
        elif sub_load >= self.thermal_yellow_pct and not is_reverse_export:
            violations.append(
                ViolationItem(
                    category="thermal_overload",
                    severity="YELLOW",
                    element="substation_transformer",
                    value=round(sub_load, 2),
                    limit=self.thermal_yellow_pct,
                    unit="%",
                    detail=f"主变正向视在负载率 {sub_load:.2f}% 进入重载预警 (≥{self.thermal_yellow_pct:.0f}%)",
                )
            )

        line_load = metrics.max_line_loading_pct or 0.0
        line_name = metrics.max_line_name or "line"
        if line_load >= self.thermal_red_pct:
            violations.append(
                ViolationItem(
                    category="thermal_overload",
                    severity="RED",
                    element=line_name,
                    value=round(line_load, 2),
                    limit=self.thermal_red_pct,
                    unit="%",
                    detail=f"线路 {line_name} 载流负载率 {line_load:.2f}% 超过 100% 热稳定限值",
                )
            )
        elif line_load >= self.thermal_yellow_pct:
            violations.append(
                ViolationItem(
                    category="thermal_overload",
                    severity="YELLOW",
                    element=line_name,
                    value=round(line_load, 2),
                    limit=self.thermal_yellow_pct,
                    unit="%",
                    detail=f"线路 {line_name} 载流负载率 {line_load:.2f}% 进入重载预警 (≥{self.thermal_yellow_pct:.0f}%)",
                )
            )

        red_items = [v for v in violations if v.severity == "RED"]
        yellow_items = [v for v in violations if v.severity == "YELLOW"]

        if red_items:
            grade: GradeLevel = "RED"
            active = red_items
        elif yellow_items:
            grade = "YELLOW"
            active = yellow_items
        else:
            grade = "GREEN"
            active = []

        # Preserve bottleneck priority order
        priority = ["overvoltage", "undervoltage", "thermal_overload", "reverse_loading", "voltage_unbalance"]
        active_cats = {v.category for v in active}
        bottlenecks = [c for c in priority if c in active_cats]
        dominant = bottlenecks[0] if bottlenecks else None

        if grade == "GREEN":
            summary = (
                f"依据 {self.name}，全网电压 ({metrics.v_min_pu:.4f}–{metrics.v_max_pu:.4f} p.u.)、"
                f"反向负载率 ({rev_pct:.1f}%)、线路最大负载 ({line_load:.1f}%) 及三相不平衡均满足绿区要求。"
            )
        else:
            summary = (
                f"依据 {self.name}，综合判定为 {grade}（{GRADE_ZH_MAP[grade]}），"
                f"主导瓶颈为 {dominant}，共检出 {len(red_items)} 项红区越限、{len(yellow_items)} 项黄区预警。"
            )

        return ComplianceResult(
            standard_profile=self.id,
            standard_name=self.name,
            grade=grade,
            grade_zh=GRADE_ZH_MAP[grade],
            dominant_bottleneck=dominant,
            bottlenecks=bottlenecks,
            violations=violations,
            summary=summary,
        )


def list_standard_profiles() -> list[str]:
    return sorted(p.stem for p in STANDARDS_DIR.glob("*.yaml"))


def load_standard_profile(profile_id: str = "cn_dlt2041_2025") -> StandardProfile:
    """Load a standard YAML profile by ID or custom file path."""
    path = Path(profile_id)
    if not path.exists():
        path = STANDARDS_DIR / f"{profile_id}.yaml"
    if not path.exists():
        valid = list_standard_profiles()
        raise ValueError(f"Unknown standard_profile '{profile_id}'. Available: {valid}")
    with path.open("r", encoding="utf-8") as f:
        data = yaml.safe_load(f)
    return StandardProfile(data)


def snapshot_standard(snapshot: RunSnapshot) -> StandardProfile:
    """Read the rules used by a run, with ID lookup for older snapshots."""
    if snapshot.standard_settings is not None:
        return StandardProfile(snapshot.standard_settings)
    return load_standard_profile(snapshot.standard_profile)
