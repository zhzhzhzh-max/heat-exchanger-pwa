# -*- coding: utf-8 -*-
"""
查找表数据与 Excel 函数等价实现
================================
数据来源：换热器设计自动计算表V4.xlsx 的 9 张查找表（已从原表逐格导出）。
本模块不依赖 openpyxl / 原 xlsx 文件，纯 Python。
"""
import json
import math
import bisect
import os

_DIR = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(_DIR, "tables.json"), "r", encoding="utf-8") as _f:
    TABLES = json.load(_f)


# ---------------------------------------------------------------- Excel 函数等价
def xl_round(x, n=0):
    """Excel ROUND：四舍五入（远离零），非 Python 的银行家舍入"""
    if x is None:
        return 0.0
    f = 10 ** n
    return math.floor(abs(x) * f + 0.5) / f * (1 if x >= 0 else -1)


def mround(x, m):
    """Excel MROUND(x, m)：取最接近 m 倍数的值（此处 x 均为正）"""
    return math.floor(x / m + 0.5) * m


def ceiling(x, m):
    """Excel CEILING(x, m)：向上取到 m 的倍数"""
    return math.ceil(x / m) * m


def roundup(x, n=0):
    """Excel ROUNDUP：向远离零方向取整"""
    f = 10 ** n
    return math.ceil(x * f) / f if x >= 0 else -math.ceil(-x * f) / f


def median3(a, b, c):
    """Excel MEDIAN(三数)：取中位数（C50 用它把界面温度夹在上下限之间）"""
    return sorted([a, b, c])[1]


def safe_div(a, b, default=0.0):
    return a / b if b not in (0, None) and b != 0 else default


def antoine(T):
    """Antoine 饱和水蒸气压 [Pa]，T [℃]（原表 3 处均用此式）"""
    return 10 ** (8.07131 - 1730.63 / (233.426 + T)) * 133.322


# ---------------------------------------------------------------- 查找表工具
def _rows(name):
    return TABLES[name]


def vlookup(name, key, col, default=0.0):
    """Excel VLOOKUP(精确匹配)：按首列查第 col 列（1-based）"""
    for r in _rows(name):
        if r and r[0] is not None and r[0] == key:
            v = r[col - 1]
            return v if isinstance(v, (int, float)) else default
    return default


def index_match(name, T, col, row_end, row_start=3):
    """
    Excel INDEX(表!$A$3:$G$N, MATCH(T, $A$3:$A$N, 1), col)
    近似匹配取 <= T 的那一行（不插值）。用于 D62 内的冷却水比热。
    """
    data = [r for r in _rows(name)[row_start - 1: row_end]
            if r and isinstance(r[0], (int, float))]
    if not data:
        return 0.0
    temps = [r[0] for r in data]
    k = bisect.bisect_right(temps, T) - 1
    k = max(0, min(k, len(data) - 1))
    return data[k][col - 1]


def interp(name, T, col, row_end, row_start=3):
    """
    复刻原表所有物性插值公式：
      IF(OR(T<表!A3, T>表!A_N), "",
         INDEX(表!A3:G_N, MATCH(T,表!A3:A_N,1), col)
         + (T - INDEX(A3:A_N,k)) / (INDEX(A3:A_N,k+1) - INDEX(A3:A_N,k))
           * (INDEX(A3:G_N,k+1,col) - INDEX(A3:G_N,k,col)))
    即：MATCH 近似匹配找下界 k，再在 k 与 k+1 之间线性插值。
    row_end 按各公式实际引用的末行传入（77 / 88 / 178 三种）。
    """
    data = [r for r in _rows(name)[row_start - 1: row_end]
            if r and isinstance(r[0], (int, float))]
    if not data:
        return 0.0
    temps = [r[0] for r in data]
    # Excel 的越界判断用表内 A3 / A_row_end 的实际温度
    if T < temps[0] or T > data[-1][0]:
        return 0.0          # 原表返回 ""，语义即"不适用"；复刻为 0 并另给警告
    k = bisect.bisect_right(temps, T) - 1
    k = max(0, k)
    if k >= len(data) - 1:  # 恰好落在末行：原表 INDEX(k+1) 会 #REF!，此处稳健取末值
        return data[-1][col - 1]
    t1, t2 = temps[k], temps[k + 1]
    v1, v2 = data[k][col - 1], data[k + 1][col - 1]
    if t2 == t1:
        return v1
    return v1 + (T - t1) / (t2 - t1) * (v2 - v1)


def lookup_shell_recommend(production, case):
    """
    复刻 换热器设计!H18 数组公式：
      LOOKUP(1, 0/((产量档<=D3)*(工况=D5)), 推荐壳径!B2:B28)
    返回"不超过产量的最大档位且工况匹配"的最后一个 DN。
    """
    best = ""
    for r in _rows("推荐壳径")[1:]:     # 跳过表头
        s = r[0]
        if not s or "+" not in str(s):
            continue
        a, b = str(s).split("+", 1)
        try:
            q, c = float(a), float(b)
        except ValueError:
            continue
        if q <= production and c == case:
            best = r[1]
    return best


# ---------------------------------------------------------------- 半自动推荐值
# 壳体标准公称直径（管路表格 A4:A19）。推荐壳径表可能给出非标准值（如 550），
# 按用户要求「向上取标准 DN」映射，保证 VLOOKUP 能查到壳体内径。
STD_SHELL_DN = (100, 125, 150, 200, 250, 300, 350, 400, 450, 500,
                600, 700, 800, 900, 1000, 1200)


def recommend_shell_dn(production, case):
    """换热器设计!H18 推荐壳径 → 向上取到标准 DN。

    原表 H18 数组公式：LOOKUP(1, 0/((档位产量<=产量)*(工况=工况)), 推荐壳径!B2:B28)
    即「不超过产量的最大档位且工况匹配」的最后一个 DN；本函数再按 STD_SHELL_DN
    向上归一（产量 1000/工况1 → 550 → 600）。
    """
    v = lookup_shell_recommend(production, case)
    if v in ("", None):
        return 150
    try:
        v = float(v)
    except (TypeError, ValueError):
        return 150
    for d in STD_SHELL_DN:
        if d >= v:
            return d
    return STD_SHELL_DN[-1]


def recommend_shell_wall(shell_dn, p_total, material, weld_eff,
                         corrosion_allow, init_wall=0.005):
    """换热器设计!H19 推荐壁厚 [m] = ROUND(总页!D77, 0)/1000。

    总页 D77 = CEILING(MAX(2, (P+0.4)*D22*1000/(2*σ*φ-(P+0.4))) + C2, 2)
    其中 D22 = VLOOKUP(DN,管路表格,2) - 2*壁厚，与待求壁厚互为依赖，
    故用不动点迭代（CEILING 取到 2 mm 台阶，2~3 轮即收敛）。
    """
    sig = material_stress(material)
    pc = p_total + 0.4
    denom = 2 * sig * weld_eff - pc
    base_inner = vlookup("管路表格", shell_dn, 2)
    wall = float(init_wall)
    for _ in range(30):
        d22 = base_inner - 2 * wall
        term = (pc * d22 * 1000 / denom) if denom > 0 else 0.0
        raw_mm = ceiling(max(2.0, term) + corrosion_allow, 2)
        new_wall = xl_round(raw_mm, 0) / 1000.0
        if abs(new_wall - wall) < 1e-12:
            wall = new_wall
            break
        wall = new_wall
    return wall


def recommend_baffle_pitch(shell_dn, shell_wall):
    """换热器设计!L21 推荐折流板间距 [m] = 0.5 * 总页!D22（壳体内径）。"""
    return 0.5 * (vlookup("管路表格", shell_dn, 2) - 2 * shell_wall)


def tube_count_lookup(shell_dn, tube_dn, arrangement):
    """【历史/对照】旧查表法：INDEX(最大列管数量, MATCH, MATCH)。
    现产品默认改走 tube_count() 格点程序计算；此函数保留供回归对比。
    """
    tube_label = {10: "14管", 15: "18管", 20: "25管"}.get(tube_dn, "18管")
    label = tube_label + "-" + ("三角" if arrangement == 1 else "正方")
    hdr = _rows("最大列管数量")[0]
    try:
        ci = hdr.index(label)
    except ValueError:
        return 0
    for r in _rows("最大列管数量")[1:]:
        if r and r[0] == shell_dn:
            return r[ci]
    return 0


def tube_count(Di, d_out, pt, b3, mode, passes=1, lane_extra=0.0):
    """【第 4 步·程序布管】按格点法计算最大列管数（用户 2026-12-04 文档3）。

    全部长度单位统一为 mm：
      Di       壳体内径
      d_out    换热管外径
      pt       正常管心距
      b3       最外层管外缘至壳体内壁距离（= 边缘距离 edge_distance）
      mode     1=正三角形，2=正方形
      passes   1=单管程，2=双管程（默认 1）
      lane_extra 双管程隔板槽额外管心距（默认 0）
    返回满足 sqrt(x²+y²)<=R 且（单程 或 |x|>=half_lane）的管心格点总数。
      R = (Di - 2*b3 - d_out)/2
      half_lane = (pt + lane_extra)/2 （双管程），否则 0
    正方形格点 x=i*pt, y=j*pt；正三角 x=i*pt+dx, y=j*pt*sqrt(3)/2，
      dx=0(j 偶) 或 pt/2(j 奇)。
    """
    if pt <= 0 or Di <= 0:
        return 0
    R = (Di - 2 * b3 - d_out) / 2
    if R <= 0:
        return 0
    half_lane = (pt + lane_extra) / 2 if passes == 2 else 0.0
    n = int(math.ceil(R / pt)) + 1
    count = 0
    for j in range(-n, n + 1):
        y = j * pt * (math.sqrt(3) / 2 if mode == 1 else 1.0)
        dx = (pt / 2 if (mode == 1 and j % 2 != 0) else 0.0)
        for i in range(-n - 1, n + 2):
            x = i * pt + dx
            if x * x + y * y <= R * R + 1e-9 and abs(x) >= half_lane - 1e-9:
                count += 1
    return count


def tie_rod_count(shell_dn, tube_dn):
    """复刻 总页!D39：拉杆数量表，列名 "10mm"/"12mm"/"16mm"。
    换热管 DN10/15/20 分别对应拉杆直径 10/12/16 mm（用户最新口径）。
    """
    label = {10: "10mm", 15: "12mm", 20: "16mm"}.get(tube_dn, "12mm")
    hdr = _rows("拉杆数量")[0]
    try:
        ci = hdr.index(label)
    except ValueError:
        return 0
    for r in _rows("拉杆数量")[1:]:
        if r and r[0] == shell_dn:
            return r[ci]
    return 0


def material_stress(mat):
    """通用材料物性表 B3(304)=137 / B4(316L)=120 许用应力 MPa"""
    return 137.0 if mat == 1 else 120.0


def material_lambda(mat):
    """通用材料物性表 D3(304)=16.2 / D4(316L)=16.3 导热 W/(m·K)"""
    return 16.2 if mat == 1 else 16.3


def material_E(mat):
    """管材弹性模量 E（MPa），GB/T 151 附录C 固有频率计算用。
    304 / 316L 常温下均取 1.93e5 MPa（工程常用值）。"""
    return 1.93e5 if mat in (1, 2) else 1.93e5


def material_rho(mat):
    """管材密度 ρs（kg/m³），GB/T 151 附录C 单位管长质量计算用。
    304=7930 / 316L=7980。"""
    return 7930.0 if mat == 1 else 7980.0
