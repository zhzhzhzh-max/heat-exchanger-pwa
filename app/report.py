# -*- coding: utf-8 -*-
"""
换热器设计计算表 V4 · 报告数据装配 + 几何规整（本地电脑端专用）
===============================================================
职责（只读地复用既有内核，不改动逐格对齐链）：
  1. normalize()     把计算值按步长规整到工程可用值（默认 0.01 m 就近），
                     返回规整值 + 前后对照。
  2. recalc_fixed()  给定固定几何 (DN, 壁厚, B, L) 回代重算整条链与全部核验，
                     口径与 cell_detail / build_report 完全一致：
                       · 工况1/3：一次 feed_forward(L=L) 即得自洽 state；
                       · 工况2：固定 L 迭代界面温度 Ti，再跑环③ T_g,out。
  3. build_report_data()  一次产出报告所需的全部结构化数据：
                       · 阵列 Top3 推荐方案（前置，供"从阵列中选一个"）
                       · 选定方案的原始详细设计 + 核验 + 振动
                       · 规整建议 + 规整回代重算后的核验与前后对照
                       · 报告基本信息（工况、日期、计算人）

报告章节顺序（用户口径）：
  阵列 Top3 → 选定方案设计输入 → 热负荷/冷却水 → 温差 → 传热系数 →
  面积与排布 → 核验 → 几何规整（回代重算） → 最终定稿输出
"""
from __future__ import annotations

import datetime
import math
from collections import OrderedDict

from config import get_config, get_constants, validate
from engine import feed_forward
from iteration import (solve, solve_ring3, initial_interface_temp,
                       initial_gas_outlet_temp)
from results import build_report, finalize_state, CASE_NAMES, _inputs
from matrix import (build_matrix, cell_detail, _clean_overrides,
                    _wall_for, baffle_geometry, JUDGE_NAME)
from vibration import analyze as analyze_vibration, max_pitch
from margin import (_hot_side as _margin_hot_side, _row as _margin_row,
                    DEFAULT_FACTORS as MARGIN_FACTORS, BASE_FACTOR_KEY)
from cellmeta import json_safe

__all__ = ["normalize", "recalc_fixed", "build_report_data", "normalize_options"]

DEFAULT_STEP = 0.01          # 规整步长（m），B / L 默认 0.01 m
DEFAULT_MODE = "nearest"     # 就近 / up / down
NORMALIZE_MODES = ("nearest", "up", "down")

# 标题用工况短名（不带括号说明，贴近模板「1000标方…冷却器换热面积计算书」）
CASE_SHORT = {1: "碱液-冷却水换热器", 2: "纯化氢气冷却器", 3: "纯氢气冷却器"}


# ---------------------------------------------------------------- 规整
def normalize(value, step=DEFAULT_STEP, mode=DEFAULT_MODE):
    """把数值按步长规整；mode = nearest(就近) / up(向上) / down(向下)。"""
    if value is None or not math.isfinite(float(value)) or step <= 0:
        return None
    v, s = float(value), float(step)
    if mode == "up":
        out = math.ceil(v / s - 1e-12) * s
    elif mode == "down":
        out = math.floor(v / s + 1e-12) * s
    else:
        out = round(v / s) * s
    # 消除浮点尾数（如 0.33000000000000007）
    decimals = max(0, int(round(-math.log10(s))) + 1)
    return round(out, decimals)


def normalize_options():
    return OrderedDict([
        ("step", DEFAULT_STEP), ("mode", DEFAULT_MODE),
        ("modes", list(NORMALIZE_MODES)),
        ("note", "B（折流板间距）与 L（换热管有效长度）按步长规整到工程可用值，"
                 "默认 0.01 m 就近；Nt（列管数量）与 L（列管总长度）可手动指定覆盖，"
                 "规整后回代重算全部核验，保证报告自洽。"),
    ])


# ---------------------------------------------------------------- 公式代入变量
# 从收敛后的 state 抽取报告「计算过程与公式」所需的全部中间量，
# 键名即内核地址，保证报告展示的公式与逐格计算严格同口径。
_FORMULA_KEYS = (
    "S.D11", "S.D12", "S.D13", "S.D14", "S.D15", "S.D16",
    "S.D23", "S.D24", "S.D25", "S.D26", "S.D27", "S.D33", "S.D34",
    "S.D36", "S.D37", "S.D38", "S.D42", "S.D44", "S.D48", "S.D52",
    "S.D56", "S.D61", "S.D62", "S.D63", "S.D64", "S.D65",
    "S.D66", "S.D67", "S.D68", "S.D69", "S.D70", "S.D71", "S.D72",
    "S.D73", "S.D74", "S.D81", "S.D82", "S.D83", "S.D84", "S.D85",
    "S.D86", "S.D87", "S.D88", "S.D89", "S.D90", "S.D91",
    "AUX.LMTD_R", "AUX.LMTD_P", "AUX.passes", "AUX.Xi_pass",
    "AUX.C13_band", "AUX.C13_w", "AUX.C13_Nu", "AUX.C13_f_10000",
    "AUX.C13_Nu_lam_2300", "AUX.C13_Nu_turb_10000",
    "K.C4", "K.C5", "K.C6", "K.C7", "K.C8", "K.C9", "K.C10",
    "K.C11", "K.C12", "K.C13", "K.C14", "K.C15",
    "K.C18", "K.C19", "K.C20", "K.C21", "K.C22", "K.C23", "K.C24",
    "K.C25", "K.C26", "K.C27", "K.C28", "K.C31", "K.C32",
    "K.C35", "K.C36", "K.C41",
    "K.C43", "K.C44", "K.C45", "K.C46", "K.C47", "K.C48", "K.C49",
    "K.C50", "K.C52", "K.C53", "K.C54", "K.C55", "K.C56", "K.C57",
    "K.C58",
    "T.C16", "T.C17", "T.C18", "T.C19", "T.C22", "T.C23", "T.C24",
    "T.C25", "T.C26", "T.C28", "T.C29", "T.C30", "T.C31", "T.C32",
    "T.C33", "T.C34", "T.C36",
)


def _formula_vars(st):
    """抽取收敛 state 中公式代入所需中间量（键名为内核地址）。"""
    out = OrderedDict((k, st[k]) for k in _FORMULA_KEYS if k in st)
    # 工况2 冷凝段 cp_film 按 (T1+t2)/2 查冷却水物性表（非 S.D52 冷侧 cp），
    # 内核无独立地址，由 S.D62 = m_cond·(r + cp_film·(T1−t2)) 反推，保证代入值与内核一致。
    m_cond, r, dT = st.get("S.D61", 0.0), st.get("S.D56", 0.0) * 1000.0, (
        st.get("S.D12", 0.0) - st.get("S.D15", 0.0))
    if m_cond > 0 and dT > 0:
        out["AUX.cp_film_cond"] = st.get("S.D62", 0.0) / m_cond - r
    # 湍流分支 f 按实际管程 Re（engine.py 局部量，无独立地址）
    re_i = st.get("K.C11", 0.0)
    if re_i > 10000:
        out["AUX.C13_f_re"] = 1 / (0.79 * math.log(re_i) - 1.64) ** 2
    return out


# ---------------------------------------------------------------- 固定几何回代重算
def _assemble_from_state(st, case, cfg, const, dn, wall, b, L_fixed, Ti_final, ring3):
    """由固定几何的 state 组装与 cell_detail 同结构的核验结果。"""
    # 包装成最小 SolveResult 供 build_report 走完全相同的判定链
    class _MiniRes:
        pass
    r = _MiniRes()
    r.state = st
    r.cfg = cfg
    r.const = const
    r.L0 = L_fixed
    r.L_final = L_fixed
    r.Ti0 = initial_interface_temp(cfg) if case == 2 else 0.0
    r.Ti_final = Ti_final
    r.iterations = 0
    r.converged = True
    r.reason = "固定几何规整回代重算"
    r.max_delta = 0.0
    r.oscillation = None
    r.ring3 = ring3
    rep = build_report(r)                 # 内部再 finalize_state，补齐全部判定
    st = rep["state"]
    calc = {x["name"]: x["value"] for x in rep["calculation_results"]}

    # 振动硬判据（与 matrix._brief / cell_detail 完全一致）
    vib = analyze_vibration(st, case, None)
    ds, b_min, b_max = baffle_geometry(dn, wall, cfg["tube_dn"])
    vp = max_pitch(st, case, None, b_min=b_min, b_max=b_max)

    def _plain(row):
        return OrderedDict([("name", row["name"]), ("value", row["value"]),
                            ("unit", row["unit"]), ("judge", row.get("judge"))])

    verification = [_plain(x) for x in rep["verification"]]
    bv = vp["b_vib_max"]
    verification.append(OrderedDict([
        ("name", "最大允许震颤折流板间距"),
        ("value", round(bv, 4) if bv is not None else None),
        ("unit", "m"),
        ("judge", "✅ 合格" if vib["ok"] else "❌ 振颤超限"),
    ]))

    jdetail = [OrderedDict([
        ("name", JUDGE_NAME.get(j["key"], "其他核验项")),
        ("group", j["group"]), ("value", j["value"]), ("pass", j["pass"]),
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

    return json_safe(OrderedDict([
        ("ok", True), ("case", case), ("dn", dn), ("b", b), ("wall", wall),
        ("L", L_fixed), ("ds", ds), ("Ti_final", Ti_final),
        ("_full_state", st),
        ("vibration", vib), ("vib_pitch", vp),
        ("formulas", _formula_vars(st)),
        ("design", [_plain(x) for x in rep["calculation_results"]]),
        ("verification", verification),
        ("overall", rep["verification_overall"]),
        ("summary_overall", rep["summary_overall"]),
        ("judgements", OrderedDict([
            ("明细", jdetail),
            ("通过数", rep["judgements"]["✅ 通过数"]),
            ("不合格数", n_bad_total),
            ("总体结论", rep["judgements"]["总体结论"]),
        ])),
        ("state", OrderedDict([
            ("Q_total", st["S.D64"]), ("Q_cell_waste", st["Q.D4"]),
            ("Q_exchanger", st["Q.D7"]), ("W_c", st["S.D65"]),
            ("m_h", st["S.D11"]), ("S_D11", st["S.D11"]),
            ("dTm", st["S.D70"]),
            ("K", st["S.D71"]), ("A_calc", st["S.D72"]),
            ("A_design", st["S.D73"]), ("margin_pct", st["S.D74"]),
            ("Nt", st["S.D25"]), ("Nb", st["S.D37"]), ("L", st["S.D36"]),
            ("end_gap", st["S.D38"]), ("B", st["S.D27"]),
            ("tb", st["H.H26"]),
            ("control_span", st.get("AUX.control_span_m")),
            ("tb_min", st.get("AUX.tb_min_mm")),
            ("center_hole", bool(st.get("AUX.center_hole", False))),
            ("dP_i", st["K.C15"]), ("dP_o", st["K.C41"]),
            ("alpha_i", st["K.C13"]), ("alpha_o", st["K.C32"]),
            ("Re_i", st["K.C11"]), ("Re_o", st["K.C26"]),
            ("T2_recalc", st["T.C6"]),
            ("T1", st["S.D12"]), ("T2_spec", st["S.D13"]),
            ("t1", st["S.D14"]), ("t2", st["S.D15"]),
            ("Ds", st["S.D22"]), ("do", st["S.D23"]), ("di", st["S.D24"]),
            ("V", st["K.C25"]), ("Vc", vib["Vc"]),
            ("meta", rep["meta"]),
        ])),
    ]))


def recalc_fixed(case, params, constants, dn, wall, b, L_fixed,
                 Ti_fixed=None, nt_fixed=None):
    """固定几何 (DN, 壁厚, B, L[, Nt]) 回代重算整条链与全部核验。

    与 cell_detail(未规整) 传入同一 L/Nt 时数值应严格一致。
    nt_fixed: 手动指定列管数（None 时按格点法自动计算）。
    """
    case = int(case)
    ov = _clean_overrides(params)
    const = get_constants(_clean_overrides(constants) or None)
    cfg = get_config(dict(ov, case=case, shell_dn=int(dn),
                          shell_wall=float(wall), baffle_pitch=float(b)))
    validate(cfg)
    L_fixed = float(L_fixed)
    _nt = (int(nt_fixed) if nt_fixed is not None and int(nt_fixed) > 0 else None)

    if case == 2:
        # 固定 L 迭代界面温度 Ti（Colburn-Hougen 耦合），初值取收敛基准或定性温度
        Ti = (float(Ti_fixed) if Ti_fixed is not None
              else initial_interface_temp(cfg))
        nmax = int(const["MAX_ITER"])
        eps = float(const["TOL"])
        st = None
        for _ in range(nmax):
            st = feed_forward(cfg, const, L=L_fixed, Ti=Ti, nt_override=_nt)
            Ti_new = st["K.C50"]
            if math.isfinite(Ti_new) and abs(Ti_new - Ti) < eps:
                Ti = Ti_new
                break
            Ti = Ti_new
        st = feed_forward(cfg, const, L=L_fixed, Ti=Ti, nt_override=_nt)
        st, ring3 = solve_ring3(cfg, const, L_fixed, Ti, st)
    else:
        Ti = 0.0
        ring3 = None
        st = feed_forward(cfg, const, L=L_fixed, Ti=Ti, nt_override=_nt)
        # 工况1/3 的环③占位（与 iteration.solve 一致）
        st, ring3 = solve_ring3(cfg, const, L_fixed, Ti, st)

    return _assemble_from_state(st, case, cfg, const, int(dn), float(wall),
                                float(b), L_fixed, Ti, ring3)


# ---------------------------------------------------------------- 报告数据总装配
def _margin_basis_from_state(case, st, Ti_final, const_base):
    """用报告定稿 state 构造 margin._basis 同形的锁定基准（锁 L / Nt / A_design）。"""
    do, di = st["S.D23"], st["S.D24"]
    lam_w = st["K.C35"]
    Rfi, Rfo = st["S.D33"], st["S.D34"]
    R_tube = do * math.log(do / di) / (2 * lam_w) if do > di > 0 and lam_w > 0 else 0.0
    R_foul = Rfi * do / di + R_tube + Rfo
    return OrderedDict([
        ("case", case), ("case_name", CASE_NAMES[case]),
        ("hot_fluid", {1: "碱液", 2: "湿氢气/饱和水蒸气", 3: "氢气"}.get(case, "")),
        ("base_factor", float(const_base[BASE_FACTOR_KEY])),
        ("L_fixed", float(st["S.D36"])),
        ("Ti_fixed", float(Ti_final or 0.0)),
        ("Nt", st["S.D25"]), ("do", do), ("di", di),
        ("Rfi", Rfi), ("Rfo", Rfo), ("lam_w", lam_w),
        ("R_tube", R_tube), ("R_foul", R_foul),
        ("Q0", st["S.D64"]), ("dTm", st["S.D70"]),
        ("A_design", st["S.D73"]), ("Wc0", st["S.D65"]),
        ("alpha_i0", st["K.C13"]), ("Re_i0", st["K.C11"]),
        ("alpha_hot0", st["K.C32"]), ("K0", st["K.C36"]),
        ("A_req0", st["S.D72"]), ("margin0", st["S.D74"]),
        ("W_h0", st["S.D11"]), ("Re_o0", st["K.C26"]),
        ("converged", True), ("iterations", 0),
    ])


def build_margin_data(case, ov, const_ov, dn, wall, b_final, st_final, Ti_final,
                      factors=None):
    """锁定报告定稿换热器（DN/壁厚/B/L/Nt/A_design），算不同负荷工况下的面积冗余。

    完全复用 margin._hot_side / margin._row 的逐列口径，输出两版（固定 Wc / 全联动），
    仅保留报告所需的精简核心列。基准行 f=1.1 直接取定稿 state，保证与报告数字一致。
    """
    case = int(case)
    const_base = get_constants(_clean_overrides(const_ov) or None)
    bf = float(const_base[BASE_FACTOR_KEY])
    factors = [float(x) for x in (factors or MARGIN_FACTORS) if float(x) > 0]
    all_f = [bf] + sorted(set(factors) - {bf})
    cfg_final = get_config(dict(_clean_overrides(ov), case=case,
                                shell_dn=int(dn), shell_wall=float(wall),
                                baffle_pitch=float(b_final)))
    basis = _margin_basis_from_state(case, st_final, Ti_final, const_base)

    core = ("factor", "scale", "Q", "T2_calc", "A_req", "A_design",
            "margin_pct", "verdict", "is_base")
    modes = OrderedDict()
    for mode, mname in (("fixed_wc", "固定冷却水流量"), ("linked", "冷却水随热负荷联动")):
        rows = []
        for f in all_f:
            if abs(f - bf) < 1e-12:
                st, Ti, iters, ok = st_final, basis["Ti_fixed"], 0, True
            else:
                const_f = dict(const_base)
                const_f[BASE_FACTOR_KEY] = f
                st, Ti, iters, ok = _margin_hot_side(case, cfg_final, const_f, basis)
            full = _margin_row(case, f, basis, st, Ti, iters, ok, mode,
                               const_base)
            rows.append(OrderedDict((k, full[k]) for k in core))
        modes[mode] = OrderedDict([("name", mname), ("rows", rows)])

    return json_safe(OrderedDict([
        ("case", case),
        ("base_factor", bf), ("factors", all_f),
        ("A_design", basis["A_design"]), ("L_fixed", basis["L_fixed"]),
        ("Nt", basis["Nt"]), ("modes", modes),
    ]))


def build_report_data(case=1, params=None, constants=None, weights=None,
                      selected=None, normalize_step=DEFAULT_STEP,
                      normalize_mode=DEFAULT_MODE, calc_date=None,
                      calc_by="", with_matrix=True, toc=True,
                      manual_nt=None, manual_L=None,
                      report_title=None, project_name=None, device_name=None):
    """产出报告所需全部结构化数据（纯 JSON 可序列化）。

    selected: {"dn":450, "b":1.392, "wall":0.008}；缺省取阵列 Top1。
    normalize_step / normalize_mode: 规整步长与方向；None/0 表示不规整。
    toc: 是否生成目录（False 时大标题下直接接正文）。
    report_title: 报告大标题，留空使用默认“产量+工况+换热面积计算书”。
    project_name: 项目名称，留空同大标题（单独填写时独立显示）。
    device_name: 设备名称，留空按工况自动生成。
    manual_nt / manual_L: 手动指定的列管数与列管总长度（m），优先于自动规整值；
        给定后以此固定几何回代重算整条链与全部核验。
    """
    case = int(case)
    ov = _clean_overrides(params)
    const = get_constants(_clean_overrides(constants) or None)
    base = get_config(dict(ov, case=case))

    # ① 阵列 Top3（前置）
    top3 = []
    if with_matrix:
        m = build_matrix(case=case, params=ov, constants=None, weights=weights)
        top3 = m["sorted"][:3]
        top3_detail = []
        for r in top3:
            cell = next((c for c in m["cells"] if c["id"] == r["id"]), {})
            top3_detail.append(OrderedDict([
                ("rank", r["rank"]), ("score", r["score"]),
                ("dn", r["dn"]), ("b", r["b"]), ("label", r["label"]),
                ("wall", cell.get("wall")), ("area", r["area"]),
                ("vib_ok", r["vib_ok"]), ("nb", r.get("nb")),
                ("single_baffle", r.get("single_baffle", False)),
                ("parts", r["parts"]),
            ]))
    else:
        top3_detail = []

    # ② 选定方案（默认阵列 Top1）
    if selected and selected.get("dn") is not None and selected.get("b") is not None:
        dn = int(selected["dn"])
        b = float(selected["b"])
        wall = (float(selected["wall"]) if selected.get("wall") is not None
                else _wall_for(dn, base, ov.get("shell_wall")))
    elif top3_detail:
        dn, b, wall = (int(top3_detail[0]["dn"]), float(top3_detail[0]["b"]),
                       float(top3_detail[0]["wall"]))
    else:
        cfg = get_config(dict(ov, case=case))
        dn, b, wall = (cfg["shell_dn"], cfg["baffle_pitch"], cfg["shell_wall"])

    orig = cell_detail(case=case, params=ov, constants=None,
                       dn=dn, b=b, wall=wall)
    st = None
    cfg_sel = get_config(dict(ov, case=case, shell_dn=dn, shell_wall=wall,
                              baffle_pitch=b))
    rep = build_report(solve(cfg_sel, const))
    st = rep["state"]

    # ③ 几何规整（B、L 就近到步长；Nt/L 可手动覆盖）+ 回代重算
    step = float(normalize_step) if normalize_step else 0.0
    mode = normalize_mode or DEFAULT_MODE
    L_orig = float(st["S.D36"])
    Nt_orig = int(round(float(st["S.D25"])))
    mnt = int(manual_nt) if manual_nt is not None and int(manual_nt) > 0 else None
    mL = float(manual_L) if manual_L is not None and float(manual_L) > 0 else None

    if step > 0 or mnt is not None or mL is not None:
        b_norm = normalize(b, step, mode) if step > 0 else b
        L_norm = mL if mL is not None else (normalize(L_orig, step, mode)
                                            if step > 0 else L_orig)
        Nt_norm = mnt if mnt is not None else Nt_orig
        norm = OrderedDict([
            ("step", step), ("mode", mode), ("enabled", True),
            ("b", OrderedDict([
                ("before", b), ("after", b_norm),
                ("changed", abs(b_norm - b) > 1e-9), ("manual", False)])),
            ("L", OrderedDict([
                ("before", L_orig), ("after", L_norm),
                ("changed", abs(L_norm - L_orig) > 1e-9),
                ("manual", mL is not None)])),
            ("Nt", OrderedDict([
                ("before", Nt_orig), ("after", Nt_norm),
                ("changed", Nt_norm != Nt_orig),
                ("manual", mnt is not None)])),
        ])
        if b_norm and b_norm > 0 and L_norm > 0 and Nt_norm > 0:
            final = recalc_fixed(case, ov, None, dn, wall, b_norm, L_norm,
                                 Ti_fixed=rep["meta"].get("Ti 终值 (℃)"),
                                 nt_fixed=Nt_norm)
        else:
            final = None
    else:
        norm = OrderedDict([("enabled", False), ("step", 0), ("mode", mode)])
        final = None

    # ③.5 不同工况下冗余（锁定定稿换热器几何与面积）
    if final and final.get("_full_state"):
        m_st = final["_full_state"]
        m_b, m_Ti = (final["b"] if "b" in final else b_norm), final.get("Ti_final")
    else:
        m_st, m_Ti, m_b = st, rep["meta"].get("Ti 终值 (℃)"), b
    margin_data = build_margin_data(case, ov, None, dn, wall, m_b, m_st, m_Ti)

    # ③.6 布管示意图数据（锁定定稿几何与列管数）
    from tube_layout_fig import layout_data
    if final and final.get("_full_state"):
        l_st = final["_full_state"]
        l_cfg = get_config(dict(ov, case=case, shell_dn=dn, shell_wall=wall,
                                baffle_pitch=final["b"]))
        l_nt = final["state"]["Nt"]
    else:
        l_st, l_cfg, l_nt = st, cfg_sel, st["S.D25"]
    layout = layout_data(l_st, l_cfg, nt_actual=l_nt)

    # ④ 报告基本信息
    auto_title = "%g标方%s换热面积计算书" % (
        base["production"], CASE_SHORT.get(case, "换热器"))
    title = str(report_title).strip() if report_title else ""
    title = title or auto_title
    project = str(project_name).strip() if project_name else ""
    project = project or title
    case_full = CASE_NAMES.get(case, "未知工况")
    auto_device = case_full.split("：")[-1]
    device = str(device_name).strip() if device_name else ""
    device = device or auto_device
    info = OrderedDict([
        ("case", case),
        ("case_name", case_full),
        ("title", title),
        ("auto_title", auto_title),
        ("project_name", project),
        ("device_name", device),
        ("calc_date", calc_date or datetime.date.today().isoformat()),
        ("calc_by", calc_by or ""),
        ("production", base["production"]),
    ])

    return json_safe(OrderedDict([
        ("ok", True),
        ("info", info),
        ("toc", bool(toc)),
        ("inputs", _inputs(cfg_sel)),
        ("formulas", _formula_vars(st)),
        ("top3", top3_detail),
        ("selected", OrderedDict([("dn", dn), ("b", b), ("wall", wall)])),
        ("original", orig),
        ("state", OrderedDict([
            ("Q_total", st["S.D64"]), ("Q_cell_waste", st["Q.D4"]),
            ("Q_exchanger", st["Q.D7"]), ("W_c", st["S.D65"]),
            ("m_h", st["S.D11"]), ("S_D11", st["S.D11"]),
            ("dTm", st["S.D70"]), ("K", st["S.D71"]),
            ("alpha_i", st["K.C13"]), ("alpha_o", st["K.C32"]),
            ("Re_i", st["K.C11"]), ("Re_o", st["K.C26"]),
            ("A_calc", st["S.D72"]), ("A_design", st["S.D73"]),
            ("margin_pct", st["S.D74"]), ("Nt", st["S.D25"]),
            ("Nb", st["S.D37"]), ("L", st["S.D36"]),
            ("end_gap", st["S.D38"]), ("B", st["S.D27"]),
            ("tb", st["H.H26"]),
            ("control_span", st.get("AUX.control_span_m")),
            ("tb_min", st.get("AUX.tb_min_mm")),
            ("center_hole", bool(st.get("AUX.center_hole", False))),
            ("dP_i", st["K.C15"]), ("dP_o", st["K.C41"]),
            ("V", st["K.C25"]), ("Vc", orig["vibration"]["Vc"]),
            ("T1", st["S.D12"]), ("T2_spec", st["S.D13"]),
            ("t1", st["S.D14"]), ("t2", st["S.D15"]),
            ("T2_recalc", st["T.C6"]),
            ("Ds", st["S.D22"]), ("do", st["S.D23"]), ("di", st["S.D24"]),
            ("meta", rep["meta"]),
        ])),
        ("normalize", norm),
        ("final", final),
        ("layout", json_safe(layout)),
        ("margin_analysis", margin_data),
        ("normalize_options", normalize_options()),
    ]))
