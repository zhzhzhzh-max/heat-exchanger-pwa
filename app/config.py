# -*- coding: utf-8 -*-
"""
换热器设计计算表 V4 · 第 1 步：输入参数字典
============================================
本文件是整本 Excel「换热器设计自动计算表V4.xlsx」的**唯一输入入口**。
每个参数都标注了它在原 Excel 中的单元格地址，便于逐格核对。

用法：
    from config import get_config, excel_config, derive_defaults, print_params, validate
    cfg = get_config()                    # 半自动默认值（推荐值口径，第 8.5c 步起）
    cfg = excel_config()                  # Excel 原表当前值（对齐基准，验收脚本用）
    cfg = get_config({"case": 2})         # 覆盖任意参数
    cfg = get_config({"shell_dn": 150})   # 半自动项也可手动覆盖
    derive_defaults({"production": 2000})  # 只算半自动项默认值（前端快速随动）
    derive_defaults({"shell_dn": 800},     # 【第 9b 步】手动锁 DN 作锚点，
                    locked=["shell_dn"])    # 壁厚 / B 的推荐值按 800 重算
    print_params(cfg)                     # 打印参数清单
    validate(cfg)                         # 返回告警列表，非法 choices 直接报错

参数分四类（共 32 项）：
    A 类 = 手动输入 11 项：第 1 表黄色手动输入区，用户日常要改的
    B 类 = 固定常量 2 项：原表硬编码在单元格里的固定值（不在输入区）
    C 类 = 半自动输入 18 项：默认值由公式 / 推荐值算出，允许手动覆盖，
          通常不必改。用 derive 字段表达「默认公式」（含新增管程数 passes）。
    R 类 = 引用联动 1 项：总页 D31 腐蚀裕量，跟随 D28。

【第 8.5c 步改造：半自动默认值 = 推荐值】（用户 2026 决策）
  原表 E18/E19/E21 只是把推荐值「显示」在旁边，D18/D19/D21 仍是手工输入；
  现按用户要求让推荐值真正驱动输入，并随产量快速联动：
    * 壳体 DN   = 推荐壳径表(产量, 工况) 向上取标准 DN（550 → 600）
    * 壳体壁厚  = ROUND(总页!D77 GB150 计算壁厚, 0)/1000，不动点迭代消去自引用
    * 折流板 B  = 0.5 × 壳体内径 D22
    * 其余半自动项默认值 = 原表当前常量（32/37、50/20、25/0.002/2/0.85/
      0.0002/0.0002、管心距、边缘距离），改分类不改变数值
  ⚠ 默认结果因此与原表快照不同（DN150→600，L 28.96m→约 3m）。
    所有验收脚本统一改用 excel_config() 显式复现原表，产品默认走推荐值。

【历史修正（相对原 xlsx 当前状态）】
  1) 总页 D31「腐蚀裕量（GB150 强度用）」：原表硬编码 2、未引用 D28，
     导致改 D28 不影响强度计算。现改为引用 D28，二者永远一致。
  2) 第 1 表 D24「管心距」、D25「边缘距离」：原为纯公式派生、未列入输入。
     现列入输入，默认值按原公式自动计算，允许手动覆盖。
  3) 端部间距 0.05 判定：见 results.py，加 1e-9 容差修浮点噪声误报。

另有 ENGINE_CONSTANTS：嵌在公式字面量里的物理 / 工艺 / 经验常数，
第 2 步起由计算引擎引用，集中放这里便于以后统一调整。

约定与坑（均按原表忠实记录）：
  * D4「电解槽废热」默认 None，对应 Excel 空单元格；None 表示启用自动计算。
    引擎里必须把 None / 0 / "" 一律视为「未填」，否则会踩 IF(D4=0,...) 的坑。
  * D18 / D20 原表单位列误标为 m，实际是公称直径 DN；查「管路表格」换算：
      DN15 -> 外径 0.018 m，DN10 -> 外径 0.014 m；DN150 -> 壳内径 0.159 m。
  * D12 原表 E12 标注「1=后置；2=前置」，而 Q.D7 的公式逻辑是
      =1 取 100% 废热、=2 取 50%。二者语义看似相反，复刻以公式为准。
  * 注意区分两个 D31：
      换热器设计!D31 = 壳侧污垢热阻 Rfo（G2 组，C 类半自动输入）
      总页_输入输出汇总!D31 = 腐蚀裕量（G3 组，R 类引用联动）
  * 半自动 / 引用项的默认规则：
      D18 壳体 DN    = 推荐壳径(产量,工况) 向上取标准 DN
      D19 壁厚       = ROUND(总页!D77,0)/1000（不动点迭代）
      D21 折流板 B   = 0.5 × 总页!D22
      D10/D11 冷却水温 = 32 / 37 ℃
      D13/D14 允许压降 = 50 / 20 kPa
      D26~D31         = 25 / 0.002 / 2 / 0.85 / 0.0002 / 0.0002
      D24 管心距 pt   = D20=10→0.019，=15→0.025，=20→0.032（DN20 新增规格 Φ25×2）
      D25 边缘距离    = MAX(D24*0.25, H25)      H25 = 0.008（国标下限）
      总页 D31        = 换热器设计!D28
  * 依赖链（get_config 用固定点迭代解析，不依赖 PARAMS 书写顺序）：
      DN ← (产量, 工况)；壁厚 ← (DN, P_total, 材质, D29, D28)；
      B ← (DN, 壁厚)；管心距 ← 换热管 DN；边缘距离 ← 管心距；总页D31 ← D28
    即：跟「壳体 DN」有关的输入项共 2 个（壁厚 D19、折流板间距 B D21）；
    管心距 D24 跟的是「换热管 DN」D20，不要混淆。
  * 【第 9b 步】手改 DN 也要联动：/api/derive 把「手动态」半自动项当作
    **锚点（locked）**——锚点值不重算，但下游自动项按锚点值继续重算。
      手动锁 DN=800 → 壁厚按 800 查 GB150 → B 按 800 与该壁厚算，
      三者始终一致；与 /api/calc 的 get_config(overrides) 口径完全相同。
    旧行为保留：不传 locked 时，所有半自动项仍一律按公式重算。
"""
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any

from tables import (recommend_shell_dn, recommend_shell_wall,
                    recommend_baffle_pitch, recommend_baffle_thickness,
                    min_baffle_thickness)


@dataclass(frozen=True)
class Param:
    key: str            # Python 参数名
    cell: str           # 原 Excel 单元格地址（sheet!addr）
    name: str           # 中文名
    unit: str           # 单位（原表标注）
    default: Any        # 原表当前值；derive 项此值为 None（由公式算出）
    group: str          # 分组
    kind: str = "A"     # A=手动输入 / B=固定常量 / C=半自动输入 / R=引用联动
    choices: tuple = () # 下拉可选值（空表示任意数值）
    derive: Any = None  # callable(cfg)->value：未提供覆盖时按此算默认值
    rule: str = ""      # 默认值规则的可读说明（清单里展示）
    note: str = ""      # 说明 / 注意事项
    depends: tuple = () # 【第 9b 步】上游依赖参数 key（前端展示依赖链用）


G1 = "一、基础设计输入"
G2 = "二、几何与材料参数"
G3 = "三、原表固定常量与引用联动项"

# 顺序严格按原表行号排列，便于与 Excel 输入区逐项对照。
# 依赖关系由 get_config 的固定点迭代解决，不要求被依赖项写在前面。
PARAMS = [
    # ---------------- G1 一、基础设计输入 ----------------
    Param("production", "换热器设计!D3", "产量（标方氢气）", "Nm³/h", 1000, G1,
          note="由它折算热流体流量；「推荐壳径」也按产量+工况查表，改这里 DN/壁厚/B 会快速随动"),
    Param("waste_heat", "换热器设计!D4", "电解槽废热", "W", None, G1,
          note="None=空=自动计算；填数值则直接采用（原表此路不乘 1.1）"),
    Param("case", "换热器设计!D5", "工况选择", "-", 1, G1, choices=(1, 2, 3),
          note="1=碱液-冷却水；2=湿氢气(含饱和水蒸气)冷凝；3=纯氢气；切换会改推荐 DN"),
    Param("hot_side", "换热器设计!D6", "热流体走程", "-", 2, G1, choices=(1, 2),
          note="1=管程；2=壳程。工况 2/3 默认 2"),
    Param("flow_dir", "换热器设计!D7", "流动方向", "-", 1, G1, choices=(1, 2),
          note="1=逆流；2=并流"),
    Param("T1", "换热器设计!D8", "热流体进口温度 T1", "℃", 90, G1),
    Param("T2_spec", "换热器设计!D9", "热流体工艺出口温度 T2_spec", "℃", 40, G1),
    Param("t1", "换热器设计!D10", "冷却水进口温度 t1", "℃", None, G1, kind="C",
          derive=lambda c: 32.0, rule="固定默认 32 ℃",
          note="半自动输入：自动时取 32℃，允许手动覆盖"),
    Param("t2_spec", "换热器设计!D11", "冷却水工艺出口温度 t2_spec", "℃", None, G1, kind="C",
          derive=lambda c: 37.0, rule="固定默认 37 ℃",
          note="半自动输入：自动时取 37℃，允许手动覆盖"),
    Param("layout", "换热器设计!D12", "碱液换热器布置方式", "-", 1, G1, choices=(1, 2),
          note="E12 标注 1=后置/2=前置；公式逻辑 =1 取 100% 废热、=2 取 50%，以公式为准"),
    Param("dP_i_allow", "换热器设计!D13", "管程允许压降 [ΔP]i", "kPa", None, G1, kind="C",
          derive=lambda c: 50.0, rule="固定默认 50 kPa",
          note="半自动输入：自动时取 50 kPa，允许手动覆盖"),
    Param("dP_o_allow", "换热器设计!D14", "壳程允许压降 [ΔP]o", "kPa", None, G1, kind="C",
          derive=lambda c: 20.0, rule="固定默认 20 kPa",
          note="半自动输入：自动时取 20 kPa（工况 2 建议 5~20），允许手动覆盖"),

    # ---------------- G2 二、几何与材料参数 ----------------
    Param("shell_dn", "换热器设计!D18", "壳体尺寸 DN", "DN", None, G2, kind="C",
          choices=(100, 125, 150, 200, 250, 300, 350, 400, 450, 500,
                   600, 700, 800, 900, 1000, 1200),
          derive=lambda c: recommend_shell_dn(c["production"], c["case"]),
          rule="推荐壳径表(产量,工况) 向上取标准 DN",
          note="半自动输入：默认按产量+工况查推荐壳径表并向上归到标准 DN（550→600）；可手动覆盖",
          depends=("production", "case")),
    Param("shell_wall", "换热器设计!D19", "壳体壁厚", "m", None, G2, kind="C",
          derive=lambda c: recommend_shell_wall(
              c["shell_dn"], c["P_total"], c["material"],
              c["weld_eff"], c["corrosion_allow"]),
          rule="ROUND(总页!D77 GB150 计算壁厚,0)/1000（随 DN 随动）",
          note="半自动输入：默认按 DN 算 GB150 推荐壁厚并直接填好；可手动覆盖",
          depends=("shell_dn", "P_total", "material", "weld_eff",
                   "corrosion_allow")),
    Param("tube_dn", "换热器设计!D20", "换热管尺寸 DN", "DN", 15, G2, choices=(10, 15, 20),
          note="DN10→外径 0.014 m；DN15→外径 0.018 m；DN20→外径 0.025 m（Φ25×2，新增规格）；同时决定 D24 管心距默认值"),
    Param("baffle_pitch", "换热器设计!D21", "折流板间距 B", "m", None, G2, kind="C",
          derive=lambda c: recommend_baffle_pitch(c["shell_dn"], c["shell_wall"]),
          rule="推荐值 = 0.5 × 壳体内径 D22（随 DN/壁厚随动）",
          note="半自动输入：B 为折流板中心间距（含一个板厚 tb）；最小值 MAX(0.05,0.2·D22)、最大值 MIN(5·D22,无支撑跨距)",
          depends=("shell_dn", "shell_wall")),
    Param("baffle_thickness", "换热器设计!H26", "折流板厚度 tb", "m", None, G2, kind="C",
          derive=lambda c: recommend_baffle_thickness(c["shell_dn"],
                                                      c["baffle_pitch"] * 1000.0),
          rule="推荐值按 DN 分档：<400→4mm，400~900→6mm，≥900→8mm，且不小于 GB/T151 表7-29 在该 B 下的最小名义厚度",
          note="半自动输入：B 含一个板厚；Kern 法换热计算不计厚度，仅用于端部距离与振动跨距；手动改小到国标最小值以下判不合格",
          depends=("shell_dn", "baffle_pitch")),
    Param("arrangement", "换热器设计!D22", "管子排列方式", "-", 2, G2, choices=(1, 2),
          note="1=正三角形；2=正方形（影响 Nt 与当量直径 de）"),
    Param("tube_center", "换热器设计!H27", "管束中心排布", "-", 1, G2, choices=(1, 2),
          note="1=中心有管（默认格点法）；2=中心空洞（整阵平移使圆心落在正三角边中点，中心无管且对称）；"
               "手动减少列管数时优先删最外缘管"),
    Param("passes", "换热器设计!D32", "管程数", "-", None, G2, kind="C",
          choices=(1, 2), derive=lambda c: 1, rule="默认单管程 1（可选双管程 2）",
          note="半自动输入：1=单管程（默认）；2=双管程。双管程时管程流通面积减半、流速与 Re 加倍、压降按多管程公式、LMTD 乘温差修正系数 F；布管中心隔板排除半宽由管程数决定"),
    Param("material", "换热器设计!D23", "材质", "-", 2, G2, choices=(1, 2),
          note="1=304（许用应力137MPa, λ=16.2）；2=316L（120MPa, λ=16.3）；改这里推荐壁厚随动"),
    Param("tube_pitch", "换热器设计!D24", "管心距 pt", "m", None, G2, kind="C",
          derive=lambda c: 0.025 if c["tube_dn"] == 15 else (0.032 if c["tube_dn"] == 20 else 0.019),
          rule="D20=10→0.019，=15→0.025，=20→0.032",
          note="半自动输入：默认按换热管 DN 自动算，可手动覆盖；影响 Nt 与壳程当量直径 de",
          depends=("tube_dn",)),
    Param("edge_distance", "换热器设计!D25", "边缘距离", "m", None, G2, kind="C",
          derive=lambda c: max(c["tube_pitch"] * 0.25, c["edge_min_gb"]),
          rule="MAX(D24*0.25, H25)",
          note="半自动输入：默认取管心距 1/4 与国标下限 0.008 m 的较大值，可手动覆盖",
          depends=("tube_pitch", "edge_min_gb")),
    Param("baffle_cut", "换热器设计!D26", "折流板缺口占壳径比例 Z", "%", None, G2, kind="C",
          derive=lambda c: 25.0, rule="固定默认 25 %",
          note="半自动输入：自动时取 25%（工况 2 推荐 20~35），允许手动覆盖"),
    Param("tube_wall", "换热器设计!D27", "传热管壁厚", "m", None, G2, kind="C",
          derive=lambda c: 0.002, rule="固定默认 0.002 m",
          note="半自动输入：自动时取 0.002 m，允许手动覆盖"),
    Param("corrosion_allow", "换热器设计!D28", "腐蚀裕量 C2", "mm", None, G2, kind="C",
          derive=lambda c: 2.0, rule="固定默认 2 mm",
          note="半自动输入：总页 D31 引用本格；改这里推荐壁厚与强度计算同步随动"),
    Param("weld_eff", "换热器设计!D29", "焊接接头系数 φ", "-", None, G2, kind="C",
          derive=lambda c: 0.85, rule="固定默认 0.85",
          note="半自动输入：自动时取 0.85；改这里推荐壁厚随动"),
    Param("Rfi", "换热器设计!D30", "管侧污垢热阻 Rfi", "m²·K/W", None, G2, kind="C",
          derive=lambda c: 0.0002, rule="固定默认 0.0002",
          note="半自动输入：冷却水经验 0.0002~0.0004，允许手动覆盖"),
    Param("Rfo", "换热器设计!D31", "壳侧污垢热阻 Rfo", "m²·K/W", None, G2, kind="C",
          derive=lambda c: 0.0002, rule="固定默认 0.0002",
          note="半自动输入：碱液/气体经验 0.0002~0.0005，允许手动覆盖"),

    # ---------------- G3 三、原表固定常量与引用联动项 ----------------
    Param("lye_conc", "总页_输入输出汇总!D10", "碱液浓度", "wt%", 30, G3, kind="B",
          note="原表固定值；当前计算链未直接参与公式，仅作记录"),
    Param("P_total", "总页_输入输出汇总!D16", "壳程操作绝对总压 P_total", "MPa", None, G3, kind="C",
          derive=lambda c: 1.6, rule="固定默认 1.6 MPa",
          note="半自动输入：自动时取 1.6 MPa，可手动覆盖；工况 2 的 Antoine / 含水率 / 混合气分压均以此为总压；改这里推荐壁厚随动"),
    Param("corrosion_allow_shell", "总页_输入输出汇总!D31", "腐蚀裕量（GB150 强度用）", "mm",
          None, G3, kind="R",
          derive=lambda c: c["corrosion_allow"],
          rule="跟随 D28 (corrosion_allow)",
          note="【已修正】原表硬编码 2 未引用 D28；现引用 D28 并随其联动，不再独立设值",
          depends=("corrosion_allow",)),
    Param("channel_type", "总页_输入输出汇总!D35", "管箱型式", "-", 1, G3, kind="B",
          choices=(1, 2), note="原表下拉 1/2；当前计算链未使用该值"),
    Param("edge_min_gb", "换热器设计!H25", "国标边缘距离下限", "m", None, G3, kind="C",
          derive=lambda c: 0.008, rule="固定默认 0.008 m",
          note="半自动输入：自动时取 0.008 m，可手动覆盖；用于 D25 = MAX(D24*0.25, H25) 的国标下限"),
]

BY_KEY = OrderedDict((p.key, p) for p in PARAMS)
CELL_OF = OrderedDict((p.key, p.cell) for p in PARAMS)

# 半自动项 key 清单（前端 /api/derive 随动用）
SEMI_AUTO_KEYS = tuple(p.key for p in PARAMS if p.derive is not None)

# 【第 9b 步】跟「壳体尺寸 DN」直接相关的半自动输入项（依赖链下游）
DN_DOWNSTREAM_KEYS = ("shell_wall", "baffle_pitch", "baffle_thickness")


def dependency_names(key):
    """返回某参数上游依赖的中文名列表（前端字段提示用）。"""
    p = BY_KEY.get(key)
    if p is None:
        return []
    return [BY_KEY[k].name for k in p.depends if k in BY_KEY]


def dependency_graph():
    """全部半自动/引用项的依赖边：{key: {keys:[...], names:[...]}}。

    前端据此在字段提示里展示「依赖：壳体尺寸 DN、壳体壁厚」，
    一眼可分辨哪些几何量随 DN 联动、哪些只随产量/换热管 DN。
    """
    return OrderedDict(
        (p.key, OrderedDict([("keys", list(p.depends)),
                             ("names", dependency_names(p.key))]))
        for p in PARAMS if p.derive is not None)


# ---------------------------------------------------------------- Excel 原表基准
# 原 xlsx 当前输入区快照。第 8.5c 步起产品默认改为推荐值口径，
# 而 step2_spec.json 的 238 格缓存值、6 个验收脚本全部基于这份快照，
# 故验收统一用 excel_config() 显式覆盖回原表值，二者互不干扰。
EXCEL_BASELINE = OrderedDict([
    ("t1", 32.0), ("t2_spec", 37.0),
    ("dP_i_allow", 50.0), ("dP_o_allow", 20.0),
    ("shell_dn", 150), ("shell_wall", 0.005), ("baffle_pitch", 0.074),
    ("passes", 1),
    ("tube_pitch", 0.025), ("edge_distance", 0.008),
    ("baffle_cut", 25.0), ("tube_wall", 0.002),
    ("corrosion_allow", 2.0), ("weld_eff", 0.85),
    ("Rfi", 0.0002), ("Rfo", 0.0002),
    ("corrosion_allow_shell", 2.0),
])


# ---------------------------------------------------------------- 常数登记
# 嵌在公式字面量里的常数。第 2 步起由引擎 import，避免散落在各处魔数。
ENGINE_CONSTANTS = OrderedDict([
    # 电化学 / 标况（工况热量及流量计算 D4、D5、D23）
    ("FARADAY_C_PER_MOL",       96485.0),
    ("VM_STD_M3_PER_MOL",       0.022414),
    ("CELL_VOLTAGE_V",          2.0),
    ("CURRENT_EFFICIENCY",      0.82),
    ("THERMONEUTRAL_VOLTAGE_V", 1.48),
    ("M_H2_G_PER_MOL",          2.01588),
    # 工艺冗余 / 前置后置分流
    ("FLOW_MARGIN",             1.1),   # 只乘在流量上（碱液 D19、氢气 D23）
    ("PREPOST_DIVISOR",         2.0),   # layout=2 时废热减半
    ("XI_ONE_PASS",             1.5),   # 单管程管程压降进出口局部阻力（原表 C15 内嵌 1.5）
    ("XI_TWO_PASS",             4.0),   # 双管程回弯局部阻力系数 ξ（文档取 3~4，取 4）
    # 列管长度迭代（总页 D36）
    ("AREA_MARGIN",             0.20),
    ("L_DAMPING",               0.7),
    ("INIT_L_FACTOR",           3.0),   # 【改进】迭代初值 = 壳体内径 × 3，取代 Excel 的 0/1 兜底
    ("L_MROUND_M",              0.002),
    ("END_GAP_MIN_M",           0.05),
    ("END_GAP_FIX_M",           0.1),
    ("END_GAP_TOL_M",           1e-9),  # 【第 8.5c 步】端部间距判定容差，修 1e-16 浮点噪声误报
    # 冷凝 / 气体
    ("R_GAS_J_PER_MOL_K",       8.314),
    ("GRAVITY",                 9.81),
    ("M_H2_MIX_G_PER_MOL",      2.016),
    ("M_H2O_G_PER_MOL",         18.015),
    ("M_H2_KG_PER_MOL",         0.002016),  # C46 内嵌（kg/mol）
    ("M_H2O_KG_PER_MOL",        0.018015),  # C46 / C50 / C53 内嵌（kg/mol）
    # Colburn-Hougen 冷凝（原表 C31/C32/C50 内嵌常数）
    ("CH_LAMBDA_FILM",          0.6),       # 液膜导热 W/(m·K) → 0.6^3
    ("CH_RHO_FILM",             1000.0),    # 凝液密度 kg/m³    → 1000^2
    ("CH_MU_FILM",              0.0003),    # 凝液粘度 Pa·s
    ("CH_NU_COEF",              0.725),     # Nusselt 膜冷凝系数
    ("CH_HO_DISCOUNT",          0.7),       # Re_o<2000 时 h_o,CH 折扣
    ("CH_RE_THRESHOLD",         2000.0),    # 折扣判据
    ("CH_MEDIAN_EPS",           0.1),       # C50 的 MEDIAN 夹逼余量
    ("ANTOINE_A",               8.07131),
    ("ANTOINE_B",               1730.63),
    ("ANTOINE_C",               233.426),
    ("ANTOINE_MMHG_TO_PA",      133.322),
    # 环③ 温度核验页：等效 C_h,eff + ε-NTU 校核迭代
    ("TG0_C",                   45.0),   # 【改进·用户指定】T_g,out 统一初值 45℃
    # 迭代设置（原表：迭代计算 / 最多 100 次 / 精度 0.001）
    ("MAX_ITER",                100),
    ("TOL",                     0.001),
    # 物性表有效温度区间
    ("PROP_T_MIN",              25.0),
    ("PROP_T_MAX",              99.0),
])


# ---------------------------------------------------------------- 接口
def _check_unknown(overrides):
    unknown = [k for k in overrides if k not in BY_KEY]
    if unknown:
        raise KeyError("未知参数 %r；可用参数见 config.BY_KEY" % unknown)


def _resolve_derived(cfg, overrides):
    """固定点迭代解析 C/R 类默认值，自动处理多级依赖。

    derive 里对依赖项用 c["key"] 严格访问；若本轮尚未就绪会抛 KeyError，
    该参数留到下一轮。最多 len(pending)+3 轮，正常 3 轮内全部收敛。
    """
    for p in PARAMS:
        if p.derive is not None and p.key in overrides:
            cfg[p.key] = overrides[p.key]          # 手动覆盖优先
    pending = [p for p in PARAMS
               if p.derive is not None and p.key not in overrides]
    for _ in range(len(pending) + 3):
        left = []
        for p in pending:
            try:
                cfg[p.key] = p.derive(cfg)
            except (KeyError, TypeError, ZeroDivisionError):
                left.append(p)
        pending = left
        if not pending:
            return
    raise RuntimeError("半自动参数依赖无法解析：%s" % [p.key for p in pending])


# 测试专用开关：验收脚本在进程开头调 set_baseline_defaults(True)，
# 之后本进程内所有 get_config() 都会自动合并 EXCEL_BASELINE，从而复现原表。
# 产品代码（网页 / 命令行）不调用它，保持「默认=推荐值」口径。
_BASELINE_DEFAULT = False


def set_baseline_defaults(flag=True):
    """让本进程的 get_config() 默认采用 Excel 原表输入（供验收脚本使用）。"""
    global _BASELINE_DEFAULT
    _BASELINE_DEFAULT = bool(flag)
    return _BASELINE_DEFAULT


def get_config(overrides=None):
    """返回参数字典（语义化 key）。overrides 可覆盖任意项，未知 key 直接报错。

    阶段 1：A/B 类直接取 default 或 overrides；
    阶段 2：C/R 类用固定点迭代解析 derive，支持多级依赖（DN→壁厚→B）。
    返回的 cfg 里不含 None（除 waste_heat 的「未填」语义），全部可直接运算。
    """
    overrides = overrides or {}
    if _BASELINE_DEFAULT:
        overrides = baseline_overrides(overrides)
    _check_unknown(overrides)
    cfg = OrderedDict()
    for p in PARAMS:                       # 阶段 1
        if p.derive is None:
            cfg[p.key] = overrides.get(p.key, p.default)
    _resolve_derived(cfg, overrides)       # 阶段 2
    return cfg


def excel_config(overrides=None):
    """Excel 原表当前输入快照（对齐基准）。overrides 可在此基础上再改。

    用于全部验收脚本，保证第 2~8.5b 步的逐格对齐不受「默认=推荐值」影响。
    """
    ov = OrderedDict(EXCEL_BASELINE)
    if overrides:
        _check_unknown(overrides)
        ov.update(overrides)
    return get_config(ov)


def baseline_overrides(overrides=None):
    """把 Excel 原表基准值合并进 overrides（用于命令行 --baseline / 验收脚本）。

    下游 results.solve_case / margin.analyze 内部都是 get_config(dict(ov, case=...))，
    只要 overrides 带上基准值就能复现原表，无需改动那些模块。
    """
    ov = OrderedDict(EXCEL_BASELINE)
    if overrides:
        _check_unknown(overrides)
        ov.update(overrides)
    return ov


def derive_defaults(overrides=None, locked=None):
    """给定当前表单参数，返回全部半自动/引用项的默认值（自动态）。

    【第 9b 步】locked = 界面上「取消自动」手动锁定的半自动项 key 集合。
      * locked 项：用表单值作为**锚点**，不再按公式重算；
      * 其余项：由依赖链重算，且读到的是锚点值，因此下游跟着联动。
    例：derive_defaults({"shell_dn": 800}, locked=["shell_dn"])
        → shell_dn=800（锚点）、shell_wall 按 800 查 GB150、
          baffle_pitch 按 800 与该壁厚算 0.5·Ds。
    这与 get_config({"shell_dn": 800}) 完全一致，保证
    /api/derive（界面显示）与 /api/calc（实际计算）口径统一。

    兼容：locked 为空（默认）时所有半自动项一律重算，行为同第 8.5c 步。
    """
    overrides = overrides or {}
    _check_unknown(overrides)
    anchors = {}
    for k in (locked or ()):
        if k not in BY_KEY:
            raise KeyError("locked 里的未知参数 %r" % k)
        # 只有「确实是半自动/引用项」且「表单给了值」的才当锚点；
        # A/B 类本来就在 overrides 里参与阶段 1，无需锚定。
        if BY_KEY[k].derive is not None and k in overrides:
            anchors[k] = overrides[k]
    cfg = OrderedDict()
    for p in PARAMS:
        if p.derive is None:
            cfg[p.key] = overrides.get(p.key, p.default)
    _resolve_derived(cfg, anchors)      # 锚点先入 cfg，下游 derive 读到它
    return OrderedDict((p.key, cfg[p.key])
                       for p in PARAMS if p.derive is not None)


# 完整解析后的默认值（推荐值口径），供表单初始化等使用
DEFAULTS = get_config()


def get_constants(overrides=None):
    """返回公式内嵌常数，允许按 key 覆盖（用于调参，不改变 Excel 对齐基准）。"""
    c = OrderedDict(ENGINE_CONSTANTS)
    if overrides:
        unknown = [k for k in overrides if k not in c]
        if unknown:
            raise KeyError("未知常数 %r" % unknown)
        c.update(overrides)
    return c


def validate(cfg):
    """校验参数，返回告警列表；非法 choices / 非数值直接抛 ValueError。"""
    errors, warns = [], []
    for p in PARAMS:
        v = cfg.get(p.key)
        if p.choices and v not in p.choices:
            errors.append("%s(%s)=%r，可选值 %s" % (p.key, p.cell, v, p.choices))
        if v is None:
            continue
        if not isinstance(v, (int, float)) or isinstance(v, bool):
            errors.append("%s(%s) 必须是数值，实际 %r" % (p.key, p.cell, v))
    if errors:
        raise ValueError("参数校验失败：\n  " + "\n  ".join(errors))

    if cfg["T1"] <= cfg["T2_spec"]:
        warns.append("T1 应大于 T2_spec（热流体被冷却）")
    if cfg["t2_spec"] <= cfg["t1"]:
        warns.append("t2_spec 应大于 t1（冷却水被加热）")
    c = get_constants()
    # 物性按「定性温度（进/出口平均温度）」查表，单点温度可以超过物性表上限：
    # 例如 T1=100℃、T2_spec=40℃ → 定性温度 70℃ 仍在 25~99℃ 表内。
    # 因此不再对单点温度做 25~99℃ 限制（第 11 步用户确认、界面也不再标注）；
    # 仅当两侧定性温度越界时才给出提示。
    t_hot = (cfg["T1"] + cfg["T2_spec"]) / 2.0
    t_cold = (cfg["t1"] + cfg["t2_spec"]) / 2.0
    for label, v in (("热侧定性温度", t_hot), ("冷侧定性温度", t_cold)):
        if not (c["PROP_T_MIN"] <= v <= c["PROP_T_MAX"]):
            warns.append("%s=%.2f℃ 超出 %g~%g℃ 查表区间，物性按边界值取用"
                         % (label, v, c["PROP_T_MIN"], c["PROP_T_MAX"]))
    if cfg["waste_heat"] is None:
        warns.append("电解槽废热为空 → 启用自动计算（由产量推算）")
    return warns


def _disp_width(s):
    return sum(2 if ord(ch) > 127 else 1 for ch in s)


def _pad(s, w):
    return s + " " * max(0, w - _disp_width(s))


def _fmt(v):
    if v is None:
        return "<空> → 自动计算"
    if isinstance(v, float):
        return ("%.6g" % v)
    return str(v)


def print_params(cfg=None, show_constants=False):
    """打印分组参数清单，用于与 Excel 输入区逐项核对。"""
    cfg = cfg or get_config()
    print("=" * 100)
    print("换热器设计自动计算表 V4 · 输入参数清单（半自动推荐值口径）")
    print("=" * 100)
    groups = OrderedDict()
    for p in PARAMS:
        groups.setdefault(p.group, []).append(p)
    idx = 0
    for gname, items in groups.items():
        cnt = {k: sum(1 for p in items if p.kind == k) for k in "ABCR"}
        label = {"A": "手动输入", "B": "固定常量", "C": "半自动", "R": "引用联动"}
        tags = ["%s %d" % (label[k], cnt[k]) for k in "ABCR" if cnt[k]]
        print("\n【%s】 %s" % (gname, " / ".join(tags)))
        print("  " + _pad("#", 4) + _pad("Excel 地址", 26) + _pad("参数", 34)
              + _pad("单位", 12) + _pad("当前值", 20) + "可选值 / 说明")
        print("  " + "-" * 96)
        for p in items:
            idx += 1
            opt = ("[" + ",".join(str(x) for x in p.choices) + "] ") if p.choices else ""
            flag = {"C": "[半自动·默认公式·可改] ", "R": "[引用联动] "}.get(p.kind, "")
            rule = ("默认=%s；" % p.rule) if p.rule else ""
            print("  " + _pad(str(idx), 4) + _pad(p.cell, 26) + _pad(p.name, 34)
                  + _pad(p.unit, 12) + _pad(_fmt(cfg.get(p.key)), 20)
                  + opt + flag + rule + p.note)
    print("\n" + "-" * 100)
    n = {k: sum(1 for p in PARAMS if p.kind == k) for k in "ABCR"}
    print("合计 %d 项：A 手动输入 %d，B 固定常量 %d，C 半自动 %d，R 引用联动 %d"
          % (len(PARAMS), n["A"], n["B"], n["C"], n["R"]))
    print("C 类默认按推荐值/公式自动计算、允许手动覆盖；改产量/工况时 DN/壁厚/B 快速随动。")
    print("手动锁定 DN 后，壁厚 / B 的推荐值会按该 DN 重算（第 9b 步锚点联动）。")
    print("跟壳体 DN 有关的输入项：壳体壁厚 D19、折流板间距 B D21；"
          "管心距 D24 跟的是换热管 DN D20。")
    print("对照 Excel 原表请用 excel_config()（验收脚本统一使用）。")
    for w in validate(cfg):
        print("  [提示] " + w)

    if show_constants:
        print("\n【公式内嵌常数 ENGINE_CONSTANTS】%d 项" % len(ENGINE_CONSTANTS))
        for k, v in ENGINE_CONSTANTS.items():
            print("  " + _pad(k, 32) + "= " + str(v))
    print("=" * 100)


if __name__ == "__main__":
    import sys
    if "--baseline" in sys.argv:
        print_params(excel_config())
    else:
        print_params(show_constants="--constants" in sys.argv)
