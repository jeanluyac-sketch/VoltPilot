"""Feeder registry and metadata for built-in OpenDSS test circuits."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any


FEEDERS_DIR = Path(__file__).parent


@dataclass(frozen=True)
class FeederSpec:
    id: str
    name: str
    name_en: str
    nominal_kv: float
    frequency_hz: float
    substation_rated_kva: float
    region_hint: str
    default_standard: str
    master_dss: Path
    description: str
    recommended_der_buses: tuple[str, ...]
    source_citation: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "name_en": self.name_en,
            "nominal_kv": self.nominal_kv,
            "frequency_hz": self.frequency_hz,
            "substation_rated_kva": self.substation_rated_kva,
            "region_hint": self.region_hint,
            "default_standard": self.default_standard,
            "description": self.description,
            "recommended_der_buses": list(self.recommended_der_buses),
            "source_citation": self.source_citation,
        }


FEEDER_REGISTRY: dict[str, FeederSpec] = {
    "cn_10kv_demo": FeederSpec(
        id="cn_10kv_demo",
        name="中国典型 10 kV 农网/郊区辐射状馈线 (12 节点)",
        name_en="China Typical 10 kV Radial Distribution Feeder (12-Bus)",
        nominal_kv=10.0,
        frequency_hz=50.0,
        substation_rated_kva=5000.0,
        region_hint="CN",
        default_standard="cn_dlt2041_2025",
        master_dss=FEEDERS_DIR / "cn_10kv_demo" / "master.dss",
        description="50 Hz、110/10.5 kV 5 MVA 有载调压主变 + YJV150/LGJ120/LGJ70 典型国产线路参数，含 9.5 km 主干及两条分支，专为分布式光伏并网承载力（DL/T 2041-2025）与电压治理演示构建。",
        recommended_der_buses=("b6", "b8", "b10", "b12"),
        source_citation="VoltPilot open synthetic Chinese 10 kV benchmark (LGJ-120/70 & YJV22-3x150 parameters).",
    ),
    "ieee13": FeederSpec(
        id="ieee13",
        name="IEEE 13 节点标准配电测试馈线 (4.16 kV)",
        name_en="IEEE 13-Node Test Feeder (4.16 kV)",
        nominal_kv=4.16,
        frequency_hz=60.0,
        substation_rated_kva=5000.0,
        region_hint="US",
        default_standard="us_ansi_c84_1",
        master_dss=FEEDERS_DIR / "ieee13" / "master.dss",
        description="经典高负荷、强三相不平衡 4.16 kV 短馈线，含首端分相调压器、并联电容器及 4.16/0.48 kV 降压变，适合快速验证不平衡、过载与多方案调压。",
        recommended_der_buses=("671", "675", "680", "633"),
        source_citation="IEEE PES Distribution System Analysis Subcommittee / W. H. Kersting (EPRI OpenDSS).",
    ),
    "ieee34": FeederSpec(
        id="ieee34",
        name="IEEE 34 节点长距离农网测试馈线 (24.9 kV)",
        name_en="IEEE 34-Node Long Rural Test Feeder (24.9 kV)",
        nominal_kv=24.9,
        frequency_hz=60.0,
        substation_rated_kva=2500.0,
        region_hint="US",
        default_standard="us_ansi_c84_1",
        master_dss=FEEDERS_DIR / "ieee34" / "master.dss",
        description="长距离轻载 24.9 kV 农网馈线，含两级串行有载调压器与 24.9/4.16 kV 支线变，对分布式光伏末端抬压极为敏感。",
        recommended_der_buses=("832", "840", "848", "860"),
        source_citation="IEEE PES Distribution System Analysis Subcommittee (Official EPRI OpenDSS ieee34Mod1).",
    ),
    "ieee123": FeederSpec(
        id="ieee123",
        name="IEEE 123 节点多调压器标准配电馈线 (4.16 kV)",
        name_en="IEEE 123-Node Multi-Regulator Test Feeder (4.16 kV)",
        nominal_kv=4.16,
        frequency_hz=60.0,
        substation_rated_kva=5000.0,
        region_hint="US",
        default_standard="us_ansi_c84_1",
        master_dss=FEEDERS_DIR / "ieee123" / "master.dss",
        description="大型 4.16 kV 复杂多分支配电网，含 4 组调压器与大量单/两/三相不平衡负荷，适合复杂拓扑下的承载力评估与多点协同治理。",
        recommended_der_buses=("67", "76", "97", "108"),
        source_citation="IEEE PES Distribution System Analysis Subcommittee (Official EPRI OpenDSS IEEE123Master).",
    ),
}


def list_feeders() -> list[str]:
    return list(FEEDER_REGISTRY.keys())


def get_feeder_spec(feeder_id: str) -> FeederSpec:
    key = feeder_id.strip().lower()
    if key not in FEEDER_REGISTRY:
        raise ValueError(f"Unknown feeder_id '{feeder_id}'. Available feeders: {list_feeders()}")
    return FEEDER_REGISTRY[key]
