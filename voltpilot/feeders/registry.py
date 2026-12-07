"""Feeder registry, metadata, and sandboxed custom OpenDSS `.dss` loader."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
import threading
from typing import Any


FEEDERS_DIR = Path(__file__).parent
_REGISTRY_LOCK = threading.RLock()

_VALID_FEEDER_ID = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{2,39}$")
_FORBIDDEN_DSS_CMD = re.compile(
    r"^\s*(?:system|doscmd|plot|show|export|save|fileedit|close|set\s+datapath)\b",
    re.IGNORECASE,
)
_REDIRECT_CMD = re.compile(r"^\s*(?:redirect|compile)\s+(.+?)\s*$", re.IGNORECASE)
_BUSCOORDS_CMD = re.compile(r"^\s*buscoords\s+(.+?)\s*$", re.IGNORECASE)
_MAX_DSS_BYTES = 2 * 1024 * 1024  # 2 MB per file
_MAX_LOCAL_COMPANION_FILES = 32


class DSSSandboxError(ValueError):
    """Raised when an uploaded `.dss` script violates sandbox security rules."""


class LocalPathNotAllowedError(PermissionError):
    """Raised when a requested local `.dss` file is outside authorized directories."""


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
    is_custom: bool = False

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
            "is_custom": self.is_custom,
        }


BUILTIN_FEEDER_IDS: frozenset[str] = frozenset({"cn_10kv_demo", "ieee13", "ieee34", "ieee123"})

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


def validate_dss_script(content: str, filename: str = "master.dss") -> None:
    """Sandbox validator blocking unsafe OpenDSS shell/file-escape directives in uploaded scripts."""
    raw_bytes = content.encode("utf-8", errors="ignore")
    if len(raw_bytes) > _MAX_DSS_BYTES:
        raise DSSSandboxError(f"DSS 文件 '{filename}' 超过 2 MB 安全上限。")

    for line_no, raw_line in enumerate(content.splitlines(), start=1):
        # Strip inline OpenDSS comments (! or //)
        line = raw_line.split("!", 1)[0].split("//", 1)[0].strip()
        if not line:
            continue
        if _FORBIDDEN_DSS_CMD.match(line):
            raise DSSSandboxError(
                f"安全护栏拦截：文件 '{filename}' 第 {line_no} 行包含禁止的 OpenDSS 系统/文件指令（{line[:40]}）。"
            )
        m = _REDIRECT_CMD.match(line)
        if m:
            target = m.group(1).strip().strip('"').strip("'")
            # Strip trailing inline arguments if any
            target = target.split()[0]
            if (
                ".." in target
                or target.startswith(("/", "\\"))
                or re.match(r"^[A-Za-z]:", target)
            ):
                raise DSSSandboxError(
                    f"安全护栏拦截：文件 '{filename}' 第 {line_no} 行包含越界路径引用 '{target}'，仅允许同目录相对文件名。"
                )


def register_custom_feeder(
    feeder_id: str,
    master_dss_content: str,
    staging_root: Path,
    *,
    name: str | None = None,
    nominal_kv: float = 10.0,
    frequency_hz: float = 50.0,
    substation_rated_kva: float = 5000.0,
    default_standard: str = "cn_dlt2041_2025",
    extra_files: dict[str, str] | None = None,
    recommended_der_buses: tuple[str, ...] = (),
) -> FeederSpec:
    """Validate, stage, and register a user-supplied custom OpenDSS feeder."""
    fid = feeder_id.strip().lower()
    if not _VALID_FEEDER_ID.match(fid):
        raise ValueError(f"非法 feeder_id '{feeder_id}'，需为 3–40 位字母/数字/下划线/短横线。")
    if fid in BUILTIN_FEEDER_IDS:
        raise ValueError(f"feeder_id '{fid}' 与内置标准算例重名，请使用其他名称（例如 custom_10kv）。")
    if nominal_kv <= 0 or substation_rated_kva <= 0:
        raise ValueError("nominal_kv 与 substation_rated_kva 必须大于 0。")

    validate_dss_script(master_dss_content, "master.dss")
    cleaned_extras: dict[str, str] = {}
    for fname, fcontent in (extra_files or {}).items():
        safe_name = Path(fname).name
        if safe_name != fname or ".." in fname:
            raise DSSSandboxError(f"附属文件名 '{fname}' 非法，仅允许纯文件名。")
        validate_dss_script(fcontent, safe_name)
        cleaned_extras[safe_name] = fcontent

    feeder_dir = (staging_root / fid).resolve()
    feeder_dir.mkdir(parents=True, exist_ok=True)
    master_path = feeder_dir / "master.dss"
    master_path.write_text(master_dss_content, encoding="utf-8")
    for safe_name, fcontent in cleaned_extras.items():
        (feeder_dir / safe_name).write_text(fcontent, encoding="utf-8")

    spec = FeederSpec(
        id=fid,
        name=name or f"自定义配电馈线 ({fid})",
        name_en=name or f"Custom Distribution Feeder ({fid})",
        nominal_kv=float(nominal_kv),
        frequency_hz=float(frequency_hz),
        substation_rated_kva=float(substation_rated_kva),
        region_hint="CN" if default_standard.startswith("cn_") else "US",
        default_standard=default_standard,
        master_dss=master_path,
        description=f"用户上传的自定义 OpenDSS 配电网模型（{nominal_kv} kV，参考容量 {substation_rated_kva:.0f} kVA）。",
        recommended_der_buses=tuple(recommended_der_buses),
        source_citation="User-supplied custom OpenDSS feeder (sandbox-validated).",
        is_custom=True,
    )
    with _REGISTRY_LOCK:
        FEEDER_REGISTRY[fid] = spec
    return spec


def unregister_custom_feeder(feeder_id: str) -> None:
    key = feeder_id.strip().lower()
    if key in BUILTIN_FEEDER_IDS:
        return
    with _REGISTRY_LOCK:
        FEEDER_REGISTRY.pop(key, None)


def derive_feeder_id_from_path(master_path: Path) -> str:
    """Derive a valid custom feeder_id from a local `.dss` file path."""
    stem = master_path.stem.lower()
    if stem in ("master", "main", "circuit"):
        stem = master_path.parent.name.lower() or "local_feeder"
    cleaned = re.sub(r"[^a-z0-9_-]+", "_", stem).strip("_-")
    if not cleaned or not cleaned[0].isalnum():
        cleaned = f"local_{cleaned or 'feeder'}"
    if len(cleaned) < 3:
        cleaned = f"local_{cleaned}"
    if cleaned in BUILTIN_FEEDER_IDS:
        cleaned = f"local_{cleaned}"
    return cleaned[:40]


def _extract_relative_references(content: str) -> tuple[list[str], list[str]]:
    """Return (dss_redirects, buscoords_files) referenced inside a sandbox-validated script."""
    redirects: list[str] = []
    buscoords: list[str] = []
    for raw_line in content.splitlines():
        line = raw_line.split("!", 1)[0].split("//", 1)[0].strip()
        if not line:
            continue
        m = _REDIRECT_CMD.match(line)
        if m:
            target = m.group(1).strip().strip('"').strip("'").split()[0]
            redirects.append(target)
            continue
        mb = _BUSCOORDS_CMD.match(line)
        if mb:
            target = mb.group(1).strip().strip('"').strip("'").split()[0]
            buscoords.append(target)
    return redirects, buscoords


def collect_local_dss_files(
    dss_path: str | Path,
    allowed_dirs: list[Path] | tuple[Path, ...],
) -> tuple[Path, str, dict[str, str]]:
    """Safely read a local `.dss` master file and its same-folder relative dependencies.

    Enforces:
    - Explicit directory allow-list (`allowed_dirs` must be non-empty)
    - Resolved-path containment inside an allowed directory (blocks symlink/path escapes)
    - Full `validate_dss_script` sandbox validation on the master and every redirected file
    """
    resolved_roots = [Path(d).expanduser().resolve() for d in allowed_dirs]
    if not resolved_roots:
        raise LocalPathNotAllowedError(
            "Local .dss loading is disabled by default. Launch VoltPilot with --allow-dir <folder> "
            "(or set VOLTPILOT_ALLOW_DIRS) to authorize reading local OpenDSS models."
        )

    master = Path(dss_path).expanduser().resolve()
    if not any(master.is_relative_to(root) for root in resolved_roots):
        raise LocalPathNotAllowedError(
            f"Path '{dss_path}' is outside authorized --allow-dir directories."
        )
    if not master.is_file():
        raise FileNotFoundError(f"Local OpenDSS file not found: '{dss_path}'.")
    if master.suffix.lower() != ".dss":
        raise DSSSandboxError(f"Expected a .dss file, got '{master.name}'.")

    base_dir = master.parent.resolve()
    master_content = master.read_text(encoding="utf-8", errors="replace")
    validate_dss_script(master_content, master.name)

    extra_files: dict[str, str] = {}
    queue: list[str] = []
    redirects, buscoords = _extract_relative_references(master_content)
    queue.extend(redirects)

    def _safe_companion(rel_name: str, *, validate_as_dss: bool) -> str | None:
        if (
            ".." in rel_name
            or "/" in rel_name
            or "\\" in rel_name
            or re.match(r"^[A-Za-z]:", rel_name)
        ):
            raise DSSSandboxError(
                f"Companion reference '{rel_name}' must be a flat filename in the same folder as '{master.name}'."
            )
        if rel_name in extra_files or rel_name == master.name:
            return None
        if len(extra_files) >= _MAX_LOCAL_COMPANION_FILES:
            raise DSSSandboxError(
                f"Exceeded maximum companion file limit ({_MAX_LOCAL_COMPANION_FILES}) for local feeder."
            )
        candidate = (base_dir / rel_name).resolve()
        if not candidate.is_relative_to(base_dir) or not any(
            candidate.is_relative_to(root) for root in resolved_roots
        ):
            raise DSSSandboxError(f"Companion file '{rel_name}' escapes authorized feeder directory.")
        if not candidate.is_file():
            raise FileNotFoundError(f"Referenced companion file '{rel_name}' not found next to '{master.name}'.")
        text = candidate.read_text(encoding="utf-8", errors="replace")
        if len(text.encode("utf-8", errors="ignore")) > _MAX_DSS_BYTES:
            raise DSSSandboxError(f"Companion file '{rel_name}' exceeds 2 MB safety limit.")
        if validate_as_dss:
            validate_dss_script(text, rel_name)
        extra_files[rel_name] = text
        return text

    for bc in buscoords:
        _safe_companion(bc, validate_as_dss=False)

    while queue:
        ref = queue.pop(0)
        text = _safe_companion(ref, validate_as_dss=True)
        if text is not None:
            sub_redirs, sub_bcs = _extract_relative_references(text)
            queue.extend(sub_redirs)
            for bc in sub_bcs:
                _safe_companion(bc, validate_as_dss=False)

    return master, master_content, extra_files


def list_feeders() -> list[str]:
    with _REGISTRY_LOCK:
        return list(FEEDER_REGISTRY.keys())


def get_feeder_spec(feeder_id: str) -> FeederSpec:
    key = feeder_id.strip().lower()
    with _REGISTRY_LOCK:
        if key not in FEEDER_REGISTRY:
            raise ValueError(f"Unknown feeder_id '{feeder_id}'. Available feeders: {list(FEEDER_REGISTRY.keys())}")
        return FEEDER_REGISTRY[key]
