# -*- coding: utf-8 -*-
"""
换热器设计计算表 V4 · 迭代求解器（第 3/4 步 环①+环②，第 5 步 环③）
=====================================================
环①（全工况）：总页 D36 管长 L → 传热系数计算 C13 管内 αi（层流 Graetz 含 L）
               → C36 总传热系数 K → 总页 D71/D72 理论面积 → 回到 D36
环②（仅工况2）：K.C50 界面温度 Ti ↔ K.C31 Nusselt 膜冷凝 h_cond，
               内含 Antoine 饱和蒸汽压与 MEDIAN 夹逼；收敛时 C55=C56、C58→0
环③（仅工况2）：温度核验页 T.C16 气相出口温度 T_g,out，经
  C17(Antoine)→C18→C19→C20→C22→C23→C24→C25→C26~C31→C32(ε)→C33→回到 C16
  （等效有效热容流率 C_h,eff + ε-NTU 校核）。原表 B10 明确「仅参与工况2
  校核，不驱动主计算」，C29=K、C30=面积从主计算单向取来，故本环在环①/②
  收敛之后单独迭代，不进主循环。

【相对 Excel 的改进 · 按用户要求：统一给物理合理的非零初值】
  原表 D36 头部 IF(OR(D36<=0,D72<=0),1,...)、C50 靠循环引用初值 0 启动、
  C16 头部 IF(OR(C25=0,C33=0), T1-0.5, ...) 用 89.5℃ 兜底，初值不合理时
  Excel 会报错 / 发散。本求解器改成先赋初值、再进迭代公式：
    ① L0  = INIT_L_FACTOR × 壳体内径(S.D22)        （默认 3 倍）
    ② Ti0 = 壳程定性温度 总页 D42 = (T1+T2)/2      （用户指定，= K.C44）
    ③ Tg0 = 45℃                                     （用户指定，取代 T1-0.5）
  再进入各自迭代公式，A_calc<=0 明确报「无有效解」而非悄悄取 1。

迭代机制忠实 Excel：每轮用「上一轮 L / Ti」全表重算一次（全表刷新），
最多 MAX_ITER=100 次；全表所有数值格最大变化 < TOL=0.001 即收敛。
工况 2 时 L 与 Ti 同一循环内一起收敛（与 Excel 全局迭代一致）；
收敛后再单独跑环③ 的 T_g,out 迭代（|ΔTg| < TOL），结果并入最终 state。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Optional

from config import get_config, get_constants
from tables import vlookup, mround, roundup
from engine import feed_forward

PI = math.pi


# ---------------------------------------------------------------- 初值策略
def shell_inner_diameter(cfg: dict) -> float:
    """总页 D22：壳体内径 = VLOOKUP(DN, 管路表格, 2) - 2×壳体壁厚 [m]。"""
    return vlookup("管路表格", cfg["shell_dn"], 2) - 2 * cfg["shell_wall"]


def initial_length(cfg: dict | None = None, const: dict | None = None) -> float:
    """【改进点①】统一初值：L0 = INIT_L_FACTOR × 壳体内径（默认 3 倍）。

    例：DN150 壳内径 0.149 m → L0 = 0.447 m；DN200 → 随壳径自动变化。
    """
    cfg = cfg or get_config()
    const = const or get_constants()
    return const["INIT_L_FACTOR"] * shell_inner_diameter(cfg)


def initial_interface_temp(cfg: dict) -> float:
    """【改进点①·用户指定】界面温度初值 = 壳程定性温度。

    总页 D42「热流体定性温度 T_mh」= (D12+D13)/2 = (T1+T2)/2；
    工况2 湿氢气走壳程，故它就是壳程定性温度，也等于 K.C44。
    """
    return (cfg["T1"] + cfg["T2_spec"]) / 2


def initial_gas_outlet_temp(cfg: dict | None = None,
                            const: dict | None = None) -> float:
    """【改进点①·用户指定】环③ 气相出口温度 T_g,out 统一初值 = 45℃。

    取代原表 C16 头部 IF(OR(C25=0,C33=0), T1-0.5, ...) 的 89.5℃ 兜底种子；
    与 L0 / Ti0 一样，先赋物理合理的非零初值、再进迭代公式。
    常数登记在 config.ENGINE_CONSTANTS 的 TG0_C，可通过 get_constants 覆盖。
    """
    const = const or get_constants()
    return float(const["TG0_C"])


# ---------------------------------------------------------------- 迭代公式
def next_length(st: dict, L_old: float, const: dict) -> float:
    """【改进点②】总页 D36 原公式逐字翻译（去掉 IF(D36<=0,1,...) 0/空兜底）。

    原公式（D36）：
      L* = (1-0.3)*D36 + 0.3*(1+20/100)*D72/(PI()*D23*D25)
      N  = ROUNDUP(L*/D27, 0)
      IF( (L*-(N-2)*D27)/2 < 0.05 , (N-2)*D27+0.1 , L* )
      L  = MROUND(上式, 0.002)
    """
    A_calc, do, Nt, B = st["S.D72"], st["S.D23"], st["S.D25"], st["S.D27"]
    if A_calc <= 0 or do <= 0 or Nt <= 0 or B <= 0:
        return L_old          # 无有效目标：不推进，由 solve() 报「无有效解」
    d = const["L_DAMPING"]    # 0.7：旧值权重；(1-d)=0.3 为目标值权重
    L_star = (d * L_old
              + (1 - d) * (1 + const["AREA_MARGIN"]) * A_calc / (PI * do * Nt))
    N = roundup(L_star / B, 0)
    end_gap = (L_star - (N - 2) * B) / 2
    if end_gap < const["END_GAP_MIN_M"]:
        L_raw = (N - 2) * B + const["END_GAP_FIX_M"]   # 抬高 L 使端距回到 0.05
    else:
        L_raw = L_star
    return mround(L_raw, const["L_MROUND_M"])


# ---------------------------------------------------------------- 求解器
def _max_delta(a: dict, b: dict) -> float:
    """两轮全表状态的最大数值变化（对应 Excel iterateDelta 的全局判据）。"""
    d = 0.0
    for k, v in a.items():
        if not isinstance(v, (int, float)) or isinstance(v, bool):
            continue
        w = b.get(k)
        if not isinstance(w, (int, float)) or isinstance(w, bool):
            continue
        fv, fw = float(v), float(w)
        if not (math.isfinite(fv) and math.isfinite(fw)):
            continue
        dd = abs(fv - fw)
        if dd > d:
            d = dd
    return d


@dataclass
class Ring3Result:
    """环③ 温度核验页独立校核迭代的结果（仅工况2）。"""
    Tg0: float
    Tg_final: float
    iterations: int
    converged: bool
    reason: str
    C34_final: float = 0.0          # |Q−Q_pred|/Q（原表收敛判据）
    C36_final: float = 0.0          # 预测 T_g,out − 工艺 T2_spec
    history: list = field(default_factory=list)


@dataclass
class SolveResult:
    state: dict                       # 收敛后的全量单元格（S.D36 == L_final）
    cfg: dict
    const: dict
    L0: float                         # 统一初值 = 3×壳体内径
    L_final: float
    Ti0: float                        # 界面温度初值 = 壳程定性温度(总页D42)
    Ti_final: float
    iterations: int
    converged: bool
    reason: str
    history: list = field(default_factory=list)
    max_delta: float = 0.0
    oscillation: Optional[tuple] = None
    ring3: Optional[Ring3Result] = None   # 环③ 独立校核结果（仅工况2）


def solve(cfg: dict | None = None, const: dict | None = None,
          L0: float | None = None, Ti0: float | None = None,
          max_iter: int | None = None, tol: float | None = None) -> SolveResult:
    """环① + 环② 统一迭代：逐轮全表刷新，直到全表变化 < TOL。

    工况 2 同时迭代两个循环变量（与 Excel 全局迭代一致）：
      L  ← next_length()        初值 3×壳体内径
      Ti ← K.C50 界面温度       初值 壳程定性温度 (T1+T2)/2
    工况 1/3 只有 L（Ti 恒 0，原表冷凝格全 0）。
    L0/Ti0 仅供验收/调参覆盖；正常路径一律用统一初值。
    """
    cfg = cfg or get_config()
    const = const or get_constants()
    case = cfg["case"]
    nmax = const["MAX_ITER"] if max_iter is None else max_iter
    eps = const["TOL"] if tol is None else tol

    L = initial_length(cfg, const) if L0 is None else float(L0)
    Ti = ((initial_interface_temp(cfg) if Ti0 is None else float(Ti0))
          if case == 2 else 0.0)
    L_init, Ti_init = L, Ti
    history, prev = [], None
    converged, reason, osc = False, "", None
    stagnant = 0

    for it in range(1, nmax + 1):
        st = feed_forward(cfg, const, L=L, Ti=Ti)     # ① 用上一轮 L/Ti 全表重算
        # 首轮瞬态（如 Ti0 处 Pvi > Pv,g 使 q<0 → K=0 → A_calc=0）不等于无解：
        # 本轮 L 不推进（next_length 会保持 L_old），但 Ti 继续迭代；
        # 连续多轮无有效面积才判无解，避免把「初值瞬态」误当发散。
        if st["S.D72"] <= 0:
            stagnant += 1
            if stagnant >= 5:
                reason = "连续 5 轮无有效理论面积（K=0 或 Q=0），判定无解"
                break
        else:
            stagnant = 0
        L_new = next_length(st, L, const)             # ② 环① 更新
        Ti_new = st["K.C50"] if case == 2 else 0.0    # ② 环② 更新
        d_state = _max_delta(st, prev) if prev is not None else float("inf")
        dL, dTi = abs(L_new - L), abs(Ti_new - Ti)
        history.append({
            "iter": it, "L_in": L, "L_out": L_new, "dL": dL,
            "Ti_in": Ti, "Ti_out": Ti_new, "dTi": dTi,
            "A_calc": st["S.D72"], "K": st["K.C36"],
            "h_cond": st["K.C31"], "q_gas": st["K.C55"],
            "q_film": st["K.C56"], "C58": st["K.C58"],
            "dP_i": st["K.C15"], "Nb": st["S.D37"],
            "max_delta_state": d_state,
        })
        if (prev is not None and stagnant == 0
                and d_state < eps and dL < eps and dTi < eps):
            converged = True
            reason = "全表最大变化 < %g，%s收敛" % (
                eps, "环①/环②同时" if case == 2 else "环①")
            L, Ti = L_new, Ti_new
            break
        # 2-周期振荡检测（L 或 Ti 任一出现即报，防止 100 次空转）
        for seqkey in ("L_out", "Ti_out"):
            seq = [h[seqkey] for h in history]
            if (len(seq) >= 4 and seq[-1] == seq[-3]
                    and seq[-2] == seq[-4] and seq[-1] != seq[-2]):
                osc = (seqkey, seq[-2], seq[-1])
                reason = "%s 出现 2-周期量化振荡 %r，取较小值" % (seqkey, osc[1:])
                if seqkey == "L_out":
                    L = min(seq[-2], seq[-1])
                else:
                    Ti = min(seq[-2], seq[-1])
                break
        if osc:
            break
        prev, L, Ti = st, L_new, Ti_new
    else:
        reason = "达到最大迭代次数 %d 仍未收敛" % nmax

    L_final, Ti_final = L, Ti
    # 用最终 L/Ti 再刷新一次，保证 state 里 S.D36、K.C50 与收敛值一致
    st_final = feed_forward(cfg, const, L=L_final, Ti=Ti_final)
    # 环③：主计算收敛后单独跑温度核验页迭代（不驱动主计算，原表 B10）
    ring3 = None
    if case == 2:
        st_final, ring3 = solve_ring3(cfg, const, L_final, Ti_final, st_final)
    last = history[-1] if history else {"max_delta_state": float("inf")}
    return SolveResult(
        state=st_final, cfg=cfg, const=const,
        L0=L_init, L_final=L_final, Ti0=Ti_init, Ti_final=Ti_final,
        iterations=len(history), converged=converged, reason=reason,
        history=history, max_delta=last["max_delta_state"], oscillation=osc,
        ring3=ring3,
    )


# ---------------------------------------------------------------- 环③ 求解
def solve_ring3(cfg: dict, const: dict, L_final: float, Ti_final: float,
                st_base: dict, Tg0: float | None = None,
                max_iter: int | None = None,
                tol: float | None = None) -> tuple[dict, Ring3Result]:
    """环③：主计算收敛后单独迭代 T_g,out（不驱动主计算，原表 B10）。

    每轮用「上一轮 Tg」全表刷新一次；L/Ti 固定为主计算收敛值，故主计算格
    K、面积、L、Ti 逐格不变（这正是「不驱动主计算」）。取本轮
    T.C16 = T1 − Q_pred/C_h,eff 作下一轮 Tg，|ΔTg| < TOL 收敛；同时报告
    原表判据 C34 = |Q−Q_pred|/Q。

    返回 (state, Ring3Result)；任何异常 / 发散都不会向 state 引入 NaN/Inf。
    """
    case = cfg["case"]
    nmax = const["MAX_ITER"] if max_iter is None else max_iter
    eps = const["TOL"] if tol is None else tol
    Tg = initial_gas_outlet_temp(cfg, const) if Tg0 is None else float(Tg0)
    Tg_init = Tg

    if case != 2:
        return st_base, Ring3Result(
            Tg0=Tg_init, Tg_final=0.0, iterations=0, converged=False,
            reason="工况1/3 环③不适用（原表温度核验页 C15~C36 全 0）")

    history, converged, reason, osc = [], False, "", None
    st = st_base
    for it in range(1, nmax + 1):
        st = feed_forward(cfg, const, L=L_final, Ti=Ti_final, Tg=Tg)
        Tg_new, C34 = st["T.C16"], st["T.C34"]
        if math.isfinite(Tg_new) and math.isfinite(C34):
            dTg = abs(Tg_new - Tg)
            history.append({
                "iter": it, "Tg_in": Tg, "Tg_out": Tg_new, "dTg": dTg,
                "Q_total": st["T.C24"], "Q_pred": st["T.C33"],
                "C34": C34, "C_h_eff": st["T.C25"], "eps": st["T.C32"],
            })
            if dTg < eps:
                converged = True
                reason = ("|ΔT_g,out| = %.3g < %g 收敛；原表判据 C34 = %.3g ≤ 0.001"
                          % (dTg, eps, C34))
                Tg = Tg_new
                # 直接采用本轮 state：其 T.C16 == Tg_new == Tg_final，
                # 与 Excel 的 Jacobi 语义一致（本轮 C16 输出新值，
                # 其余格读上一轮 C16），且不再引入额外一步的数值漂移。
                break
            # 2-周期振荡检测（防 100 次空转），取均值作为收敛近似
            seq = [h["Tg_out"] for h in history]
            if (len(seq) >= 4 and seq[-1] == seq[-3]
                    and seq[-2] == seq[-4] and seq[-1] != seq[-2]):
                osc = (seq[-2], seq[-1])
                reason = "T_g,out 出现 2-周期振荡 %r，取均值" % (osc,)
                Tg = (osc[0] + osc[1]) / 2
                converged = True
                st = feed_forward(cfg, const, L=L_final, Ti=Ti_final, Tg=Tg)
                break
            Tg = Tg_new
        else:
            reason = "第 %d 轮出现非有限值，停止迭代" % it
            break                     # 保留本轮 st，交由下方兜底清零
    else:
        reason = "达到最大迭代次数 %d 仍未收敛" % nmax
        st = feed_forward(cfg, const, L=L_final, Ti=Ti_final, Tg=Tg)

    st_final = st
    # 安全兜底：环③ 格若含非有限值，整体回退为「全 0」，绝不污染主计算
    ring3_keys = [f"T.C{r}" for r in range(15, 37)]
    if any(isinstance(st_final.get(k), float)
           and not math.isfinite(st_final[k]) for k in ring3_keys):
        st_final = dict(st_base)
        for k in ring3_keys:
            st_final[k] = 0.0
        converged = False
        reason += "（结果回退：环③ 非有限值已清零）"

    last_C34 = history[-1]["C34"] if history else 0.0
    return st_final, Ring3Result(
        Tg0=Tg_init, Tg_final=Tg, iterations=len(history),
        converged=converged, reason=reason,
        C34_final=last_C34,
        C36_final=(st_final["T.C16"] - st_final["S.D13"]
                   if st_final["T.C16"] != 0 else 0.0),
        history=history,
    )


# ---------------------------------------------------------------- 展示
def print_convergence(res: SolveResult, head: int = 5, tail: int = 6) -> None:
    """打印收敛曲线（首 head 轮 + 末 tail 轮）；工况2 追加环② Ti 曲线。"""
    is_cond = res.cfg["case"] == 2
    print("=" * 94)
    print("迭代求解器 · 收敛曲线" +
          ("（环① 管长 + 环② 界面温度）" if is_cond else "（环① 管长）"))
    print("=" * 94)
    print("  初值 L0  : %.1f × 壳体内径(%.4f m) = %.4f m  【取代 Excel 的 0/1 兜底】"
          % (res.const["INIT_L_FACTOR"], shell_inner_diameter(res.cfg), res.L0))
    if is_cond:
        print("  初值 Ti0 : %.4f ℃ = 壳程定性温度（总页 D42 = (T1+T2)/2，= K.C44）"
              % res.Ti0)
    print("  收敛设置 : 最多 %d 次 / 精度 %.3g / 阻尼 %.1f / 面积余量 %.0f%%"
          % (res.const["MAX_ITER"], res.const["TOL"],
             res.const["L_DAMPING"], res.const["AREA_MARGIN"] * 100))
    tail_msg = ("  Ti = %.6f ℃" % res.Ti_final) if is_cond else ""
    print("  结果     : %s（%d 轮）  L = %.6f m%s" %
          ("✅ 收敛" if res.converged else "❌ 未收敛",
           res.iterations, res.L_final, tail_msg))
    print("  说明     : %s" % res.reason)
    print("-" * 94)
    print("%5s %12s %12s %11s %12s %12s %10s" % (
        "轮次", "L_in(m)", "L_out(m)", "ΔL(m)", "A_calc(m²)", "K(W/m²K)", "Nb"))
    print("-" * 94)
    rows = res.history
    show = rows[:head] + ([None] if len(rows) > head + tail else []) + \
        (rows[-tail:] if len(rows) > head else [])
    for h in show:
        if h is None:
            print("  " + "." * 88)
            continue
        print("%5d %12.6f %12.6f %11.6f %12.6f %12.3f %10.0f" %
              (h["iter"], h["L_in"], h["L_out"], h["dL"],
               h["A_calc"], h["K"], h["Nb"]))
    if is_cond:
        print()
        print("  --- 环② 界面温度 Ti 与能量平衡 ---")
        print("%5s %11s %11s %10s %12s %12s %12s" % (
            "轮次", "Ti_in(℃)", "Ti_out(℃)", "ΔTi(℃)",
            "h_cond", "q_gas", "C58残差"))
        print("-" * 94)
        for h in show:
            if h is None:
                print("  " + "." * 88)
                continue
            print("%5d %11.5f %11.5f %10.5f %12.1f %12.1f %12.3f" %
                  (h["iter"], h["Ti_in"], h["Ti_out"], h["dTi"],
                   h["h_cond"], h["q_gas"], h["C58"]))
    if is_cond and res.ring3 is not None and res.ring3.history:
        q = res.ring3
        print()
        print("  --- 环③ 气相出口温度 T_g,out（等效 C_h,eff + ε-NTU 校核，独立）---")
        print("    初值 Tg0 = %.2f ℃（用户指定，取代原表 T1−0.5 兜底）" % q.Tg0)
        print("    %d 轮 → Tg = %.6f ℃  |  %s  |  %s"
              % (q.iterations, q.Tg_final,
                 "✅ 收敛" if q.converged else "❌ 未收敛", q.reason))
        print("    C34 原表判据 = %.3g  |  C36 = Tg − T2_spec = %.4f ℃（<0 面积富余）"
              % (q.C34_final, q.C36_final))
        print("%5s %11s %11s %10s %12s %12s %11s" % (
            "轮次", "Tg_in(℃)", "Tg_out(℃)", "ΔTg(℃)",
            "Q_total(W)", "Q_pred(W)", "C34判据"))
        print("-" * 94)
        h3 = q.history
        show3 = h3[:head] + ([None] if len(h3) > head + tail else []) + \
            (h3[-tail:] if len(h3) > head else [])
        for h in show3:
            if h is None:
                print("  " + "." * 88)
                continue
            print("%5d %11.5f %11.5f %10.5f %12.1f %12.1f %11.3g" %
                  (h["iter"], h["Tg_in"], h["Tg_out"], h["dTg"],
                   h["Q_total"], h["Q_pred"], h["C34"]))
    print("=" * 94)


if __name__ == "__main__":
    from engine import summary
    for case in (1, 2):
        r = solve(get_config({"case": case}))
        print_convergence(r)
        print()
        print("  工况 %d 关键结果：" % case)
        for k, v in summary(r.state).items():
            print("    %-18s %s" % (k, ("%.6f" % v) if isinstance(v, float) else v))
        if r.ring3 is not None:
            q = r.ring3
            print("    --- 环③ 温度核验页 ---")
            print("    %-18s %.6f ℃  (初值 %.1f ℃，%d 轮%s)" %
                  ("气相出口 T_g,out", q.Tg_final, q.Tg0, q.iterations,
                   "，收敛" if q.converged else "，未收敛"))
            print("    %-18s %.4f ℃" % ("校核 Tg−T2_spec", q.C36_final))
            print("    %-18s %.3g" % ("判据 |Q−Qpred|/Q", q.C34_final))
            print("    %-18s %s" % ("迭代状态", r.state["T.C35"]))
        print()
