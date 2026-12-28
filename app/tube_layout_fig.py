# -*- coding: utf-8 -*-
r"""
换热器设计计算表 V4 · 管板布管几何数据（PWA 报告预览用，无 matplotlib）
=========================================================
按程序布管口径计算布管几何（供前端 SVG 绘制布管示意图）：
  · 最大外缘：壳体内径圆 R_shell = Di/2
  · 排布外缘：管心布管极限圆 R = (Di - 2*b3 - do)/2
  · 列管排布：与 tables.tube_count 完全同口径的格点法（正三角/正方、单/双管程）
  · 拉杆排布：tie_rod_count 根，均布于管束外缘间隙，避开管心
"""
from __future__ import annotations

import math

from tables import tube_count, tube_grid_points

__all__ = ["tube_layout_points", "layout_data"]


def tube_layout_points(Di, d_out, pt, b3, mode, passes=1, lane_extra=0.0,
                       center_hole=False):
    """与 tables.tube_count 完全同口径的格点坐标列表（mm）。

    直接复用 tables.tube_grid_points，保证内核与图示布管一致。
    调用方可断言 len(...) == tube_count(...)。
    """
    return tube_grid_points(Di, d_out, pt, b3, mode, passes,
                            lane_extra, center_hole)


def _rod_diameter(tube_dn):
    """拉杆直径 mm：换热管 DN10/15/20 -> 拉杆 10/12/16 mm。"""
    return {10: 10.0, 15: 12.0, 20: 16.0}.get(int(tube_dn), 12.0)


def _pick_rod_positions(n_rods, R, do, d_rod, grid_pts, half_lane):
    """从最外圈格点中均布选 n_rods 个作为拉杆位（占据格点、不布管，
    与内核 Nt = 格点数 - 拉杆数 完全同口径）。"""
    if n_rods <= 0 or not grid_pts:
        return []
    candidates = [p for p in grid_pts
                  if not (half_lane > 0 and abs(p[0]) < half_lane - 1e-9)]
    placed, used = [], []
    for k in range(n_rods):
        target = 2 * math.pi * k / n_rods - math.pi / 2
        best, best_score = None, -1e18
        for idx, (x, y) in enumerate(candidates):
            if idx in used:
                continue
            r = math.hypot(x, y)
            a = math.atan2(y, x)
            da = abs((a - target + math.pi) % (2 * math.pi) - math.pi)
            score = r * 0.2 - da * 500.0
            if score > best_score:
                best_score, best = score, (idx, (x, y))
        if best is not None:
            used.append(best[0])
            placed.append(best[1])
    return placed


def _pick_layer_even(ring, m):
    """一层内按角度均匀对称地保留 m 个（尽量成对 p / -p 保留）。"""
    n = len(ring)
    if m >= n:
        return list(ring)
    if m <= 0:
        return []
    ordered = sorted(ring, key=lambda p: math.atan2(p[1], p[0]))
    # 均匀角度索引，尽量让相邻保留点等角距
    idx = sorted({int(round(t * n / m)) % n for t in range(m)})
    return [ordered[i] for i in idx[:m]]


def _symmetric_select(pts, k):
    """从外向内选 k 个管心：减少列管时先删最靠近外缘的，保证剩余管束对称。

    按半径精确分层，整层保留内圈、整层删除外圈；仅临界层按角度均匀对称抽稀。
    这样任意被删管半径 ≥ 任意保留管半径（外缘优先），且剩余分布保持对称。
    """
    if k >= len(pts):
        return list(pts)
    if k <= 0:
        return []
    rings = {}
    for p in pts:
        r = round(math.hypot(p[0], p[1]), 5)
        rings.setdefault(r, []).append(p)
    chosen, remain = [], k
    for r in sorted(rings):                     # 由内向外保留 → 外缘优先删
        ring = rings[r]
        if remain >= len(ring):
            chosen.extend(ring)
            remain -= len(ring)
        else:
            chosen.extend(_pick_layer_even(ring, remain))
            remain = 0
            break
    return chosen


def layout_data(st, cfg, nt_actual=None):
    """从收敛 state + cfg 组装布管图所需的全部几何数据（mm）。"""
    Di = float(st["S.D22"]) * 1000.0
    do = float(st["S.D23"]) * 1000.0
    pt = float(st["S.D26"]) * 1000.0
    b3 = float(st.get("AUX.b3_mm", cfg["edge_distance"] * 1000.0))
    mode = int(st["S.D29"])
    passes = int(cfg.get("passes", 1) or 1)
    lane_extra = float(st.get("AUX.lane_extra_mm", cfg["shell_wall"] * 1000.0 + 2.0))
    n_rods = int(round(float(st.get("S.D39", 0))))
    d_rod = _rod_diameter(cfg.get("tube_dn", 20))
    center_hole = bool(st.get("AUX.center_hole", int(cfg.get("tube_center", 1)) == 2))
    nt_grid = len(tube_layout_points(Di, do, pt, b3, mode, passes, lane_extra,
                                     center_hole))
    assert nt_grid == tube_count(Di, do, pt, b3, mode, passes, lane_extra,
                                 center_hole)

    R_shell = Di / 2
    R = (Di - 2 * b3 - do) / 2
    half_lane = (pt + lane_extra) / 2 if passes == 2 else 0.0
    all_pts = tube_layout_points(Di, do, pt, b3, mode, passes, lane_extra,
                                 center_hole)

    # 拉杆占据最外圈均布的格点（默认 Nt = 格点总数 - 拉杆数，口径与内核一致）
    rods = _pick_rod_positions(n_rods, R, do, d_rod, all_pts, half_lane)
    rod_set = {(round(x, 6), round(y, 6)) for x, y in rods}
    free = [p for p in all_pts if (round(p[0], 6), round(p[1], 6)) not in rod_set]
    nt = int(round(float(nt_actual if nt_actual is not None else st["S.D25"])))
    nt_max = nt_grid - n_rods
    tubes = _symmetric_select(free, nt) if nt <= nt_max else list(free)

    return dict(
        Di=Di, do=do, pt=pt, b3=b3, mode=mode, passes=passes,
        lane_extra=lane_extra, half_lane=half_lane,
        R_shell=R_shell, R=R, R_bundle=R + do / 2,
        d_rod=d_rod, n_rods=n_rods, nt_grid=nt_grid, nt=nt,
        nt_max=nt_max, nt_cut=max(0, nt_max - nt),
        center_hole=center_hole,
        tubes=tubes, rods=rods,
        dn=int(cfg["shell_dn"]),
        L=float(st["S.D36"]),
        count_ok=1 <= nt <= nt_max and len(tubes) == nt,
    )
