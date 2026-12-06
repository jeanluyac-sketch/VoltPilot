"""Deterministic OpenDSS simulation engine, immutable RunStore, and physics guardrails."""

from __future__ import annotations

from concurrent.futures import Future
from datetime import datetime, timezone
import difflib
from hashlib import sha256
import json
import math
import os
from pathlib import Path
from queue import Queue
import re
import sqlite3
import threading
import uuid
from typing import Any, Callable, TypeVar

import numpy as np

from voltpilot.feeders.registry import FeederSpec, get_feeder_spec, list_feeders
from voltpilot.schemas import (
    BranchFlowSummary,
    BusVoltageSummary,
    DERModification,
    PowerFlowMetrics,
    RunSnapshot,
)
from voltpilot.standards import StandardProfile, load_standard_profile

_T = TypeVar("_T")

# The OpenDSS DLL binds thread-local state to the thread that imports it.
# Keep import and API calls on one worker. A daemon leaves that worker alive
# through Python shutdown, avoiding Windows access violations when a pool joins it.
_DSS_JOBS: Queue[Callable[[], None]] = Queue()
_DSS_START_LOCK = threading.Lock()
_DSS_MODULE: Any = None


def _process_dss_jobs() -> None:
    while True:
        _DSS_JOBS.get()()


_DSS_WORKER = threading.Thread(
    target=_process_dss_jobs, name="voltpilot-opendss", daemon=True
)


def _get_dss_on_worker() -> Any:
    """Import `dss` lazily on the dedicated OpenDSS worker thread only."""
    global _DSS_MODULE
    if _DSS_MODULE is None:
        import dss as dss_mod  # noqa: PLC0415

        _DSS_MODULE = dss_mod
    return _DSS_MODULE


def _run_on_dss_thread(fn: Callable[[], _T]) -> _T:
    """Execute a callable exclusively on the single persistent OpenDSS thread."""
    if threading.current_thread() is _DSS_WORKER:
        return fn()
    with _DSS_START_LOCK:
        if not _DSS_WORKER.is_alive():
            _DSS_WORKER.start()

    result: Future[_T] = Future()

    def execute() -> None:
        try:
            result.set_result(fn())
        except BaseException as error:
            result.set_exception(error)

    _DSS_JOBS.put(execute)
    return result.result()


class SimulationError(Exception):
    """Structured domain error returned cleanly to MCP / UI callers."""

    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}



def resolve_bus_name(requested_bus: str, all_buses: list[str]) -> str:
    """Return the feeder's canonical bus name or a structured rejection."""
    lookup = {bus.lower(): bus for bus in all_buses}
    key = requested_bus.strip().lower()
    if key in lookup:
        return lookup[key]

    suggestions = difflib.get_close_matches(key, lookup.keys(), n=5, cutoff=0.35)
    raise SimulationError(
        code="INVALID_BUS",
        message=f"母线 '{requested_bus}' 不存在于当前网架中。按防幻觉护栏拒绝继续仿真。",
        details={
            "requested_bus": requested_bus,
            "suggested_buses": [lookup[name] for name in suggestions] or all_buses[:8],
            "total_buses": len(all_buses),
        },
    )

class RunStore:
    """Thread-safe immutable snapshot ledger (in-memory or SQLite-backed) for No-Simulation-No-Issuance."""

    def __init__(self, persist_path: Path | None = None) -> None:
        self._lock = threading.RLock()
        self._runs: dict[str, RunSnapshot] = {}
        self._order: list[str] = []
        self._counter = 0
        self.persist_path: Path | None = Path(persist_path).resolve() if persist_path is not None else None
        if self.persist_path is not None:
            self._init_sqlite()
            self._load_from_sqlite()

    def _connect(self) -> sqlite3.Connection:
        assert self.persist_path is not None
        self.persist_path.parent.mkdir(parents=True, exist_ok=True)
        return sqlite3.connect(str(self.persist_path), timeout=10.0)

    def _init_sqlite(self) -> None:
        conn = self._connect()
        try:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS snapshots (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id TEXT UNIQUE NOT NULL,
                    timestamp_utc TEXT NOT NULL,
                    feeder_id TEXT NOT NULL,
                    label TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                )
                """
            )
            conn.commit()
        finally:
            conn.close()

    def _load_from_sqlite(self) -> None:
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT run_id, payload_json FROM snapshots ORDER BY seq ASC"
            ).fetchall()
        finally:
            conn.close()
        max_num = 0
        for rid, payload_json in rows:
            try:
                snap = RunSnapshot.model_validate_json(payload_json)
            except Exception:
                continue
            self._runs[rid] = snap
            self._order.append(rid)
            m = re.match(r"^vp_(\d+)_", rid)
            if m:
                max_num = max(max_num, int(m.group(1)))
        self._counter = max(max_num, len(self._order))

    def next_run_id(self) -> str:
        with self._lock:
            self._counter += 1
            short = uuid.uuid4().hex[:6]
            return f"vp_{self._counter:04d}_{short}"

    def save(self, snapshot: RunSnapshot) -> RunSnapshot:
        with self._lock:
            if snapshot.run_id in self._runs:
                raise SimulationError(
                    code="DUPLICATE_RUN_ID",
                    message=f"Run snapshot {snapshot.run_id!r} already exists.",
                )
            stored = snapshot.model_copy(deep=True)
            if self.persist_path is not None:
                conn = self._connect()
                try:
                    conn.execute(
                        "INSERT INTO snapshots (run_id, timestamp_utc, feeder_id, label, payload_json) VALUES (?, ?, ?, ?, ?)",
                        (
                            stored.run_id,
                            stored.timestamp_utc,
                            stored.feeder_id,
                            stored.label,
                            stored.model_dump_json(),
                        ),
                    )
                    conn.commit()
                except sqlite3.IntegrityError as exc:
                    raise SimulationError(
                        code="DUPLICATE_RUN_ID",
                        message=f"Run snapshot {snapshot.run_id!r} already exists in persistent ledger.",
                    ) from exc
                finally:
                    conn.close()
            self._runs[snapshot.run_id] = stored
            self._order.append(snapshot.run_id)
            return snapshot

    def export_bundle(self, run_ids: list[str]) -> dict[str, Any]:
        """Export verified snapshots into a tamper-evident reproducible JSON evidence bundle."""
        if not run_ids:
            raise SimulationError(code="NO_SIMULATION_EVIDENCE", message="至少需要提供 1 个有效 run_id 才能导出证据包。")
        snaps = [self.require(rid).model_dump() for rid in dict.fromkeys(run_ids)]
        canonical = json.dumps(snaps, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        digest = sha256(canonical.encode("utf-8")).hexdigest()
        return {
            "schema_version": "voltpilot-evidence-v0.4",
            "exported_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "snapshot_count": len(snaps),
            "run_ids": [s["run_id"] for s in snaps],
            "integrity_sha256": digest,
            "snapshots": snaps,
        }

    def import_bundle(self, bundle: dict[str, Any]) -> dict[str, Any]:
        """Verify integrity digest and import missing snapshots from a colleague's evidence bundle."""
        if not isinstance(bundle, dict) or "snapshots" not in bundle or not isinstance(bundle["snapshots"], list):
            raise SimulationError(code="INVALID_BUNDLE", message="证据包格式无效：缺少 snapshots 列表。")
        snaps_raw = bundle["snapshots"]
        expected_digest = bundle.get("integrity_sha256")
        if expected_digest:
            canonical = json.dumps(snaps_raw, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
            actual_digest = sha256(canonical.encode("utf-8")).hexdigest()
            if actual_digest != expected_digest:
                raise SimulationError(
                    code="BUNDLE_INTEGRITY_MISMATCH",
                    message="证据包 SHA-256 校验失败，内容可能已被修改，拒绝导入。",
                )
        imported: list[str] = []
        skipped: list[str] = []
        with self._lock:
            for item in snaps_raw:
                snap = RunSnapshot.model_validate(item)
                if snap.run_id in self._runs:
                    skipped.append(snap.run_id)
                    continue
                self.save(snap)
                imported.append(snap.run_id)
        return {"imported_run_ids": imported, "skipped_existing_run_ids": skipped}

    def get(self, run_id: str) -> RunSnapshot | None:
        with self._lock:
            snapshot = self._runs.get(run_id)
            return snapshot.model_copy(deep=True) if snapshot is not None else None

    def require(self, run_id: str) -> RunSnapshot:
        snap = self.get(run_id)
        if snap is None:
            raise SimulationError(
                code="INVALID_RUN_ID",
                message=f"未找到有效的物理仿真快照 run_id='{run_id}'。依据 No-Simulation-No-Issuance 护栏，拒绝签发未核验结果。",
                details={"available_run_ids": self.list_ids()[-10:]},
            )
        return snap

    def list_ids(self) -> list[str]:
        with self._lock:
            return list(self._order)

    def list_snapshots(self) -> list[RunSnapshot]:
        with self._lock:
            return [self._runs[rid].model_copy(deep=True) for rid in self._order]


class OpenDSSEngine:
    """Thread-safe deterministic OpenDSS wrapper with single-thread DLL affinity and physics guardrails."""

    def __init__(self, store: RunStore | None = None) -> None:
        self.store = store or RunStore()

    def _compile_feeder(self, spec: FeederSpec) -> Any:
        dss_mod = _get_dss_on_worker()
        engine = dss_mod.DSS
        prev_cwd = os.getcwd()
        try:
            engine.ClearAll()
            engine.Text.Command = f'Compile "{spec.master_dss.resolve()}"'
            if engine.Error.Number != 0:
                raise SimulationError(
                    code="DSS_COMPILE_ERROR",
                    message=f"OpenDSS 编译馈线 {spec.id} 失败: {engine.Error.Description}",
                )
            return engine
        finally:
            # OpenDSS `Compile` mutates process CWD to the .dss directory; always restore it.
            os.chdir(prev_cwd)

    def inspect_feeder(self, feeder_id: str) -> dict[str, Any]:
        """Compile a feeder and return verified structural metadata."""
        spec = get_feeder_spec(feeder_id)
        return _run_on_dss_thread(lambda: self._inspect_feeder_worker(spec))

    def _inspect_feeder_worker(self, spec: FeederSpec) -> dict[str, Any]:
        eng = self._compile_feeder(spec)
        ckt = eng.ActiveCircuit
        bus_names = list(ckt.AllBusNames)

        bus_catalog: list[dict[str, Any]] = []
        for bname in bus_names:
            ckt.SetActiveBus(bname)
            bus = ckt.ActiveBus
            nodes = [int(n) for n in bus.Nodes if int(n) in (1, 2, 3)]
            kv_ln = float(bus.kVBase)
            kv_ll = round(kv_ln * math.sqrt(3), 3) if kv_ln > 0 else 0.0
            bus_catalog.append(
                {
                    "bus": bname,
                    "phases": sorted(set(nodes)),
                    "kv_base_ll": kv_ll,
                    "distance_km": round(float(bus.Distance), 3),
                }
            )

        regulators = list(ckt.RegControls.AllNames)
        regulators = [r for r in regulators if r and r.lower() != "none"]
        transformers = list(ckt.Transformers.AllNames)
        transformers = [t for t in transformers if t and t.lower() != "none"]

        total_load_kw = 0.0
        loads = ckt.Loads
        if loads.Count > 0:
            idx = loads.First
            while idx > 0:
                total_load_kw += float(loads.kW)
                idx = loads.Next

        return {
            "feeder": spec.to_dict(),
            "bus_count": len(bus_names),
            "line_count": int(ckt.Lines.Count),
            "load_count": int(loads.Count),
            "baseline_nominal_load_kw": round(total_load_kw, 2),
            "transformers": transformers,
            "regulators": regulators,
            "available_feeders": list_feeders(),
            "recommended_der_buses": list(spec.recommended_der_buses),
            "buses_sample": bus_catalog[:25],
            "all_bus_names": bus_names,
        }

    @staticmethod
    def _resolve_bus(ckt: Any, requested_bus: str) -> tuple[str, list[int], float]:
        """Validate bus existence case-insensitively and return (canonical_name, phases, kv_base_ln)."""
        canonical = resolve_bus_name(requested_bus, list(ckt.AllBusNames))
        ckt.SetActiveBus(canonical)
        bus = ckt.ActiveBus
        nodes = sorted({int(n) for n in bus.Nodes if int(n) in (1, 2, 3)})
        kv_ln = float(bus.kVBase)
        return canonical, nodes, kv_ln

    @staticmethod
    def _apply_modifications(ckt: Any, eng: Any, modifications: list[DERModification]) -> list[str]:
        """Apply validated PV/EV/BESS modifications to the active OpenDSS circuit."""
        applied_notes: list[str] = []
        for idx, mod in enumerate(modifications, start=1):
            canonical_bus, avail_phases, kv_ln = OpenDSSEngine._resolve_bus(ckt, mod.bus)
            if kv_ln <= 0:
                raise SimulationError(
                    code="ZERO_KV_BASE",
                    message=f"母线 '{canonical_bus}' 基准电压为 0，无法接入分布式电源。",
                )

            if mod.phases == 3:
                if len(avail_phases) < 3:
                    raise SimulationError(
                        code="PHASE_MISMATCH",
                        message=(
                            f"母线 '{canonical_bus}' 仅具备相别 {avail_phases}，不支持三相 (phases=3) 接入。"
                            "请改为单相接入并指定对应 node_phase，或选择三相母线。"
                        ),
                        details={"bus": canonical_bus, "available_phases": avail_phases},
                    )
                bus_terminal = f"{canonical_bus}.1.2.3"
                kv_rating = kv_ln * math.sqrt(3)
            elif mod.phases == 1:
                chosen_phase = mod.node_phase if mod.node_phase is not None else avail_phases[0]
                if chosen_phase not in avail_phases:
                    raise SimulationError(
                        code="PHASE_MISMATCH",
                        message=f"母线 '{canonical_bus}' 不存在第 {chosen_phase} 相，合法相别为 {avail_phases}。",
                        details={"bus": canonical_bus, "available_phases": avail_phases},
                    )
                bus_terminal = f"{canonical_bus}.{chosen_phase}"
                kv_rating = kv_ln
            else:
                raise SimulationError(
                    code="UNSUPPORTED_PHASES",
                    message=f"暂仅支持 1 相或 3 相 DER 接入，收到 phases={mod.phases}。",
                )

            elem_name = mod.name or f"vp_{mod.der_type}_{idx}_{canonical_bus}"
            elem_name = elem_name.replace(".", "_").replace(" ", "_")

            if mod.der_type == "pv":
                if mod.kw < 0:
                    raise SimulationError(
                        code="INVALID_POWER",
                        message="光伏 (pv) 有功出力 kw 必须为非负数。",
                    )
                if mod.kw == 0 and mod.kvar == 0:
                    continue
                cmd = (
                    f"New Generator.{elem_name} bus1={bus_terminal} phases={mod.phases} "
                    f"kv={kv_rating:.6f} kw={mod.kw:.4f} kvar={mod.kvar:.4f} model=1 "
                    f"vminpu=0.75 vmaxpu=1.35"
                )
                eng.Text.Command = cmd
                applied_notes.append(
                    f"PV({elem_name}) @ {bus_terminal}: P=+{mod.kw:.1f} kW, Q={mod.kvar:+.1f} kvar"
                )

            elif mod.der_type == "ev":
                if mod.kw < 0:
                    raise SimulationError(
                        code="INVALID_POWER",
                        message="电动汽车充电桩 (ev) 负荷 kw 必须为非负数。",
                    )
                if mod.kw == 0 and mod.kvar == 0:
                    continue
                q_val = mod.kvar if mod.kvar != 0 else mod.kw * math.tan(math.acos(0.98))
                cmd = (
                    f"New Load.{elem_name} bus1={bus_terminal} phases={mod.phases} "
                    f"conn=wye model=1 kv={kv_rating:.6f} kw={mod.kw:.4f} kvar={q_val:.4f} "
                    f"vminpu=0.80 vmaxpu=1.35"
                )
                eng.Text.Command = cmd
                applied_notes.append(
                    f"EV({elem_name}) @ {bus_terminal}: P_load={mod.kw:.1f} kW, Q_load={q_val:.1f} kvar"
                )

            elif mod.der_type == "bess":
                if abs(mod.kw) < 1e-6 and abs(mod.kvar) < 1e-6:
                    continue
                if mod.kw < 0:
                    # BESS charging (absorbing excess power from grid)
                    cmd = (
                        f"New Load.{elem_name} bus1={bus_terminal} phases={mod.phases} "
                        f"conn=wye model=1 kv={kv_rating:.6f} kw={abs(mod.kw):.4f} kvar={-mod.kvar:.4f} "
                        f"vminpu=0.80 vmaxpu=1.35"
                    )
                    eng.Text.Command = cmd
                    applied_notes.append(
                        f"BESS-Charge({elem_name}) @ {bus_terminal}: P_absorb={abs(mod.kw):.1f} kW, Q={mod.kvar:+.1f} kvar"
                    )
                else:
                    # BESS discharging (injecting power into grid)
                    cmd = (
                        f"New Generator.{elem_name} bus1={bus_terminal} phases={mod.phases} "
                        f"kv={kv_rating:.6f} kw={mod.kw:.4f} kvar={mod.kvar:.4f} model=1 "
                        f"vminpu=0.75 vmaxpu=1.35"
                    )
                    eng.Text.Command = cmd
                    applied_notes.append(
                        f"BESS-Discharge({elem_name}) @ {bus_terminal}: P_inject=+{mod.kw:.1f} kW, Q={mod.kvar:+.1f} kvar"
                    )

            if eng.Error.Number != 0:
                raise SimulationError(
                    code="DSS_MODIFICATION_ERROR",
                    message=f"向 OpenDSS 添加元件 {elem_name} 失败: {eng.Error.Description}",
                )

        return applied_notes

    @staticmethod
    def _extract_bus_voltages(ckt: Any) -> list[BusVoltageSummary]:
        """Extract per-bus voltages (p.u.) and exact GB/T 15543 negative-sequence unbalance."""
        summaries: list[BusVoltageSummary] = []
        a_rot = complex(-0.5, math.sqrt(3) / 2.0)
        a2_rot = a_rot * a_rot

        for bname in ckt.AllBusNames:
            ckt.SetActiveBus(bname)
            bus = ckt.ActiveBus
            kv_ln = float(bus.kVBase)
            if kv_ln <= 0:
                continue

            nodes = [int(n) for n in bus.Nodes]
            raw_pu = list(bus.puVmagAngle)  # [mag1, ang1, mag2, ang2, ...]
            raw_v = list(bus.Voltages)      # [re1, im1, re2, im2, ...]

            phase_mags: dict[int, float] = {}
            phase_phasors: dict[int, complex] = {}
            for i, node_num in enumerate(nodes):
                if node_num not in (1, 2, 3):
                    continue
                mag_pu = float(raw_pu[2 * i])
                if mag_pu <= 1e-6:
                    continue
                phase_mags[node_num] = mag_pu
                phase_phasors[node_num] = complex(float(raw_v[2 * i]), float(raw_v[2 * i + 1]))

            if not phase_mags:
                continue

            mags = list(phase_mags.values())
            unbalance_pct: float | None = None
            if 1 in phase_phasors and 2 in phase_phasors and 3 in phase_phasors:
                va, vb, vc = phase_phasors[1], phase_phasors[2], phase_phasors[3]
                v1 = (va + a_rot * vb + a2_rot * vc) / 3.0
                v2 = (va + a2_rot * vb + a_rot * vc) / 3.0
                if abs(v1) > 1e-6:
                    unbalance_pct = 100.0 * abs(v2) / abs(v1)

            summaries.append(
                BusVoltageSummary(
                    bus=bname,
                    distance_km=round(float(bus.Distance), 4),
                    kv_base_ll=round(kv_ln * math.sqrt(3), 3),
                    phases=sorted(phase_mags.keys()),
                    v_min_pu=round(min(mags), 5),
                    v_max_pu=round(max(mags), 5),
                    v_mean_pu=round(float(np.mean(mags)), 5),
                    unbalance_pct=round(unbalance_pct, 3) if unbalance_pct is not None else None,
                )
            )

        summaries.sort(key=lambda item: (item.distance_km, item.bus))
        return summaries

    @staticmethod
    def _extract_branches_and_coords(
        ckt: Any,
    ) -> tuple[list[BranchFlowSummary], dict[str, tuple[float, float]]]:
        """Extract topology branch edges with thermal loading and optional OpenDSS bus coordinates."""
        unit_to_km = {
            1: 1.609344,   # mi
            2: 0.3048,     # kft
            3: 1.0,        # km
            4: 0.001,      # m
            5: 0.0003048,  # ft
        }
        branches: list[BranchFlowSummary] = []

        lines = ckt.Lines
        if lines.Count > 0:
            idx = lines.First
            while idx > 0:
                lname = str(lines.Name)
                b1 = str(lines.Bus1).split(".", 1)[0].strip()
                b2 = str(lines.Bus2).split(".", 1)[0].strip()
                norm_amps = float(lines.NormAmps)
                elem = ckt.ActiveCktElement
                n_phases = int(elem.NumPhases)
                cmags = list(elem.CurrentsMagAng)
                t1_mags = [float(cmags[2 * k]) for k in range(min(n_phases, len(cmags) // 2))]
                max_amps = max(t1_mags) if t1_mags else 0.0
                loading = (100.0 * max_amps / norm_amps) if norm_amps > 0 else 0.0
                raw_len = float(lines.Length)
                factor = unit_to_km.get(int(lines.Units), 0.0)
                length_km = round(raw_len * factor, 4) if factor > 0 else None
                if b1 and b2 and b1.lower() != b2.lower():
                    branches.append(
                        BranchFlowSummary(
                            name=f"Line.{lname}",
                            kind="line",
                            bus1=b1,
                            bus2=b2,
                            phases=n_phases,
                            loading_pct=round(loading, 2),
                            current_amps=round(max_amps, 2),
                            norm_amps=round(norm_amps, 2) if norm_amps > 0 else None,
                            length_km=length_km,
                        )
                    )
                idx = lines.Next

        xfmrs = ckt.Transformers
        if xfmrs.Count > 0:
            idx = xfmrs.First
            while idx > 0:
                xname = str(xfmrs.Name)
                rated_kva = float(xfmrs.kVA)
                elem = ckt.ActiveCktElement
                n_phases = int(elem.NumPhases)
                raw_buses = [str(b).split(".", 1)[0].strip() for b in elem.BusNames]
                distinct_buses = list(dict.fromkeys(b for b in raw_buses if b))
                if len(distinct_buses) >= 2:
                    powers = list(elem.Powers)
                    n_cond = int(elem.NumConductors)
                    p_t1 = sum(float(powers[2 * k]) for k in range(min(n_cond, len(powers) // 2)))
                    q_t1 = sum(float(powers[2 * k + 1]) for k in range(min(n_cond, len(powers) // 2)))
                    s_kva = math.hypot(p_t1, q_t1)
                    loading = (100.0 * s_kva / rated_kva) if rated_kva > 0 else 0.0
                    branches.append(
                        BranchFlowSummary(
                            name=f"Transformer.{xname}",
                            kind="transformer",
                            bus1=distinct_buses[0],
                            bus2=distinct_buses[1],
                            phases=n_phases,
                            loading_pct=round(loading, 2),
                        )
                    )
                idx = xfmrs.Next

        bus_coords: dict[str, tuple[float, float]] = {}
        for bname in ckt.AllBusNames:
            ckt.SetActiveBus(bname)
            bus = ckt.ActiveBus
            if bool(bus.Coorddefined):
                bx, by = float(bus.x), float(bus.y)
                if math.isfinite(bx) and math.isfinite(by):
                    bus_coords[str(bname)] = (round(bx, 4), round(by, 4))

        return branches, bus_coords

    def solve_fault_study(
        self,
        feeder_id: str,
        target_bus: str | None = None,
        modifications: list[DERModification] | None = None,
    ) -> dict[str, Any]:
        """Run OpenDSS native FaultStudy on the passive network and validate bus/DER metadata."""
        spec = get_feeder_spec(feeder_id)
        mods = list(modifications or [])
        return _run_on_dss_thread(lambda: self._solve_fault_study_worker(spec, target_bus, mods))

    def _solve_fault_study_worker(
        self,
        spec: FeederSpec,
        target_bus: str | None,
        mods: list[DERModification],
    ) -> dict[str, Any]:
        eng = self._compile_feeder(spec)
        ckt = eng.ActiveCircuit
        all_buses = list(ckt.AllBusNames)

        canonical_target: str | None = None
        if target_bus is not None:
            canonical_target = resolve_bus_name(target_bus, all_buses)

        validated_mods: list[dict[str, Any]] = []
        for mod in mods:
            c_bus, avail_phases, kv_ln = self._resolve_bus(ckt, mod.bus)
            if kv_ln <= 0:
                raise SimulationError(
                    code="ZERO_KV_BASE",
                    message=f"母线 '{c_bus}' 基准电压为 0，无法接入分布式电源。",
                )
            if mod.phases == 3 and len(avail_phases) < 3:
                raise SimulationError(
                    code="PHASE_MISMATCH",
                    message=f"母线 '{c_bus}' 仅具备相别 {avail_phases}，不支持三相 (phases=3) 接入。",
                    details={"bus": c_bus, "available_phases": avail_phases},
                )
            if mod.phases == 1:
                chosen = mod.node_phase if mod.node_phase is not None else avail_phases[0]
                if chosen not in avail_phases:
                    raise SimulationError(
                        code="PHASE_MISMATCH",
                        message=f"母线 '{c_bus}' 不存在第 {chosen} 相，合法相别为 {avail_phases}。",
                        details={"bus": c_bus, "available_phases": avail_phases},
                    )
            if mod.der_type in ("pv", "ev") and mod.kw < 0:
                raise SimulationError(
                    code="INVALID_POWER",
                    message=f"{mod.der_type} 有功功率 kw 必须为非负数。",
                )
            validated_mods.append(
                {
                    "bus": c_bus,
                    "der_type": mod.der_type,
                    "kw": float(mod.kw),
                    "phases": int(mod.phases),
                    "kv_base_ln": kv_ln,
                    "kv_base_ll": kv_ln * math.sqrt(3),
                }
            )

        eng.Text.Command = "Solve Mode=FaultStudy"
        if eng.Error.Number != 0:
            raise SimulationError(
                code="DSS_FAULT_STUDY_ERROR",
                message=f"OpenDSS 短路电流计算失败: {eng.Error.Description}",
            )

        bus_faults: list[dict[str, Any]] = []
        for bname in all_buses:
            ckt.SetActiveBus(bname)
            bus = ckt.ActiveBus
            kv_ln = float(bus.kVBase)
            if kv_ln <= 0:
                continue
            nodes = sorted({int(n) for n in bus.Nodes if int(n) in (1, 2, 3)})
            if not nodes:
                continue
            kv_ll = kv_ln * math.sqrt(3)
            raw_isc = list(bus.Isc)
            mags_a = [
                math.hypot(float(raw_isc[2 * i]), float(raw_isc[2 * i + 1]))
                for i in range(len(raw_isc) // 2)
            ]
            max_isc_ka = (max(mags_a) / 1000.0) if mags_a else 0.0

            z1_raw = list(bus.Zsc1)
            z0_raw = list(bus.Zsc0)
            zsc1 = complex(float(z1_raw[0]), float(z1_raw[1])) if len(z1_raw) >= 2 else 0j
            zsc0 = complex(float(z0_raw[0]), float(z0_raw[1])) if len(z0_raw) >= 2 else 0j

            if len(nodes) >= 3:
                isc3_ka: float | None = max_isc_ka
                mvasc3_mva: float | None = math.sqrt(3) * kv_ll * max_isc_ka
                denom_slg = abs(2.0 * zsc1 + zsc0)
                if denom_slg > 1e-9 and abs(zsc1) > 1e-9 and max_isc_ka > 0:
                    v_pre_ln_kv = max_isc_ka * abs(zsc1)
                    isc1_ka = 3.0 * v_pre_ln_kv / denom_slg
                else:
                    isc1_ka = max_isc_ka
                xr_ratio = (zsc1.imag / zsc1.real) if abs(zsc1.real) > 1e-9 else None
            else:
                isc3_ka = None
                mvasc3_mva = None
                isc1_ka = max_isc_ka
                xr_ratio = None

            bus_faults.append(
                {
                    "bus": str(bname),
                    "distance_km": round(float(bus.Distance), 4),
                    "kv_base_ll": round(kv_ll, 3),
                    "kv_base_ln": round(kv_ln, 4),
                    "phases": nodes,
                    "isc3_base_ka": round(isc3_ka, 4) if isc3_ka is not None else None,
                    "isc1_base_ka": round(isc1_ka, 4),
                    "mvasc3_mva": round(mvasc3_mva, 2) if mvasc3_mva is not None else None,
                    "zsc1_mag_ohm": round(abs(zsc1), 4) if abs(zsc1) > 0 else None,
                    "zsc0_mag_ohm": round(abs(zsc0), 4) if abs(zsc0) > 0 else None,
                    "xr_ratio": round(xr_ratio, 2) if xr_ratio is not None else None,
                }
            )

        bus_faults.sort(key=lambda item: (item["distance_km"], item["bus"]))
        return {
            "feeder": spec.to_dict(),
            "canonical_target_bus": canonical_target,
            "validated_modifications": validated_mods,
            "bus_faults": bus_faults,
        }

    @staticmethod
    def _extract_metrics(
        ckt: Any,
        spec: FeederSpec,
        bus_voltages: list[BusVoltageSummary],
        converged: bool,
    ) -> PowerFlowMetrics:
        if not converged or not bus_voltages:
            return PowerFlowMetrics(converged=False, substation_rated_kva=spec.substation_rated_kva)

        # Exclude rigid HV sourcebus from distribution min/max screening when MV buses exist
        screen_buses = [
            b for b in bus_voltages
            if b.bus.lower() not in ("sourcebus", "src_110")
        ] or bus_voltages

        v_min_item = min(screen_buses, key=lambda b: b.v_min_pu)
        v_max_item = max(screen_buses, key=lambda b: b.v_max_pu)

        # Physical collapse guard (OpenDSS may converge to a collapsed Vminpu floor under extreme overload)
        if v_min_item.v_min_pu < 0.40 or v_max_item.v_max_pu > 1.80:
            return PowerFlowMetrics(converged=False, substation_rated_kva=spec.substation_rated_kva)

        # OpenDSS TotalPower is negative when source supplies load, positive when feeder exports reverse power
        tp = ckt.TotalPower
        sub_p_kw = -float(tp[0])
        sub_q_kvar = -float(tp[1])
        sub_s_kva = math.hypot(sub_p_kw, sub_q_kvar)
        sub_loading_pct = 100.0 * sub_s_kva / spec.substation_rated_kva

        reverse_kw = max(0.0, -sub_p_kw)
        reverse_loading_pct = 100.0 * reverse_kw / spec.substation_rated_kva

        losses_raw = ckt.Losses  # watts, vars
        losses_kw = float(losses_raw[0]) / 1000.0

        # Active loads & generators
        total_load_kw = 0.0
        if ckt.Loads.Count > 0:
            idx = ckt.Loads.First
            while idx > 0:
                total_load_kw += float(ckt.Loads.kW)
                idx = ckt.Loads.Next

        total_gen_kw = 0.0
        if ckt.Generators.Count > 0:
            idx = ckt.Generators.First
            while idx > 0:
                total_gen_kw += float(ckt.Generators.kW)
                idx = ckt.Generators.Next

        denom_kw = max(abs(sub_p_kw), total_load_kw, total_gen_kw, 1.0)
        loss_pct = 100.0 * losses_kw / denom_kw

        # Max line thermal loading
        max_line_pct = 0.0
        max_line_name: str | None = None
        lines = ckt.Lines
        if lines.Count > 0:
            idx = lines.First
            while idx > 0:
                lname = lines.Name
                norm_amps = float(lines.NormAmps)
                if norm_amps > 0:
                    elem = ckt.ActiveCktElement
                    n_phases = int(elem.NumPhases)
                    cmags = list(elem.CurrentsMagAng)
                    # First terminal phase current magnitudes are at even indices 0..2*n_phases-2
                    t1_mags = [float(cmags[2 * k]) for k in range(min(n_phases, len(cmags) // 2))]
                    if t1_mags:
                        loading = 100.0 * max(t1_mags) / norm_amps
                        if loading > max_line_pct:
                            max_line_pct = loading
                            max_line_name = lname
                idx = lines.Next

        # Max 3-phase unbalance
        unbal_candidates = [b for b in screen_buses if b.unbalance_pct is not None]
        if unbal_candidates:
            worst_u = max(unbal_candidates, key=lambda b: b.unbalance_pct or 0.0)
            max_unbal = worst_u.unbalance_pct
            max_unbal_bus = worst_u.bus
        else:
            max_unbal = 0.0
            max_unbal_bus = None

        # Regulator / transformer tap snapshot
        taps: dict[str, float] = {}
        regs = ckt.RegControls
        if regs.Count > 0:
            idx = regs.First
            while idx > 0:
                rname = regs.Name
                xfm = regs.Transformer
                wdg = int(regs.Winding)
                ckt.Transformers.Name = xfm
                ckt.Transformers.Wdg = wdg
                taps[f"{rname}({xfm})"] = round(float(ckt.Transformers.Tap), 5)
                idx = regs.Next

        return PowerFlowMetrics(
            converged=True,
            v_min_pu=round(v_min_item.v_min_pu, 5),
            v_min_bus=v_min_item.bus,
            v_max_pu=round(v_max_item.v_max_pu, 5),
            v_max_bus=v_max_item.bus,
            total_load_kw=round(total_load_kw, 2),
            total_gen_kw=round(total_gen_kw, 2),
            substation_p_kw=round(sub_p_kw, 2),
            substation_q_kvar=round(sub_q_kvar, 2),
            substation_s_kva=round(sub_s_kva, 2),
            substation_rated_kva=spec.substation_rated_kva,
            substation_loading_pct=round(sub_loading_pct, 2),
            reverse_power_kw=round(reverse_kw, 2),
            reverse_loading_pct=round(reverse_loading_pct, 2),
            losses_kw=round(losses_kw, 2),
            loss_pct=round(loss_pct, 2),
            max_line_loading_pct=round(max_line_pct, 2),
            max_line_name=max_line_name,
            max_unbalance_pct=round(max_unbal, 3) if max_unbal is not None else None,
            max_unbalance_bus=max_unbal_bus,
            regulator_taps=taps,
        )

    def run_power_flow(
        self,
        feeder_id: str,
        standard_profile: str | StandardProfile = "cn_dlt2041_2025",
        load_scale: float = 1.0,
        modifications: list[DERModification] | None = None,
        label: str = "baseline",
        reg_vreg_delta: float | None = None,
        mitigation_applied: str | None = None,
        mitigation_params: dict[str, Any] | None = None,
        param_provenance: dict[str, str] | None = None,
        save_snapshot: bool = True,
    ) -> RunSnapshot:
        """Compile feeder, apply load scaling & DERs, solve power flow, evaluate compliance, store snapshot."""
        if load_scale <= 0 or load_scale > 10.0:
            raise SimulationError(
                code="INVALID_LOAD_SCALE",
                message=f"负荷倍率 load_scale={load_scale} 超出合理范围 (0, 10.0]。",
            )

        spec = get_feeder_spec(feeder_id)
        std = load_standard_profile(standard_profile) if isinstance(standard_profile, str) else standard_profile
        mods = list(modifications or [])
        valid_levels = {"measured", "assumed", "default"}
        provenance: dict[str, Any] = {
            "feeder_model": "assumed" if spec.is_custom else "default",
            "load_scale": "assumed" if abs(load_scale - 1.0) > 1e-6 else "default",
            "der_modifications": "assumed" if mods else "default",
            "standard_profile": "default",
        }
        for k, v in (param_provenance or {}).items():
            if v not in valid_levels:
                raise SimulationError(
                    code="INVALID_PROVENANCE",
                    message=f"参数来源标签 '{k}={v}' 非法，仅支持 measured（实测）、assumed（假设）或 default（默认）。",
                )
            provenance[k] = v

        return _run_on_dss_thread(
            lambda: self._run_power_flow_worker(
                spec=spec,
                std=std,
                load_scale=load_scale,
                mods=mods,
                label=label,
                reg_vreg_delta=reg_vreg_delta,
                mitigation_applied=mitigation_applied,
                mitigation_params=mitigation_params,
                param_provenance=provenance,
                save_snapshot=save_snapshot,
            )
        )

    def _run_power_flow_worker(
        self,
        spec: FeederSpec,
        std: StandardProfile,
        load_scale: float,
        mods: list[DERModification],
        label: str,
        reg_vreg_delta: float | None,
        mitigation_applied: str | None,
        mitigation_params: dict[str, Any] | None,
        param_provenance: dict[str, Any],
        save_snapshot: bool,
    ) -> RunSnapshot:
        eng = self._compile_feeder(spec)
        ckt = eng.ActiveCircuit
        sol = ckt.Solution

        # Apply uniform load scaling
        if abs(load_scale - 1.0) > 1e-6:
            sol.LoadMult = float(load_scale)

        # Apply optional OLTC / RegControl setpoint shift
        reg_notes: list[str] = []
        if reg_vreg_delta is not None and abs(reg_vreg_delta) > 1e-6:
            regs = ckt.RegControls
            if regs.Count > 0:
                idx = regs.First
                while idx > 0:
                    old_vreg = float(regs.ForwardVreg)
                    new_vreg = max(108.0, min(130.0, old_vreg + reg_vreg_delta))
                    regs.ForwardVreg = new_vreg
                    reg_notes.append(f"RegControl.{regs.Name}: vreg {old_vreg:.1f} -> {new_vreg:.1f} V")
                    idx = regs.Next

        mod_notes = self._apply_modifications(ckt, eng, mods)

        eng.Text.Command = "Set MaxIterations=60 MaxControlIter=60"
        sol.Solve()
        converged = bool(sol.Converged)

        bus_voltages = self._extract_bus_voltages(ckt) if converged else []
        metrics = self._extract_metrics(ckt, spec, bus_voltages, converged)
        converged = metrics.converged
        branches: list[BranchFlowSummary] = []
        bus_coords: dict[str, tuple[float, float]] = {}
        if converged and save_snapshot:
            branches, bus_coords = self._extract_branches_and_coords(ckt)

        # Re-evaluate compliance on verified metrics
        screen_buses = [
            b for b in bus_voltages
            if b.bus.lower() not in ("sourcebus", "src_110")
        ] or bus_voltages
        compliance = std.evaluate(metrics, screen_buses)

        assumptions = [
            f"稳态典型断面潮流仿真（OpenDSS Snapshot Mode，load_scale={load_scale:.2f}）",
            f"合规标准：{std.name}（有效电压范围 {std.v_min_pu:.2f}–{std.v_max_pu:.2f} p.u.，反向负载率绿/黄/红阈值 {std.reverse_green_max_pct:.0f}%/{std.reverse_red_min_pct:.0f}%）",
            f"主变/首端参考额定容量：{spec.substation_rated_kva:.0f} kVA",
        ]
        if mod_notes:
            assumptions.append("已接入元件：" + "; ".join(mod_notes))
        if reg_notes:
            assumptions.append("调压器设定点调整：" + "; ".join(reg_notes))
        if std.disclaimer:
            assumptions.append(std.disclaimer)

        feeder_hash: str | None = None
        if save_snapshot and spec.master_dss.is_file():
            feeder_hash = sha256(spec.master_dss.read_bytes()).hexdigest()[:16]

        snapshot = RunSnapshot(
            run_id=self.store.next_run_id(),
            timestamp_utc=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            feeder_id=spec.id,
            feeder_sha256=feeder_hash,
            standard_profile=std.id,
            standard_settings=std.raw,
            label=label,
            load_scale=load_scale,
            modifications=mods,
            mitigation_applied=mitigation_applied,
            mitigation_params=dict(mitigation_params or {}),
            param_provenance=dict(param_provenance),
            converged=converged,
            metrics=metrics,
            compliance=compliance,
            bus_voltages=screen_buses,
            branches=branches,
            bus_coords=bus_coords,
            assumptions=assumptions,
        )

        if save_snapshot:
            self.store.save(snapshot)
        return snapshot
