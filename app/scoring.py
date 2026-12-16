# -*- coding: utf-8 -*-
"""
换热器设计计算表 V4 · 第 11 步：方案综合评分（选型"优中选优"）
==================================================================
【定位】阵列矩阵先由振动模块（vibration.py）做硬判据淘汰，本模块在
**合格方案之间**按综合分排序。独立脚本，便于频繁调整指标与权重。

【评分指标】（用户 2026-12 确认口径，可在 METRICS 直接改）
  1. 长径比 L/Ds       目标区间 4~6，落在区间满分，偏离按比例衰减
  2. 总换热面积 A      越小越好（换热能力已由振动+判定保证，此处只比经济性）
  3. 压降 ΔPi+ΔPo      越小越好（泵功耗）
  4. 壳程流速 Vo       越小越好（冲蚀/振动风险；过低由面积项约束）
  5. 经济性 金属耗量    越小越好（管重+壳重+管板重+折流板重）

  不参与评分（用户明确）：面积裕度（固定 20%）、稳健性（各方案均满足）、
  制造规整（后期统一处理）、振颤（作硬判据淘汰，不计分）。

【权重】半默认值：DEFAULT_WEIGHTS 给出工程默认，调用方传 weights 覆盖；
输出标注每项 weight_source = "自动默认" / "手动覆盖"。权重自动归一化到和=1。

【归一化】在同一批候选方案池内做 min-max（反映"这一批里谁更优"）；
区间型指标落在目标区间得 1.0，区间外按 目标边界/实际值 平滑衰减。
综合分 = 100 × Σ(权重 × 单项得分)。

独立运行：
    python scoring.py          打印指标与权重定义
"""
from __future__ import annotations

import math
from collections import OrderedDict

__all__ = ["METRICS", "DEFAULT_WEIGHTS", "metal_mass_kg",
           "metrics_from_state", "rank", "score_report"]

# ---------------------------------------------------------------- 指标定义
# direction: "range" 目标区间满分区间外衰减 / "min" 越小越好 / "max" 越大越好
METRICS = OrderedDict([
    ("aspect",    OrderedDict([("name", "长径比 L/Ds"), ("unit", "-"),
                                ("direction", "range"), ("low", 4.0), ("high", 6.0),
                                ("desc", "4~6 工程推荐区间，偏离按比例衰减")])),
    ("area",      OrderedDict([("name", "总换热面积"), ("unit", "m²"),
                                ("direction", "min"),
                                ("desc", "越小越省材料；换热能力已由判定保证")])),
    ("pressure",  OrderedDict([("name", "总压降（管程+壳程）"), ("unit", "kPa"),
                                ("direction", "min"),
                                ("desc", "越小泵功耗越低")])),
    ("velocity",  OrderedDict([("name", "壳程流速"), ("unit", "m/s"),
                                ("direction", "min"),
                                ("desc", "越小冲蚀/振动风险越低")])),
    ("economy",   OrderedDict([("name", "金属耗量（估算）"), ("unit", "kg"),
                                ("direction", "min"),
                                ("desc", "管+壳+管板+折流板钢材重量，越低越省")])),
])

DEFAULT_WEIGHTS = OrderedDict([
    ("aspect", 0.20), ("area", 0.25), ("pressure", 0.25),
    ("velocity", 0.15), ("economy", 0.15),
])

# 管材密度 kg/m³（304 / 316L），金属耗量估算用
_RHO_STEEL = 7930.0


def metal_mass_kg(Ds, wall, L, do, di, Nt, Nb, cut_pct, tb=0.006,
                  rho_steel=None):
    """金属耗量估算（kg）：换热管 + 壳体筒体 + 管板 + 折流板。

    工程近似，用于方案之间横向比较（绝对值不作预算依据）：
      · 管束 = Nt·π/4·(do²−di²)·L·ρ
      · 壳体 = π·Ds·wall·L·ρ
      · 管板 = 2·π/4·Ds²·ts·ρ，ts ≈ 2·wall
      · 折流板 = Nb·π/4·Ds²·tb·(1−缺口率)·ρ
    """
    rho = rho_steel or _RHO_STEEL
    m_tube = Nt * math.pi / 4 * (do ** 2 - di ** 2) * L * rho
    m_shell = math.pi * Ds * wall * L * rho
    ts = 2 * wall
    m_sheet = 2 * math.pi / 4 * Ds ** 2 * ts * rho
    cut = max(0.0, min(0.9, float(cut_pct) / 100.0))
    m_baffle = Nb * math.pi / 4 * Ds ** 2 * tb * (1 - cut) * rho
    return m_tube + m_shell + m_sheet + m_baffle


def metrics_from_state(state, wall, tb=0.006):
    """从完整 state 抽取五项指标原值。wall=该方案壳体壁厚（m）。"""
    s = state
    g = lambda k, d=0.0: s.get(k, d)
    Ds, do, di = g("S.D22"), g("S.D23"), g("S.D24")
    L, Nt, Nb = g("S.D36"), g("S.D25"), g("S.D37")
    A = g("S.D73")
    dP = g("H.D46", 0.0) + g("H.D45", 0.0)
    Vo = g("K.C25", 0.0)
    aspect = L / Ds if Ds > 0 else 0.0
    mass = metal_mass_kg(Ds, wall, L, do, di, Nt, Nb,
                         g("S.D28", 25.0), tb=tb)
    return OrderedDict([
        ("aspect", aspect), ("area", A), ("pressure", dP),
        ("velocity", Vo), ("economy", mass),
    ])


def _norm(vals, direction, low=None, high=None):
    """方案池内归一化到 0~1。返回与 vals 等长的得分列表。"""
    finite = [v for v in vals if isinstance(v, (int, float)) and math.isfinite(v)]
    if not finite:
        return [0.0] * len(vals)
    if direction == "range" and low is not None and high is not None:
        out = []
        for v in vals:
            if not isinstance(v, (int, float)) or not math.isfinite(v):
                out.append(0.0)
            elif low <= v <= high:
                out.append(1.0)
            elif v < low:
                out.append(low / v if v > 0 else 0.0)
            else:
                out.append(high / v if v > 0 else 0.0)
        return out
    lo, hi = min(finite), max(finite)
    if hi - lo < 1e-12:
        return [1.0] * len(vals)
    out = []
    for v in vals:
        if not isinstance(v, (int, float)) or not math.isfinite(v):
            out.append(0.0)
        elif direction == "min":
            out.append((hi - v) / (hi - lo))
        else:                              # max
            out.append((v - lo) / (hi - lo))
    return out


def rank(items, weights=None):
    """对方案列表综合评分并排序。

    items: [{id, metrics:{key:value}, ok:bool}, ...]（ok=振动+判定是否合格）
    weights: 覆盖默认权重；未给的键用默认，多余键忽略，自动归一化。
    返回 (scored列表按score降序, 权重明细)
    """
    wsrc = OrderedDict()
    w = OrderedDict()
    for key in METRICS:
        if weights and key in weights and isinstance(weights[key], (int, float)) \
                and weights[key] >= 0:
            w[key] = float(weights[key])
            wsrc[key] = "手动覆盖"
        else:
            w[key] = DEFAULT_WEIGHTS[key]
            wsrc[key] = "自动默认"
    total = sum(w.values()) or 1.0
    w = OrderedDict((k, v / total) for k, v in w.items())

    keys = list(METRICS)
    norms = {}
    for key in keys:
        met = METRICS[key]
        vals = [it.get("metrics", {}).get(key) for it in items]
        norms[key] = _norm(vals, met["direction"],
                           met.get("low"), met.get("high"))

    scored = []
    for i, it in enumerate(items):
        parts = OrderedDict()
        total_score = 0.0
        for key in keys:
            sc = norms[key][i]
            parts[key] = OrderedDict([("raw", it.get("metrics", {}).get(key)),
                                      ("score", sc), ("weight", w[key])])
            total_score += w[key] * sc
        scored.append(OrderedDict([
            ("id", it.get("id")), ("ok", it.get("ok", True)),
            ("score", total_score * 100), ("parts", parts),
        ]))
    scored.sort(key=lambda x: (-x["score"], str(x["id"])))
    for rank_i, row in enumerate(scored, 1):
        row["rank"] = rank_i

    weight_detail = OrderedDict([
        ("weights", w), ("sources", wsrc),
        ("criteria", OrderedDict([
            (k, OrderedDict([("name", METRICS[k]["name"]),
                             ("unit", METRICS[k]["unit"]),
                             ("direction", METRICS[k]["direction"]),
                             ("desc", METRICS[k]["desc"]),
                             ("low", METRICS[k].get("low")),
                             ("high", METRICS[k].get("high"))]))
            for k in keys])),
    ])
    return scored, weight_detail


def score_report(items, weights=None):
    """返回可直接进 API 的完整评分结构（排序结果 + 权重说明）。"""
    scored, wd = rank(items, weights)
    return OrderedDict([
        ("ranked", scored),
        ("criteria", wd["criteria"]),
        ("weights", wd["weights"]),
        ("weight_sources", wd["sources"]),
        ("note", "综合分=100×Σ(权重×单项得分)；单项在合格方案池内 min-max 归一化。"
                 "长径比 4~6 区间内满分、区间外按比例衰减；振动作硬判据先行淘汰、不计分。"),
    ])


if __name__ == "__main__":
    print("【综合评分指标与默认权重】")
    for k, m in METRICS.items():
        print("  %-9s %-18s 方向=%-5s 权重=%.0f%%  %s"
              % (k, m["name"], m["direction"], DEFAULT_WEIGHTS[k] * 100, m["desc"]))
    print("  权重合计 = %.0f%%" % (sum(DEFAULT_WEIGHTS.values()) * 100))
