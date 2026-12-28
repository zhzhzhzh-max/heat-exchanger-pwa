# -*- coding: utf-8 -*-
"""
换热器设计计算表 V4 · 第 10 步：矩阵计算（壳体 DN × 折流板间距 B）
=================================================================
给正式用户界面用：一次算出「壳径档位 × 折流板间距档位」的设计方案矩阵，
格子只带摘要，点开再由 /api/cell_detail 取完整核验结果，保持响应轻量。

档位规则（按用户口径，2026-? 第 10 步确认）：

  壳体 DN
    · 自动态：以推荐壳径为中心，在标准 DN 库里上下各取 2 档（共 5 个）；
              碰到库的顶/底就截止，不足 5 个是正常现象。
    · 手动态：只用用户选定的那 1 个 DN。

  折流板间距 B
    · 自动态：系数 [0.3, 0.5, 1, 1.5, 2.0, 2.5, 3, 4] × 壳体内径 Ds
              （推荐值 0.5×Ds 正好落在档位里）。
    · 手动态：系数 [0.3, 0.5, 1, 2, 2.5, 3, 4] × 用户输入的 B 值
              （1 倍 = 用户当前方案）。
    · 下限 B_min = MAX(0.2·Ds, 0.05)：候选值小于它时按下限计算。
    · 上限 B_max = MIN(5·Ds, 无支撑跨距)：候选值超过它则该档及之后都不计算
      （系数递增，直接截断），矩阵里留空并注明「超出上限」。
    · Ds / B_min / B_max 逐 DN 行按该行的壁厚重算，因为壳体内径随 DN 变。

  每格只跑「当前选中的工况」（用户确认）；合格格子点开可看到该工况的
  设计结果与核验结果，另可按需加载三工况对照。

  全部有效结果另给一份按设计换热面积升序的清单。

本模块只读地调用既有内核（config / tables / iteration / results），
不修改任何逐格对齐逻辑。
"""
from __future__ import annotations

from collections import OrderedDict

from config import get_config, get_constants, validate
from tables import (STD_SHELL_DN, recommend_shell_dn, recommend_shell_wall,
                    vlookup)
from iteration import solve
from results import build_report, CASE_NAMES
from cellmeta import json_safe
from vibration import analyze as analyze_vibration, max_pitch
from scoring import metrics_from_state, score_report

__all__ = ["B_FACTORS_AUTO", "B_FACTORS_MANUAL", "dn_candidates",
           "baffle_geometry", "baffle_candidates", "build_matrix",
           "cell_detail", "JUDGE_NAME"]

# 折流板间距扫描系数
B_FACTORS_AUTO = (0.3, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 4.0)
B_FACTORS_MANUAL = (0.3, 0.5, 1.0, 2.0, 2.5, 3.0, 4.0)

# 判定格 → 中文名（正式界面不出现单元格地址）
JUDGE_NAME = OrderedDict([
    ("H.E42", "换热面积余量"), ("H.E43", "出口温度 T2"),
    ("H.E44", "壁厚"), ("H.E45", "壳程压降"),
    ("H.E46", "管程压降"), ("H.E47", "端部距离"),
    ("H.E48", "折流板中心间距"), ("H.E49", "折流板厚度"),
    ("H.A49", "换热器设计总判定"),
    ("S.E74", "面积余量 5~25%"), ("S.E75", "管程压降"),
    ("S.E76", "壳程压降"), ("S.D80", "折流板间距校核"),
    ("S.E80", "折流板间距校核"), ("S.E89", "ε-NTU 反算 T2"),
    ("S.E91", "热平衡误差"), ("S.A92", "总页核心校核"),
    ("T.C8", "单相 ε-NTU 判定"), ("T.C35", "气相出口温度迭代"),
])


def _clean_overrides(raw):
    """只保留有值的覆盖项（自动态前端提交 null / 空串，视为不锁定）。"""
    out = {}
    for k, v in (raw or {}).items():
        if v is None or v == "":
            continue
        out[k] = v
    return out


def _wall_for(dn, base, wall_locked):
    """该 DN 行的壳体壁厚：用户锁了就用锁定值，否则按 GB150 随 DN 重算。"""
    if wall_locked is not None:
        return float(wall_locked)
    return recommend_shell_wall(dn, base["P_total"], base["material"],
                                base["weld_eff"], base["corrosion_allow"])


def dn_candidates(production, case, dn_manual=None):
    """返回 (标准 DN 列表, 模式 'auto'|'manual', 推荐 DN)。

    自动态：推荐 DN 在 STD_SHELL_DN 里上下各取 2 档，共 5 个；碰顶/底截止。
    手动态：只用用户选定的 1 个 DN。库以后扩充了 STD_SHELL_DN 即自动生效。
    """
    rec = recommend_shell_dn(float(production), int(case))
    if dn_manual is not None:
        return [int(dn_manual)], "manual", rec
    try:
        i = STD_SHELL_DN.index(rec)
    except ValueError:                     # 库里没有则取最接近的
        i = min(range(len(STD_SHELL_DN)),
                key=lambda k: abs(STD_SHELL_DN[k] - rec))
    lo, hi = max(0, i - 2), min(len(STD_SHELL_DN) - 1, i + 2)
    return list(STD_SHELL_DN[lo:hi + 1]), "auto", rec


def baffle_geometry(dn, wall, tube_dn):
    """该 DN 行的壳体内径 Ds、折流板间距下限 / 上限 [m]。

    与引擎逐格一致：S.D22 = 壳体内径；S.D79 = MAX(Ds/5,0.05)；
    H.J21 = MIN(5·Ds, 无支撑跨距)。
    """
    ds = vlookup("管路表格", dn, 2) - 2 * wall
    b_min = max(ds / 5.0, 0.05)
    b_max = min(5.0 * ds, vlookup("管路表格", tube_dn, 5))
    return ds, b_min, b_max


def baffle_candidates(b_auto, b_input, ds, b_min, b_max):
    """生成本行的 B 档位，返回 (与 factors 严格等长对齐的列表, 被截断系数)。

    对齐很重要：cols[i] 必须对应 factors[i]，否则矩阵列会错位。
      · 低于下限 → clamp 到 b_min（多档可能同值，仍逐档计算，直观展示「按下限」）；
      · 超过上限 → 该档及之后全部置 None（矩阵留空，注明超出上限）。
    """
    factors = B_FACTORS_AUTO if b_auto else B_FACTORS_MANUAL
    base = ds if b_auto else float(b_input)
    base_name = "壳体内径 Ds" if b_auto else "输入 B"
    out = [None] * len(factors)
    truncated = []
    for i, f in enumerate(factors):
        b = f * base
        if b > b_max + 1e-12:
            truncated = list(factors[i:])
            break                      # 系数递增，后面无需再算
        clamped = b < b_min - 1e-12
        if clamped:
            b = b_min
        out[i] = OrderedDict([
            ("factor", f),
            ("label", ("%g×" % f) + (" (按下限)" if clamped else "")),
            ("b", b), ("clamped", clamped), ("base_name", base_name),
        ])
    return out, truncated


def _brief(rep, case=1, wall=0.006):
    """从完整报告里抽出格子摘要（不含单元格地址）。附振动硬判据与评分指标。"""
    st = rep["state"]
    calc = {r["name"]: r["value"] for r in rep["calculation_results"]}

    # 不合格项以判定汇总为准（覆盖换热器设计 / 总页 / 温度核验页全部判定格），
    # 再从核验结果表按名称补上实际数值与单位。不做同名去重——不同判定格的
    # 中文名可能相同（如「壳程压降」同时出现在 H.E45 与 S.E76），去重会漏项。
    val_by_name = {r["name"]: (r["value"], r["unit"])
                   for r in rep["verification"]}
    bad = []
    for j in rep["judgements"]["明细"]:
        if j["pass"]:
            continue
        name = JUDGE_NAME.get(j["key"], "其他核验项")
        value, unit = val_by_name.get(name, (None, ""))
        bad.append(OrderedDict([
            ("name", name), ("group", j["group"]),
            ("value", value), ("unit", unit), ("judge", str(j["value"])),
        ]))

    n_bad = int(rep["judgements"]["❌ 不合格数"])
    # 折流板数分档（用户口径）：Nb=0 无折流板 → 直接判不合格；Nb=1 单板 → 黄色谨慎
    nb = int(round(st.get("S.D37", 0) or 0))
    no_baffle = nb <= 0
    single_baffle = (nb == 1)
    if no_baffle:
        bad.append(OrderedDict([
            ("name", "无折流板"), ("group", "布局"),
            ("value", nb), ("unit", "块"), ("judge", "❌ 无折流板"),
        ]))
        n_bad += 1
    # 振动硬判据（GB/T 151-2026 附录 C）：只读 state，不改逐格计算链。
    vib = analyze_vibration(st, case, None)
    vib_ok = bool(vib["ok"])
    # 综合评分所需指标（原值），排序在 build_matrix 统一做（方案池内归一化）
    metrics = metrics_from_state(st, wall)
    return OrderedDict([
        ("ok", n_bad == 0 and vib_ok),
        ("calc_ok", n_bad == 0),          # 原判定（不含振动）
        ("vib_ok", vib_ok),               # 振动硬判据
        ("nb", nb),                       # 折流板数（布局分档用）
        ("no_baffle", no_baffle),         # 无折流板 → 红标剔除
        ("single_baffle", single_baffle), # 单板 → 黄标谨慎（仍算合格、进排序）
        ("vibration", OrderedDict([
            ("ok", vib_ok),
            ("summary", vib["summary"]),
            ("V", vib["inputs"]["V"]), ("Vc", vib["Vc"]),
            ("V_over_Vc", vib["V_over_Vc"]),
            ("fv_over_f1", vib["fh_freq"]["fv_over_f1"]),
            ("ft_over_f1", vib["fh_freq"]["ft_over_f1"]),
            ("y_max_mm", vib["amplitude"]["y_max_mm"]),
            ("y_allow_mm", vib["amplitude"]["y_allow_mm"]),
            ("acoustic_risk", vib["acoustic"]["risk"]),
        ])),
        ("metrics", metrics),
        ("overall", rep["verification_overall"]),
        ("area", calc.get("换热面积")),
        ("L", calc.get("换热管有效长度 L")),
        ("Nt", calc.get("列管数量")),
        ("Nb", calc.get("折流板数量")),
        ("K", st.get("S.D71")),
        ("margin_pct", st.get("S.D74")),
        ("dP_i", st.get("H.D46")),
        ("dP_o", st.get("H.D45")),
        ("bad_count", n_bad),
        ("bad_items", bad),
        ("converged", rep["meta"]["迭代状态"]),
    ])


def _solve_one(base_ov, const, case, dn, wall, b):
    """跑一个 (DN, B) 组合，返回完整报告。"""
    ov = dict(base_ov)
    ov["case"] = int(case)
    ov["shell_dn"] = dn
    ov["shell_wall"] = wall
    ov["baffle_pitch"] = b
    cfg = get_config(ov)
    validate(cfg)
    return build_report(solve(cfg, const))


def build_matrix(case=1, params=None, constants=None, weights=None):
    """主入口：生成 DN × B 方案矩阵 + 按综合评分排序清单。

    params 语义与 /api/derive 一致：半自动项「给了值」= 用户手动锁定，
    「没给值 / null」= 自动态。因此：
      · shell_dn      有值 → 手动态（1 个 DN）；无值 → 自动态（±2 档）
      · baffle_pitch  有值 → 手动态（乘输入 B）；无值 → 自动态（乘内径）
      · shell_wall    有值 → 壁厚锁定；无值 → 随 DN 重算
    """
    case = int(case)
    if case not in (1, 2, 3):
        raise ValueError("case 只能是 1 / 2 / 3，收到 %r" % case)
    ov = _clean_overrides(params)
    const = get_constants(_clean_overrides(constants) or None)
    base = get_config(dict(ov, case=case))

    dn_manual = ov.get("shell_dn")
    b_manual = ov.get("baffle_pitch")
    wall_locked = ov.get("shell_wall")
    b_auto = b_manual is None

    dns, dn_mode, rec_dn = dn_candidates(base["production"], case, dn_manual)
    factors = B_FACTORS_AUTO if b_auto else B_FACTORS_MANUAL
    b_input = (None if b_auto else float(b_manual))

    rows, cells, skipped = [], [], 0
    for r, dn in enumerate(dns):
        wall = _wall_for(dn, base, wall_locked)
        ds, b_min, b_max = baffle_geometry(dn, wall, base["tube_dn"])
        cols, truncated = baffle_candidates(b_auto, b_input, ds, b_min, b_max)
        rows.append(OrderedDict([
            ("dn", dn), ("wall", wall), ("ds", ds),
            ("b_min", b_min), ("b_max", b_max),
            ("columns", cols), ("truncated", truncated),
        ]))
        grid_row = []
        for c in range(len(factors)):
            if cols[c] is None:
                grid_row.append(None)       # 该档超出上限，不计算
                skipped += 1
                continue
            slot = cols[c]
            rep = _solve_one(ov, const, case, dn, wall, slot["b"])
            item = OrderedDict([
                ("id", "r%dc%d" % (r, c)), ("row", r), ("col", c),
                ("dn", dn), ("wall", wall), ("ds", ds),
                ("factor", slot["factor"]), ("label", slot["label"]),
                ("b", slot["b"]), ("clamped", slot["clamped"]),
                ("b_min", b_min), ("b_max", b_max),
            ])
            item.update(_brief(rep, case=case, wall=wall))
            cells.append(item)
            grid_row.append(item["id"])
        rows[r]["grid"] = grid_row

    # ---- 综合评分排序：仅合格方案参与 ----
    # 振动硬判据或设计判定任一不合格 → 不进入评分池、不参与排序；
    # 评分池内归一化也只针对合格方案，避免不合格项拉偏单项得分。
    valid = [c for c in cells if isinstance(c.get("area"), (int, float))]
    qualified = [c for c in valid if c.get("ok")]
    rank_items = [OrderedDict([
        ("id", c["id"]), ("ok", c["ok"]), ("metrics", c["metrics"]),
    ]) for c in qualified]
    score_rep = score_report(rank_items, weights)

    sorted_cells = []
    for r in score_rep["ranked"]:
        c = next((x for x in qualified if x["id"] == r["id"]), None)
        if c is None:
            continue
        sorted_cells.append(OrderedDict([
            ("id", c["id"]), ("dn", c["dn"]), ("label", c["label"]),
            ("b", c["b"]), ("area", c["area"]), ("ok", c["ok"]),
            ("calc_ok", c["calc_ok"]), ("vib_ok", c["vib_ok"]),
            ("nb", c.get("nb")), ("single_baffle", c.get("single_baffle", False)),
            ("bad_count", c["bad_count"]), ("row", c["row"]), ("col", c["col"]),
            ("score", round(r["score"], 2)), ("rank", r["rank"]),
            ("parts", OrderedDict([
                (k, OrderedDict([("raw", p["raw"]), ("score", round(p["score"], 4))]))
                for k, p in r["parts"].items()])),
        ]))

    return json_safe(OrderedDict([
        ("ok", True), ("case", case),
        ("case_name", CASE_NAMES.get(case, "未知工况")),
        ("mode", OrderedDict([
            ("dn", dn_mode), ("b", "auto" if b_auto else "manual"),
            ("wall", "manual" if wall_locked is not None else "auto"),
            ("recommend_dn", rec_dn),
            ("b_base", "壳体内径 Ds" if b_auto else "用户输入的 B"),
            ("b_input", b_input),
        ])),
        ("dn_list", [r["dn"] for r in rows]),
        ("rows", rows),
        ("factors", list(factors)),
        ("grid", [r["grid"] for r in rows]),
        ("cells", cells),
        ("sorted", sorted_cells),
        ("scoring", OrderedDict([
            ("criteria", score_rep["criteria"]),
            ("weights", score_rep["weights"]),
            ("weight_sources", score_rep["weight_sources"]),
            ("note", score_rep["note"]),
        ])),
        ("stats", OrderedDict([
            ("dn_count", len(dns)), ("factor_count", len(factors)),
            ("total", len(cells)),
            ("ok", sum(1 for c in cells if c["ok"])),
            ("bad", sum(1 for c in cells if not c["ok"])),
            ("skipped", skipped),
        ])),
        ("limits_note",
         "B 下限 = MAX(0.2×壳体内径, 0.05 m)，低于下限按下限计算；"
         "B 上限 = MIN(5×壳体内径, 无支撑跨距)，超出上限的档位不计算。"
         "上下限按每行的 DN 与壁厚分别重算。"),
    ]))


def _plain(row):
    """结果表行 → 正式界面用的 {名称, 数值, 单位, 判定}，去掉单元格地址。"""
    return OrderedDict([
        ("name", row["name"]), ("value", row["value"]),
        ("unit", row["unit"]), ("judge", row.get("judge")),
    ])


def cell_detail(case=1, params=None, constants=None, dn=None, b=None,
                wall=None, with_cases=False):
    """点开某个格子时的完整核验结果（当前工况），可附带三工况对照。"""
    case = int(case)
    ov = _clean_overrides(params)
    const = get_constants(_clean_overrides(constants) or None)
    if dn is None or b is None:
        raise ValueError("cell_detail 需要 dn 与 b")
    dn, b = int(dn), float(b)
    base = get_config(dict(ov, case=case))
    w = float(wall) if wall is not None else _wall_for(
        dn, base, ov.get("shell_wall"))
    rep = _solve_one(ov, const, case, dn, w, b)
    st = rep["state"]

    # 振动校核（GB/T 151-2026 附录 C，只读 state）
    vib = analyze_vibration(st, case, None)
    # 最大允许震颤折流板间距：其余条件不变时，按同一附录 C 判据扫描出的
    # 折流板间距上限。用于解释「几何折流板间距合格 / 振动却不合格」的困惑。
    ds, b_min, b_max = baffle_geometry(dn, w, base["tube_dn"])
    vp = max_pitch(st, case, None, b_min=b_min, b_max=b_max)

    # 核验结果表追加一行「最大允许震颤折流板间距」，判定沿用振动硬判据：
    # 当前 B ≤ 上限且当前振动合格 → 合格；否则不合格（范围列给出上限与当前 B）。
    verification = [_plain(r) for r in rep["verification"]]
    bv = vp["b_vib_max"]
    verification.append(OrderedDict([
        ("name", "最大允许震颤折流板间距"),
        ("value", round(bv, 4) if bv is not None else None),
        ("unit", "m"),
        ("judge", "✅ 合格" if vib["ok"] else "❌ 振颤超限"),
    ]))

    # 不合格项明细：振动硬判据不合格时追加一条，避免「0 项不合格却标振颤」。
    jdetail = [OrderedDict([
        ("name", JUDGE_NAME.get(j["key"], "其他核验项")),
        ("group", j["group"]),
        ("value", j["value"]), ("pass", j["pass"]),
    ]) for j in rep["judgements"]["明细"]]
    n_bad_base = int(rep["judgements"]["❌ 不合格数"])
    if not vib["ok"]:
        jdetail.append(OrderedDict([
            ("name", "振动校核（GB/T 151-2026 附录C）"),
            ("group", "振动硬判据"),
            ("value", vib["summary"]), ("pass", False),
        ]))
        n_bad_total = n_bad_base + 1
    else:
        n_bad_total = n_bad_base

    detail = OrderedDict([
        ("ok", True), ("case", case), ("dn", dn), ("b", b), ("wall", w),
        ("vibration", vib),
        ("vib_pitch", vp),
        ("ds", ds),
        ("design", [_plain(r) for r in rep["calculation_results"]]),
        ("verification", verification),
        ("overall", rep["verification_overall"]),
        ("summary_overall", rep["summary_overall"]),
        ("judgements", OrderedDict([
            ("明细", jdetail),
            ("通过数", rep["judgements"]["✅ 通过数"]),
            ("不合格数", n_bad_total),
            ("总体结论", rep["judgements"]["总体结论"]),
        ])),
        ("meta", OrderedDict([
            ("工况名称", rep["meta"]["工况名称"]),
            ("迭代状态", rep["meta"]["迭代状态"]),
            ("迭代轮数", rep["meta"]["迭代轮数"]),
            ("收敛说明", rep["meta"]["收敛说明"]),
        ])),
    ])

    if with_cases:
        cases = []
        for c in (1, 2, 3):
            r = _solve_one(ov, const, c, dn, w, b)
            cv = {x["name"]: x["value"] for x in r["calculation_results"]}
            cases.append(OrderedDict([
                ("case", c), ("case_name", CASE_NAMES[c]),
                ("area", cv.get("换热面积")),
                ("L", cv.get("换热管有效长度 L")),
                ("Nt", cv.get("列管数量")), ("Nb", cv.get("折流板数量")),
                ("K", r["state"].get("S.D71")),
                ("margin_pct", r["state"].get("S.D74")),
                ("overall", r["verification_overall"]),
                ("ok", r["judgements"]["❌ 不合格数"] == 0),
            ]))
        detail["cases"] = cases

    return json_safe(detail)
