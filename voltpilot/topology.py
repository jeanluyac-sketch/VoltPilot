"""Pure-Python radial single-line topology layout & static/interactive heatmaps for VoltPilot v0.3."""

from __future__ import annotations

from collections import deque
from math import isclose, sqrt
from pathlib import Path
from typing import Any

import matplotlib
matplotlib.use("Agg")
from matplotlib.lines import Line2D
import matplotlib.pyplot as plt

from voltpilot.engine import SimulationError
from voltpilot.schemas import BranchFlowSummary, BusVoltageSummary, RunSnapshot
from voltpilot.standards import StandardProfile, snapshot_standard


GRADE_NODE_COLORS = {
    "GREEN": "#16a34a",
    "YELLOW": "#d97706",
    "RED": "#dc2626",
    "SOURCE": "#1e293b",
    "UNKNOWN": "#64748b",
}


def _configure_fonts() -> None:
    plt.rcParams["font.sans-serif"] = [
        "Microsoft YaHei",
        "SimHei",
        "DejaVu Sans",
        "Arial",
    ]
    plt.rcParams["axes.unicode_minus"] = False


def _bus_voltage_grade(bv: BusVoltageSummary | None, std: StandardProfile) -> str:
    if bv is None:
        return "SOURCE"
    single_phase_220v = len(bv.phases) == 1 and isclose(bv.kv_base_ll, 0.22 * sqrt(3), abs_tol=0.001)
    v_min = std.lv_1ph_min_pu if single_phase_220v else std.v_min_pu
    v_max = std.lv_1ph_max_pu if single_phase_220v else std.v_max_pu
    warn_min = v_min + (std.v_warn_min_pu - std.v_min_pu)
    warn_max = v_max - (std.v_max_pu - std.v_warn_max_pu)
    if bv.v_max_pu > v_max or bv.v_min_pu < v_min:
        return "RED"
    if bv.unbalance_pct is not None and bv.unbalance_pct >= std.unbalance_short_max_pct:
        return "RED"
    if bv.v_max_pu > warn_max or bv.v_min_pu < warn_min:
        return "YELLOW"
    if bv.unbalance_pct is not None and bv.unbalance_pct > std.unbalance_normal_max_pct:
        return "YELLOW"
    return "GREEN"


def _branch_color_and_width(br: BranchFlowSummary) -> tuple[str, float]:
    if br.kind == "transformer":
        if br.loading_pct >= 100.0:
            return "#dc2626", 4.6
        if br.loading_pct >= 80.0:
            return "#d97706", 3.8
        return "#4f46e5", 3.2
    pct = br.loading_pct
    if pct >= 100.0:
        return "#dc2626", 4.8
    if pct >= 80.0:
        return "#d97706", 3.8
    if pct >= 50.0:
        return "#0284c7", 3.0
    return "#64748b", 2.1


def _collect_der_tags(snapshot: RunSnapshot) -> dict[str, list[str]]:
    tags: dict[str, list[str]] = {}
    for mod in snapshot.modifications:
        key = mod.bus.lower()
        if mod.der_type == "pv":
            if mod.kw > 0:
                q_str = f" Q{mod.kvar:+.0f}" if abs(mod.kvar) > 1.0 else ""
                tags.setdefault(key, []).append(f"PV {mod.kw:.0f}kW{q_str}")
            elif abs(mod.kvar) > 1.0:
                tags.setdefault(key, []).append(f"SVG {mod.kvar:+.0f}kvar")
        elif mod.der_type == "ev" and mod.kw > 0:
            tags.setdefault(key, []).append(f"EV {mod.kw:.0f}kW")
        elif mod.der_type == "bess" and abs(mod.kw) > 0.5:
            mode = "chg" if mod.kw < 0 else "dis"
            tags.setdefault(key, []).append(f"BESS {abs(mod.kw):.0f}kW({mode})")
    return tags


def compute_feeder_layout(snapshot: RunSnapshot) -> dict[str, tuple[float, float]]:
    """Compute clean non-overlapping 2D single-line coordinates using OpenDSS coords or radial tree BFS."""
    nodes_set: set[str] = {b.bus for b in snapshot.bus_voltages}
    for br in snapshot.branches:
        nodes_set.add(br.bus1)
        nodes_set.add(br.bus2)
    all_nodes = sorted(nodes_set)
    if not all_nodes:
        return {}

    # 1. Use true OpenDSS coordinates when defined for at least 80% of buses
    coord_lookup = {k.lower(): v for k, v in snapshot.bus_coords.items()}
    matched = {n: coord_lookup[n.lower()] for n in all_nodes if n.lower() in coord_lookup}
    if len(matched) >= max(2, int(0.8 * len(all_nodes))):
        xs = [p[0] for p in matched.values()]
        ys = [p[1] for p in matched.values()]
        span_x = max(xs) - min(xs)
        span_y = max(ys) - min(ys)
        if span_x > 1e-6 or span_y > 1e-6:
            scale = max(span_x, span_y, 1.0)
            cx, cy = (min(xs) + max(xs)) / 2.0, (min(ys) + max(ys)) / 2.0
            pos = {n: ((p[0] - cx) / scale * 10.0, (p[1] - cy) / scale * 6.0) for n, p in matched.items()}
            # Place any unmapped bus near its neighbor
            for br in snapshot.branches:
                if br.bus1 in pos and br.bus2 not in pos:
                    px, py = pos[br.bus1]
                    pos[br.bus2] = (px + 0.35, py)
                elif br.bus2 in pos and br.bus1 not in pos:
                    px, py = pos[br.bus2]
                    pos[br.bus1] = (px - 0.35, py)
            for idx, n in enumerate(all_nodes):
                pos.setdefault(n, (0.0, float(idx) * 0.3))
            return pos

    # 2. Pure-Python hierarchical radial tree layout (longest trunk along y=0, alternating laterals)
    canonical = {n.lower(): n for n in all_nodes}
    adj: dict[str, list[str]] = {n: [] for n in all_nodes}
    for br in snapshot.branches:
        u = canonical.get(br.bus1.lower(), br.bus1)
        v = canonical.get(br.bus2.lower(), br.bus2)
        if u != v:
            if v not in adj[u]:
                adj[u].append(v)
            if u not in adj[v]:
                adj[v].append(u)
    for n in adj:
        adj[n].sort()

    bv_map = {b.bus.lower(): b for b in snapshot.bus_voltages}

    def _pick_root() -> str:
        for preferred in ("src_110", "sourcebus", "sub", "b0_sub", "650", "800", "150"):
            if preferred in canonical:
                return canonical[preferred]
        xf_sources = [br.bus1 for br in snapshot.branches if br.kind == "transformer"]
        if xf_sources:
            return canonical.get(xf_sources[0].lower(), xf_sources[0])
        return min(all_nodes, key=lambda n: (bv_map[n.lower()].distance_km if n.lower() in bv_map else -1.0, n))

    root = _pick_root()

    # Build BFS spanning forest (handles disconnected micro-islands gracefully)
    children: dict[str, list[str]] = {n: [] for n in all_nodes}
    depth: dict[str, int] = {}
    visited: set[str] = set()
    roots: list[str] = []

    def _bfs(start: str) -> None:
        roots.append(start)
        q: deque[str] = deque([start])
        visited.add(start)
        depth[start] = 0
        while q:
            u = q.popleft()
            for v in adj[u]:
                if v not in visited:
                    visited.add(v)
                    depth[v] = depth[u] + 1
                    children[u].append(v)
                    q.append(v)

    _bfs(root)
    for n in all_nodes:
        if n not in visited:
            _bfs(n)

    # Subtree height & leaf-width (iterative post-order avoids recursion limit on long chains)
    order: list[str] = []
    for r in roots:
        stack = [r]
        while stack:
            u = stack.pop()
            order.append(u)
            stack.extend(children[u])

    height: dict[str, int] = {}
    leaves: dict[str, int] = {}
    for u in reversed(order):
        ch = children[u]
        if not ch:
            height[u] = 0
            leaves[u] = 1
        else:
            height[u] = 1 + max(height[c] for c in ch)
            leaves[u] = sum(leaves[c] for c in ch)

    # Pin main trunk (deepest child at each step from primary root) at y = 0.0
    y_pos: dict[str, float] = {}
    x_pos: dict[str, float] = {}
    side_toggle = 1.0

    def _assign_subtree(u: str, y_center: float, is_trunk: bool, y_step: float) -> None:
        nonlocal side_toggle
        y_pos[u] = y_center
        ch = children[u]
        if not ch:
            return
        if is_trunk:
            # Deepest child stays along y=0.0; laterals alternate cleanly above (+y) and below (-y)
            ch_sorted = sorted(ch, key=lambda c: (height[c], leaves[c]), reverse=True)
            main_child = ch_sorted[0]
            _assign_subtree(main_child, y_center, True, y_step)
            up_cursor = y_center + y_step
            down_cursor = y_center - y_step
            for lat in ch_sorted[1:]:
                span = max(1.0, float(leaves[lat])) * (y_step * 0.85)
                if side_toggle > 0:
                    target_y = up_cursor + (span - y_step * 0.85) * 0.5
                    up_cursor += span + y_step * 0.35
                else:
                    target_y = down_cursor - (span - y_step * 0.85) * 0.5
                    down_cursor -= span + y_step * 0.35
                side_toggle *= -1.0
                _assign_subtree(lat, target_y, False, y_step * 0.85)
        else:
            direction = 1.0 if y_center >= 0 else -1.0
            total_l = sum(leaves[c] for c in ch)
            ch_sorted = sorted(ch, key=lambda c: (height[c], leaves[c]), reverse=True)
            if len(ch_sorted) == 1:
                _assign_subtree(ch_sorted[0], y_center, False, y_step)
            else:
                offset = -(total_l - 1) * 0.5 * y_step * 0.8
                for c in ch_sorted:
                    c_span = leaves[c] * y_step * 0.8
                    cy = y_center + direction * (offset + c_span * 0.5 - y_step * 0.4)
                    offset += c_span
                    _assign_subtree(c, cy, False, max(0.45, y_step * 0.85))

    base_y_step = 1.25 if len(all_nodes) <= 25 else (1.05 if len(all_nodes) <= 50 else 0.9)
    for r_idx, r in enumerate(roots):
        _assign_subtree(r, 0.0 if r_idx == 0 else -3.5 - r_idx * 1.5, r_idx == 0, base_y_step)

    # Check if distance_km gives clean horizontal spread
    dists = [bv_map[n.lower()].distance_km for n in all_nodes if n.lower() in bv_map]
    max_dist = max(dists) if dists else 0.0
    use_dist = max_dist > 0.1 and len({round(d, 3) for d in dists}) >= max(3, len(all_nodes) // 3)

    if use_dist:
        min_step = max(0.35, max_dist / max(len(all_nodes) * 1.1, 8.0))
        for r in roots:
            q: deque[str] = deque([r])
            x_pos[r] = bv_map[r.lower()].distance_km if r.lower() in bv_map else -min_step * 1.55
            while q:
                u = q.popleft()
                for v in children[u]:
                    raw_x = bv_map[v.lower()].distance_km if v.lower() in bv_map else x_pos[u] + min_step
                    x_pos[v] = max(raw_x, x_pos[u] + min_step * 1.05)
                    q.append(v)
    else:
        for n in all_nodes:
            x_pos[n] = float(depth.get(n, 0)) * 1.15

    return {n: (round(x_pos.get(n, 0.0), 4), round(y_pos.get(n, 0.0), 4)) for n in all_nodes}


def _draw_topology_axis(ax: Any, snap: RunSnapshot, std: StandardProfile, pos: dict[str, tuple[float, float]]) -> None:
    bv_map = {b.bus.lower(): b for b in snap.bus_voltages}
    der_tags = _collect_der_tags(snap)
    canonical = {n.lower(): n for n in pos}
    n_buses = len(pos)
    compact = n_buses > 40

    ax.set_facecolor("#f8fafc")

    # Draw branches (lines & transformers)
    for br in snap.branches:
        u = canonical.get(br.bus1.lower())
        v = canonical.get(br.bus2.lower())
        if not u or not v:
            continue
        x1, y1 = pos[u]
        x2, y2 = pos[v]
        color, lw = _branch_color_and_width(br)
        ls = "--" if br.kind == "transformer" else "-"
        scale_lw = lw * (0.65 if compact else 1.0)
        ax.plot([x1, x2], [y1, y2], color=color, linewidth=scale_lw, linestyle=ls, alpha=0.88, zorder=1, solid_capstyle="round")
        if not compact and n_buses <= 22 and br.loading_pct >= 25.0:
            mx, my = (x1 + x2) / 2.0, (y1 + y2) / 2.0
            ax.text(
                mx, my - 0.14, f"{br.loading_pct:.0f}%",
                fontsize=6.5, color=color, ha="center", va="top", alpha=0.85, zorder=2,
            )

    # Identify key buses to always annotate on large feeders
    key_buses = {
        (snap.metrics.v_max_bus or "").lower(),
        (snap.metrics.v_min_bus or "").lower(),
        *der_tags.keys(),
    }

    # Draw bus nodes
    for node, (nx, ny) in pos.items():
        bv = bv_map.get(node.lower())
        b_grade = _bus_voltage_grade(bv, std)
        is_source = bv is None or node.lower() in ("sourcebus", "src_110")
        has_der = node.lower() in der_tags
        fill = GRADE_NODE_COLORS["SOURCE"] if is_source else GRADE_NODE_COLORS[b_grade]

        if has_der:
            ax.scatter(
                [nx], [ny],
                s=220 if compact else 420,
                facecolors="none",
                edgecolors="#2563eb",
                linewidths=2.0,
                zorder=3,
            )

        marker = "D" if is_source else "o"
        size = (55 if is_source else (28 if b_grade == "GREEN" else 65)) if compact else (175 if is_source else 185)
        ax.scatter(
            [nx], [ny],
            s=size,
            c=fill,
            marker=marker,
            edgecolors="#0f172a",
            linewidths=0.9 if not compact else 0.5,
            zorder=4,
        )

        show_label = (not compact) or is_source or (b_grade in ("RED", "YELLOW")) or (node.lower() in key_buses)
        if show_label:
            y_off = 10 if ny >= 0 else -13
            va = "bottom" if ny >= 0 else "top"
            if bv is not None and not compact and n_buses <= 24:
                lbl = f"{node}\n{bv.v_max_pu:.3f}"
                fs = 7.2
            elif bv is not None and (b_grade == "RED" or node.lower() in key_buses):
                lbl = f"{node} ({bv.v_max_pu:.3f})"
                fs = 6.8 if compact else 7.4
            else:
                lbl = node
                fs = 6.4 if compact else 7.0
            ax.annotate(
                lbl,
                xy=(nx, ny),
                xytext=(0, y_off),
                textcoords="offset points",
                ha="center",
                va=va,
                fontsize=fs,
                fontweight="bold" if (b_grade == "RED" or has_der or is_source) else "normal",
                color="#991b1b" if b_grade == "RED" else "#0f172a",
                zorder=5,
            )

        if has_der:
            tag_text = "\n".join(der_tags[node.lower()])
            dy = -20 if ny >= 0 else 18
            all_xs = [p[0] for p in pos.values()]
            near_right = (max(all_xs) - min(all_xs)) > 1e-6 and (nx - min(all_xs)) / (max(all_xs) - min(all_xs)) > 0.82
            ax.annotate(
                tag_text,
                xy=(nx, ny),
                xytext=(8 if near_right else 0, dy),
                textcoords="offset points",
                ha="right" if near_right else "center",
                va="top" if dy < 0 else "bottom",
                fontsize=6.7,
                fontweight="bold",
                color="#1d4ed8",
                bbox={"boxstyle": "round,pad=0.25", "fc": "#eff6ff", "ec": "#3b82f6", "lw": 0.9},
                zorder=6,
            )

    xs = [p[0] for p in pos.values()]
    ys = [p[1] for p in pos.values()]
    pad_x = max(0.8, (max(xs) - min(xs)) * 0.14)
    pad_y = max(0.95, (max(ys) - min(ys)) * 0.34)
    ax.set_xlim(min(xs) - pad_x, max(xs) + pad_x)
    ax.set_ylim(min(ys) - pad_y, max(ys) + pad_y)
    ax.set_xticks([])
    ax.set_yticks([])
    for spine in ax.spines.values():
        spine.set_edgecolor("#cbd5e1")
        spine.set_linewidth(1.0)

    g = snap.compliance.grade if snap.compliance else "UNKNOWN"
    m = snap.metrics
    ax.set_title(
        f"{snap.label}  [{g}]  ({snap.run_id})\n"
        f"V: {m.v_min_pu:.4f}–{m.v_max_pu:.4f} p.u. | 反向负载: {m.reverse_loading_pct:.1f}% | "
        f"最大线载: {m.max_line_loading_pct:.2f}% | 网损: {m.losses_kw:.1f} kW",
        fontsize=9.6,
        fontweight="bold",
        color=GRADE_NODE_COLORS.get(g, "#0f172a"),
        pad=10,
    )


def plot_topology_heatmap_matplotlib(
    snapshots: list[RunSnapshot],
    output_path: Path,
) -> dict[str, Any]:
    """Render static publication-grade single-line topology heatmap (single or before/after pair)."""
    _configure_fonts()
    valid = [s for s in snapshots if s.converged]
    if not valid:
        raise SimulationError(code="NO_CONVERGED_RUNS", message="所选 run_id 均未收敛，无法绘制拓扑热力图。")
    if len(valid) > 2:
        # Compare baseline (first) and best/last snapshot side-by-side
        valid = [valid[0], valid[-1]]

    primary = valid[0]
    if not primary.branches:
        raise SimulationError(
            code="EMPTY_TOPOLOGY",
            message=f"快照 {primary.run_id} 未包含支路拓扑信息，无法绘制单线拓扑图。",
        )

    std = snapshot_standard(primary)
    # Share identical layout across before/after comparison panels
    shared_pos = compute_feeder_layout(primary)

    if len(valid) == 1:
        fig, ax = plt.subplots(1, 1, figsize=(11.8, 5.3), dpi=170)
        _draw_topology_axis(ax, valid[0], std, shared_pos)
    else:
        fig, axes = plt.subplots(1, 2, figsize=(14.6, 5.4), dpi=170)
        for ax, snap in zip(axes, valid):
            _draw_topology_axis(ax, snap, std, shared_pos)

    legend_handles = [
        Line2D([0], [0], marker="D", color="w", label="电源/变电站", markerfacecolor="#1e293b", markeredgecolor="#0f172a", markersize=8),
        Line2D([0], [0], marker="o", color="w", label="绿区节点", markerfacecolor="#16a34a", markeredgecolor="#0f172a", markersize=8),
        Line2D([0], [0], marker="o", color="w", label="黄区预警", markerfacecolor="#d97706", markeredgecolor="#0f172a", markersize=8),
        Line2D([0], [0], marker="o", color="w", label="红区越限", markerfacecolor="#dc2626", markeredgecolor="#0f172a", markersize=8),
        Line2D([0], [0], marker="o", color="w", label="DER 接入点", markerfacecolor="#eff6ff", markeredgecolor="#2563eb", markeredgewidth=2.0, markersize=9),
        Line2D([0], [0], color="#64748b", lw=2.2, label="线载 <50%"),
        Line2D([0], [0], color="#0284c7", lw=3.0, label="线载 50–80%"),
        Line2D([0], [0], color="#d97706", lw=3.8, label="线载 80–100%"),
        Line2D([0], [0], color="#dc2626", lw=4.6, label="线载 ≥100%"),
        Line2D([0], [0], color="#4f46e5", lw=2.8, ls="--", label="变压器"),
    ]
    fig.legend(
        handles=legend_handles,
        loc="lower center",
        ncol=5,
        fontsize=8.2,
        frameon=True,
        facecolor="#ffffff",
        edgecolor="#cbd5e1",
        bbox_to_anchor=(0.5, 0.01),
    )

    mode_title = "治理前后单线拓扑热力对比" if len(valid) == 2 else "配电网单线拓扑电压与线载热力图"
    fig.suptitle(
        f"VoltPilot {mode_title} | 馈线: {primary.feeder_id} | 标准: {std.id}",
        fontsize=12.6,
        fontweight="bold",
        y=0.98,
    )
    fig.tight_layout(rect=[0.0, 0.09, 1.0, 0.93])
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output_path, dpi=170)
    plt.close(fig)

    return {
        "plot_type": "topology_heatmap",
        "path": str(output_path.resolve()),
        "run_ids": [s.run_id for s in valid],
        "feeder_id": primary.feeder_id,
        "standard_profile": std.id,
        "node_count": len(shared_pos),
        "branch_count": len(primary.branches),
    }


def build_topology_plotly_figure(snapshot: RunSnapshot, title: str | None = None) -> Any:
    """Build interactive hoverable Plotly single-line topology heatmap for Streamlit UI."""
    import plotly.graph_objects as go  # noqa: PLC0415

    if not snapshot.converged or not snapshot.branches:
        raise SimulationError(code="EMPTY_TOPOLOGY", message="该快照未收敛或缺少支路拓扑数据。")

    std = snapshot_standard(snapshot)
    pos = compute_feeder_layout(snapshot)
    canonical = {n.lower(): n for n in pos}
    bv_map = {b.bus.lower(): b for b in snapshot.bus_voltages}
    der_tags = _collect_der_tags(snapshot)

    fig = go.Figure()

    # Group edges by color/width bucket for fast rendering + hover midpoints
    mid_x: list[float] = []
    mid_y: list[float] = []
    mid_hover: list[str] = []

    for br in snapshot.branches:
        u = canonical.get(br.bus1.lower())
        v = canonical.get(br.bus2.lower())
        if not u or not v:
            continue
        x1, y1 = pos[u]
        x2, y2 = pos[v]
        color, lw = _branch_color_and_width(br)
        dash = "dash" if br.kind == "transformer" else "solid"
        fig.add_trace(
            go.Scatter(
                x=[x1, x2],
                y=[y1, y2],
                mode="lines",
                line={"color": color, "width": lw * 1.15, "dash": dash},
                hoverinfo="skip",
                showlegend=False,
            )
        )
        mid_x.append((x1 + x2) / 2.0)
        mid_y.append((y1 + y2) / 2.0)
        extra_i = f"<br>电流: {br.current_amps:.1f} / {br.norm_amps:.1f} A" if br.current_amps is not None and br.norm_amps else ""
        extra_l = f"<br>长度: {br.length_km:.3f} km" if br.length_km is not None else ""
        mid_hover.append(
            f"<b>{br.name}</b> ({'变压器' if br.kind == 'transformer' else '线路'})"
            f"<br>连接: {br.bus1} -> {br.bus2} ({br.phases} 相)"
            f"<br>负载率: <b>{br.loading_pct:.1f}%</b>"
            f"{extra_i}{extra_l}"
        )

    if mid_x:
        fig.add_trace(
            go.Scatter(
                x=mid_x,
                y=mid_y,
                mode="markers",
                marker={"size": 10, "color": "rgba(0,0,0,0)"},
                hovertext=mid_hover,
                hoverinfo="text",
                showlegend=False,
                name="支路悬停",
            )
        )

    # DER halo markers
    hx, hy = [], []
    for node, (nx, ny) in pos.items():
        if node.lower() in der_tags:
            hx.append(nx)
            hy.append(ny)
    if hx:
        fig.add_trace(
            go.Scatter(
                x=hx,
                y=hy,
                mode="markers",
                marker={"size": 24, "color": "rgba(37,99,235,0.12)", "line": {"color": "#2563eb", "width": 2.5}},
                hoverinfo="skip",
                name="DER 接入节点",
            )
        )

    # Nodes grouped by grade for clean interactive legend
    grade_labels = {
        "SOURCE": "电源/变电站",
        "GREEN": "绿区节点 (GREEN)",
        "YELLOW": "黄区预警 (YELLOW)",
        "RED": "红区越限 (RED)",
    }
    compact = len(pos) > 36
    for g_key, g_label in grade_labels.items():
        nx_list, ny_list, text_list, hover_list = [], [], [], []
        for node, (nx, ny) in pos.items():
            bv = bv_map.get(node.lower())
            is_source = bv is None or node.lower() in ("sourcebus", "src_110")
            node_g = "SOURCE" if is_source else _bus_voltage_grade(bv, std)
            if node_g != g_key:
                continue
            nx_list.append(nx)
            ny_list.append(ny)
            dtags = der_tags.get(node.lower(), [])
            if not compact or g_key in ("SOURCE", "RED") or dtags:
                text_list.append(node)
            else:
                text_list.append("")
            if bv is None:
                hover_list.append(f"<b>{node}</b><br>角色: 高压电源/首端母线")
            else:
                unbal = f"{bv.unbalance_pct:.2f}%" if bv.unbalance_pct is not None else "单/两相"
                der_line = f"<br>DER: <b>{' + '.join(dtags)}</b>" if dtags else ""
                hover_list.append(
                    f"<b>母线 {node}</b> [{node_g}]"
                    f"<br>电压等级: {bv.kv_base_ll:.3f} kV | 相别: {bv.phases}"
                    f"<br>电气距离: {bv.distance_km:.3f} km"
                    f"<br>电压 Vmin / Vmean / Vmax: <b>{bv.v_min_pu:.4f} / {bv.v_mean_pu:.4f} / {bv.v_max_pu:.4f} p.u.</b>"
                    f"<br>三相不平衡度: {unbal}"
                    f"{der_line}"
                )
        if not nx_list:
            continue
        fig.add_trace(
            go.Scatter(
                x=nx_list,
                y=ny_list,
                mode="markers+text" if any(text_list) else "markers",
                text=text_list,
                textposition="top center",
                textfont={"size": 10 if not compact else 9, "color": "#0f172a"},
                marker={
                    "size": 16 if g_key == "SOURCE" else (15 if not compact else (12 if g_key == "RED" else 8)),
                    "symbol": "diamond" if g_key == "SOURCE" else "circle",
                    "color": GRADE_NODE_COLORS[g_key],
                    "line": {"color": "#0f172a", "width": 1.2},
                },
                hovertext=hover_list,
                hoverinfo="text",
                name=g_label,
            )
        )

    grade = snapshot.compliance.grade if snapshot.compliance else "UNKNOWN"
    m = snapshot.metrics
    fig_title = title or (
        f"{snapshot.label} [{grade}] ({snapshot.run_id}) — "
        f"V: {m.v_min_pu:.4f}–{m.v_max_pu:.4f} p.u. | 反向负载: {m.reverse_loading_pct:.1f}% | 网损: {m.losses_kw:.1f} kW"
    )
    fig.update_layout(
        title={"text": fig_title, "font": {"size": 14, "color": "#0f172a"}},
        plot_bgcolor="#f8fafc",
        paper_bgcolor="#ffffff",
        height=430,
        margin={"l": 20, "r": 20, "t": 54, "b": 24},
        xaxis={"visible": False, "showgrid": False, "zeroline": False},
        yaxis={"visible": False, "showgrid": False, "zeroline": False, "scaleanchor": None},
        legend={"orientation": "h", "yanchor": "bottom", "y": -0.06, "xanchor": "center", "x": 0.5},
        hovermode="closest",
    )
    return fig
