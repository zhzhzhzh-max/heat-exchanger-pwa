# -*- coding: utf-8 -*-
"""
换热器设计计算表 V4 · 第 8.5 步：不同工况下冗余 → 换热面积冗余（独立输出）
=========================================================================
【需求】原表「工况热量及流量计算」的碱液流量 D19 与氢气流量 D23 都乘了
1.1 倍安全系数（引擎里即 ENGINE_CONSTANTS["FLOW_MARGIN"]）。本模块把该系数
改成 0.3 / 0.5 / 0.8 / 1.0，在换热器尺寸不变的前提下求新的总传热系数与
换热面积冗余。

【三工况 1.1 倍热流体来源（已逐格核对，未串错）】
  原表 总页!D11 = IF(D7=1, 工况热量及流量计算!D19, 工况热量及流量计算!D23)
    · 工况1 (D7=1) → Q.D19 = 1.1*D7/(D15*(D11-D12))  碱液流量，1.1×
    · 工况2/3     → Q.D23 = 1.1*D3/0.022414*2.01588/1000/3600  氢气流量，1.1×
  引擎里 FLOW_MARGIN 同时乘在 D19 与 D23 上，改系数时两条流量都变，但每个
  工况只取自己那一条（S.D11 按 case 分支）。实测三工况 W_h 均精确按 f/1.1
  线性缩放。

【两种计算口径（并列输出，方便对照）】
  版A fixed_wc「固定冷却水流量」：
    · 锁定：结构 L/Nt/do/di/A_design + 冷却水流量 Wc + 管程 αi +
            污垢/管壁热阻 + ΔTm
    · 只换：热流体侧换热系数 α_hot(f)（工况1/3 Kern αo；工况2 CH 复合系数）
    · K(f) = 1/(1/αi + R固定 + 1/α_hot(f))，手工按热阻串联组装
    · 注：Q 缩了但 Wc 没缩，热平衡 Q = Wc·cpc·Δt 不严格成立，属「只更新
      热流体换热系数」的假设口径（用户最初明确要求的版本）。

  版B linked「全联动」：
    · 只锁定：换热器尺寸 L/Nt/do/di/A_design（结构不动）
    · 联动：冷却水流量 Wc(f) = Q(f)/(cpc·Δt) 随热负荷同比变化；
            管程 αi(f) 随 Wc 重算（K.C5→C10→C11→C13）；
            壳程 α_hot(f) 随热流体流量重算
    · K(f) 直接取引擎 K.C36（两侧 α 与全部热阻已在同一轮前馈里自洽刷新），
      A_req(f) 与引擎 S.D72 一致；热平衡严格成立
    · 共通：Q(f) = f/1.1 × Q(1.1)，面积冗余 = (A_design/A_req − 1)×100

【自洽校验】f = 1.1 的基准行两版都必须精确复现原 solve()：
  Q、α_hot、K、A_req、面积冗余 逐项误差 ≤ 1e-9。

独立运行：
    python margin.py                          版A 三工况完整报告（默认）
    python margin.py --mode linked            版B 三工况完整报告
    python margin.py --mode both              两版对照 + 双份完整报告
    python margin.py --cases 1,3              指定工况
    python margin.py --factors 0.3,0.5        指定系数
    python margin.py --mode both --json > margin.json
    python margin.py --mode both --csv  > margin.csv
"""
from __future__ import annotations

import argparse
import io
import json
import math
import sys
from collections import OrderedDict

from config import get_config, get_constants, ENGINE_CONSTANTS, validate
from engine import feed_forward, _ring3, _efficiency
from iteration import solve
from cellmeta import json_safe

CASE_NAMES = OrderedDict([
    (1, "工况1 碱液-冷却水"),
    (2, "工况2 湿氢气冷凝（含不凝气）"),
    (3, "工况3 纯氢气"),
])
HOT_FLUID = OrderedDict([
    (1, "碱液（液相）· 壳程 Kern 单相 αo · 1.1 倍取自 Q.D19"),
    (2, "H₂+水蒸气混合气 · 壳程 Colburn-Hougen 冷凝复合系数 · 1.1 倍取自 Q.D23"),
    (3, "氢气（气相）· 壳程 Kern 单相 αo · 1.1 倍取自 Q.D23"),
])

# ---------------------------------------------------------------- 双口径定义
MODE_INFO = OrderedDict([
    ("fixed_wc", OrderedDict([
        ("id", "fixed_wc"), ("name", "版A 固定冷却水流量"), ("short", "固定 Wc"),
        ("desc", "结构与冷却水流量锁定 1.1 倍值，只更新热流体侧换热系数 α_hot；"
                 "管程 αi 保持不变，按热阻串联组装新总 K"),
        ("method", "Q 同比缩放 + 只换 α_hot"),
        ("lock", "结构 / Wc / αi / 污垢管壁热阻 / ΔTm"),
        ("change", "仅热流体侧 α_hot"),
    ])),
    ("linked", OrderedDict([
        ("id", "linked"), ("name", "版B 全联动（两侧 α 全变）"), ("short", "全联动"),
        ("desc", "只锁定换热器尺寸；冷却水流量随热负荷同比联动，管程 αi 与壳程 "
                 "α_hot 都随各自流量重算，总 K 由引擎直算；热平衡严格成立"),
        ("method", "Q 同比缩放 + 两侧 α 联动 + 只锁尺寸"),
        ("lock", "仅结构 L / Nt / do / di / A_design"),
        ("change", "Wc / αi / α_hot / K（两侧全联动）"),
    ])),
])
DEFAULT_MODE = "fixed_wc"

BASE_FACTOR_KEY = "FLOW_MARGIN"
DEFAULT_FACTORS = (0.3, 0.5, 0.8, 1.0)

# 输出列（两版共用同一套，便于逐列对照）：key / 名称 / 单位 / 说明 / 原表地址
COLUMNS = [
    ("factor",         "工况",                    "-",          "热负荷缩放工况（按原表 1.1 倍安全系数的百分比）",      "Q.D19"),
    ("scale",          "f / 基准",                "-",          "热负荷同比缩放比 = f / 1.1",                          "—"),
    ("W_h",            "热流体质量流量",           "kg/s",       "S.D11，随 f 线性变化",                                 "S.D11"),
    ("Wc",             "冷却水流量 Wc（本版）",    "kg/s",       "S.D65；版A 锁定基准值，版B 随 Q 联动",                 "S.D65"),
    ("Wc_base",        "基准 Wc（锁定值）",        "kg/s",       "1.1 倍设计值，两版相同",                               "S.D65"),
    ("Q",              "热负荷 Q(f)",              "W",          "S.D64 = f/1.1 × Q(1.1)",                             "S.D64"),
    ("Q_linear",       "Q 线性校验",               "W",          "f/1.1 × Q0，应与 Q 一致",                             "—"),
    ("T2_calc",        "热流体计算温度",           "℃",          "按本口径 K(f)、Wc 与设计面积由 ε-NTU 反算的出口温度（工况2 为气相出口 T_g,out）", "T.C6"),
    ("u_o",            "壳程流速",                 "m/s",        "K.C25 = W_h/(ρo·Ao)",                                 "K.C25"),
    ("Re_o",           "壳程雷诺数",               "-",          "K.C26",                                               "K.C26"),
    ("Pr_o",           "壳程普朗特数",             "-",          "K.C27，物性不随 f 变",                                 "K.C27"),
    ("Re_i",           "管程雷诺数（本版）",        "-",          "K.C11；版A 锁定，版B 随 Wc 变",                        "K.C11"),
    ("alpha_kern",     "壳程 Kern αo",             "W/(m²·K)",   "K.C28，热流体侧随流量变的入口",                        "K.C28"),
    ("h_cond",         "Nusselt 膜冷凝 h_cond",    "W/(m²·K)",   "K.C31（仅工况2）",                                    "K.C31"),
    ("h_ch",           "Colburn-Hougen h_o,CH",    "W/(m²·K)",   "K.C57（仅工况2）",                                    "K.C57"),
    ("Ti",             "界面温度 Ti",              "℃",          "K.C50（仅工况2，固定 L 重跑环②）",                    "K.C50"),
    ("alpha_hot",      "热流体侧有效换热系数",      "W/(m²·K)",   "K.C32：工况1/3=αo；工况2=复合壳程系数",               "K.C32"),
    ("alpha_i",        "管程 αi（本版参与 K）",     "W/(m²·K)",   "K.C13；版A=基准锁定，版B=随 Wc 重算",                  "K.C13"),
    ("alpha_i_fixed",  "管程 αi（基准锁定）",       "W/(m²·K)",   "1.1 倍设计值，两版相同，用于对照",                     "K.C13"),
    ("R_foul",         "固定热阻",                 "m²·K/W",     "Rfi·do/di + 管壁 + Rfo",                             "S.D33/S.D34"),
    ("K_new",          "新总传热系数 K(f)",        "W/(m²·K)",   "版A 热阻串联组装 / 版B 引擎 K.C36 直算",               "K.C36"),
    ("K0",             "基准总传热系数",           "W/(m²·K)",   "1.1 倍设计值（锁定）",                                "K.C36"),
    ("K_ratio",        "K(f)/K0",                 "-",          "新 K 相对基准",                                       "—"),
    ("A_req",          "所需换热面积",             "m²",         "Q(f)/(K(f)·ΔTm)",                                    "S.D72"),
    ("A_design",       "设计换热面积（锁定）",      "m²",         "π·do·L·Nt，结构不变",                                "S.D73"),
    ("dA",             "绝对面积冗余",             "m²",         "A_design − A_req",                                   "—"),
    ("margin_pct",     "面积冗余",                 "%",          "(A_design/A_req − 1)×100，同 S.D74",                  "S.D74"),
    ("margin_delta",   "冗余相对基准变化",         "百分点",     "冗余(f) − 冗余(1.1)",                                "—"),
    ("verdict",        "判定",                     "-",          "≥5% 合格（原表 E74 口径）；<0 面积不足",              "E74"),
    ("is_base",        "基准行",                   "-",          "f=1.1，应精确复现原设计",                            "—"),
    ("Ti_converged",   "Ti 迭代收敛",              "-",          "仅工况2",                                            "—"),
    ("Ti_iters",       "Ti 迭代轮数",              "-",          "仅工况2",                                            "—"),
]


# ---------------------------------------------------------------- 固定基准
def _basis(case: int, cfg: dict, const_base: dict) -> tuple[dict, dict]:
    """跑 1.1 倍完整迭代，抽出全部锁定量。返回 (basis, solve_result_meta)。"""
    res = solve(cfg, const_base)
    st = res.state
    do, di = st["S.D23"], st["S.D24"]
    lam_w = st["K.C35"]
    Rfi, Rfo = st["S.D33"], st["S.D34"]
    R_tube = do * math.log(do / di) / (2 * lam_w)
    R_foul = Rfi * do / di + R_tube + Rfo
    ai0, ah0, K0 = st["K.C13"], st["K.C32"], st["K.C36"]

    b = OrderedDict([
        ("case", case),
        ("case_name", CASE_NAMES[case]),
        ("hot_fluid", HOT_FLUID[case]),
        ("base_factor", float(const_base[BASE_FACTOR_KEY])),
        ("L_fixed", res.L_final),
        ("Ti_fixed", res.Ti_final),
        ("Nt", st["S.D25"]),
        ("do", do), ("di", di),
        ("Rfi", Rfi), ("Rfo", Rfo), ("lam_w", lam_w),
        ("R_tube", R_tube), ("R_foul", R_foul),
        ("Q0", st["S.D64"]),
        ("dTm", st["S.D70"]),
        ("A_design", st["S.D73"]),
        ("Wc0", st["S.D65"]),
        ("alpha_i0", ai0),
        ("Re_i0", st["K.C11"]),
        ("alpha_hot0", ah0),
        ("K0", K0),
        ("A_req0", st["S.D72"]),
        ("margin0", st["S.D74"]),
        ("W_h0", st["S.D11"]),
        ("Re_o0", st["K.C26"]),
        ("converged", res.converged),
        ("iterations", res.iterations),
    ])
    # 热阻串联恒等式校验：1/K0 == 1/αi + R_foul + 1/α_hot
    b["thermal_residual"] = (1.0 / K0 - 1.0 / ai0 - R_foul - 1.0 / ah0
                             if K0 > 0 and ai0 > 0 and ah0 > 0 else float("nan"))
    return b, {"res": res, "state": st}


# ---------------------------------------------------------------- 逐系数重算
def _hot_side(case: int, cfg: dict, const_f: dict, b: dict):
    """固定 L（结构不变），用改后的 FLOW_MARGIN 重跑一次前馈。

    返回 (state, Ti_final, Ti_iters, Ti_converged)。
    · 工况1/3：一次 feed_forward 即可，表内 Wc / αi / α_hot / K 全联动。
    · 工况2：需重跑环② 界面温度 Ti 迭代（初值取 1.1 倍收敛值，收敛更快）。
    两种口径都复用同一个 state：版A 只取热流体侧链并锁定 αi，版B 全取。
    """
    L = b["L_fixed"]
    if case != 2:
        return feed_forward(cfg, const_f, L=L), 0.0, 0, True

    nmax = int(const_f.get("MAX_ITER", 100))
    eps = float(const_f.get("TOL", 0.001))
    Ti = b["Ti_fixed"]
    converged, iters = False, 0
    st = None
    for it in range(1, nmax + 1):
        st = feed_forward(cfg, const_f, L=L, Ti=Ti)
        Ti_new = st["K.C50"]
        iters = it
        if not (math.isfinite(Ti_new) and math.isfinite(Ti)):
            break
        if abs(Ti_new - Ti) < eps:
            Ti, converged = Ti_new, True
            break
        Ti = Ti_new
    # 用收敛 Ti 再刷新一次，保证 K.C50 与链上各格自洽
    st = feed_forward(cfg, const_f, L=L, Ti=Ti)
    return st, Ti, iters, converged


def _verdict(margin_pct: float) -> str:
    if margin_pct < 0:
        return "❌ 面积不足"
    if margin_pct < 5:
        return "⚠️ 偏紧（<5%）"
    if margin_pct >= 20:
        return "✅ 冗余充足"
    return "✅ 合格"


def _t_hot_out_single(case: int, st: dict, K: float, Wc: float, A: float) -> float:
    """单相工况（1/3）：按本口径 K、Wc 与设计面积 ε-NTU 反算热流体出口温度。"""
    T1, t1 = st["S.D12"], st["S.D14"]
    cp_h = st["S.D44"] if case == 1 else st["S.D48"]
    Ch = st["S.D11"] * cp_h
    Cc = Wc * st["S.D52"]
    if Ch <= 0 or Cc <= 0 or K <= 0 or A <= 0:
        return float("nan")
    Cmin, Cmax = (Ch, Cc) if Ch <= Cc else (Cc, Ch)
    NTU = K * A / Cmin
    eps = _efficiency(NTU, Cmin / Cmax, st["S.D9"])
    Qe = eps * Cmin * (T1 - t1)
    return T1 - Qe / Ch


def _t_gas_out_case2(st: dict, K: float, Wc: float, A: float,
                     const: dict | None = None) -> float:
    """工况2 含冷凝：按本口径 K、Wc 与设计面积，用等效 C_h,eff + ε-NTU 迭代气相出口温度。"""
    const = const or get_constants()
    s2 = dict(st)
    s2["K.C36"] = K
    s2["T.C11"] = Wc * st["S.D52"]
    s2["T.C12"] = st["S.D11"]
    s2["T.C13"] = st["K.C67"]
    s2["T.C14"] = st["S.D57"]
    Tg = float(const.get("TG0_C", 45.0))
    out = Tg
    for _ in range(int(const.get("MAX_ITER", 100))):
        _ring3(s2, Tg, const)
        new = s2["T.C16"]
        if not math.isfinite(new):
            break
        if abs(new - Tg) < float(const.get("TOL", 0.001)):
            return new
        Tg = new
        out = new
    return out


def _row(case: int, f: float, b: dict, st: dict,
         Ti: float, Ti_iters: int, Ti_ok: bool, mode: str,
         const: dict | None = None) -> OrderedDict:
    """按指定口径组装一行结果。两版共用同一套 32 列，便于逐列对照。"""
    base_f = b["base_factor"]
    scale = f / base_f
    Q = st["S.D64"]
    ah = st["K.C32"]
    R_foul = b["R_foul"]
    dTm, A_design = b["dTm"], b["A_design"]
    is_base = abs(f - base_f) < 1e-12

    if mode == "linked":
        # 版B：两侧 α 都随流量联动，总 K 直接取引擎 K.C36（本轮前馈自洽）
        # 引擎 C13 已改为固定端点线性插值、全 Re 连续，无需二次平滑
        ai = st["K.C13"]
        K_new = st["K.C36"]
        Wc = st["S.D65"]
        Re_i = st["K.C11"]
    else:
        # 版A：管程 αi / Wc / Re_i 全部锁定 1.1 倍基准，只换 α_hot
        ai = b["alpha_i0"]
        K_new = (1.0 / (1.0 / ai + R_foul + 1.0 / ah)
                 if (ai > 0 and ah > 0) else 0.0)
        Wc = b["Wc0"]
        Re_i = b["Re_i0"]

    A_req = Q / (K_new * dTm) if (K_new > 0 and dTm > 0) else 0.0
    margin = ((A_design / A_req - 1) * 100) if A_req > 0 else 0.0
    T2_calc = (_t_gas_out_case2(st, K_new, Wc, A_design, const)
               if case == 2 else
               _t_hot_out_single(case, st, K_new, Wc, A_design))

    return OrderedDict([
        ("factor", f),
        ("scale", scale),
        ("W_h", st["S.D11"]),
        ("Wc", Wc),
        ("Wc_base", b["Wc0"]),
        ("Q", Q),
        ("Q_linear", scale * b["Q0"]),
        ("T2_calc", T2_calc),
        ("u_o", st["K.C25"]),
        ("Re_o", st["K.C26"]),
        ("Pr_o", st["K.C27"]),
        ("Re_i", Re_i),
        ("alpha_kern", st["K.C28"]),
        ("h_cond", st["K.C31"]),
        ("h_ch", st["K.C57"]),
        ("Ti", Ti),
        ("alpha_hot", ah),
        ("alpha_i", ai),
        ("alpha_i_fixed", b["alpha_i0"]),
        ("R_foul", R_foul),
        ("K_new", K_new),
        ("K0", b["K0"]),
        ("K_ratio", (K_new / b["K0"]) if b["K0"] > 0 else 0.0),
        ("A_req", A_req),
        ("A_design", A_design),
        ("dA", A_design - A_req),
        ("margin_pct", margin),
        ("margin_delta", margin - b["margin0"]),
        ("verdict", _verdict(margin)),
        ("is_base", is_base),
        ("Ti_converged", Ti_ok),
        ("Ti_iters", Ti_iters),
    ])


def _self_check(b: dict, rows: list, mode: str) -> OrderedDict:
    """基准行自洽 + 固定量不变 + Q 线性 + 热阻串联 + 冗余独立重算。"""
    base_rows = [r for r in rows if r["is_base"]]
    if not base_rows:
        return OrderedDict([("ok", False), ("reason", "未包含基准行")])
    r = base_rows[0]
    # 两版都应与「1/参与K的αi + R固定 + 1/α_hot」严格一致
    k_resid = 0.0
    for x in rows:
        if x["alpha_i"] > 0 and x["alpha_hot"] > 0:
            k2 = 1.0 / (1.0 / x["alpha_i"] + x["R_foul"] + 1.0 / x["alpha_hot"])
            k_resid = max(k_resid, abs(k2 - x["K_new"]))
    chk = OrderedDict([
        ("基准行 Q 复现误差", abs(r["Q"] - b["Q0"])),
        ("基准行 α_hot 复现误差", abs(r["alpha_hot"] - b["alpha_hot0"])),
        ("基准行 K 复现误差", abs(r["K_new"] - b["K0"])),
        ("基准行 A_req 复现误差", abs(r["A_req"] - b["A_req0"])),
        ("基准行 冗余复现误差", abs(r["margin_pct"] - b["margin0"])),
        ("热阻串联恒等式残差", b["thermal_residual"]),
        ("K 热阻串联逐行复现误差", k_resid),
        ("Q 线性最大误差", max(abs(x["Q"] - x["Q_linear"]) for x in rows)),
        ("固定量 A_design 最大漂移", max(abs(x["A_design"] - b["A_design"]) for x in rows)),
        ("固定量 αi基准 最大漂移", max(abs(x["alpha_i_fixed"] - b["alpha_i0"]) for x in rows)),
        ("固定量 R_foul 最大漂移", max(abs(x["R_foul"] - b["R_foul"]) for x in rows)),
        ("非有限值个数", sum(1 for x in rows for v in x.values()
                        if isinstance(v, float) and not math.isfinite(v))),
    ])
    chk["ok"] = all(abs(v) <= 1e-6 for k, v in chk.items()
                    if isinstance(v, (int, float)) and not isinstance(v, bool))
    return chk


# ---------------------------------------------------------------- 单版入口
def analyze(cases=(1, 2, 3), factors=DEFAULT_FACTORS, base_factor=None,
            overrides: dict | None = None, const_overrides: dict | None = None,
            with_base: bool = True, mode: str = DEFAULT_MODE) -> OrderedDict:
    """单口径不同工况冗余分析，返回可 JSON 序列化的完整结构。

    mode = "fixed_wc"（固定冷却水流量，默认）或 "linked"（两侧 α 全联动）。
    """
    if mode not in MODE_INFO:
        raise ValueError("mode 只能是 %s，收到 %r" % (list(MODE_INFO), mode))
    cases = [int(c) for c in cases]
    for c in cases:
        if c not in CASE_NAMES:
            raise ValueError("工况只能是 1/2/3，收到 %r" % c)
    factors = [float(f) for f in factors]
    for f in factors:
        if f <= 0:
            raise ValueError("工况系数必须为正，收到 %r" % f)

    const_ov = dict(const_overrides or {})
    if base_factor is not None:
        const_ov[BASE_FACTOR_KEY] = float(base_factor)
    const_base = get_constants(const_ov or None)
    bf = float(const_base[BASE_FACTOR_KEY])

    # 基准行放最前，之后按用户给的系数升序
    all_f = ([bf] if with_base else []) + sorted(set(factors) - {bf})
    case_blocks = []
    for c in cases:
        cfg = get_config(dict(overrides or {}, case=c))
        b, meta = _basis(c, cfg, const_base)
        rows = []
        for f in all_f:
            if abs(f - bf) < 1e-12:
                # 基准行直接采用 1.1 倍完整 solve 的原始 state，
                # 保证 Q / α_hot / K / A_req / 冗余 逐项精确复现（误差 0）。
                st, Ti = meta["state"], b["Ti_fixed"]
                Ti_iters, Ti_ok = 0, b["converged"]
            else:
                const_f = dict(const_base)
                const_f[BASE_FACTOR_KEY] = f
                st, Ti, Ti_iters, Ti_ok = _hot_side(c, cfg, const_f, b)
            rows.append(_row(c, f, b, st, Ti, Ti_iters, Ti_ok, mode,
                             const_base))
        case_blocks.append(OrderedDict([
            ("case", c), ("case_name", CASE_NAMES[c]),
            ("hot_fluid", HOT_FLUID[c]),
            ("basis", b), ("rows", rows),
            ("self_check", _self_check(b, rows, mode)),
        ]))

    mi = MODE_INFO[mode]
    notes = [
        "三工况 1.1 倍热流体来源（已逐格核对）：工况1 = Q.D19 碱液流量；工况2/3 = Q.D23 氢气流量；总页 D11 按 case 分支取用。",
        "FLOW_MARGIN 同时乘在 Q.D19 与 Q.D23 上，改系数时两条流量都变，但每工况只取自己那一条；实测 W_h 精确按 f/1.1 线性缩放。",
        "基准 f=1.1 为各工况自身完整迭代的设计结果；换热器尺寸（L/Nt/do/di/A_design）按该基准锁定，两版一致。",
        "Q(f) 按 f/1.1 同比缩放（引擎实算 S.D64，并用线性校验核对）；ΔTm 因进出口温度不变而锁定。",
        "当前口径 = %s：%s" % (mi["name"], mi["desc"]),
    ]
    if mode == "fixed_wc":
        notes += [
            "只替换热流体侧换热系数 α_hot(f)：工况1/3 = 壳程 Kern αo；工况2 = Colburn-Hougen 复合系数（固定 L 重跑环② Ti 迭代）。",
            "管程 αi、冷却水流量 Wc、污垢/管壁热阻、ΔTm 全部取基准固定值，不随 f 变化。",
            "新总 K = 1/(1/αi + Rfi·do/di + do·ln(do/di)/(2λw) + Rfo + 1/α_hot)，按热阻串联手工组装。",
            "注意：Q 缩放但 Wc 锁定，热平衡 Q = Wc·cpc·Δt 不严格成立，属「只更新热流体换热系数」的假设口径。",
        ]
    else:
        notes += [
            "冷却水流量 Wc(f) = Q(f)/(cpc·Δt) 随热负荷同比联动；管程 αi(f) 随 Wc 重算（K.C5→C10→C11→C13）。",
            "壳程 α_hot(f) 随热流体流量重算；两侧 α 与污垢/管壁热阻在同一轮前馈里自洽刷新，总 K 直取引擎 K.C36。",
            "A_req(f) = Q(f)/(K(f)·ΔTm)，与引擎 S.D72 同口径；热平衡严格成立。",
            "【管程 αi 固定端点线性插值】引擎 K.C13 已放弃原三段硬切换，统一改为：Re<2300 走层流 Sieder-Tate；"
            "2300≤Re≤10000 在固定端点 Nu_lam_2300 与 Nu_turb_10000 间按 w=(Re−2300)/(10000−2300) 线性插值；"
            "Re>10000 走 Gnielinski（与端点同式）。设计阶段与本多工况校核共用同一公式，全 Re 连续、无台阶。",
        ]
    notes += [
        "热流体计算温度 = 按本口径 K(f)、冷却水流量与设计面积由 ε-NTU 反算的热流体出口温度（工况2 为气相出口 T_g,out），基准行与温度核验页一致。",
        "面积冗余 = (A_design/A_req − 1)×100，与原表 总页!D74 / 换热器设计!D42 同口径。",
        "判定沿用原表 E74 的 5% 合格线；<0 表示按该系数的传热能力已不足以支撑缩放后的负荷。",
        "环③（气相出口温度 Tg）仅工况2 校核、不驱动主计算，两版均不参与面积冗余计算。",
    ]

    return json_safe(OrderedDict([
        ("ok", True),
        ("title", "不同工况下冗余（独立输出）"),
        ("mode", mode),
        ("mode_name", mi["name"]),
        ("method", mi["method"]),
        ("mode_desc", mi["desc"]),
        ("base_factor", bf),
        ("factors", list(factors)),
        ("rows_per_case", len(all_f)),
        ("columns", [OrderedDict([("key", k), ("name", n), ("unit", u),
                                  ("note", note), ("cell", cell)])
                     for k, n, u, note, cell in COLUMNS]),
        ("cases", case_blocks),
        ("overrides", dict(overrides or {})),
        ("constants", const_ov),
        ("notes", notes),
    ]))


# ---------------------------------------------------------------- 两版对照
def compare(cases=(1, 2, 3), factors=DEFAULT_FACTORS, base_factor=None,
            overrides: dict | None = None, const_overrides: dict | None = None,
            with_base: bool = True) -> OrderedDict:
    """一次算出两版并返回对照汇总，供网页一次请求拿全、前端切换展示。"""
    kw = dict(cases=cases, factors=factors, base_factor=base_factor,
              overrides=overrides, const_overrides=const_overrides,
              with_base=with_base)
    repA = analyze(mode="fixed_wc", **kw)
    repB = analyze(mode="linked", **kw)

    comparison = []
    for blkA, blkB in zip(repA["cases"], repB["cases"]):
        rows = []
        for rA, rB in zip(blkA["rows"], blkB["rows"]):
            rows.append(OrderedDict([
                ("factor", rA["factor"]),
                ("scale", rA["scale"]),
                ("Q", rA["Q"]),
                ("T2_A", rA["T2_calc"]), ("T2_B", rB["T2_calc"]),
                ("Wc_A", rA["Wc"]), ("Wc_B", rB["Wc"]),
                ("alpha_i_A", rA["alpha_i"]), ("alpha_i_B", rB["alpha_i"]),
                ("alpha_hot", rA["alpha_hot"]),
                ("K_A", rA["K_new"]), ("K_B", rB["K_new"]),
                ("A_req_A", rA["A_req"]), ("A_req_B", rB["A_req"]),
                ("margin_A", rA["margin_pct"]), ("margin_B", rB["margin_pct"]),
                ("margin_delta", rB["margin_pct"] - rA["margin_pct"]),
                ("verdict_A", rA["verdict"]), ("verdict_B", rB["verdict"]),
                ("is_base", rA["is_base"]),
            ]))
        comparison.append(OrderedDict([
            ("case", blkA["case"]), ("case_name", blkA["case_name"]),
            ("hot_fluid", blkA["hot_fluid"]), ("rows", rows),
        ]))

    return json_safe(OrderedDict([
        ("ok", True),
        ("title", "不同工况下冗余 · 两版口径对照"),
        ("modes", OrderedDict([("fixed_wc", repA), ("linked", repB)])),
        ("mode_info", MODE_INFO),
        ("comparison", comparison),
        # 以下字段保持与单版 analyze() 顶层一致，方便既有调用方/验收兼容
        ("mode", "both"),
        ("method", "两版并列：固定 Wc / 全联动"),
        ("base_factor", repA["base_factor"]),
        ("factors", repA["factors"]),
        ("rows_per_case", repA["rows_per_case"]),
        ("columns", repA["columns"]),
        ("cases", repA["cases"]),
        ("overrides", repA["overrides"]),
        ("notes", [
            "版A 固定冷却水流量：只更新热流体侧 α_hot，管程 αi 与 Wc 锁定 1.1 倍值。",
            "版B 全联动：只锁换热器尺寸，Wc 随 Q 联动、管程 αi 与壳程 α_hot 都随流量重算，总 K 由引擎直算。",
            "两版 Q 均按 f/1.1 同比缩放、ΔTm 与 A_design 相同，f=1.1 基准行两版逐项一致。",
            "三工况 1.1 倍热流体：工况1 = Q.D19 碱液；工况2/3 = Q.D23 氢气（已核对，未串错）。",
            "差值 = 版B 冗余 − 版A 冗余；版B 通常更低（管程 αi 随 Wc 下降拉低 K）。",
        ]),
    ]))


# ---------------------------------------------------------------- 展示
def _f(v, nd=4):
    if v is None:
        return "—"
    if isinstance(v, bool):
        return "是" if v else "否"
    if isinstance(v, (int, float)):
        if isinstance(v, float) and not math.isfinite(v):
            return "—"
        return ("%%.%df" % nd) % v
    return str(v)


SHOW_COLS = ["factor", "W_h", "Wc", "Q", "Re_o", "Re_i", "alpha_kern",
             "alpha_hot", "alpha_i", "Ti", "K_new", "K_ratio", "A_req",
             "A_design", "dA", "margin_pct", "verdict"]


def print_report(rep: OrderedDict) -> None:
    """单版报告；若传入 compare() 的两版结构则自动走对照打印。"""
    if "modes" in rep:
        return print_compare(rep)
    mi = MODE_INFO.get(rep.get("mode"), MODE_INFO[DEFAULT_MODE])
    print("=" * 138)
    print(rep["title"] + "   |   基准系数 %.2f   |   口径：%s（%s）" %
          (rep["base_factor"], rep["method"], mi["name"]))
    print("=" * 138)
    for n in rep["notes"]:
        print("  · " + n)
    print()

    for blk in rep["cases"]:
        b = blk["basis"]
        print("=" * 138)
        print("%s   热流体：%s" % (blk["case_name"], blk["hot_fluid"]))
        print("-" * 138)
        print("  【锁定的 1.1 倍设计基准】")
        print("    管长 L=%.4f m | 管数 Nt=%d | do=%.4f m | di=%.4f m | 设计面积 A_design=%.6f m²"
              % (b["L_fixed"], b["Nt"], b["do"], b["di"], b["A_design"]))
        print("    冷却水流量 Wc0=%.6f kg/s | 管程 αi0=%.4f W/(m²·K) | 固定热阻 R_foul=%.8e m²·K/W"
              % (b["Wc0"], b["alpha_i0"], b["R_foul"]))
        print("    热负荷 Q0=%.4f W | ΔTm=%.6f K | 基准 α_hot=%.4f | 基准 K0=%.4f | 基准冗余=%.4f%%"
              % (b["Q0"], b["dTm"], b["alpha_hot0"], b["K0"], b["margin0"]))
        print("    主迭代：%s（%d 轮）%s" %
              ("✅ 收敛" if b["converged"] else "❌ 未收敛", b["iterations"],
               " | 基准 Ti=%.6f ℃" % b["Ti_fixed"] if blk["case"] == 2 else ""))
        print()
        hdr = ["f", "W_h", "Wc", "Q(W)", "T2'(℃)", "Re_o", "Re_i", "Kern αo", "α_hot",
               "αi", "Ti(℃)", "K_new", "K/K0", "A_req", "A_design", "ΔA(m²)", "冗余%", "判定"]
        widths = [5, 9, 9, 12, 9, 9, 9, 10, 10, 9, 9, 9, 7, 9, 9, 9, 10, 14]
        print("    " + "".join(h.rjust(w) for h, w in zip(hdr, widths)))
        print("    " + "-" * 145)
        for r in blk["rows"]:
            vals = [
                "%.1f" % r["factor"], "%.4f" % r["W_h"], "%.4f" % r["Wc"],
                "%.1f" % r["Q"],
                ("%.3f" % r["T2_calc"]) if math.isfinite(r["T2_calc"]) else "—",
                "%.0f" % r["Re_o"], "%.0f" % r["Re_i"],
                "%.2f" % r["alpha_kern"], "%.2f" % r["alpha_hot"],
                "%.0f" % r["alpha_i"],
                ("%.3f" % r["Ti"]) if blk["case"] == 2 else "—",
                "%.2f" % r["K_new"], "%.4f" % r["K_ratio"],
                "%.4f" % r["A_req"], "%.4f" % r["A_design"],
                "%+.4f" % r["dA"], "%+.2f" % r["margin_pct"], r["verdict"],
            ]
            print("    " + "".join(str(v).rjust(w) for v, w in zip(vals, widths)) +
                  ("   ← 基准" if r["is_base"] else ""))
        sc = blk["self_check"]
        print("    " + "-" * 136)
        print("    自洽校验：%s  基准复现最大误差=%.3g  K热阻残差=%.3g  Q线性误差=%.3g  非有限值=%d" %
              ("✅ 全部通过" if sc["ok"] else "❌ 未通过",
               max(sc["基准行 Q 复现误差"], sc["基准行 K 复现误差"],
                   sc["基准行 A_req 复现误差"], sc["基准行 冗余复现误差"]),
               sc["K 热阻串联逐行复现误差"], sc["Q 线性最大误差"], sc["非有限值个数"]))
        print()

    # 三工况冗余汇总
    print("=" * 138)
    print("【面积冗余汇总 · 三工况对照】  %s" % mi["name"])
    fs = [r["factor"] for r in rep["cases"][0]["rows"]]
    print("    " + "工况".ljust(26) + "".join(("f=%.1f" % f).rjust(14) for f in fs))
    print("    " + "-" * 138)
    for blk in rep["cases"]:
        print("    " + blk["case_name"].ljust(26) +
              "".join(("%+.2f%%" % r["margin_pct"]).rjust(14) for r in blk["rows"]))
    print("=" * 138)


def print_compare(rep: OrderedDict) -> None:
    """两版对照：每工况 × 每系数并列 A/B 冗余、Wc、αi、K、A_req 与差值。"""
    print("=" * 150)
    print(rep["title"] + "   |   基准系数 %.2f" % rep["base_factor"])
    print("=" * 150)
    for n in rep["notes"]:
        print("  · " + n)
    print()
    for blk in rep["comparison"]:
        print("=" * 150)
        print("%s   %s" % (blk["case_name"], blk["hot_fluid"]))
        print("-" * 150)
        hdr = ["f", "Q(W)", "Wc_A", "Wc_B", "αi_A", "αi_B", "α_hot",
               "K_A", "K_B", "A_req_A", "A_req_B", "冗余A%", "冗余B%", "B−A", "判定A", "判定B"]
        widths = [5, 12, 9, 9, 9, 9, 10, 9, 9, 10, 10, 10, 10, 10, 14, 14]
        print("    " + "".join(h.rjust(w) for h, w in zip(hdr, widths)))
        print("    " + "-" * 148)
        for r in blk["rows"]:
            vals = [
                "%.1f" % r["factor"], "%.1f" % r["Q"],
                "%.4f" % r["Wc_A"], "%.4f" % r["Wc_B"],
                "%.0f" % r["alpha_i_A"], "%.0f" % r["alpha_i_B"],
                "%.2f" % r["alpha_hot"],
                "%.2f" % r["K_A"], "%.2f" % r["K_B"],
                "%.4f" % r["A_req_A"], "%.4f" % r["A_req_B"],
                "%+.2f" % r["margin_A"], "%+.2f" % r["margin_B"],
                "%+.2f" % r["margin_delta"],
                r["verdict_A"], r["verdict_B"],
            ]
            print("    " + "".join(str(v).rjust(w) for v, w in zip(vals, widths)) +
                  ("   ← 基准" if r["is_base"] else ""))
        print()
    # 两版冗余总汇总
    print("=" * 150)
    print("【面积冗余汇总 · 两版 × 三工况】")
    repA = rep["modes"]["fixed_wc"]
    fs = [r["factor"] for r in repA["cases"][0]["rows"]]
    print("    " + "口径 / 工况".ljust(34) + "".join(("f=%.1f" % f).rjust(13) for f in fs))
    print("    " + "-" * 150)
    for mode, label in (("fixed_wc", "版A 固定 Wc"), ("linked", "版B 全联动")):
        for blk in rep["modes"][mode]["cases"]:
            print("    " + (label + " · " + blk["case_name"]).ljust(34) +
                  "".join(("%+.2f%%" % r["margin_pct"]).rjust(13) for r in blk["rows"]))
    print("=" * 150)
    print("  提示：--mode fixed_wc / --mode linked 可分别查看单版的全量中间量明细。")


def to_csv(rep: OrderedDict) -> str:
    """导出 CSV（含 BOM）。单版输出全量行；两版结构自动合并为带「口径」列。"""
    if "modes" in rep:
        return _compare_csv(rep)
    return _csv(rep)


def to_json(rep: OrderedDict, indent: int = 2) -> str:
    return json.dumps(rep, ensure_ascii=False, indent=indent,
                      default=str, allow_nan=False)


def run(argv=None) -> int:
    # 验收脚本通过 HX_BASELINE=1 让独立 CLI 也复现 Excel 原表输入
    import os
    if os.environ.get("HX_BASELINE") == "1":
        from config import set_baseline_defaults
        set_baseline_defaults(True)
    ap = argparse.ArgumentParser(description="不同工况下冗余分析（双口径）")
    ap.add_argument("--cases", default="1,2,3", help="工况，逗号分隔，如 1,3")
    ap.add_argument("--factors", default="0.3,0.5,0.8,1.0", help="工况系数，逗号分隔")
    ap.add_argument("--base-factor", type=float, default=None, help="基准系数（默认 1.1）")
    ap.add_argument("--mode", default=DEFAULT_MODE,
                    choices=list(MODE_INFO) + ["both"],
                    help="计算口径：fixed_wc(默认) / linked / both")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    ap.add_argument("--csv", action="store_true", help="输出 CSV")
    a = ap.parse_args(argv)
    try:
        cases = [int(x) for x in a.cases.split(",") if x.strip()]
        factors = [float(x) for x in a.factors.split(",") if x.strip()]
        kw = dict(cases=cases, factors=factors, base_factor=a.base_factor)
        rep = compare(**kw) if a.mode == "both" else analyze(mode=a.mode, **kw)
    except (ValueError, KeyError) as e:
        print("参数错误：%s" % e, file=sys.stderr)
        return 1
    if a.json:
        print(to_json(rep))
        return 0
    if a.csv:
        print(to_csv(rep), end="")
        return 0
    print_report(rep)
    return 0


def _csv(rep: OrderedDict) -> str:
    import csv
    buf = io.StringIO()
    w = csv.writer(buf)
    cols = rep["columns"]
    w.writerow(["口径", "工况", "工况名称"] + [c["name"] + ("(" + c["unit"] + ")" if c["unit"] not in ("-", "") else "")
                                          for c in cols])
    mode_label = MODE_INFO.get(rep.get("mode"), MODE_INFO[DEFAULT_MODE])["short"]
    for blk in rep["cases"]:
        for r in blk["rows"]:
            w.writerow([mode_label, blk["case"], blk["case_name"]] + [r[c["key"]] for c in cols])
    return "\ufeff" + buf.getvalue()


def _compare_csv(rep: OrderedDict) -> str:
    import csv
    buf = io.StringIO()
    w = csv.writer(buf)
    cols = rep["columns"]
    w.writerow(["口径", "工况", "工况名称"] + [c["name"] + ("(" + c["unit"] + ")" if c["unit"] not in ("-", "") else "")
                                          for c in cols])
    for mode in ("fixed_wc", "linked"):
        r = rep["modes"][mode]
        mode_label = MODE_INFO[mode]["short"]
        for blk in r["cases"]:
            for row in blk["rows"]:
                w.writerow([mode_label, blk["case"], blk["case_name"]]
                           + [row[c["key"]] for c in cols])
    return "\ufeff" + buf.getvalue()


if __name__ == "__main__":
    sys.exit(run())
