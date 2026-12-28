"""浏览器内 API 桥：与 app.py 路由同口径，供 fetch 拦截层调用。"""
from collections import OrderedDict
import json

from config import (BY_KEY, PARAMS, DEFAULTS, SEMI_AUTO_KEYS, DN_DOWNSTREAM_KEYS,
                    EXCEL_BASELINE, ENGINE_CONSTANTS, get_config, excel_config,
                    get_constants, validate, derive_defaults, dependency_names,
                    dependency_graph)
from results import SHEET_OF_PREFIX, build_report, finalize_state
from cellmeta import build_cell_meta, cell_rows, cell_stats, json_safe
from matrix import build_matrix, cell_detail
from margin import (analyze as analyze_margin, compare as compare_margin,
                    DEFAULT_FACTORS, COLUMNS as MARGIN_COLUMNS,
                    CASE_NAMES as MARGIN_CASES, MODE_INFO as MARGIN_MODE_INFO,
                    DEFAULT_MODE as MARGIN_DEFAULT_MODE)
from iteration import solve

CELL_META = build_cell_meta()


def _num(v):
    if v is None:
        return None
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, (int, float)):
        return v
    s = str(v).strip()
    if s == "" or s.lower() in ("none", "null", "auto"):
        return None
    try:
        f = float(s)
        return int(f) if f.is_integer() else f
    except ValueError:
        return s


def clean_params(raw):
    out = {}
    for k, v in (raw or {}).items():
        if k not in BY_KEY or k == "case":
            continue
        v = _num(v)
        if v is not None:
            out[k] = v
    return out


def clean_constants(raw):
    out = {}
    for k, v in (raw or {}).items():
        if k in ENGINE_CONSTANTS:
            v = _num(v)
            if v is not None:
                out[k] = v
    return out


def schema():
    items = []
    for p in PARAMS:
        derived = p.derive is not None
        items.append(OrderedDict([
            ("key", p.key), ("cell", p.cell), ("name", p.name),
            ("unit", p.unit), ("group", p.group), ("kind", p.kind),
            ("choices", list(p.choices)), ("rule", p.rule),
            ("depends_names", dependency_names(p.key)),
            ("note", p.note), ("derived", derived),
            ("default", DEFAULTS.get(p.key) if derived else p.default),
            ("auto_default", derived),
        ]))
    consts = [OrderedDict([("key", k), ("default", v)])
              for k, v in ENGINE_CONSTANTS.items()]
    return OrderedDict([
        ("ok", True), ("params", items), ("constants", consts),
        ("semi_auto_keys", list(SEMI_AUTO_KEYS)),
        ("dn_downstream_keys", list(DN_DOWNSTREAM_KEYS)),
        ("dependencies", dependency_graph()),
        ("excel_baseline", OrderedDict(EXCEL_BASELINE)),
        ("default_mode", "recommend"),
        ("default_mode_note", "半自动项默认按推荐值/公式自动填充并随产量快速随动；"
                              "点「Excel 基准」可一键切回原表输入，用于逐格对齐排查。"),
        ("cases", [OrderedDict([("id", i), ("name", n)])
                   for i, n in ((1, "工况1 碱液-冷却水"),
                                (2, "工况2 湿氢气冷凝"),
                                (3, "工况3 纯氢气"))]),
        ("sheets", list(SHEET_OF_PREFIX.values())),
        ("margin", OrderedDict([
            ("base_factor", ENGINE_CONSTANTS["FLOW_MARGIN"]),
            ("factors", list(DEFAULT_FACTORS)),
            ("cases", [OrderedDict([("id", k), ("name", v)])
                       for k, v in MARGIN_CASES.items()]),
            ("columns", [OrderedDict([("key", k), ("name", n), ("unit", u),
                                      ("note", note), ("cell", cell)])
                         for k, n, u, note, cell in MARGIN_COLUMNS]),
            ("modes", list(MARGIN_MODE_INFO.values())),
            ("default_mode", MARGIN_DEFAULT_MODE),
            ("mode_choices", list(MARGIN_MODE_INFO) + ["both"]),
        ])),
    ])


def health():
    return {"ok": True, "version": "2.2.0-PWA", "derive_locked": True,
            "matrix": True, "cell_margin": True, "report_html": True,
            "cells": len(CELL_META),
            "params": len(PARAMS), "sheets": len(SHEET_OF_PREFIX)}


def dispatch(path, payload):
    p = payload or {}
    if path == "/api/health":
        return health()
    if path == "/api/schema":
        return schema()
    if path == "/api/derive":
        ov = clean_params(p.get("params"))
        if p.get("case") is not None:
            ov["case"] = int(p["case"])
        raw_locked = p.get("locked")
        anchor_keys = [k for k in ov if BY_KEY[k].derive is not None]
        if isinstance(raw_locked, list):
            anchor_keys += [k for k in raw_locked
                            if isinstance(k, str) and k in BY_KEY
                            and BY_KEY[k].derive is not None]
        locked = list(dict.fromkeys(k for k in anchor_keys if k in ov))
        vals = derive_defaults(ov, locked=locked)
        return {"ok": True, "case": ov.get("case", 1),
                "semi_auto_keys": list(SEMI_AUTO_KEYS),
                "values": vals, "locked": locked,
                "anchors": OrderedDict((k, vals[k]) for k in locked)}
    if path in ("/api/result", "/api/cell_detail"):
        case = int(p.get("case", 1))
        ov, cov = clean_params(p.get("params")), clean_constants(p.get("constants"))
        cfg = get_config(dict(ov, case=case))
        return cell_detail(case=case, params=ov, constants=cov,
                           dn=cfg["shell_dn"] if path == "/api/result" else p.get("dn"),
                           b=cfg["baffle_pitch"] if path == "/api/result" else p.get("b"),
                           wall=cfg["shell_wall"] if path == "/api/result" else p.get("wall"),
                           with_cases=bool(p.get("with_cases")))
    if path == "/api/matrix":
        return build_matrix(case=int(p.get("case", 1)),
                            params=clean_params(p.get("params")),
                            constants=clean_constants(p.get("constants")),
                            weights=p.get("weights"))
    if path == "/api/cell_margin":
        case = int(p.get("case", 1))
        ov, cov = clean_params(p.get("params")), clean_constants(p.get("constants"))
        dn, b = p.get("dn"), p.get("b")
        if dn is None or b is None:
            raise ValueError("cell_margin 需要 dn 与 b")
        geo = dict(ov or {})
        geo["shell_dn"] = int(dn)
        geo["baffle_pitch"] = float(b)
        if p.get("wall") is not None:
            geo["shell_wall"] = float(p["wall"])
        factors = [float(f) for f in (p.get("factors") or list(DEFAULT_FACTORS))]
        rep = compare_margin(cases=[case], factors=factors, overrides=geo,
                             const_overrides=cov or None)
        blk = rep["comparison"][0]
        basis = rep["modes"]["fixed_wc"]["cases"][0]["basis"]
        return OrderedDict([
            ("ok", True), ("title", "不同工况下冗余 · 当前换热器"),
            ("case", case), ("case_name", blk["case_name"]),
            ("target", OrderedDict([
                ("dn", int(dn)), ("b", float(b)),
                ("wall", float(p["wall"]) if p.get("wall") is not None else None),
                ("A_design", basis["A_design"]), ("L", basis["L_fixed"]),
                ("Nt", basis["Nt"])])),
            ("rows", blk["rows"]), ("factors", factors)])
    if path == "/api/margin":
        mode = p.get("mode") or MARGIN_DEFAULT_MODE
        if mode not in list(MARGIN_MODE_INFO) + ["both"]:
            raise ValueError("mode 只能是 fixed_wc / linked / both")
        cases = [int(c) for c in (p.get("cases") or [1, 2, 3])]
        factors = [float(f) for f in (p.get("factors") or list(DEFAULT_FACTORS))]
        kw = dict(cases=cases, factors=factors,
                  overrides=clean_params(p.get("params")) or None,
                  const_overrides=clean_constants(p.get("constants")) or None)
        return (compare_margin(**kw) if mode == "both"
                else analyze_margin(mode=mode, **kw))
    if path == "/api/report_html":
        from report import build_report_data
        from report_html import render_html
        case = int(p.get("case", 1))
        ov, cov = clean_params(p.get("params")), clean_constants(p.get("constants"))
        sel = p.get("selected")
        if isinstance(sel, dict):
            sel = {k: _num(v) for k, v in sel.items()
                   if v is not None and v != ""}
        step = p.get("normalize_step")
        step = _num(step) if step is not None else None
        manual_nt = p.get("manual_nt")
        manual_nt = int(manual_nt) if manual_nt not in (None, "") else None
        manual_L = p.get("manual_L")
        manual_L = _num(manual_L) if manual_L not in (None, "") else None
        data = build_report_data(
            case=case, params=ov, constants=cov,
            weights=p.get("weights"), selected=sel,
            normalize_step=step,
            normalize_mode=p.get("normalize_mode") or "nearest",
            calc_by=str(p.get("calc_by") or ""),
            calc_date=str(p.get("calc_date") or "") or None,
            report_title=str(p.get("report_title") or "").strip() or None,
            project_name=str(p.get("project_name") or "").strip() or None,
            device_name=str(p.get("device_name") or "").strip() or None,
            toc=bool(p.get("toc", True)),
            with_matrix=bool(p.get("with_matrix", False)),
            manual_nt=manual_nt, manual_L=manual_L)
        html = render_html(data)
        return OrderedDict([
            ("ok", True), ("title", data["info"]["title"]),
            ("filename", "%s.pdf" % data["info"]["title"]),
            ("html", html),
            ("nt", data["final"]["state"]["Nt"] if data.get("final") else data["state"]["Nt"]),
            ("modules", ["report", "report_html", "tube_layout_fig", "mathml"]),
        ])
    if path == "/api/calc":
        case = int(p.get("case", 1))
        ov, cov = clean_params(p.get("params")), clean_constants(p.get("constants"))
        builder = excel_config if p.get("baseline") else get_config
        cfg = builder(dict(ov, case=case))
        res = solve(cfg, get_constants(cov or None))
        rep = build_report(res)
        rows = cell_rows(rep["state"], CELL_META, case=case)
        return {"ok": True, "case": case, "warnings": validate(cfg),
                "report": rep, "cells": rows, "cell_stats": cell_stats(rows)}
    raise ValueError("未知接口 " + path)


def dispatch_json(path, payload_json):
    """返回 JSON 字符串，供 JS 端 JSON.parse。入参为 JSON 文本。"""
    try:
        payload = json.loads(payload_json) if isinstance(payload_json, str) else (payload_json or {})
        return json.dumps(json_safe(dispatch(path, payload)), ensure_ascii=False)
    except Exception as e:
        import traceback
        return json.dumps({"ok": False, "error": str(e),
                           "trace": traceback.format_exc(limit=6)}, ensure_ascii=False)
