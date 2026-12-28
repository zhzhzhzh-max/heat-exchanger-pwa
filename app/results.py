# -*- coding: utf-8 -*-
"""
换热器设计计算表 V4 · 第 6 步：结果汇总 + 核验区
==================================================
职责：把第 3~5 步收敛后的全量 state，组织成与原 Excel 一致的
      「完整设计结果表」，并补齐前馈引擎未输出的展示 / 判定格。

分层边界（重要）：
  * engine.py      = 计算层（数值公式），第 2 步起不再改动
  * iteration.py   = 迭代层（3 个收敛环），第 3~5 步起不再改动
  * results.py     = 展示层（本文件）：只做「引用、判定、分支、组织」，
                     绝不回写 SolveResult.state，故前 5 步验收全部原样保住。

本步补齐的 33 个公式格（原 Excel 有、engine.state 没有）：
  1) K.G4                          单管流通面积 = C4 / 总页D25（纯引用）
  2) 4 张中间表 21 格              全部是「=另一张表某格」的纯引用
  3) 换热器设计 8 格               E18/E19/E21 推荐值说明、A49 核验总判定、
                                  D43 三工况分支、E43/E47 判定重写
  4) 总页 7 格                     E74/E75/E76/E80/E89/E91 判定 + A95 工况说明
  5) 温度核验页                    C8/C35/C36 的三工况分支文本
                                  （engine 里工况1/3 的 C35/C36 为 0，原表为文本）

三工况分支（按原公式逐字复刻；第 11 步仅对工况2 ε-NTU 项作豁免修正）：
  工况1 碱液-冷却水 / 工况3 纯氢气：
      H.D43 = ROUND(温度核验页!C6, 2)     单相 ε-NTU 反算 T2
      T.C8  = ✅ 合格 / ⚠️ 复核           |T2−T2_spec|≤3
      T.C35 = "工况1不适用"               T.C36 = "-"
      S.A95 = 工况1 说明文案
  工况2 湿氢气冷凝：
      H.D43 = ROUND(温度核验页!C16, 2)    环③ 气相出口温度 T_g,out
      T.C8  = ✅ 合格（含冷凝，单相 ε-NTU 反算 T2 判定豁免）
      S.E89 = ✅ 与LMTD一致（含冷凝，ε-NTU 反算 T2 豁免）
      S.A92 = 豁免 |D89−D13|≤3，仅保留面积余量 5~25% 与热平衡 ≤10%
      T.C35 = ✅ 迭代收敛 / ⚠️ 未收敛     T.C36 = T_g,out − T2_spec（数值）
      S.A95 = 工况2 说明文案

对外接口：
    finalize_state(res)          -> 补齐后的全量单元格字典（新字典，不改原 state）
    build_report(res)            -> 结构化完整设计结果表（dict）
    make_report(case, overrides) -> 一步出报告
    print_report(res)            -> 打印结果表
    to_json(res / report)        -> JSON 字符串（供第 8 步网页使用）
    solve_case(case, overrides)  -> SolveResult（供第 7 步命令行使用）
验证：verify_step6.py（工况1 全量输出与 Excel 逐格对齐）
"""
from __future__ import annotations

import json
import math
from collections import OrderedDict

from config import get_config, get_constants, PARAMS
from engine import feed_forward, T_C8_CASE2_OK as T_C8_CASE2
from iteration import solve
from tables import xl_round

# ---------------------------------------------------------------- 表 / 地址映射
SHEET_OF_PREFIX = OrderedDict([
    ("H", "换热器设计"), ("Q", "工况热量及流量计算"),
    ("S", "总页_输入输出汇总"), ("K", "传热系数计算"),
    ("T", "温度核验页"),
    ("M1", "热负荷温差中间计算"), ("M2", "传热系数中间计算"),
    ("M3", "压降中间计算"), ("M4", "结构强度中间计算"),
])

CASE_NAMES = OrderedDict([
    (1, "工况1：碱液 - 冷却水（单相显热）"),
    (2, "工况2：湿氢气 - 饱和水蒸气冷凝（含不凝气）"),
    (3, "工况3：纯氢气（单相显热）"),
])

# 总页 A95 的两段说明文案（原表 IF(D7=2, 工况2文案, 工况1文案)；工况3 同工况1）
CASE_NOTE_1 = ("工况1（碱液-冷却水）：碱液固定30%，按定性温度自动查碱液物性表；"
               "冷却水流量按热量守恒自动求出；K由热阻串联正式计算")
CASE_NOTE_2 = ("工况2（氢气-饱和水蒸气冷凝，收集不凝汽）：壳程底部设凝液排液口；"
               "折流板缺口向下；折流板缺口20~35%（优先20~25%）；冷凝热=显热+潜热；"
               "壳程含不凝气冷凝用复合换热系数；壳程压降控制5~20kPa。")

# 工况2 的 T.C8 文案由 engine.T_C8_CASE2_OK 单一来源导出（见文件头 import），
# 含冷凝时单相 ε-NTU 反算 T2 判定豁免、直接判合格（第 11 步用户确认）。

# ---------------------------------------------------------------- 4 张中间表定义
# 每行：(C列地址, 项目名, 公式/来源说明, 引用源 state key, 单位, 单位格地址)
# 21 格全部是纯引用，值直接取引用源，不做任何二次计算。
MID_TABLES = OrderedDict([
    ("M1", {
        "sheet": "热负荷温差中间计算", "title": "热负荷与温差中间计算",
        "rows": [
            ("C3", "热流体放热量 Qh", "Qh = Qsen + Qlat（工况2含潜热）", "S.D64", "W", "D3"),
            ("C4", "冷凝水质量 ΔW", "ΔW = Wh·(wv1-wv2)（工况2）", "S.D61", "kg/s", "D4"),
            ("C5", "冷却水流量 Wc", "Wc = Qh/(Cpc·(t2-t1)) 热量守恒", "S.D65", "kg/s", "D5"),
            ("C6", "对数平均温差 ΔTm", "逆流/并流取温差端", "S.D68", "℃", "D6"),
            ("C7", "温差校正系数 FT", "单壳程单管程 = 1", "S.D69", "-", "D7"),
            ("C8", "有效平均温差 ΔT", "ΔT = ΔTm·FT", "S.D70", "℃", "D8"),
        ],
    }),
    ("M2", {
        "sheet": "传热系数中间计算", "title": "传热系数与面积中间计算",
        "rows": [
            ("C3", "管程 αi",
             "管程分段：Re<2300层流Sieder-Tate；2300≤Re<10000过渡Gnielinski"
             "(Petukhov f=(0.79lnRe-1.64)^-2)；Re≥10000湍流Dittus-Boelter(n=0.3/0.4)",
             "K.C13", "W/(m²·K)", "D3"),
            ("C4", "壳程 αo",
             "壳程分段：Re<2300层流Sieder-Tate(de)；2300≤Re<10000过渡"
             "Gnielinski(de)；Re≥10000湍流Kern 0.36Re^0.55Pr^(1/3)",
             "K.C28", "W/(m²·K)", "D4"),
            ("C5", "复合壳程 h_o,total",
             "工况2(大量不凝气+少量蒸汽冷凝): Colburn-Hougen 展开迭代收敛求"
             "界面温度T_i→总包h_o,CH; 工况1: Kern αo",
             "K.C32", "W/(m²·K)", "D5"),
            ("C6", "总传热系数 K",
             "热阻串联 1/K=1/αi+Rfi·do/di+do·ln/(2λw)+Rfo+1/ho",
             "K.C36", "W/(m²·K)", "D6"),
            ("C7", "理论面积 Acalc", "Acalc = Qh/(K·ΔT)", "S.D72", "m²", "D7"),
            ("C8", "实际面积 Ad", "Ad = π·do·L·Nt", "S.D73", "m²", "D8"),
            ("C9", "面积余量 Cf", "Cf = (Ad/Acalc-1)×100%", "S.D74", "%", "D9"),
        ],
    }),
    ("M3", {
        "sheet": "压降中间计算", "title": "管程/壳程压降中间计算",
        "rows": [
            ("C3", "管程摩擦系数 f_i", "Blasius f=0.3164/Re^0.25", "K.C14", "-", "D3"),
            ("C4", "管程压降 ΔPi", "f·(L/di)·ρu²/2·Np+局部", "K.C15", "kPa", "D4"),
            ("C5", "壳程摩擦系数 f_o", "Kern f_o=0.5Re^(-0.36)", "K.C39", "-", "D5"),
            ("C6", "壳程压降 ΔPo", "f_o·(Ds/de)·(Nb+1)·ρu²/2", "K.C41", "kPa", "D6"),
        ],
    }),
    ("M4", {
        "sheet": "结构强度中间计算", "title": "筒体/换热管壁厚、折流板校核",
        "rows": [
            ("C3", "筒体壁厚 δ", "δ = Pc·Di/(2[σ]φ-Pc)+C2，[σ]查材料表", "S.D77", "mm", "D3"),
            ("C4", "换热管壁厚 δt", "δt = Pc·di/(2[σ]-Pc)+裕量，[σ]查材料表", "S.D78", "mm", "D4"),
            ("C5", "折流板最小间距 Bmin", "Bmin = max(Ds/5,50mm)", "S.D79", "m", "D5"),
            ("C6", "折流板间距校核", "B ≥ Bmin", "S.D80", "-", "D6"),
        ],
    }),
])

# 判定格清单（用于 judgements 汇总）
JUDGE_CELLS = OrderedDict([
    ("换热器设计·核验结果", ["H.E42", "H.E43", "H.E44", "H.E45", "H.E46",
                             "H.E47", "H.E48", "H.E49", "H.A49"]),
    ("总页·结果判定", ["S.E74", "S.E75", "S.E76", "S.D80", "S.E80",
                       "S.E89", "S.E91", "S.A92"]),
    ("温度核验页", ["T.C8", "T.C35"]),
])


# ---------------------------------------------------------------- 工具
def _xl_str(v):
    """Excel 用 & 拼接数值时的文本形态（General 格式，整数不带 .0）。"""
    if v is None:
        return ""
    if isinstance(v, str):
        return v
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        if isinstance(v, int) or float(v).is_integer():
            return str(int(v))
        return "%.10g" % v
    return str(v)


def _disp_width(s):
    return sum(2 if ord(ch) > 127 else 1 for ch in str(s))


def _pad(s, w):
    s = str(s)
    return s + " " * max(0, w - _disp_width(s))


def _fmt(v, digits=6):
    if v is None:
        return "-"
    if isinstance(v, str):
        return v
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        if isinstance(v, int) or float(v).is_integer():
            return str(int(v))
        return ("%%.%df" % digits) % v
    return str(v)


def cell_addr(key: str) -> str:
    """'S.D73' -> '总页_输入输出汇总!D73'"""
    pre, addr = key.split(".", 1)
    return "%s!%s" % (SHEET_OF_PREFIX.get(pre, pre), addr)


# ---------------------------------------------------------------- 核心：补齐 state
def finalize_state(res) -> dict:
    """返回补齐 33 个展示/判定格后的全量 state（新字典，绝不改 res.state）。

    补齐内容见模块头注释。所有判定按原 Excel 公式逐字翻译；H.D45/D46 沿用
    第 2 步起按用户要求「修正显示引用」后的值（K.C41 / K.C15）。
    """
    st = dict(res.state)
    cfg, case = res.cfg, res.cfg["case"]

    # ① 传热系数计算 G4（辅助格，纯引用：单管流通面积）
    st["K.G4"] = st["K.C4"] / st["S.D25"] if st["S.D25"] else 0.0

    # ② 4 张中间表 21 格：全部是「=另一张表某格」的纯引用
    for pre, tbl in MID_TABLES.items():
        for addr, _label, _formula, ref, _unit, _uaddr in tbl["rows"]:
            st[pre + "." + addr] = st[ref]

    # ③ 换热器设计：推荐值说明（& 拼接）
    st["H.E18"] = "推荐值:DN" + _xl_str(st.get("H.H18", ""))
    st["H.E19"] = "推荐值:" + _xl_str(st.get("H.H19", 0)) + "mm"
    st["H.E21"] = ("最小值:" + _xl_str(st.get("H.H21", 0)) + "m；"
                   + "最大值:" + _xl_str(st.get("H.J21", 0)) + "m；"
                   + "推荐值:" + _xl_str(st.get("H.L21", 0)) + "m")

    # ③ 三工况分支：H.D43 = ROUND(IF(工况=2, 温度核验页!C16, 温度核验页!C6), 2)
    t_out = st["T.C16"] if case == 2 else st["T.C6"]
    st["H.D43"] = xl_round(t_out, 2)
    st["H.E43"] = "✅ 合格" if st["H.D43"] < st["H.D9"] else "❌ 超限"

    # ③ H.E47 原表含 J21 上限：IF(IF(D47>=0.05,D47,"❌ 超限")<J21,"✅ 合格","❌ 超限")
    #    Excel 中文本 > 数字，故 D47<0.05 时内层的文本分支恒判为 False。
    #    【第 8.5c 步】加 1e-9 容差：D38 理论值恰为 0.05，但 MROUND 取整 +
    #    浮点噪声 ±1e-16 会让严格 >= 把 0.049999999999997 误报「❌ 超限」
    #    （实测 38 组参数中 5 组）。精确值与 Excel 原判定由 cellmeta 两列展示。
    d47 = st["H.D47"]
    tol = get_constants().get("END_GAP_TOL_M", 1e-9)
    inner_ok = isinstance(d47, (int, float)) and d47 >= 0.05 - tol
    st["H.E47"] = ("✅ 合格" if inner_ok and d47 < st["H.J21"] else "❌ 超限")

    # ③ H.A49：COUNTIF(E42:E49,"*❌*")>0（含新增折流板厚度核验 E49）
    e_flags = [st.get("H.E%d" % r, "") for r in range(42, 50)]
    st["H.A49"] = ("❌ 存在不合格项，请调整输入"
                   if any("❌" in str(f) for f in e_flags)
                   else "✅ 核心校核通过")

    # ④ 总页 E 列判定（原表公式）
    ratio = st["S.D73"] / st["S.D72"] - 1 if st["S.D72"] else 0.0
    st["S.E74"] = ("✅ 合格" if 0.05 <= ratio <= 0.25 else "❌ 余量超5~25%")
    st["S.E75"] = ("✅ 合格" if st["K.C15"] <= st["S.D17"] else "❌ 超限")
    st["S.E76"] = ("✅ 合格" if st["K.C41"] <= st["S.D18"] else "❌ 超限")
    st["S.E80"] = ("✅ 合格" if st["S.D27"] >= st["S.D79"] else "❌ B过小")
    if case == 2:
        # 工况2 含冷凝：单相 ε-NTU 反算 T2 不适用，按用户确认豁免、直接判合格
        st["S.E89"] = "✅ 与LMTD一致（工况2含冷凝，ε-NTU 反算 T2 豁免）"
    else:
        st["S.E89"] = ("✅ 与LMTD一致"
                       if abs(st["S.D12"] - (st["S.D88"] / st["S.D81"]
                                            if st["S.D81"] else 0.0) - st["S.D13"]) <= 3
                       else "⚠️ 复核")
    st["S.E91"] = "✅ 合格" if st["S.D91"] <= 10 else "❌ 超10%"
    st["S.A95"] = CASE_NOTE_2 if case == 2 else CASE_NOTE_1

    # ⑤ 温度核验页三工况分支（原表 C8 / C35 / C36）
    if case == 2:
        st["T.C8"] = T_C8_CASE2
        # C35 / C36 由 engine._ring3 在环③收敛轮给出，保持不动
    else:
        st["T.C8"] = ("✅ 合格" if abs(st["S.D89"] - st["S.D13"]) <= 3 else "⚠️ 复核")
        st["T.C35"] = "工况1不适用"
        st["T.C36"] = "-"

    return st


# ---------------------------------------------------------------- 报告结构
def _row(st, key, name, unit="", judge_key=None, source=""):
    return OrderedDict([
        ("key", key), ("cell", cell_addr(key)), ("name", name),
        ("value", st.get(key)), ("unit", unit),
        ("judge", st.get(judge_key) if judge_key else None),
        ("judge_cell", cell_addr(judge_key) if judge_key else None),
        ("source", source),
    ])


def _inputs(cfg):
    rows = []
    for p in PARAMS:
        rows.append(OrderedDict([
            ("key", p.key), ("cell", p.cell), ("name", p.name),
            ("value", cfg.get(p.key)), ("unit", p.unit),
            ("kind", p.kind), ("group", p.group),
            ("rule", p.rule), ("note", p.note),
        ]))
    return rows


def build_report(res) -> "OrderedDict":
    """把收敛结果组织成完整设计结果表（有序 dict，可直接 JSON 序列化）。"""
    st = finalize_state(res)
    cfg, case = res.cfg, res.cfg["case"]
    q = res.ring3

    meta = OrderedDict([
        ("工况", case), ("工况名称", CASE_NAMES.get(case, "未知工况")),
        ("工况说明", st["S.A95"]),
        ("迭代状态", "✅ 收敛" if res.converged else "❌ 未收敛"),
        ("迭代轮数", res.iterations), ("收敛说明", res.reason),
        ("L 初值 (m)", res.L0), ("L 终值 (m)", res.L_final),
        ("Ti 初值 (℃)", res.Ti0), ("Ti 终值 (℃)", res.Ti_final),
        ("最大全表变化", res.max_delta),
        ("环③ 状态", (OrderedDict([
            ("初值 Tg0 (℃)", q.Tg0), ("终值 Tg_out (℃)", q.Tg_final),
            ("迭代轮数", q.iterations),
            ("收敛", q.converged), ("说明", q.reason),
            ("C34 判据", q.C34_final), ("C36 = Tg−T2_spec (℃)", q.C36_final),
        ]) if q is not None else None)),
        ("迭代设置", OrderedDict([
            ("最多次数", res.const["MAX_ITER"]), ("精度", res.const["TOL"]),
            ("L 阻尼", res.const["L_DAMPING"]),
            ("面积余量", res.const["AREA_MARGIN"]),
        ])),
    ])

    # 三、计算结果（换热器设计 D35~D38）
    calc = [
        _row(st, "H.D35", "列管数量", "个", source="总页!D25"),
        _row(st, "H.D36", "换热面积", "m²", source="总页!D73"),
        _row(st, "H.D37", "折流板数量", "个", source="总页!D37"),
        _row(st, "H.D38", "换热管有效长度 L", "m", source="总页!D36"),
    ]

    # 四、核验结果（换热器设计 D42~D48 + E42~E48 + A49）
    ver = [
        _row(st, "H.D42", "换热面积余量", "%", "H.E42", "ROUND(总页!D74,2)"),
        _row(st, "H.D43", "出口温度 T2", "℃", "H.E43",
             "ROUND(IF(工况=2,温度核验页!C16,温度核验页!C6),2)"),
        _row(st, "H.D44", "壁厚", "m", "H.E44", "换热器设计!D19"),
        _row(st, "H.D45", "壳程压降", "kPa", "H.E45",
             "ROUND(传热系数计算!C41,5)【按用户要求修正显示引用】"),
        _row(st, "H.D46", "管程压降", "kPa", "H.E46",
             "ROUND(传热系数计算!C15,5)【按用户要求修正显示引用】"),
        _row(st, "H.D47", "端部距离", "m", "H.E47", "总页!D38（管板至最近板边缘）"),
        _row(st, "H.D48", "折流板中心间距", "m", "H.E48", "总页!D27"),
        _row(st, "H.D49", "折流板厚度", "m", "H.E49", "换热器设计!H26（≥GB/T151 表7-29）"),
    ]

    # 总页结果区 D71~A92
    sum_rows = [
        _row(st, "S.D71", "总传热系数 K", "W/(m²·K)", source="传热系数计算!C36"),
        _row(st, "S.D72", "理论换热面积 Acalc", "m²", source="Qh/(K·ΔT)"),
        _row(st, "S.D73", "设备实际面积 Ad", "m²", source="π·do·L·Nt"),
        _row(st, "S.D74", "面积余量 Cf", "%", "S.E74", "(Ad/Acalc−1)×100%"),
        _row(st, "S.D75", "管程压降 ΔPi", "kPa", "S.E75", "传热系数计算!C15"),
        _row(st, "S.D76", "壳程压降 ΔPo", "kPa", "S.E76", "传热系数计算!C41"),
        _row(st, "S.D77", "筒体计算壁厚 δ", "mm", source="GB150"),
        _row(st, "S.D78", "换热管计算壁厚 δt", "mm", source="GB151"),
        _row(st, "S.D79", "折流板最小间距 B_min", "m", source="max(Ds/5,0.05)"),
        _row(st, "S.D80", "折流板间距校核", "-", "S.E80", "B ≥ B_min"),
        _row(st, "S.D81", "热容量流率 C_h", "W/K", source="m_h·cp_h"),
        _row(st, "S.D82", "热容量流率 C_c", "W/K", source="Wc·Cpc"),
        _row(st, "S.D83", "C_min", "W/K", source="MIN(C_h,C_c)"),
        _row(st, "S.D84", "C_max", "W/K", source="MAX(C_h,C_c)"),
        _row(st, "S.D85", "热容量比 C_r", "-", source="C_min/C_max"),
        _row(st, "S.D86", "传热单元数 NTU", "-", source="K·Ad/C_min"),
        _row(st, "S.D87", "效能 ε", "-", source="逆流/并流 ε-NTU"),
        _row(st, "S.D88", "实际换热量 Q_actual", "W", source="ε·C_min·(T1−t1)"),
        _row(st, "S.D89", "ε-NTU 反算 T2", "℃", "S.E89", "T1−Q_actual/C_h"),
        _row(st, "S.D90", "ε-NTU 反算 t2", "℃", source="t1+Q_actual/C_c"),
        _row(st, "S.D91", "热平衡误差", "%", "S.E91", "|Qh−Wc·Cpc·Δt|/Qh"),
    ]

    # 温度核验页 C3~C36（按工况分支列出全部格）
    temp_rows = [
        _row(st, "T.C3", "传热单元数 NTU", "-", source="总页!D86"),
        _row(st, "T.C4", "效能 ε", "-", source="总页!D87"),
        _row(st, "T.C5", "实际换热量 Q_actual", "W", source="总页!D88"),
        _row(st, "T.C6", "ε-NTU 反算 T2", "℃", source="总页!D89"),
        _row(st, "T.C7", "ε-NTU 反算 t2", "℃", source="总页!D90"),
        _row(st, "T.C8", "单相 ε-NTU 判定", "-", source="|T2−T2_spec|≤3"),
    ]
    temp_ref = [
        _row(st, "T.C11", "冷却水热容流率 C_c", "W/K", source="总页!D82"),
        _row(st, "T.C12", "热侧入口总质量流量 m_mix,in", "kg/s", source="总页!D11"),
        _row(st, "T.C13", "混合气体比热 cp_mix", "J/(kg·K)", source="传热系数计算!C67"),
        _row(st, "T.C14", "热侧入口含水率 w_in", "-", source="总页!D57"),
    ]
    temp_ring3_labels = [
        ("T.C15", "氢气质量流量 m_H2", "kg/s"),
        ("T.C16", "【迭代】热侧气相出口温度 T_g,out", "℃"),
        ("T.C17", "出口饱和水蒸气分压 P_v,out", "Pa"),
        ("T.C18", "出口水蒸气摩尔分数 y_v,out", "-"),
        ("T.C19", "出口质量含水率 w_out", "-"),
        ("T.C20", "出口水蒸气质量流量 m_steam,out", "kg/s"),
        ("T.C21", "入口水蒸气质量流量 m_steam,in", "kg/s"),
        ("T.C22", "冷凝质量流量 m_cond", "kg/s"),
        ("T.C23", "冷凝有效相变焓 ΔH_eff", "J/kg"),
        ("T.C24", "总热负荷 Q_total", "W"),
        ("T.C25", "等效热侧热容流率 C_h,eff", "W/K"),
        ("T.C26", "C_min", "W/K"),
        ("T.C27", "C_max", "W/K"),
        ("T.C28", "C_r", "-"),
        ("T.C29", "总传热系数 U(=K)", "W/(m²·K)"),
        ("T.C30", "实际换热面积 A", "m²"),
        ("T.C31", "NTU", "-"),
        ("T.C32", "效能 ε（逆/并流）", "-"),
        ("T.C33", "预测热负荷 Q_pred", "W"),
        ("T.C34", "收敛判据 |Q−Q_pred|/Q", "-"),
        ("T.C35", "迭代状态", "-"),
        ("T.C36", "校核：预测 T_g,out − 工艺 T2_spec", "℃"),
    ]
    temp_ring3 = [_row(st, k, n, u) for k, n, u in temp_ring3_labels]

    # 4 张中间表
    mids = OrderedDict()
    for pre, tbl in MID_TABLES.items():
        rows = []
        for addr, label, formula, ref, unit, uaddr in tbl["rows"]:
            rows.append(OrderedDict([
                ("key", pre + "." + addr),
                ("cell", tbl["sheet"] + "!" + addr),
                ("name", label), ("value", st[pre + "." + addr]),
                ("unit", unit), ("unit_cell", tbl["sheet"] + "!" + uaddr),
                ("formula", formula), ("ref", cell_addr(ref)),
            ]))
        mids[pre] = OrderedDict([
            ("sheet", tbl["sheet"]), ("title", tbl["title"]), ("rows", rows),
        ])

    # 判定汇总
    judge_rows, n_ok, n_bad = [], 0, 0
    for group, keys in JUDGE_CELLS.items():
        for k in keys:
            v = st.get(k)
            if v is None:
                continue
            txt = str(v)
            bad = "❌" in txt
            n_bad += bad
            n_ok += (not bad and "✅" in txt)
            judge_rows.append(OrderedDict([
                ("group", group), ("key", k), ("cell", cell_addr(k)),
                ("value", v), ("pass", not bad),
            ]))
    judgements = OrderedDict([
        ("明细", judge_rows),
        ("✅ 通过数", n_ok), ("❌ 不合格数", n_bad),
        ("换热器设计总判定", st["H.A49"]),
        ("总页核心校核", st["S.A92"]),
        ("温度核验页状态", st["T.C35"]),
        ("总体结论", ("❌ 存在不合格项，请调整输入" if n_bad
                      else "✅ 核心校核通过")),
    ])

    report = OrderedDict([
        ("meta", meta),
        ("inputs", _inputs(cfg)),
        ("calculation_results", calc),
        ("verification", ver),
        ("verification_overall", st["H.A49"]),
        ("summary_results", sum_rows),
        ("summary_overall", st["S.A92"]),
        ("temperature_check", OrderedDict([
            ("单相 ε-NTU 块", temp_rows),
            ("工况2 输入引用", temp_ref),
            ("等效有效热容流率迭代块（仅工况2）", temp_ring3),
        ])),
        ("intermediate_tables", mids),
        ("judgements", judgements),
        ("recommendations", OrderedDict([
            ("推荐壳径", st.get("H.E18")),
            ("推荐筒体壁厚", st.get("H.E19")),
            ("折流板间距参考", st.get("H.E21")),
        ])),
        ("state", st),
    ])
    return report


# ---------------------------------------------------------------- 便捷入口 / 输出
def solve_case(case: int = 1, overrides: dict | None = None, const=None):
    """一步求解（供第 7 步命令行使用）。"""
    ov = dict(overrides or {})
    ov["case"] = case
    return solve(get_config(ov), const or get_constants())


def make_report(case: int = 1, overrides: dict | None = None, const=None):
    """一步出报告（供第 8 步网页使用）。"""
    return build_report(solve_case(case, overrides, const))


def to_json(obj, indent=2) -> str:
    """res(SolveResult) 或 report(dict) → JSON 字符串（中文不转义）。"""
    rep = obj if isinstance(obj, dict) else build_report(obj)
    return json.dumps(rep, ensure_ascii=False, indent=indent, default=str)


def _print_section(title, rows, value_title="数值"):
    print()
    print("  【%s】" % title)
    print("  " + _pad("项目", 30) + _pad(value_title, 22)
          + _pad("单位", 12) + _pad("判定", 20) + "单元格")
    print("  " + "-" * 100)
    for r in rows:
        v = r.get("value")
        jd = r.get("judge")
        print("  " + _pad(r["name"], 30) + _pad(_fmt(v), 22)
              + _pad(r.get("unit", ""), 12)
              + _pad(_fmt(jd) if jd is not None else "", 20)
              + r["cell"])


def print_report(res) -> None:
    """打印完整设计结果表（人类可读）。"""
    rep = build_report(res)
    m = rep["meta"]
    print("=" * 104)
    print("换热器设计自动计算表 V4 · 完整设计结果表（第 6 步 · 纯 Python 复刻）")
    print("=" * 104)
    print("  工况      : %s" % m["工况名称"])
    print("  迭代状态  : %s（%d 轮）  %s" % (m["迭代状态"], m["迭代轮数"], m["收敛说明"]))
    print("  管长 L    : %.6f m（初值 %.6f m = 3×壳体内径）"
          % (m["L 终值 (m)"], m["L 初值 (m)"]))
    if m["工况"] == 2:
        print("  界面温度  : %.6f ℃（初值 %.6f ℃ = 壳程定性温度）"
              % (m["Ti 终值 (℃)"], m["Ti 初值 (℃)"]))
        q = m["环③ 状态"]
        if q:
            print("  气相出口  : %.6f ℃（初值 %.1f ℃，%d 轮%s）"
                  % (q["终值 Tg_out (℃)"], q["初值 Tg0 (℃)"], q["迭代轮数"],
                     "，✅ 收敛" if q["收敛"] else "，❌ 未收敛"))
            print("  环③ 判据  : C34=%.3g ≤0.001；C36=%.4f ℃（<0 面积富余）"
                  % (q["C34 判据"], q["C36 = Tg−T2_spec (℃)"]))

    _print_section("三、计算结果", rep["calculation_results"])
    _print_section("四、核验结果", rep["verification"])
    print("  " + "-" * 100)
    print("  总判定    : %s" % rep["verification_overall"])
    _print_section("总页 · 输入输出汇总结果区", rep["summary_results"])
    print("  " + "-" * 100)
    print("  核心校核  : %s" % rep["summary_overall"])

    tc = rep["temperature_check"]
    _print_section("温度核验页 · 单相 ε-NTU 块", tc["单相 ε-NTU 块"])
    if m["工况"] == 2:
        _print_section("温度核验页 · 工况2 等效有效热容流率迭代块",
                       tc["等效有效热容流率迭代块（仅工况2）"])

    for pre, tbl in rep["intermediate_tables"].items():
        _print_section("中间表 · " + tbl["title"], tbl["rows"])

    print()
    print("  【推荐值（仅展示，不参与计算）】")
    for k, v in rep["recommendations"].items():
        print("    %-16s %s" % (k, v))

    j = rep["judgements"]
    print()
    print("  【判定汇总】 ✅ 通过 %d 项 / ❌ 不合格 %d 项" % (j["✅ 通过数"], j["❌ 不合格数"]))
    print("    换热器设计总判定 : %s" % j["换热器设计总判定"])
    print("    总页核心校核     : %s" % j["总页核心校核"])
    print("    温度核验页状态   : %s" % j["温度核验页状态"])
    print("    总体结论         : %s" % j["总体结论"])
    print("=" * 104)


if __name__ == "__main__":
    import sys
    case = 1
    as_json = "--json" in sys.argv
    for a in sys.argv[1:]:
        if a.isdigit() and int(a) in (1, 2, 3):
            case = int(a)
    r = solve_case(case)
    if as_json:
        print(to_json(r))
    else:
        print_report(r)
