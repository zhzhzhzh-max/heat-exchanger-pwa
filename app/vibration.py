# -*- coding: utf-8 -*-
"""
换热器设计计算表 V4 · 第 11 步：流体诱发振动校核（GB/T 151-2026 附录 C）
==========================================================================
【定位】选型"优中选优"的**硬判据**：阵列矩阵里振动不合格的方案直接淘汰，
不参与综合评分。本模块只读 build_report 产出的完整 state，不修改任何
逐格计算链（step2 逐格对齐基线因此不受影响）。

【依据】GB/T 151-2026 附录 C（资料性）流体诱发振动，按 C.5 核心判据：
  C.5.1 液体 / 气体：
    a) 横流速度 V > 临界横流速度 Vc → 可能流体弹性不稳定破坏；
    b) fv/f1 > 0.5 或 c) ft/f1 > 0.5，且 d) 最大振幅 y_max > 0.02·do
       → 可能旋涡/抖振破坏。
  C.5.2 气体 / 蒸汽：声频落在 0.8~1.2·fv 或 0.8~1.2·ft（一、二阶）→ 可能声振动。

【公式链】（系数查表按标准附录 C，曲线用分段线性近似，工程估算法）
  Vc  = Kc · fn · do · δs^b                         (C-5)
  δs  = m·δ / (ρo·do²)                              (C-6)
  fn  = 35.33·λ1·sqrt(E(do⁴-di⁴)/(m·l⁴))            (C-7) 等跨直管一阶
  fv  = St·V/do                                     (C-1)
  ft  = V·do/(l·T)·[3.05(1-do/T)²+0.28]             (C-2) 仅气体
  yv  = CL·ρo·do·V²/(2π²·δ·f1²·m)                   (C-24)
  yt  = CF·ρo·do·V²/(8π·δ^0.5·f1^1.5·m)             (C-25)
  c   = 1000·sqrt(ps·Z·γ/(ρo(1+k·do²/S²)))          (C-3)
  fs  = n·c/(2D)                                    (C-4)

【无支撑跨距 ℓ 的关键口径】GB/T 151 附录 C：弓形折流板窗口区（切缺区）
内的换热管每隔一块折流板才被支撑一次，其无支撑跨距取 **2×折流板间距**，
而非折流板间距本身。位于窗口区的管子跨距最大、固有频率最低、最易振动，
故校核须按最不利的 ℓ=2B 进行（保守）。本模块以 UNSUPPORTED_SPAN_FACTOR
统一控制；若确需按实体区（每板均支撑，ℓ=B）评估，可将该系数设为 1。

【精度声明】附录 C 为资料性（推荐性）工程估算法：St/CM/Ce/CL 由曲线图
线性近似读取，折流板厚度取工程默认，横流速度用壳程错流区平均流速。
**不是 CFD/流固耦合精确解**，用于方案筛选的保守判据，不替代详细设计。

独立运行：
    python vibration.py            用内置国标示例 C.7 自检
    python vibration.py --report   打印示例完整计算链
"""
from __future__ import annotations

import math
from collections import OrderedDict

from tables import material_E, material_rho

__all__ = ["analyze", "max_pitch", "LAMBDA1_FIXED_PIN", "example_C7"]

# ---------------------------------------------------------------- 工程默认
BAFFLE_THICK = 0.006        # 折流板厚度 tb（m），国标常用 6 mm，可按项目覆盖
GAS_GAMMA = 1.4             # 气体比热比 γ（氢气 1.41 / 蒸汽 ~1.3，取 1.4）
GAS_Z = 1.0                 # 压缩系数（理想气体）
Y_LIMIT_RATIO = 0.02        # 振幅上限 y ≤ 0.02·do  (C-26)
FREQ_CRIT = 0.5             # fv/f1 或 ft/f1 判据阈值  (C.5.1 b/c)
ACOUSTIC_BAND = (0.8, 1.2)  # 声振频带  (C.5.2 a)
P_DEFAULT_MPA = 1.6         # 缺 P_total 时的设计压力（绝压 MPa）
# 弓形折流板窗口区换热管的无支撑跨距系数：ℓ = FACTOR × B。
# 窗口区管子每隔一块折流板才被支撑，无支撑长度为 2 倍折流板间距（GB/T 151 附录 C）。
UNSUPPORTED_SPAN_FACTOR = 2.0

# 表 C-2 一端固定一端简支 一阶频率常数 λ1（管板固定 / 折流板简支）
_LAM1_SPANS = ((1, 15.434), (2, 11.514), (3, 10.631), (4, 10.305),
               (5, 10.150), (6, 10.065), (7, 10.014), (8, 9.980),
               (9, 9.957), (10, 9.940), (20, 9.887))
LAMBDA1_FIXED_PIN = dict(_LAM1_SPANS)

# 表 C-4 界限函数 Ce（按 S/do 线性插值）
_CE_X = (1.20, 1.25, 1.28, 1.32, 1.40, 1.50, 1.60, 1.70, 1.80, 1.90, 2.00)
_CE_TRI = (2.25, 2.03, 1.93, 1.81, 1.63, 1.47, 1.37, 1.29, 1.24, 1.20, 1.16)
_CE_SQ = (1.87, 1.73, 1.66, 1.58, 1.46, 1.35, 1.28, 1.22, 1.18, 1.15, 1.13)

# 表 C-5 升力系数 CL（30° 正三角 / 90° 正方，按 S/do 插值）
_CL_X = (1.20, 1.25, 1.33, 1.50, 1.75, 2.00)
_CL_30 = (0.090, 0.091, 0.065, 0.025, 0.164, 0.258)
_CL_90 = (0.070, 0.070, 0.070, 0.068, 0.164, 0.258)


def _lerp(x, xs, ys):
    """分段线性插值，越界取端点（工程近似）。"""
    if x <= xs[0]:
        return ys[0]
    if x >= xs[-1]:
        return ys[-1]
    for i in range(len(xs) - 1):
        if xs[i] <= x <= xs[i + 1]:
            t = (x - xs[i]) / (xs[i + 1] - xs[i])
            return ys[i] + t * (ys[i + 1] - ys[i])
    return ys[-1]


def _lambda1(n_spans):
    """按跨数取一阶频率常数 λ1（表 C-2）。"""
    if n_spans <= 1:
        return LAMBDA1_FIXED_PIN[1]
    if n_spans >= 20:
        return LAMBDA1_FIXED_PIN[20]
    if n_spans in LAMBDA1_FIXED_PIN:
        return LAMBDA1_FIXED_PIN[n_spans]
    lo = max(k for k in LAMBDA1_FIXED_PIN if k <= n_spans)
    hi = min(k for k in LAMBDA1_FIXED_PIN if k >= n_spans)
    if lo == hi:
        return LAMBDA1_FIXED_PIN[lo]
    t = (n_spans - lo) / (hi - lo)
    return LAMBDA1_FIXED_PIN[lo] + t * (LAMBDA1_FIXED_PIN[hi] - LAMBDA1_FIXED_PIN[lo])


def _strouhal(sd_ratio, triangular):
    """图 C-1 斯特罗哈数近似：30° 曲线 0.19→0.34；90° 曲线 0.41→0.26。"""
    if triangular:
        return min(0.34, max(0.19, 0.19 + 0.15 * (sd_ratio - 1.28)))
    return min(0.41, max(0.26, 0.41 - 0.15 * (sd_ratio - 1.0)))


def _added_mass(sd_ratio):
    """图 C-5 附加质量系数 CM 近似：S/d 1.0→1.8，2.2→1.1。"""
    return min(1.9, max(1.1, 2.45 - 0.65 * sd_ratio))


def _kc_b(sd_ratio, delta_s, triangular):
    """表 C-1 临界横流速度系数 Kc 与指数 b。"""
    if triangular:                       # 正三角 30°
        if 0.1 <= delta_s <= 2:
            return 3.58 * (sd_ratio - 0.9), 0.1
        return 6.53 * (sd_ratio - 0.9), 0.5
    # 正方形 90°
    if 0.03 <= delta_s <= 0.7:
        return 2.1, 0.15
    return 2.35, 0.5


def _core(state, case, triangle, rho_o, mu_o, V, do, di, pt, D, B,
          n_spans, rho_i, mat, ps_mpa, tb, gamma, zeta):
    """国标计算链核心（纯函数，便于用示例 C.7 反算校验）。"""
    sd = pt / do if do > 0 else 1.0
    k_sound = 0.907 if triangle else 0.785

    # 单位管长质量 m = mi + ms + mo  (C.2.1)
    CM = _added_mass(sd)
    mi = math.pi * di ** 2 * rho_i / 4
    ms = math.pi * do ** 2 * material_rho(mat) / 4
    mo = math.pi * do ** 2 * rho_o * CM / 4
    m = mi + ms + mo

    # 固有频率 fn  (C-7)
    # 无支撑跨距 ℓ（GB/T 151 附录 C，按折流板数与端部距离分档 —— 用户口径）：
    #   Nb≥2：g≤B 时窗区每隔一块板支撑 → ℓ = 2B；
    #         g>B 时端部缺口段成为控制跨距 → ℓ = B + g + 0.5·tb
    #         （g = 管板至最近折流板边缘净距 D38，tb = 实际折流板厚度）。
    #   Nb=1 ：单板，窗口区全程无支撑 → ℓ = 管长 L。
    #   Nb=0 ：无板，全程无支撑 → ℓ = 管长 L。
    lam1 = _lambda1(n_spans)
    L = state.get("S.D36", 0.0) or 0.0        # 两管板间有效管长（m）
    Nb = int(round(state.get("S.D37", 0) or 0))
    D38 = state.get("S.D38", 0.0) or 0.0      # 端部距离 g（管板至最近板边缘，m）
    if Nb >= 2:
        l = (D38 + B + 0.5 * tb) if D38 > B else (UNSUPPORTED_SPAN_FACTOR * B)
    else:
        l = L if L > 0 else UNSUPPORTED_SPAN_FACTOR * B
    E = material_E(mat)                      # MPa
    rad = E * (do ** 4 - di ** 4) / (m * l ** 4) if (m > 0 and l > 0) else 0.0
    fn = 35.33 * lam1 * math.sqrt(rad) if rad > 0 else 0.0
    f1 = fn

    # 对数衰减率 δ  (C-15 气体 / C-16+C-17 液体)：跨距项同样用无支撑跨距 ℓ
    lm = l
    if gamma is None:                        # 液体
        nu = mu_o / rho_o if rho_o > 0 else 0.0
        Ce = _lerp(sd, _CE_X, _CE_TRI if triangle else _CE_SQ)
        d1 = (5.57 * (do / m) * math.sqrt(rho_o * nu / f1) * Ce
              if (m > 0 and f1 > 0) else 0.0)
        d2 = (138.2 * ((n_spans - 1) / n_spans) * (rho_o * do ** 2 / (f1 * m))
              * (tb / lm) ** 0.6 if (m > 0 and f1 > 0 and lm > 0) else 0.0)
        delta = d1 + d2
        phase = "液体"
    else:                                    # 气体 C-15
        delta = 0.314 * ((n_spans - 1) / n_spans) * math.sqrt(tb / lm) if lm > 0 else 0.0
        phase = "气体"

    # 质量阻尼参数 δs 与临界横流速度  (C-6 / C-5)
    delta_s = m * delta / (rho_o * do ** 2) if (rho_o > 0 and do > 0) else 0.0
    Kc, b = _kc_b(sd, delta_s, triangle)
    Vc = Kc * fn * do * (delta_s ** b) if (fn > 0 and delta_s >= 0) else 0.0

    # 旋涡 / 抖振频率
    St = _strouhal(sd, triangle)
    fv = St * V / do if do > 0 else 0.0
    T = pt                                   # 横向节距
    lon = pt * math.sin(math.radians(60)) if triangle else pt   # 纵向节距 l
    ft = (V * do / (lon * T) * (3.05 * (1 - do / T) ** 2 + 0.28)
          if (lon > 0 and T > 0) else 0.0)
    if gamma is None:
        ft = 0.0                             # C-2 仅气体计算

    # 振幅  (C-24 / C-25)
    CL = _lerp(sd, _CL_X, _CL_30 if triangle else _CL_90)
    yv = (CL * rho_o * do * V ** 2 / (2 * math.pi ** 2 * delta * f1 ** 2 * m)
          if (delta > 0 and f1 > 0 and m > 0) else 0.0)
    CF = (0.022 if f1 <= 40 else (-0.00045 * f1 + 0.04 if f1 < 88 else 0.0))
    yt = (CF * rho_o * do * V ** 2 / (8 * math.pi * math.sqrt(delta) * f1 ** 1.5 * m)
          if (delta > 0 and f1 > 0 and m > 0) else 0.0)
    y_max = max(yv, yt)
    y_allow = Y_LIMIT_RATIO * do

    # 声振  (C-3 / C-4)，仅气体（gamma=None 表示液体，不计算声速）
    if gamma is not None and rho_o > 0 and pt > 0:
        c_sound = 1000 * math.sqrt(ps_mpa * zeta * gamma /
                                   (rho_o * (1 + k_sound * do ** 2 / pt ** 2)))
    else:
        c_sound = 0.0
    fs1, fs2 = (c_sound / (2 * D), c_sound / D) if D > 0 else (0.0, 0.0)
    lo, hi = ACOUSTIC_BAND
    acoustic = False
    acoustic_detail = []
    if gamma is not None and c_sound > 0:
        for fs in (fs1, fs2):
            for fname, f in (("fv", fv), ("ft", ft)):
                if f > 0 and lo * f < fs < hi * f:
                    acoustic = True
                    acoustic_detail.append("fs=%.1fHz 落入 0.8~1.2·%s" % (fs, fname))

    # ---- C.5 判据 ----
    a_flag = V > Vc                          # 流体弹性不稳定
    b_flag = fv / f1 > FREQ_CRIT if f1 > 0 else False
    c_flag = ft / f1 > FREQ_CRIT if f1 > 0 else False
    d_flag = y_max > y_allow
    vib_bad = a_flag or ((b_flag or c_flag) and d_flag)
    ok = (not vib_bad) and (not acoustic)

    reasons = []
    if a_flag:
        reasons.append("横流速度 %.2f > 临界 %.2f m/s（流体弹性不稳定 C.5.1a）" % (V, Vc))
    if (b_flag or c_flag) and d_flag:
        reasons.append("频率比超 0.5 且振幅 %.2fmm > 上限 %.2fmm（C.5.1b/c+d）"
                       % (y_max * 1000, y_allow * 1000))
    if acoustic:
        reasons.append("声振：" + "；".join(acoustic_detail))

    return OrderedDict([
        ("phase", phase),
        ("V", V), ("Vc", Vc), ("V_over_Vc", V / Vc if Vc > 0 else float("inf")),
        ("fh_freq", OrderedDict([("fn", fn), ("fv", fv), ("ft", ft),
                                 ("fv_over_f1", fv / f1 if f1 > 0 else 0.0),
                                 ("ft_over_f1", ft / f1 if f1 > 0 else 0.0)])),
        ("amplitude", OrderedDict([("yv_mm", yv * 1000), ("yt_mm", yt * 1000),
                                   ("y_max_mm", y_max * 1000),
                                   ("y_allow_mm", y_allow * 1000)])),
        ("coeff", OrderedDict([("lambda1", lam1), ("m", m), ("CM", CM), ("St", St),
                               ("delta", delta), ("delta_s", delta_s),
                               ("Kc", Kc), ("b", b), ("CL", CL), ("CF", CF),
                               ("L_mm", L * 1000), ("l_unsupported_mm", l * 1000)])),
        ("acoustic", OrderedDict([("fs1", fs1), ("fs2", fs2), ("c_sound", c_sound),
                                  ("risk", acoustic), ("detail", acoustic_detail)])),
        ("flags", OrderedDict([("a_fluidelastic", a_flag), ("b_vortex_ratio", b_flag),
                               ("c_buffet_ratio", c_flag), ("d_amplitude", d_flag)])),
        ("ok", ok), ("vibration_ok", not vib_bad), ("acoustic_ok", not acoustic),
        ("reasons", reasons),
        ("summary", "✅ 未见振动风险" if ok else "❌ " + "；".join(reasons)),
    ])


def max_pitch(state, case, cfg=None, b_min=None, b_max=None, n_grid=80):
    """在其余流动/几何条件不变的前提下，求满足振动硬判据的最大折流板间距。

    做法：固定 state 中的横流速度 V、物性、管径、排列、材料与支撑跨数
    （与 analyze 完全同口径），只让跨距 l 随候选折流板间距 B 变化，复用 _core
    的 GB/T 151-2026 附录C 判据在 [b_min, b_max] 上网格扫描，取最大的合格 B。
    因 l=B0 时的判定与 analyze(state) 严格一致，current_ok 与上限判定自洽。
    判据随 B 增大单调恶化（fn↓ → Vc↓、振幅↑），故取最大合格点即为允许上限。

    这是资料性工程估算：给出"若其它条件不变，折流板间距最多能放大到多少
    而不发生振颤"，用于解释矩阵里"振动不合格但几何折流板间距合格"的现象。

    返回 OrderedDict：
      b_vib_max  最大合格间距（m）；全区间合格取 b_max；全区间不合格为 None
      b_current  当前方案折流板间距（m）
      current_ok 当前 B 振动是否合格（直接取 analyze 结果，与矩阵一致）
      b_min/b_max 扫描区间；verdict 判定文字；grid 采样点 [(B, ok), ...]
    """
    st = state
    g = lambda k, d=0.0: st.get(k, d)
    do, di = g("S.D23"), g("S.D24")
    pt, D = g("S.D26"), g("S.D22")
    Nb = g("S.D37")
    n_spans = max(1, int(round(Nb)) + 1)   # 与 analyze 同口径：跨数固定
    rho_o, mu_o, V = g("K.C21"), g("K.C22"), g("K.C25")
    rho_i = g("S.D53", 995.0) or 995.0
    mat = int(g("S.D30", 2) or 2)
    triangle = int(g("S.D29", 2) or 2) == 1
    B0 = g("S.D27")

    tb = ((g("AUX.tb_mm") / 1000.0) if g("AUX.tb_mm", 0.0) > 0 else BAFFLE_THICK)
    ps_mpa = (cfg or {}).get("P_total", P_DEFAULT_MPA)
    gamma = None if int(case) == 1 else GAS_GAMMA

    if b_min is None:
        b_min = g("S.D79", 0.0) or (D / 5.0 if D > 0 else max(B0 * 0.3, 0.05))
    if b_max is None:
        b_max = max(5.0 * D if D > 0 else 0.0, B0 * 3.0)
    b_min = float(b_min)
    b_max = float(b_max)
    if b_max <= b_min:
        b_max = b_min * 1.5 + 1e-6

    def ok_at(B):
        if B <= 0:
            return False
        r = _core(st, case, triangle, rho_o, mu_o, V, do, di, pt, D, B,
                  n_spans, rho_i, mat, ps_mpa, tb, gamma, GAS_Z)
        return bool(r["ok"])

    grid = []
    for i in range(int(n_grid) + 1):
        B = b_min + (b_max - b_min) * i / n_grid
        grid.append((B, ok_at(B)))

    passing = [B for B, ok in grid if ok]
    b_vib_max = max(passing) if passing else None
    current_ok = bool(analyze(state, case, cfg)["ok"])

    if not current_ok:
        if b_vib_max is None:
            verdict = ("❌ 当前 B %.4f m 振颤不合格；扫描区间 %.3f~%.3f m 内"
                       "均无合格折流板间距，需降低壳程流速 / 增大管径或改排列"
                       % (B0, b_min, b_max))
        else:
            verdict = ("❌ 当前 B %.4f m 振颤不合格；同条件下允许上限约 %.4f m"
                       % (B0, b_vib_max))
    else:
        if b_vib_max is None:
            verdict = "✅ 当前 B %.4f m 振动合格" % B0
        else:
            verdict = ("✅ 当前 B %.4f m 振动合格；同条件下允许上限约 %.4f m"
                       % (B0, b_vib_max))

    return OrderedDict([
        ("b_vib_max", b_vib_max),
        ("b_current", B0),
        ("current_ok", current_ok),
        ("b_min", b_min), ("b_max", b_max),
        ("verdict", verdict),
        ("grid", [[round(B, 5), ok] for B, ok in grid]),
    ])


def analyze(state, case, cfg=None, tb=None, ps_mpa=None, gamma=None):
    """从 build_report 的 state  extracting 所需量并做振动校核。

    state: 完整 state dict（rep["state"]）；cfg: 原配置 dict（取 P_total）；
    tb: 折流板厚度覆盖；ps_mpa: 设计压力绝压覆盖；gamma: 气体比热比覆盖
    （None 表示按 case 自动：case1=液体，case2/3=气体）。
    """
    st = state
    g = lambda k, d=0.0: st.get(k, d)
    case = int(case)
    do, di = g("S.D23"), g("S.D24")
    pt, D, B = g("S.D26"), g("S.D22"), g("S.D27")
    Nb = g("S.D37")
    n_spans = max(1, int(round(Nb)) + 1)
    rho_o, mu_o, V = g("K.C21"), g("K.C22"), g("K.C25")
    rho_i = g("S.D53", 995.0) or 995.0        # 管程冷却水密度
    mat = int(g("S.D30", 2) or 2)
    triangle = int(g("S.D29", 2) or 2) == 1

    if tb is None:
        # 优先读取 state 中的实际折流板厚度（AUX.tb_mm，m），无则回退默认值
        tb = (g("AUX.tb_mm") / 1000.0) if g("AUX.tb_mm", 0.0) > 0 else BAFFLE_THICK
    if ps_mpa is None:
        ps_mpa = (cfg or {}).get("P_total", P_DEFAULT_MPA)
    auto_gamma = None if case == 1 else GAS_GAMMA   # 工况1 碱液液体；2/3 气体
    use_gamma = gamma if gamma is not None else auto_gamma

    res = _core(st, case, triangle, rho_o, mu_o, V, do, di, pt, D, B,
                n_spans, rho_i, mat, ps_mpa, tb, use_gamma, GAS_Z)
    res["inputs"] = OrderedDict([
        ("case", case), ("phase_guess", "液体" if case == 1 else "气体"),
        ("do_mm", do * 1000), ("di_mm", di * 1000), ("pt_mm", pt * 1000),
        ("D_mm", D * 1000), ("B_mm", B * 1000), ("n_spans", n_spans),
        ("L_mm", g("S.D36") * 1000),
        ("span_factor", UNSUPPORTED_SPAN_FACTOR),
        ("l_unsupported_mm", res["coeff"]["l_unsupported_mm"]),
        ("span_note",
         "无支撑跨距：Nb≥2 时 g≤B 取 2B、g>B 取 B+g+0.5tb；Nb≤1 取管长 L"),
        ("arrangement", "正三角30°" if triangle else "正方90°"),
        ("rho_o", rho_o), ("mu_o", mu_o), ("V", V), ("tb_mm", tb * 1000),
        ("ps_mpa", ps_mpa), ("gamma", use_gamma),
    ])
    return res


def example_C7():
    """国标示例 C.7 反算（验证公式链）。返回 (计算值, 标准值)。"""
    do, di, S, D = 0.025, 0.020, 0.032, 1.0
    rho_o, nu = 9.64, 1.1e-4
    mu_o = rho_o * nu
    m = 1.71                                  # 示例给定单位管长质量
    delta = 0.03
    fn = 34.36
    sd = S / do
    delta_s = m * delta / (rho_o * do ** 2)
    Kc = 6.53 * (sd - 0.9)
    Vc1 = Kc * fn * do * delta_s ** 0.5
    return (OrderedDict([("delta_s", delta_s), ("Kc", Kc), ("Vc1", Vc1)]),
            OrderedDict([("delta_s", 8.51), ("Kc", 2.48), ("Vc1", 6.21)]))


if __name__ == "__main__":
    import sys
    got, std = example_C7()
    print("【国标示例 C.7 反算校验】")
    for k in got:
        print("  %-10s 计算=%10.4f 标准=%10.4f 误差=%.2f%%"
              % (k, got[k], std[k], abs(got[k] - std[k]) / std[k] * 100))
    if "--report" in sys.argv:
        print("\n详细见 analyze(state, case)")
