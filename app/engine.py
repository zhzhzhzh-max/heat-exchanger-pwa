# -*- coding: utf-8 -*-
"""
换热器设计计算表 V4 · 第 2 步：前馈计算层（不含迭代）
====================================================
本模块忠实复刻 Excel 的**非迭代公式**，一次前馈算出全部中间量与结果量。

复刻原则：
  1. 所有单元格保留原地址（前缀 Q/S/K/T/H），便于与 Excel 缓存值逐格比对：
       Q = 工况热量及流量计算   S = 总页_输入输出汇总
       K = 传热系数计算         T = 温度核验页   H = 换热器设计
  2. 每一格严格按「公式原文」翻译，不做工程修正、不擅自化简。
  3. 循环变量支持外部注入（迭代求解器逐轮传「上一轮」值，忠实 Excel）：
       L  → S.D36 列管长度（环①；未注入取 FIXED_L=35.364 新表基线，保证第 2 步验收不变）
       Ti → K.C50 界面温度（环②，仅工况2；未注入取壳程定性温度 S.D42）
       Tg → T.C16 气相出口温度（环③，仅工况2；未注入则 C15~C36 全 0）
     第 3~4 步由 iteration.solve() 全表刷新迭代，环①/环② 一起收敛；
     第 5 步环③ 作为「主计算收敛后的独立校核迭代」单独跑（原表 B10：
     「仅参与工况2校核，不驱动主计算」），Tg 不进主循环，故前 4 步验收
     完全不受影响。
  4. 物性查表：24 处线性插值用 tables.interp；D62 内的冷却水比热
     是纯近似匹配取行值，用 tables.index_match（不插值）。

本步交付：feed_forward(cfg) -> state（全量单元格字典）
验证：verify_step2.py 会把 state 与 Excel 缓存值逐格比对。
"""
from __future__ import annotations

import math
from collections import OrderedDict

from config import get_config, get_constants
from tables import (
    interp, index_match, vlookup, lookup_shell_recommend,
    tube_count, tube_count_lookup, tie_rod_count, material_stress, material_lambda,
    xl_round, mround, ceiling, roundup, median3, safe_div, antoine,
    min_baffle_thickness,
)

PI = math.pi

# 未注入 L 时的默认管长（Excel 收敛态缓存值；第 3 步由迭代求解器接管）
FIXED_L = 35.364   # 新表基线收敛管长（旧列管数表为 28.96；仅用于 step2 前馈锚点）

# 工况2 温度核验页 T.C8：含冷凝时单相 ε-NTU 反算 T2 不适用。
# 第 11 步按用户确认：该项豁免、直接判合格（原表 ⚠️ 提示改为 ✅ 合格）。
# results.py 以 T_C8_CASE2 之名导出，供验收脚本与排查页复用。
T_C8_CASE2_OK = "✅ 合格（工况2含冷凝，单相 ε-NTU 反算 T2 判定豁免）"


def _g(s: dict, key: str, default=0.0):
    """读单元格：None / 字符串 视为 0（对应 Excel 空值参与算术）。"""
    v = s.get(key, default)
    if v is None or isinstance(v, str):
        return 0.0
    return float(v)


def _efficiency(NTU, Cr, flow_dir):
    """S.D87 / T.C32 效能 ε：flow_dir=1 逆流，=2 并流。忠实照抄原公式。"""
    if flow_dir == 1:
        if Cr == 1:
            return NTU / (1 + NTU)
        e = math.exp(-NTU * (1 - Cr))
        return (1 - e) / (1 - Cr * e)
    return (1 - math.exp(-NTU * (1 + Cr))) / (1 + Cr)


def _ring3(s: dict, Tg: float, const: dict) -> None:
    """温度核验页 C15~C36：工况2「等效有效热容流率 + ε-NTU」校核（环③）。

    原表 B10 注明「仅参与工况2校核，不驱动主计算」：C29=K、C30=面积、
    C11~C14 均从主计算单向取来，本环不反馈到 L / Ti / K。

    Tg = 「上一轮 C16」的注入值（第 5 步统一初值 45℃，取代原表
    IF(OR(C25=0,C33=0), T1-0.5, ...) 的 89.5℃ 兜底种子）。
    C17/C23/C24/C25 引用 C16 时一律用 Tg（Jacobi 全表刷新）；
    C16 本轮输出 T1 − C33/C25，即 iteration.solve_ring3 的下一轮 Tg。
    """
    T1, T2, t1, t2 = (s["S.D12"], s["S.D13"],
                      s["S.D14"], s["S.D15"])
    P = s["S.D16"]                        # 壳程操作绝压 MPa
    Cc, mmix = s["T.C11"], s["T.C12"]     # = S.D82 / S.D11
    cpmix, win = s["T.C13"], s["T.C14"]   # = K.C67 / S.D57
    hfg = s["S.D56"] * 1000.0            # 汽化潜热 kJ/kg → J/kg
    cpc = s["S.D52"]                      # 冷却水比热（冷侧定性温度）
    K, do, Nt, L = s["K.C36"], s["S.D23"], s["S.D25"], s["S.D36"]
    flow_dir = s["S.D9"]
    Mw = const["M_H2O_G_PER_MOL"]         # 18.015 g/mol
    Mh = const["M_H2_MIX_G_PER_MOL"]      # 2.016 g/mol

    s["T.C15"] = mmix * (1 - win)                        # 氢气质量流量
    s["T.C17"] = antoine(Tg) if Tg > 0 else 0.0          # 出口饱和蒸汽分压
    s["T.C18"] = s["T.C17"] / (P * 1_000_000.0) if P else 0.0
    yvo = s["T.C18"]                                      # 出口水蒸气摩尔分数
    s["T.C19"] = ((yvo * Mw) / (yvo * Mw + (1 - yvo) * Mh)
                  if yvo != 1 else 0.0)                   # y→w 质量含水率
    wout = s["T.C19"]
    s["T.C20"] = (s["T.C15"] * wout / (1 - wout)) if wout != 1 else 0.0
    s["T.C21"] = mmix * win                               # 入口水蒸气质量流量
    s["T.C22"] = max(0.0, s["T.C21"] - s["T.C20"])        # 冷凝质量流量
    s["T.C23"] = hfg + cpc * (Tg - t2)                    # 冷凝有效相变焓
    s["T.C24"] = (mmix * cpmix * (T1 - Tg) + s["T.C22"] * s["T.C23"]
                  if Tg < T1 else 0.0)                     # 总热负荷 Q_total
    s["T.C25"] = (s["T.C24"] / (T1 - Tg)
                  if (Tg < T1 and (T1 - Tg) != 0) else 0.0)  # C_h,eff
    s["T.C26"] = min(s["T.C25"], Cc)
    s["T.C27"] = max(s["T.C25"], Cc)
    s["T.C28"] = safe_div(s["T.C26"], s["T.C27"])
    s["T.C29"] = K                                        # 总传热系数 U(=K)
    s["T.C30"] = Nt * PI * do * L                         # 实际换热面积 A
    s["T.C31"] = safe_div(s["T.C29"] * s["T.C30"], s["T.C26"])   # NTU
    s["T.C32"] = _efficiency(s["T.C31"], s["T.C28"], flow_dir)    # 效能 ε
    s["T.C33"] = (s["T.C32"] * s["T.C26"] * (T1 - t1)
                  if s["T.C32"] != 0 else 0.0)            # 预测热负荷 Q_pred
    # C16 本轮输出 = T1 − Q_pred / C_h,eff（环③ 的不动点更新）
    s["T.C16"] = (T1 - safe_div(s["T.C33"], s["T.C25"])
                  if s["T.C25"] != 0 else Tg)
    s["T.C34"] = (abs(s["T.C24"] - s["T.C33"]) / s["T.C24"]
                  if s["T.C24"] != 0 else 0.0)            # |Q−Q_pred|/Q
    s["T.C35"] = "✅ 迭代收敛" if s["T.C34"] <= 0.001 else "⚠️ 未收敛"
    s["T.C36"] = s["T.C16"] - T2          # 校核：预测 T_g,out − 工艺 T2_spec


def lmtd_correction_factor(passes: int, Th_in: float, Th_out: float,
                           Tc_in: float, Tc_out: float):
    """温差修正系数 F（1 壳程偶数管程 TEMA E，文档2 解析式）。

    单管程 F=1（纯逆流基准，不做修正）。
    双管程按 R/P 解析式计算；R≈1 属 0/0 型，用微扰法 R+1e-5 规避除零
    （用户 2026-12-04 明确：绝不可在 R=1 时直接取 F=1，否则高估温差）。

    返回 (F, R, P)。异常/越界时返回 (1.0, R, P) 兜底，保证不发散。
    """
    if passes != 2:
        return 1.0, 0.0, 0.0
    dTc = Tc_out - Tc_in
    dTh = Th_in - Tc_in
    R = (Th_in - Th_out) / dTc if dTc != 0 else 0.0
    P = dTc / dTh if dTh != 0 else 0.0
    Rv = R
    if abs(R - 1.0) < 1e-5:               # 微扰法：R→1 的 0/0 极限
        Rv = R + 1e-5
        if abs(Rv - 1.0) < 1e-12:          # 极端浮点兜底，确保不等于 1
            Rv = 1.0 + 1e-5
    try:
        s3 = math.sqrt(1.0 + Rv * Rv)
        num = s3 / (1.0 - Rv) * math.log((1.0 - Rv * P) / (1.0 - P))
        den = math.log((2.0 - P * (1.0 + Rv - s3))
                       / (2.0 - P * (1.0 + Rv + s3)))
        F = num / den
    except (ValueError, ZeroDivisionError, OverflowError):
        # P 超出 1 壳程偶数管程可达域（ln 负数），公式无实数解。
        # 按纠错文档精神绝不取 F=1，回退保守值 0.75 并在 AUX 标记越界。
        return 0.75, R, P
    if not math.isfinite(F) or F <= 0:
        return 0.75, R, P
    return min(F, 1.0), R, P


def _build_inputs(cfg: dict) -> dict:
    """把 config 参数摊到带地址的 state 里（H 表输入区 + 派生/引用项）。"""
    s = OrderedDict()
    addrmap = {
        "production": "D3", "waste_heat": "D4", "case": "D5",
        "hot_side": "D6", "flow_dir": "D7",
        "T1": "D8", "T2_spec": "D9", "t1": "D10", "t2_spec": "D11",
        "layout": "D12", "dP_i_allow": "D13", "dP_o_allow": "D14",
        "shell_dn": "D18", "shell_wall": "D19", "tube_dn": "D20",
        "baffle_pitch": "D21", "arrangement": "D22", "material": "D23",
        "passes": "D32", "tube_pitch": "D24", "edge_distance": "D25",
        "baffle_cut": "D26", "tube_wall": "D27", "corrosion_allow": "D28",
        "weld_eff": "D29", "Rfi": "D30", "Rfo": "D31",
    }
    for k, a in addrmap.items():
        s["H." + a] = cfg.get(k)
    # 第 1 表内 H 列辅助常量 / 公式派生
    s["H.H25"] = cfg.get("edge_min_gb", 0.008)
    s["H.H26"] = cfg.get("baffle_thickness", 0.006)  # 折流板厚度 tb（实际值）
    s["H.H27"] = cfg.get("tube_center", 1)           # 管束中心排布 1=中心有管 2=中心空洞
    # 总页硬编码/引用常量
    s["S.D10"] = cfg.get("lye_conc", 30)          # 碱液浓度 wt%
    s["S.D16"] = cfg.get("P_total", 1.6)          # 壳程绝对总压 MPa
    s["S.D31"] = cfg.get("corrosion_allow_shell")  # 【修正】引用 D28
    s["S.D35"] = cfg.get("channel_type", 1)        # 管箱型式
    return s


def feed_forward(cfg: dict | None = None, const: dict | None = None,
                 L: float | None = None, Ti: float | None = None,
                 Tg: float | None = None, nt_override: int | None = None) -> dict:
    """一次前馈计算，返回全部单元格 state（OrderedDict, key='S.D64' 形式）。

    L ：本轮注入的列管长度 S.D36（环①）。None 时取 FIXED_L=35.364。
    Ti：本轮注入的界面温度 K.C50（环②，仅工况2）。
        None 时取壳程定性温度 S.D42 = (T1+T2)/2（用户指定的统一初值）。
    Tg：本轮注入的气相出口温度 T.C16（环③，仅工况2）。
        None 时温度核验页 C15~C36 全 0（保持第 2~4 步行为不变）；
        由 iteration.solve_ring3() 在主计算收敛后逐轮传入「上一轮 C16」。
    nt_override：手动指定列管数 S.D25（报告规整用）。None 时按格点法
        _nt_grid - S.D39 计算；指定后整条链的流通面积、流速、面积等随之重算。
    迭代求解器逐轮把「上一轮 L / Ti / Tg」传进来，等价于 Excel 全表刷新。
    """
    if cfg is None:
        cfg = get_config()
    if const is None:
        const = get_constants()
    s = _build_inputs(cfg)
    g = lambda k: _g(s, k)

    # ==================================================================
    # 一、工况热量及流量计算（Q）—— 纯前馈
    # ==================================================================
    s["Q.D3"] = g("H.D3")
    s["Q.D4"] = (g("Q.D3") * const["FARADAY_C_PER_MOL"]
                 * const["CELL_VOLTAGE_V"] / const["VM_STD_M3_PER_MOL"]
                 / 3600 / const["CURRENT_EFFICIENCY"])
    s["Q.D5"] = ((const["CELL_VOLTAGE_V"] - const["THERMONEUTRAL_VOLTAGE_V"])
                 / const["CELL_VOLTAGE_V"])
    # D6: IF(H.D4=0, D5*D4, H.D4) —— 空单元格 None 等价 0
    s["Q.D6"] = (s["Q.D5"] * g("Q.D4")) if g("H.D4") == 0 else g("H.D4")
    # D7: IF(H.D12=1, D6, D6/2)
    s["Q.D7"] = g("Q.D6") if g("H.D12") == 1 else g("Q.D6") / const["PREPOST_DIVISOR"]
    s["Q.D11"], s["Q.D12"] = g("H.D8"), g("H.D9")
    s["Q.D13"], s["Q.D14"] = g("H.D10"), g("H.D11")
    Tlye = (s["Q.D11"] + s["Q.D12"]) / 2          # (T1+T2)/2 = 65
    for col, key in [(2, "Q.D15"), (3, "Q.D16"), (4, "Q.D17"), (5, "Q.D18")]:
        s[key] = interp("碱液物性表", Tlye, col, 77)
    den = s["Q.D15"] * (s["Q.D11"] - s["Q.D12"])
    s["Q.D19"] = const["FLOW_MARGIN"] * g("Q.D7") / den if den != 0 else 0.0
    s["Q.D23"] = (const["FLOW_MARGIN"] * g("Q.D3") / const["VM_STD_M3_PER_MOL"]
                  * const["M_H2_G_PER_MOL"] / 1000 / 3600)

    # ==================================================================
    # 二、总页_输入输出汇总（S）—— 基础输入
    # ==================================================================
    case = g("H.D5")
    s["S.D7"], s["S.D8"], s["S.D9"] = g("H.D5"), g("H.D6"), g("H.D7")
    s["S.D11"] = g("Q.D19") if s["S.D7"] == 1 else g("Q.D23")
    s["S.D12"], s["S.D13"] = g("H.D8"), g("H.D9")
    s["S.D14"], s["S.D15"] = g("H.D10"), g("H.D11")
    s["S.D17"], s["S.D18"] = g("H.D13"), g("H.D14")

    # ---- 几何（D22~D39）----
    s["S.D22"] = vlookup("管路表格", g("H.D18"), 2) - 2 * g("H.D19")
    s["S.D23"] = vlookup("管路表格", g("H.D20"), 2)
    s["S.D24"] = s["S.D23"] - 2 * g("H.D27")
    s["S.D39"] = tie_rod_count(g("H.D18"), g("H.D20"))
    # 【第 4 步·程序布管】tube_count 由查表改为格点计算（全部 mm）
    _Di_mm = s["S.D22"] * 1000.0                       # 壳体内径
    _do_mm = s["S.D23"] * 1000.0                       # 管外径
    _pt_mm = g("H.D24") * 1000.0                       # 管心距
    _b3_mm = g("H.D25") * 1000.0                       # 边缘距离 b3
    _mode = int(g("H.D22"))                            # 1 三角 / 2 正方
    _passes_tc = int(g("H.D32")) if g("H.D32") in (1, 2, 1.0, 2.0) else 1
    # lane_extra = 壳体推荐壁厚(mm) + 2mm（用户口径）
    _lane_extra = g("H.D19") * 1000.0 + 2.0
    _center_hole = (int(g("H.H27") or 1) == 2)
    _nt_grid = tube_count(_Di_mm, _do_mm, _pt_mm, _b3_mm,
                          _mode, _passes_tc, _lane_extra, _center_hole)
    s["AUX.center_hole"] = _center_hole
    _nt_lookup = tube_count_lookup(g("H.D18"), g("H.D20"), g("H.D22"))
    _nt_max = _nt_grid - s["S.D39"]   # 当前排布（含中心空洞/管程）最大列管数
    if nt_override is not None:
        _ntv = int(nt_override)
        if _ntv < 1 or _ntv > _nt_max:
            raise ValueError(
                "手动列管数 %d 根超出当前布置的最大列管数 %d 根"
                "（%s，中心%s，格点 %d − 拉杆 %d）；请减小列管数或调整壳径/管心距/排布方式"
                % (_ntv, _nt_max, "正三角形" if _mode == 1 else "正方形",
                   "空洞" if _center_hole else "有管", _nt_grid, s["S.D39"]))
        s["S.D25"] = _ntv
    else:
        s["S.D25"] = _nt_max
    s["AUX.Nt_grid"] = _nt_grid       # 程序布管总数（减拉杆前）
    s["AUX.Nt_max"] = _nt_max         # 格点法允许的最大列管数
    s["AUX.Nt_lookup"] = _nt_lookup   # 旧查表值（对照）
    s["AUX.b3_mm"] = _b3_mm
    s["AUX.lane_extra_mm"] = _lane_extra
    s["S.D26"] = g("H.D24")          # 管心距 pt（半自动输入）
    s["S.D27"] = g("H.D21")          # 折流板间距 B
    s["S.D28"] = g("H.D26")          # 缺口比例 Z
    s["S.D29"] = g("H.D22")          # 排列方式
    s["S.D30"] = g("H.D23")          # 材质
    s["S.D32"] = g("H.D29")          # 焊接系数
    s["S.D33"] = g("H.D30")          # 管侧污垢 Rfi
    s["S.D34"] = g("H.D31")          # 壳侧污垢 Rfo
    # 折流板数量 / 端部距离：L 由调用方注入（未注入则用第 2 步固定值）
    # 【新口径】B 为折流板中心间距（含一个板厚 tb）；端部距离 g(D38) 为
    #   管板内表面到最近折流板边缘的净距，几何自洽式：
    #     L = (Nb-1)·B + tb + 2·g   →   g = [L-(Nb-1)·B-tb]/2
    #   L 仍由纯面积迭代决定（不抬高），g<0.05 时逐块拆板（每拆一块 g 增 B/2），
    #   直到 g≥0.05 或触及下限「最少保留 1 块」；仍不足由 H.E47 判定格标 ❌。
    _tb = max(0.0, float(g("H.H26") or 0.0))
    s["AUX.tb_mm"] = _tb * 1000.0
    s["S.D36"] = FIXED_L if L is None else float(L)
    _min_gap = const.get("END_GAP_MIN_M", 0.05)
    if s["S.D27"] > 0:
        _nb = roundup(s["S.D36"] / s["S.D27"], 0) - 1
        _gap = (s["S.D36"] - (_nb - 1) * s["S.D27"] - _tb) / 2
        while _gap < _min_gap - 1e-12 and _nb > 1:
            _nb -= 1
            _gap = (s["S.D36"] - (_nb - 1) * s["S.D27"] - _tb) / 2
        s["S.D37"] = _nb
        s["S.D38"] = _gap
    else:
        s["S.D37"] = 0.0
        s["S.D38"] = 0.0
    # 控制跨距（GB/T 151 附录C，用户口径）：
    #   Nb>=2：g<=B 时窗区每隔一块板支撑 → 2B；g>B 时端部缺口段控制 → B+g+0.5tb
    #   Nb<=1：单板/无板全程无支撑 → L
    _B, _g_end = s["S.D27"], s["S.D38"]
    if s["S.D37"] >= 2:
        s["AUX.control_span_m"] = ((_g_end + _B + 0.5 * _tb)
                                   if _g_end > _B else (2.0 * _B))
    else:
        s["AUX.control_span_m"] = s["S.D36"]
    # 国标表 7-29 的 L 列即「折流板间距」（中心距 B，含一个板厚）；
    # 有板（含单板）按 B 查表，无板时按整管长 L 保守取值
    _span_tbl_mm = (_B if s["S.D37"] >= 1 else s["S.D36"]) * 1000.0
    s["AUX.tb_min_mm"] = min_baffle_thickness(g("H.D18"), _span_tbl_mm)

    # ---- 物性（D42~D58）----
    Tmh = (s["S.D12"] + s["S.D13"]) / 2        # 热侧定性 65
    Tmc = (s["S.D14"] + s["S.D15"]) / 2        # 冷侧定性 34.5
    s["S.D42"], s["S.D43"] = Tmh, Tmc
    for col, key in [(2, "S.D44"), (3, "S.D45"), (4, "S.D46"), (5, "S.D47")]:
        s[key] = interp("碱液物性表", Tmh, col, 77)
    for col, key in [(3, "S.D48"), (2, "S.D49"), (5, "S.D50"), (4, "S.D51")]:
        s[key] = interp("H2物性表_1.6MPa", Tmh, col, 178)
    for col, key in [(2, "S.D52"), (3, "S.D53"), (4, "S.D54"), (5, "S.D55")]:
        s[key] = interp("冷却水物性表", Tmc, col, 77)
    s["S.D56"] = interp("水蒸气物性表_1.6MPa", Tmh, 6, 77)      # 汽化潜热 kJ/kg
    s["S.D57"] = interp("H2物性表_1.6MPa", s["S.D12"], 7, 178)  # wv1 @T1
    s["S.D58"] = interp("H2物性表_1.6MPa", s["S.D13"], 7, 178)  # wv2 @T2

    # ---- 热负荷（D61~D65）----
    if case == 2:
        s["S.D61"] = (s["S.D11"] - s["S.D11"] * (1 - s["S.D57"])
                      / (1 - s["S.D58"])) if (1 - s["S.D58"]) != 0 else 0.0
        # D62 内部是 INDEX+MATCH 近似匹配「取行值」，不插值
        cp_film = index_match("冷却水物性表",
                              (s["S.D12"] + s["S.D15"]) / 2, 2, 77)
        s["S.D62"] = s["S.D61"] * (s["S.D56"] * 1000
                                   + cp_film * (s["S.D12"] - s["S.D15"]))
        wbar = (s["S.D57"] + s["S.D58"]) / 2
        cp_v = interp("水蒸气物性表_1.6MPa", Tmh, 3, 88)
        cp_mix = (1 - wbar) * s["S.D48"] + wbar * cp_v
        s["S.D63"] = ((s["S.D11"] - s["S.D61"]) * cp_mix
                      * (s["S.D12"] - s["S.D13"]))
    elif case == 3:
        s["S.D61"] = 0.0
        s["S.D62"] = 0.0
        s["S.D63"] = s["S.D11"] * s["S.D48"] * (s["S.D12"] - s["S.D13"])
    else:
        s["S.D61"] = 0.0
        s["S.D62"] = 0.0
        s["S.D63"] = s["S.D11"] * s["S.D44"] * (s["S.D12"] - s["S.D13"])
    s["S.D64"] = s["S.D63"] + s["S.D62"]
    den_c = s["S.D52"] * (s["S.D15"] - s["S.D14"])
    s["S.D65"] = s["S.D64"] / den_c if den_c != 0 else 0.0

    # ---- 温差（D66~D70）----
    s["S.D66"] = (s["S.D12"] - s["S.D15"]) if s["S.D9"] == 1 else (s["S.D12"] - s["S.D14"])
    s["S.D67"] = (s["S.D13"] - s["S.D14"]) if s["S.D9"] == 1 else (s["S.D13"] - s["S.D15"])
    d1, d2 = s["S.D66"], s["S.D67"]
    if abs(d1 - d2) < 0.001:
        s["S.D68"] = d1
    else:
        s["S.D68"] = (d1 - d2) / math.log(d1 / d2) if (d1 / d2) > 0 else 0.0
    # 【温差修正系数·双管程】单管程 F=1；双管程按 R/P 解析式修正多管程偏离逆流的温差损失
    _passes_lmtd = int(g("H.D32")) if g("H.D32") in (1, 2, 1.0, 2.0) else 1
    F_corr, R_val, P_val = lmtd_correction_factor(
        _passes_lmtd, s["S.D12"], s["S.D13"], s["S.D14"], s["S.D15"])
    s["S.D69"] = F_corr
    s["AUX.LMTD_R"] = R_val
    s["AUX.LMTD_P"] = P_val
    # 越界标记：F 回退到 0.75 兜底值时提示 P 超出 1 壳程偶数管程可达域
    s["AUX.LMTD_out_of_range"] = (_passes_lmtd == 2 and abs(F_corr - 0.75) < 1e-12)
    s["S.D70"] = s["S.D68"] * s["S.D69"]

    # ==================================================================
    # 三、传热系数计算（K）—— 工况 2 混合气物性先算（C60~C69）
    # ==================================================================
    s["K.C43"] = (g("H.D10") + g("H.D11")) / 2 + 3      # 壳侧壁温 T_w
    s["K.C44"] = Tmh                                     # 气体主体温度 T_g
    s["K.C45"] = (s["S.D57"] + s["S.D58"]) / 2 if case == 2 else 0.0
    yv = 0.0
    if s["K.C45"] > 0:
        a = s["K.C45"] / const["M_H2O_KG_PER_MOL"]
        b = (1 - s["K.C45"]) / const["M_H2_KG_PER_MOL"]
        yv = a / (a + b) if (a + b) else 0.0
    s["K.C46"] = yv
    s["K.C47"] = yv * s["S.D16"] * 1_000_000 if yv > 0 else 0.0
    s["K.C51"] = s["K.C44"] + 273.15

    s["K.C60"] = interp("水蒸气物性表_1.6MPa", Tmh, 3, 77)   # cp_v
    s["K.C61"] = interp("水蒸气物性表_1.6MPa", Tmh, 2, 77)   # rho_v
    s["K.C62"] = interp("水蒸气物性表_1.6MPa", Tmh, 5, 77)   # mu_v
    s["K.C63"] = interp("水蒸气物性表_1.6MPa", Tmh, 4, 77)   # lam_v
    M_H2, M_V = const["M_H2_MIX_G_PER_MOL"], const["M_H2O_G_PER_MOL"]
    yH2 = 1.0 if case != 2 else 1 - yv
    s["K.C64"] = yH2
    s["K.C65"] = yH2 * M_H2 + yv * M_V
    s["K.C66"] = yH2 * s["S.D49"] + yv * s["K.C61"]                     # rho_mix
    s["K.C67"] = (1 - s["K.C45"]) * s["S.D48"] + s["K.C45"] * s["K.C60"]  # cp_mix
    den68 = yH2 * math.sqrt(M_H2) + yv * math.sqrt(M_V)
    s["K.C68"] = ((yH2 * s["S.D50"] * math.sqrt(M_H2)
                   + yv * s["K.C62"] * math.sqrt(M_V)) / den68
                  if den68 else 0.0)                                      # mu_mix
    den69 = yH2 * M_H2 ** (1 / 3) + yv * M_V ** (1 / 3)
    s["K.C69"] = ((yH2 * s["S.D51"] * M_H2 ** (1 / 3)
                   + yv * s["K.C63"] * M_V ** (1 / 3)) / den69
                  if den69 else 0.0)                                      # lam_mix

    # ---- 一、管程 αi（C4~C16）----
    passes = int(g("H.D32")) if g("H.D32") in (1, 2, 1.0, 2.0) else 1
    # 【双管程】有效流通面积 = 总管截面积 / 管程数；单管程 passes=1 面积不变
    s["K.C4"] = s["S.D25"] * PI * s["S.D24"] ** 2 / 4 / passes
    s["K.C5"] = s["S.D11"] if s["S.D8"] == 1 else s["S.D65"]
    if s["S.D8"] == 1:
        s["K.C6"] = s["S.D45"] if case == 1 else s["S.D49"]
        s["K.C7"] = s["S.D46"] if case == 1 else s["S.D50"]
        s["K.C8"] = s["S.D47"] if case == 1 else s["S.D51"]
        s["K.C9"] = s["S.D44"] if case == 1 else s["S.D48"]
    else:
        s["K.C6"] = s["S.D53"]          # 冷却水 rho
        s["K.C7"] = s["S.D54"]          # 冷却水 mu
        s["K.C8"] = s["S.D55"]          # 冷却水 lam
        s["K.C9"] = s["S.D52"]          # 冷却水 cp
    s["K.C10"] = (s["K.C5"] / (s["K.C6"] * s["K.C4"])
                  if (s["K.C4"] != 0 and s["K.C6"] != 0) else 0.0)
    s["K.C11"] = (s["K.C6"] * s["K.C10"] * s["S.D24"] / s["K.C7"]
                  if (s["K.C7"] != 0 and s["K.C10"] != 0) else 0.0)
    s["K.C12"] = (s["K.C9"] * s["K.C7"] / s["K.C8"]
                  if (s["K.C8"] != 0 and s["K.C7"] != 0) else 0.0)
    Re_i, Pr_i, di = s["K.C11"], s["K.C12"], s["S.D24"]
    L = s["S.D36"]
    lam_i, nt = s["K.C8"], s["S.D25"]
    # ---- 管程 αi：固定端点线性插值（彻底放弃原三段硬切换，全阶段统一）----
    # 辅助单元格（只依赖当前工况 Pr / di / L / 管数，与 Re 无关，故端点为固定值）：
    #   aux.f_10000       = (0.79*LN(10000)-1.64)^-2
    #   aux.Nu_lam_2300   = Re=2300 代入 Sieder-Tate 层流式
    #   aux.Nu_turb_10000 = Re=10000、Pr、f_10000 代入 Gnielinski 式
    # 分段：Re<2300 走层流原公式；2300<=Re<=10000 两端点线性插值；
    #       Re>10000 走 Gnielinski（与端点同式，保证 Re=10000 处连续）。
    f_10000 = 1 / (0.79 * math.log(10000) - 1.64) ** 2
    gz_2300 = 2300 * Pr_i * di / L if L > 0 else 0.0
    nu_lam_2300 = 1.86 * gz_2300 ** (1 / 3) if gz_2300 > 10 else 3.66
    geom = (1 + (di / nt) ** (2 / 3)) if nt else 1.0
    nu_turb_10000 = ((f_10000 / 8) * (10000 - 1000) * Pr_i
                     / (1 + 12.7 * math.sqrt(f_10000 / 8) * (Pr_i ** (2 / 3) - 1))) * geom
    aux = OrderedDict([
        ("Re", Re_i), ("Pr", Pr_i),
        ("f_10000", f_10000),
        ("Nu_lam_2300", nu_lam_2300),
        ("Nu_turb_10000", nu_turb_10000),
    ])
    if Re_i <= 0 or di <= 0:
        nu, aux["w"], aux["band"] = 0.0, 0.0, "invalid"
    elif Re_i < 2300:
        gz = Re_i * Pr_i * di / L
        nu = 1.86 * gz ** (1 / 3) if (L > 0 and gz > 10) else 3.66
        aux["w"], aux["band"] = 0.0, "laminar"
    elif Re_i <= 10000:
        w = (Re_i - 2300) / (10000 - 2300)
        nu = (1 - w) * nu_lam_2300 + w * nu_turb_10000
        aux["w"], aux["band"] = w, "linear"
    else:
        f = 1 / (0.79 * math.log(Re_i) - 1.64) ** 2
        nu = ((f / 8) * (Re_i - 1000) * Pr_i
              / (1 + 12.7 * math.sqrt(f / 8) * (Pr_i ** (2 / 3) - 1))) * geom
        aux["w"], aux["band"] = 1.0, "turbulent"
    aux["Nu"] = nu
    s["K.C13"] = nu * lam_i / di if di > 0 else 0.0
    # 辅助格落库（仅供排查/调试，不进正式界面、不参与 Excel 逐格对齐）
    for _k, _v in aux.items():
        s["AUX.C13_" + _k] = _v
    s["K.C14"] = 0.3164 / Re_i ** 0.25 if Re_i > 0 else 0.0
    # 【管程压降·双管程改造】ΔPt = Np·(f·L/di + ξ)·ρ·u实际²/2
    #   单管程：Np=1、ξ=1.5，与原表 (λL/di+1.5)ρu²/2 完全一致；
    #   双管程：Np=2、ξ=4（回弯局部阻力），u 用与传热相同的实际流速（面积已减半→加倍）。
    #   按用户 2026-12-04 纠错：压降必须用实际流速，不用单管程基准流速；公式去掉 Ft。
    xi_pass = const["XI_ONE_PASS"] if passes == 1 else const["XI_TWO_PASS"]
    np_pass = passes
    s["K.C15"] = ((np_pass * (s["K.C14"] * L / di + xi_pass) * s["K.C6"]
                   * s["K.C10"] ** 2 / 2) / 1000) if (di > 0 and s["K.C10"] != 0) else 0.0
    s["AUX.passes"] = passes
    s["AUX.Xi_pass"] = xi_pass
    s["AUX.Np_pass"] = np_pass
    s["K.C16"] = s["K.C7"]              # 壁温粘度默认=主体粘度

    # ---- 二、壳程 αo（Kern，C18~C29）----
    pt, do = s["S.D26"], s["S.D23"]
    if s["S.D29"] == 1:      # 正三角形
        s["K.C18"] = (4 * (math.sqrt(3) / 4 * pt ** 2 - PI / 8 * do ** 2)
                      / (PI / 2 * do))
    else:                    # 正方形
        s["K.C18"] = 4 * (pt ** 2 - PI / 4 * do ** 2) / (PI * do)
    s["K.C19"] = (s["S.D22"] * s["S.D27"] * (1 - do / pt)) if pt else 0.0
    s["K.C20"] = s["S.D11"] if s["S.D8"] == 2 else s["S.D65"]
    if s["S.D8"] == 2:       # 热流体走壳程
        if case == 1:
            s["K.C21"], s["K.C22"] = s["S.D45"], s["S.D46"]
            s["K.C23"], s["K.C24"] = s["S.D47"], s["S.D44"]
        elif case == 3:
            s["K.C21"], s["K.C22"] = s["S.D49"], s["S.D50"]
            s["K.C23"], s["K.C24"] = s["S.D51"], s["S.D48"]
        else:                 # 工况2 混合气物性
            s["K.C21"], s["K.C22"] = s["K.C66"], s["K.C68"]
            s["K.C23"], s["K.C24"] = s["K.C69"], s["K.C67"]
    else:                    # 冷却水走壳程
        s["K.C21"], s["K.C22"] = s["S.D53"], s["S.D54"]
        s["K.C23"], s["K.C24"] = s["S.D55"], s["S.D52"]
    s["K.C25"] = (s["K.C20"] / (s["K.C21"] * s["K.C19"])
                  if (s["K.C19"] != 0 and s["K.C21"] != 0) else 0.0)
    s["K.C26"] = (s["K.C21"] * s["K.C25"] * s["K.C18"] / s["K.C22"]
                  if (s["K.C22"] != 0 and s["K.C25"] != 0) else 0.0)
    s["K.C27"] = (s["K.C24"] * s["K.C22"] / s["K.C23"]
                  if (s["K.C23"] != 0 and s["K.C22"] != 0) else 0.0)
    Re_o, Pr_o = s["K.C26"], s["K.C27"]
    s["K.C28"] = (0.36 * Re_o ** 0.55 * Pr_o ** (1 / 3)
                  * s["K.C23"] / s["K.C18"]
                  if (Re_o > 0 and s["K.C18"] > 0) else 0.0)
    s["K.C29"] = s["K.C22"]

    # ---- 六、Colburn-Hougen 冷凝换热（工况2；环②界面温度自循环）----
    # C48 传质系数 k_c：任何工况都算（原表工况1 缓存也有值）
    s["K.C48"] = (s["K.C28"] / (s["K.C21"] * s["K.C24"])
                  if (s["K.C28"] > 0 and s["K.C21"] > 0 and s["K.C24"] > 0) else 0.0)
    if case != 2:
        # 原表 D7<>2：C31/C49/C50/C52~C58 全为 0；C32 = Kern αo
        for a in ["C31", "C49", "C50", "C52", "C53", "C54", "C55",
                  "C56", "C57", "C58"]:
            s["K." + a] = 0.0
        s["K.C32"] = s["K.C28"]
    else:
        # 【初值改进·用户指定】Ti 未注入时取壳程定性温度
        # 总页 D42 = (T1+T2)/2，也正是 K.C44 壳侧气体主体温度
        Ti_prev = s["S.D42"] if Ti is None else float(Ti)
        hfg = s["S.D56"] * 1000.0                 # 汽化潜热 kJ/kg → J/kg
        M_w = const["M_H2O_KG_PER_MOL"]
        R = const["R_GAS_J_PER_MOL_K"]
        Pvi_prev = antoine(Ti_prev)               # C50 内部嵌套项 / C49 同源

        # C31 Nusselt 膜冷凝（依赖上一轮 Ti）
        dTi = Ti_prev - s["K.C43"]
        if s["K.C18"] <= 0 or s["K.C25"] <= 0 or dTi <= 0:
            s["K.C31"] = 0.0
        else:
            num = (const["CH_LAMBDA_FILM"] ** 3
                   * const["CH_RHO_FILM"] ** 2 * const["GRAVITY"] * hfg)
            den = const["CH_MU_FILM"] * s["K.C18"] * dTi
            s["K.C31"] = const["CH_NU_COEF"] * (num / den) ** 0.25

        # C49 界面饱和蒸汽压（引用 C50 → 读上一轮 Ti）
        s["K.C49"] = Pvi_prev

        # C50 界面温度【环②核心】：MEDIAN 夹逼 + 自引用 antoine(Ti_prev)
        # 原公式分子里的 10^(8.07131-1730.63/(233.426+C50))*133.322 即 antoine(Ti_prev)
        num50 = (s["K.C28"] * s["K.C44"]
                 + s["K.C48"] * M_w * hfg
                 * (s["K.C47"] - Pvi_prev) / (R * s["K.C51"])
                 + s["K.C31"] * s["K.C43"])
        den50 = s["K.C28"] + s["K.C31"]
        raw50 = num50 / den50 if den50 > 0 else 0.0
        s["K.C50"] = median3(s["K.C43"] + const["CH_MEDIAN_EPS"],
                             s["K.C44"] - const["CH_MEDIAN_EPS"], raw50)

        # C52~C58（同轮前馈；引用 C50 的格子按 Excel 循环语义读 Ti_prev）
        s["K.C52"] = (s["K.C48"] * (s["K.C47"] - s["K.C49"])
                      / (R * s["K.C51"]))
        s["K.C53"] = s["K.C52"] * M_w * hfg
        s["K.C54"] = s["K.C28"] * (s["K.C44"] - Ti_prev)
        s["K.C55"] = s["K.C54"] + s["K.C53"]
        s["K.C56"] = s["K.C31"] * (Ti_prev - s["K.C43"])
        s["K.C57"] = (s["K.C55"] / (s["K.C44"] - s["K.C43"])
                      if s["K.C44"] - s["K.C43"] > 0 else 0.0)
        s["K.C58"] = abs(s["K.C55"] - s["K.C56"])

        # C32 复合壳程系数：低 Re 时 h_o,CH 打 0.7 折
        s["K.C32"] = (const["CH_HO_DISCOUNT"] * s["K.C57"]
                      if s["K.C26"] < const["CH_RE_THRESHOLD"]
                      else s["K.C57"])

    # ---- 四、总传热系数 K（C35~C36）----
    s["K.C35"] = material_lambda(s["S.D30"])
    if s["K.C13"] > 0 and s["K.C32"] > 0:
        R = (1 / s["K.C13"]
             + s["S.D33"] * do / di
             + do * math.log(do / di) / (2 * s["K.C35"])
             + s["S.D34"]
             + 1 / s["K.C32"])
        s["K.C36"] = 1 / R
    else:
        s["K.C36"] = 0.0

    # ---- 五、壳程压降（C39~C41）----
    s["K.C39"] = 0.5 * Re_o ** (-0.36) if Re_o > 0 else 0.0
    s["K.C40"] = max(0.0, s["S.D37"])
    s["K.C41"] = (s["K.C39"] * s["S.D22"] / s["K.C18"]
                  * (1 + s["K.C40"]) * s["K.C21"]
                  * s["K.C25"] ** 2 / 2 / 1000
                  if (s["K.C18"] > 0 and s["K.C25"] != 0) else 0.0)

    # ==================================================================
    # 四、总页结果区（S.D71~D92）
    # ==================================================================
    s["S.D71"] = s["K.C36"]
    s["S.D72"] = (s["S.D64"] / (s["S.D71"] * s["S.D70"])
                  if (s["S.D70"] > 0 and s["S.D71"] > 0) else 0.0)
    s["S.D73"] = PI * s["S.D23"] * s["S.D36"] * s["S.D25"]
    s["S.D74"] = ((s["S.D73"] / s["S.D72"] - 1) * 100
                  if s["S.D72"] > 0 else 0.0)
    s["S.D75"] = s["K.C15"]
    s["S.D76"] = s["K.C41"]

    # ---- 强度（GB150/GB151，D77~D80）----
    Pc = s["S.D16"] + 0.4
    sig_hi = material_stress(s["S.D30"])
    # 原表用 通用材料物性表!B3(304=137) / B4(316L=120)
    s["S.D77"] = ceiling(
        max(2, Pc * s["S.D22"] * 1000
            / (2 * sig_hi * s["S.D32"] - Pc)) + s["S.D31"], 2)
    if s["S.D30"] == 1:
        s["S.D78"] = (max(2, s["S.D16"] * di * 1000
                          / (2 * material_stress(1) - s["S.D16"])) + 0.5)
    else:
        s["S.D78"] = (max(1.5, s["S.D16"] * di * 1000
                          / (2 * material_stress(2) - s["S.D16"])) + 0.5)
    s["S.D79"] = max(s["S.D22"] / 5, 0.05)
    s["S.D80"] = "✅ 合格" if s["S.D27"] >= s["S.D79"] else "❌ B过小"

    # ---- ε-NTU（单相，D81~D91）----
    s["S.D81"] = s["S.D11"] * (s["S.D44"] if case == 1 else s["S.D48"])
    s["S.D82"] = s["S.D65"] * s["S.D52"]
    cmin, cmax = min(s["S.D81"], s["S.D82"]), max(s["S.D81"], s["S.D82"])
    s["S.D83"], s["S.D84"] = cmin, cmax
    Cr = s["S.D83"] / s["S.D84"] if s["S.D84"] != 0 else 0.0
    s["S.D85"] = Cr
    NTU = (s["S.D71"] * s["S.D73"] / cmin) if cmin != 0 else 0.0
    s["S.D86"] = NTU
    s["S.D87"] = _efficiency(NTU, Cr, s["S.D9"])
    s["S.D88"] = s["S.D87"] * cmin * (s["S.D12"] - s["S.D14"])
    s["S.D89"] = (s["S.D12"] - s["S.D88"] / s["S.D81"]) if s["S.D81"] else 0.0
    s["S.D90"] = (s["S.D14"] + s["S.D88"] / s["S.D82"]) if s["S.D82"] else 0.0
    s["S.D91"] = (abs(s["S.D64"] - s["S.D65"] * s["S.D52"]
                      * (s["S.D15"] - s["S.D14"])) / s["S.D64"] * 100
                  if s["S.D64"] else 0.0)
    # 第 11 步：工况2 含冷凝，总页「ε-NTU 反算 T2」是单相 ε-NTU 口径，
    # 原表对工况2 本就不适用（实测 D89=33.44 与工艺 T2_spec=40 相差 6.56℃，
    # 会把 A92 误判为不合格）。按用户确认：工况2 豁免该项，直接视为合格；
    # 面积余量 5~25% 与热平衡误差 ≤10% 两项判据照常保留。
    core_ok = (5 <= s["S.D74"] <= 25 and s["S.D91"] <= 10)
    if case != 2:
        core_ok = core_ok and abs(s["S.D89"] - s["S.D13"]) <= 3
    s["S.A92"] = ("✅ 核心校核通过" if core_ok
                  else "❌ 存在不合格项，请调整输入")

    # ==================================================================
    # 五、温度核验页（T）—— 前半单相 ε-NTU 纯引用（环③留第 5 步）
    # ==================================================================
    for src, dst in [("S.D86", "T.C3"), ("S.D87", "T.C4"),
                     ("S.D88", "T.C5"), ("S.D89", "T.C6"), ("S.D90", "T.C7")]:
        s[dst] = s[src]
    s["T.C8"] = (T_C8_CASE2_OK
                 if case == 2 else
                 ("✅ 合格" if abs(s["S.D89"] - s["S.D13"]) <= 3 else "⚠️ 复核"))
    # C11~C14 是纯引用，任何工况都有值（原表工况1 缓存也非 0）
    s["T.C11"] = s["S.D82"]       # 冷侧热容流率 C_c
    s["T.C12"] = s["S.D11"]       # 热侧入口总质量流量 m_mix,in
    s["T.C13"] = s["K.C67"]       # 混合气比热 cp_mix
    s["T.C14"] = s["S.D57"]       # 热侧入口含水率 w_in
    # ---- C15~C36：工况2 环③（等效有效热容流率 + ε-NTU 校核）----
    # 原表 B10「仅参与工况2校核，不驱动主计算」：C29=K、C30=面积、C11~C14
    # 均从主计算单向取来，本环不反馈到 L / Ti / K。故只在 Tg 被显式注入时
    # 计算（由 iteration.solve_ring3 在主计算收敛后逐轮传入「上一轮 C16」）；
    # 主循环不传 Tg → 温度核验页保持全 0，前 4 步验收完全不受影响。
    if case == 2 and Tg is not None:
        _ring3(s, float(Tg), const)
    else:
        for r in range(15, 37):
            s[f"T.C{r}"] = 0.0

    # ==================================================================
    # 六、换热器设计（H）结果区 / 核验区
    # ==================================================================
    s["H.D35"], s["H.D36"] = s["S.D25"], s["S.D73"]
    s["H.D37"], s["H.D38"] = s["S.D37"], s["S.D36"]
    s["H.D42"] = xl_round(s["S.D74"], 2)
    ratio = s["S.D73"] / s["S.D72"] - 1 if s["S.D72"] else 0
    s["H.E42"] = "✅ 合格" if 0.05 <= ratio <= 0.25 else "❌ 余量超5~25%"
    s["H.D43"] = xl_round(s["T.C6"], 2)
    s["H.E43"] = "✅ 合格" if s["H.D43"] < g("H.D9") else "❌ 超限"
    s["H.D44"] = g("H.D19")
    s["H.E44"] = "✅ 合格" if s["H.D44"] >= s["S.D77"] / 1000 else "❌ 超限"
    # 【按用户要求修正】D45/D46 显示引用改为正确的对应关系
    s["H.D45"] = xl_round(s["K.C41"], 5)     # 壳程压降 = 传热系数计算!C41
    s["H.D46"] = xl_round(s["K.C15"], 5)     # 管程压降 = 传热系数计算!C15
    s["H.E45"] = "✅ 合格" if s["K.C41"] <= s["S.D18"] else "❌ 超限"
    s["H.E46"] = "✅ 合格" if s["K.C15"] <= s["S.D17"] else "❌ 超限"
    s["H.D47"] = s["S.D38"]
    s["H.D48"] = s["S.D27"]
    # 【第 8.5c 步】端部间距 0.05 边界：原表 D36 保护分支理论上令 D38 恰为
    # 0.05，但 MROUND(L,0.002) + 浮点误差会让它抖动 ±1e-16；Excel 严格 >=
    # 会把 0.049999999999997 误判「❌ 超限」。此处加 1e-9 容差。
    # 展示层 results.finalize_state 会再补上原表 J21 上限比较。
    s["H.E47"] = ("✅ 合格"
                  if s["H.D47"] >= 0.05 - const.get("END_GAP_TOL_M", 1e-9)
                  else "❌ 超限")
    s["H.E48"] = "✅ 合格" if s["S.D27"] >= s["S.D79"] else "❌ B过小"
    # 折流板厚度核验（GB/T 151 表 7-29 最小名义厚度）：tb ≥ 最小值
    s["H.D49"] = _tb
    s["H.E49"] = ("✅ 合格"
                  if _tb * 1000.0 >= s["AUX.tb_min_mm"] - 1e-9
                  else "❌ 板厚小于国标最小值")

    # ---- 推荐值（仅展示，不参与计算）----
    s["H.H18"] = lookup_shell_recommend(g("H.D3"), case)
    s["H.H19"] = xl_round(s["S.D77"], 0)
    s["H.H21"] = max(0.05, s["S.D22"] * 0.2)
    s["H.J21"] = min(5 * s["S.D22"], vlookup("管路表格", g("H.D20"), 5))
    s["H.L21"] = 0.5 * s["S.D22"]

    return s


# 结果字段别名（便于后续 results.py / 网页使用）
RESULT_ALIASES = OrderedDict([
    ("K 总传热系数", "K.C36"), ("理论面积 Acalc", "S.D72"),
    ("实际面积 Ad", "S.D73"), ("面积余量 Cf%", "S.D74"),
    ("热负荷 Qh", "S.D64"), ("冷却水流量 Wc", "S.D65"),
    ("对数平均温差", "S.D68"), ("管程压降 kPa", "K.C15"),
    ("壳程压降 kPa", "K.C41"), ("NTU", "S.D86"), ("效能 ε", "S.D87"),
    ("反算 T2", "S.D89"), ("反算 t2", "S.D90"),
    ("列管数量 Nt", "S.D25"), ("管长 L", "S.D36"),
    ("折流板数量", "S.D37"), ("筒体计算壁厚", "S.D77"),
])


def summary(s: dict) -> "OrderedDict[str, float]":
    """关键结果摘要。"""
    return OrderedDict((name, s.get(addr)) for name, addr in RESULT_ALIASES.items())


if __name__ == "__main__":
    st = feed_forward()
    print("=" * 62)
    print("第 2 步 · 前馈计算层结果（L 固定 = %.2f m）" % FIXED_L)
    print("=" * 62)
    for k, v in summary(st).items():
        print("  %-18s %s" % (k, ("%.6f" % v) if isinstance(v, float) else v))
    print("=" * 62)
    print("共计算 %d 个单元格" % len(st))
