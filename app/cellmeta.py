# -*- coding: utf-8 -*-
"""
全量单元格元数据（第 8 步网页排查视图的数据底座）
==================================================
从 step2_spec.json 为每一格提取：
    中文标签 / 单位 / 公式说明 / Excel 公式原文 / Excel 缓存值（工况1）
再用 state 的实算值补上：Python 值 / 偏差 Δ / 是否一致。

排查视图因此能逐格回答三个问题：
    这一格是什么（标签+单位+说明）？
    原 Excel 怎么算的（公式原文）？
    Python 与 Excel 差多少（缓存值 + Δ + ✅/❌）？

列布局（原表两类版式）：
    H 换热器设计 / Q 工况热量及流量计算 / S 总页：
        A=序号  B=参数名  C=单位  D=数值  E=来源/说明
    K 传热系数计算 / T 温度核验页 / M1~M4 四张中间表：
        A=项目名  B=公式/说明  C=数值  D=单位  E=备注
"""
from __future__ import annotations

import json
import math
import os
from collections import OrderedDict

from results import SHEET_OF_PREFIX

_DIR = os.path.dirname(os.path.abspath(__file__))
SPEC = os.path.join(_DIR, "step2_spec.json")
PREFIX_OF_SHEET = {v: k for k, v in SHEET_OF_PREFIX.items()}

# (标签列, 单位列, 说明列)
COL_LAYOUT = {
    "换热器设计": ("B", "C", "E"),
    "工况热量及流量计算": ("B", "C", "E"),
    "总页_输入输出汇总": ("B", "C", "E"),
    "传热系数计算": ("A", "D", "B"),
    "温度核验页": ("A", "D", "B"),
    "热负荷温差中间计算": ("A", "D", "B"),
    "传热系数中间计算": ("A", "D", "B"),
    "压降中间计算": ("A", "D", "B"),
    "结构强度中间计算": ("A", "D", "B"),
}

HEADER_WORDS = {
    "序号", "参数", "项目", "项目名称", "数值", "单位", "备注",
    "公式 / 说明", "公式 / 来源", "来源 / 说明", "公式/说明", "-", "",
}

# 同行没有标签文字时的兜底（主要是 A 列的判定/说明公式格）
SPECIAL_LABELS = {
    "H.D4": "电解槽废热（空=自动计算）",
    "H.D32": "管程数（1 单管程 / 2 双管程）",
    "H.D47": "端部距离（管板至最近板边缘）",
    "H.E47": "端部距离核验",
    "H.D48": "折流板中心间距 B",
    "H.D49": "折流板厚度 tb",
    "H.E49": "折流板厚度核验",
    "H.H26": "折流板厚度 tb（实际值）",
    "H.H27": "管束中心排布（1有管/2空洞）",
    "H.A49": "核验结果总判定",
    "S.A92": "核心校核（总页）",
    "S.A95": "工况说明（工艺提示）",
    "H.E18": "推荐壳径（说明）",
    "H.E19": "推荐筒体壁厚（说明）",
    "H.E21": "折流板间距参考（说明）",
    "H.H25": "国标边缘距离下限 H25",
    "H.H26": "折流板厚度 tb（实际值）",
    "H.H27": "管束中心排布（1 中心有管 / 2 中心空洞）",
    "H.D49": "折流板厚度 tb",
    "H.E49": "折流板厚度核验（≥GB/T151 表7-29）",
    "K.G4": "单管流通面积（辅助格）",
}

# 与 Excel 缓存值不同属预期行为的格：显示引用修正 + 端部距离口径变更
EXPECTED_FIX = {
    "H.D45": "壳程压降 → 改引用 C41（原表误引 C15）",
    "H.D46": "管程压降 → 改引用 C15（原表误引 C41）",
    "H.D47": "端部距离 → 管板至最近板边缘净距 g=[L−(Nb−1)B−tb]/2（扣一个板厚）",
    "S.D38": "端部距离 → 管板至最近板边缘净距 g=[L−(Nb−1)B−tb]/2（扣一个板厚）",
}


def _split_addr(addr):
    return ("".join(ch for ch in addr if ch.isalpha()),
            int("".join(ch for ch in addr if ch.isdigit())))


def _text(cell):
    """取可作为展示文本的值；公式格 / 数字 / 空 均返回空串。"""
    if not cell or cell.get("f"):
        return ""
    v = cell.get("v")
    if v is None:
        return ""
    s = str(v).strip()
    if s in HEADER_WORDS or s.isdigit():
        return ""
    return s


def json_safe(obj):
    """把非有限浮点（首轮 max_delta_state=inf 等）转成 null，保证严格合法 JSON。

    Python 的 json.dumps 默认允许 NaN/Infinity，但浏览器 JSON.parse 会直接抛
    SyntaxError。网页与命令行输出统一先过这一层，避免前端整页渲染失败。
    """
    if isinstance(obj, float) and not math.isfinite(obj):
        return None
    if isinstance(obj, dict):
        return OrderedDict((k, json_safe(v)) for k, v in obj.items())
    if isinstance(obj, (list, tuple)):
        return [json_safe(v) for v in obj]
    return obj


def build_cell_meta(spec_path: str = SPEC) -> "OrderedDict[str, dict]":
    """返回 {带前缀地址: 静态元数据}，覆盖 spec 中所有 9 张表的单元格。"""
    with open(spec_path, encoding="utf-8") as f:
        spec = json.load(f)

    meta = OrderedDict()
    for sheet, cells in spec.items():
        pre = PREFIX_OF_SHEET[sheet]
        label_col, unit_col, note_col = COL_LAYOUT[sheet]
        by_addr = {c["a"]: c for c in cells}
        rowmap = {}
        for c in cells:
            col, row = _split_addr(c["a"])
            rowmap.setdefault(row, {})[col] = c

        for addr, c in by_addr.items():
            _col, row = _split_addr(addr)
            rm = rowmap.get(row, {})
            label = _text(rm.get(label_col))
            unit = _text(rm.get(unit_col))
            note = _text(rm.get(note_col))
            formula = str(c["v"]) if c.get("f") else ""
            cached = c.get("c")

            key = pre + "." + addr
            fix = EXPECTED_FIX.get(key, "")
            if fix and fix not in note:
                note = (note + " ｜ " if note else "") + "【已按用户要求修正】" + fix
            meta[key] = OrderedDict([
                ("key", key),
                ("sheet", sheet),
                ("addr", addr),
                ("cell", sheet + "!" + addr),
                ("label", label or SPECIAL_LABELS.get(key, "") or addr),
                ("unit", unit),
                ("note", note),
                ("formula", formula),
                ("has_formula", bool(c.get("f"))),
                ("excel_cached", cached),
                ("excel_kind", ("num" if isinstance(cached, (int, float))
                                and not isinstance(cached, bool)
                                else ("text" if isinstance(cached, str) else "none"))),
                ("expected_fix", fix),
            ])

    # H.D4 在原表是真空单元格，spec 未导出；补一条，保证 state 268 格全覆盖
    if "H.D4" not in meta:
        meta["H.D4"] = OrderedDict([
            ("key", "H.D4"), ("sheet", "换热器设计"), ("addr", "D4"),
            ("cell", "换热器设计!D4"),
            ("label", SPECIAL_LABELS["H.D4"]), ("unit", "W"),
            ("note", "若为空则按产量自动推算（原表此路不乘 1.1）"),
            ("formula", ""), ("has_formula", False),
            ("excel_cached", None), ("excel_kind", "none"),
            ("expected_fix", ""),
        ])
    # H.D32 为新增管程数参数，原表无此格，无缓存基准，保证 state 268 格全覆盖
    if "H.D32" not in meta:
        meta["H.D32"] = OrderedDict([
            ("key", "H.D32"), ("sheet", "换热器设计"), ("addr", "D32"),
            ("cell", "换热器设计!D32"),
            ("label", SPECIAL_LABELS["H.D32"]), ("unit", "-"),
            ("note", "半自动输入：1=单管程（默认）；2=双管程（原表无此格）"),
            ("formula", ""), ("has_formula", False),
            ("excel_cached", None), ("excel_kind", "none"),
            ("expected_fix", ""),
        ])
    # 新口径新增格：折流板厚度实际值/核验、管束中心排布，原表无这些格
    for _addr, _unit, _note in (
        ("H.H26", "m", "折流板厚度 tb 实际值（半自动按 DN 分档推荐）"),
        ("H.H27", "-", "管束中心排布：1=中心有管（默认格点法）；2=中心空洞"),
        ("H.D49", "m", "折流板厚度 tb（实际值）"),
        ("H.E49", "-", "折流板厚度核验：≥ GB/T 151 表 7-29 最小名义厚度"),
    ):
        if _addr not in meta:
            meta[_addr] = OrderedDict([
                ("key", _addr), ("sheet", "换热器设计"), ("addr", _addr.split(".")[1]),
                ("cell", "换热器设计!" + _addr.split(".")[1]),
                ("label", SPECIAL_LABELS[_addr]), ("unit", _unit),
                ("note", _note + "（原表无此格）"),
                ("formula", ""), ("has_formula", False),
                ("excel_cached", None), ("excel_kind", "none"),
                ("expected_fix", ""),
            ])
    # 标签随新口径更新（端部距离 / 中心间距）
    for _k, _label in (("H.D47", "端部距离（管板至最近板边缘）"),
                       ("H.E47", "端部距离核验"),
                       ("H.D48", "折流板中心间距 B")):
        if _k in meta:
            meta[_k]["label"] = _label
    return meta


def _delta(value, cached, kind):
    """返回 (Δ, 是否一致, 对照说明)。无基准 / 类型不同返回 (None, None, 说明)。"""
    if kind == "none":
        return None, None, "原表为空单元格，无缓存基准"
    if isinstance(cached, (int, float)) and not isinstance(cached, bool):
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            return None, False, "Python 非数值 / Excel 为数值"
        d = float(value) - float(cached)
        ok = abs(d) <= max(1e-9, abs(float(cached)) * 1e-9)
        return d, ok, ""
    # 文本
    if value is None:
        v = ""
    else:
        v = str(value)
    return None, (v == str(cached)), ""


def _extra_cols(key, value, st):
    """返回 (高精度值, Excel 原判定)，供排查表新增两列使用。

    只对浮点敏感格填内容，其余留空，不挤占 268 行的视觉宽度：
      * H.D47 / S.D38：端部间距理论值恰为 0.05，2 位小数显示看不出 ±1e-16 抖动
      * H.E47：展示「不加容差」的 Excel 严格判定，与 Python 修正后的判定并列
    """
    exact = ""
    if key in ("H.D47", "S.D38") and isinstance(value, (int, float)) \
            and not isinstance(value, bool):
        exact = "%.17g" % float(value)
    raw = ""
    if key == "H.E47":
        d47, j21 = st.get("H.D47"), st.get("H.J21")
        if isinstance(d47, (int, float)) and isinstance(j21, (int, float)):
            raw = "✅ 合格" if (d47 >= 0.05 and d47 < j21) else "❌ 超限"
    return exact, raw


def cell_rows(st: dict, meta: dict | None = None, case: int = 1) -> list:
    """按 state 顺序，把静态元数据与实算值合并成排查表行。"""
    meta = meta if meta is not None else build_cell_meta()
    rows = []
    for key, value in st.items():
        # 调试辅助格（如 AUX.C13_* 固定端点插值中间量）仅供排查内核，
        # 不属于原 Excel 单元格体系，不进逐格排查表、不计入 state 格数。
        if isinstance(key, str) and key.startswith("AUX."):
            continue
        m = meta.get(key)
        if m is None:
            pre, addr = key.split(".", 1)
            m = OrderedDict([
                ("key", key), ("sheet", SHEET_OF_PREFIX.get(pre, pre)),
                ("addr", addr), ("cell", key), ("label", addr),
                ("unit", ""), ("note", ""), ("formula", ""),
                ("has_formula", False), ("excel_cached", None),
                ("excel_kind", "none"), ("expected_fix", ""),
            ])
        d, ok, why = _delta(value, m["excel_cached"], m["excel_kind"])
        r = OrderedDict(m)
        r["value"] = value
        r["delta"] = d
        r["match"] = ok                     # True / False / None(无基准)
        r["reason"] = why
        r["case"] = case
        r["exact_value"], r["excel_raw_judge"] = _extra_cols(key, value, st)
        rows.append(r)
    return rows


def cell_stats(rows: list) -> "OrderedDict":
    """排查表统计：总数 / 一致 / 不一致 / 无基准 / 预期修正。"""
    n = len(rows)
    ok = sum(1 for r in rows if r["match"] is True)
    bad = sum(1 for r in rows if r["match"] is False
              and not r["expected_fix"])
    nobase = sum(1 for r in rows if r["match"] is None)
    fix = sum(1 for r in rows if r["expected_fix"])
    formula = sum(1 for r in rows if r["has_formula"])
    return OrderedDict([
        ("总数", n), ("✅ 与 Excel 一致", ok), ("❌ 不一致", bad),
        ("无缓存基准", nobase), ("预期修正", fix), ("含公式格", formula),
    ])


def to_csv(rows: list) -> str:
    """排查表导出 CSV（含 BOM，Excel 直接打开不乱码）。"""
    import csv
    import io
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["工作表", "地址", "项目", "单位", "Python 值",
                "Excel 缓存值", "偏差 Δ", "判定", "公式原文", "说明",
                "高精度值", "Excel 原判定"])
    for r in rows:
        flag = ("预期修正" if r["expected_fix"] else
                ("✅ 一致" if r["match"] is True else
                 ("❌ 不一致" if r["match"] is False else "无基准")))
        w.writerow([r["sheet"], r["addr"], r["label"], r["unit"],
                    "" if r["value"] is None else r["value"],
                    "" if r["excel_cached"] is None else r["excel_cached"],
                    "" if r["delta"] is None else r["delta"],
                    flag, r["formula"], r["note"],
                    r.get("exact_value", ""), r.get("excel_raw_judge", "")])
    return "\ufeff" + buf.getvalue()


if __name__ == "__main__":
    from config import get_config, get_constants
    from iteration import solve
    from results import finalize_state
    st = finalize_state(solve(get_config({"case": 1}), get_constants()))
    rows = cell_rows(st, case=1)
    print("单元格元数据 %d 条；state %d 格" % (len(build_cell_meta()), len(rows)))
    print("统计：", dict(cell_stats(rows)))
    print("\n前 8 行示例：")
    for r in rows[:8]:
        print("  %-10s %-24s %-18s Excel=%-18s %s"
              % (r["key"], r["label"][:22], str(r["value"])[:16],
                 str(r["excel_cached"])[:16],
                 "✅" if r["match"] else ("—" if r["match"] is None else "❌")))
