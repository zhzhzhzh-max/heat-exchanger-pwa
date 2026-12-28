# -*- coding: utf-8 -*-
r"""
换热器设计计算表 V4 · 报告 HTML 预览渲染（PWA 用，纯 Python）
=========================================================
把 report.build_report_data() 的数据渲染成独立 HTML 文档：
  · 版式对应电脑端 Word 报告（封面 → 可选目录 → 第一~九章与表格/公式/布管图）；
  · 公式用浏览器原生 MathML（mathml.py），统一正体、居中排版；
  · 布管示意图用内联 SVG 绘制（复用 tube_layout_fig.layout_data 的管位）；
  · 顶部带「另存为 PDF / 打印」按钮，浏览器打印对话框即可存 PDF（@page A4，
    打印时自动隐藏按钮栏）；
  · 章节与表/图编号按实际输出连续重排（不输出的章节不占号）。
"""
from __future__ import annotations

import html as _html
import math
import re
from collections import OrderedDict

from mathml import render_inline, latex_to_mathml

__all__ = ["render_html"]

# ---------------------------------------------------------------- 连续编号
_CN_NUM = "一二三四五六七八九十"
_SEC_PREFIX = re.compile(r"^[一二三四五六七八九十]+、\s*")
_CAP_PREFIX = {"表": re.compile(r"^表\s*\d+\s*[：:]\s*"),
               "图": re.compile(r"^图\s*\d+\s*[：:]\s*")}


def _cn(n):
    return _CN_NUM[n - 1] if 1 <= n <= len(_CN_NUM) else str(n)


def _next_seq(doc, key):
    doc.seq[key] += 1
    return doc.seq[key]


def _renumber_caption(doc, caption, kind):
    if not caption:
        return None
    caption = str(caption)
    m = _CAP_PREFIX[kind].match(caption)
    if not m:
        return caption
    return "%s %d：%s" % (kind, _next_seq(doc, "table" if kind == "表" else "figure"),
                         caption[m.end():])


def _E(s):
    return _html.escape("" if s is None else str(s), quote=True)


# ---------------------------------------------------------------- 布管 SVG
def _svg_layout(d):
    R = float(d["R_shell"])
    pad = R * 0.10
    draw = 2.0 * (R + pad)
    panel_w = max(R * 1.62, 250.0)
    W = draw + panel_w
    H = draw
    fs = max(10.0, R * 0.080)
    sw_shell = max(1.2, R * 0.011)
    sw_tube = max(0.55, float(d["do"]) * 0.040)

    col_shell, col_limit = "#1f4e99", "#b23a9a"
    col_tube, col_rod, col_bundle = "#c83232", "#1f6fd0", "#b8b8b8"

    out = []
    out.append('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 %.1f %.1f" '
               'role="img" aria-label="管板布管示意图">' % (W, H))
    out.append('<rect x="0" y="0" width="%.1f" height="%.1f" fill="#ffffff"/>' % (W, H))
    out.append('<g transform="translate(%.2f,%.2f)">' % (R + pad, R + pad))

    out.append('<circle cx="0" cy="0" r="%.2f" fill="none" stroke="%s" stroke-width="%.2f"/>'
               % (R, col_shell, sw_shell))
    out.append('<circle cx="0" cy="0" r="%.2f" fill="none" stroke="%s" stroke-width="%.2f"/>'
               % (d["R"], col_limit, sw_shell * 0.85))
    out.append('<circle cx="0" cy="0" r="%.2f" fill="none" stroke="%s" stroke-width="%.2f" '
               'stroke-dasharray="%.1f %.1f"/>'
               % (d["R_bundle"], col_bundle, sw_shell * 0.5, fs * 0.35, fs * 0.25))

    # 中心线
    cl = R + pad * 0.35
    out.append('<line x1="%.2f" y1="0" x2="%.2f" y2="0" stroke="#999" stroke-width="%.2f" '
               'stroke-dasharray="%.1f %.1f %.1f %.1f"/>'
               % (-cl, cl, sw_tube * 0.6, fs * 0.5, fs * 0.15, fs * 0.1, fs * 0.15))
    out.append('<line x1="0" y1="%.2f" x2="0" y2="%.2f" stroke="#999" stroke-width="%.2f" '
               'stroke-dasharray="%.1f %.1f %.1f %.1f"/>'
               % (-cl, cl, sw_tube * 0.6, fs * 0.5, fs * 0.15, fs * 0.1, fs * 0.15))

    # 双管程中心隔板带
    if int(d.get("passes", 1)) == 2 and float(d.get("half_lane", 0)) > 0:
        hl = float(d["half_lane"])
        rb = float(d["R_bundle"])
        out.append('<rect x="%.2f" y="%.2f" width="%.2f" height="%.2f" fill="#dfe8f5" '
                   'fill-opacity="0.65" stroke="none"/>' % (-hl, -rb, 2 * hl, 2 * rb))
        out.append('<line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f" stroke="%s" '
                   'stroke-width="%.2f" stroke-dasharray="%.1f %.1f"/>'
                   % (-hl, -rb, -hl, rb, col_shell, sw_shell * 0.5, fs * 0.4, fs * 0.25))
        out.append('<line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f" stroke="%s" '
                   'stroke-width="%.2f" stroke-dasharray="%.1f %.1f"/>'
                   % (hl, -rb, hl, rb, col_shell, sw_shell * 0.5, fs * 0.4, fs * 0.25))

    # 列管
    rt = float(d["do"]) / 2.0
    for x, y in d["tubes"]:
        out.append('<circle cx="%.2f" cy="%.2f" r="%.2f" fill="#ffffff" '
                   'stroke="%s" stroke-width="%.2f"/>'
                   % (x, y, rt, col_tube, max(0.5, sw_tube)))
    # 拉杆
    rr = float(d["d_rod"]) / 2.0
    for x, y in d["rods"]:
        out.append('<circle cx="%.2f" cy="%.2f" r="%.2f" fill="%s" stroke="%s" '
                   'stroke-width="%.2f"/>' % (x, y, rr, col_rod, col_rod,
                                               max(0.5, sw_tube * 0.6)))
    out.append('</g>')

    # 右侧参数框
    tx = draw + fs * 0.5
    y = fs * 1.45
    lh = fs * 1.52
    tri = "正三角形" if int(d.get("mode", 1)) == 1 else "正方形"
    lines = [
        ("DN%d · %s" % (int(d["dn"]), tri), True, fs),
        ("中心%s" % ("空洞" if d.get("center_hole") else "有管"), False, fs * 0.95),
        ("列管数 Nt = %d 根" % int(d["nt"]), False, fs),
        ("（按 Nt 计算/绘制）", False, fs * 0.88),
        ("最大可布 = %d 根" % int(d.get("nt_max", d["nt"])), False, fs * 0.95),
    ]
    if int(d.get("nt_cut", 0)) > 0:
        lines.append(("已外缘删减 %d 根" % int(d["nt_cut"]), False, fs * 0.95))
    lines += [
        ("拉杆 = %d 根 (Φ%g)" % (int(d["n_rods"]), float(d["d_rod"])), False, fs * 0.95),
        ("管心距 pt = %g mm" % float(d["pt"]), False, fs * 0.95),
        ("边缘距 b3 = %g mm" % float(d["b3"]), False, fs * 0.95),
        ("管长 L = %g m" % float(d["L"]), False, fs * 0.95),
        ("管程 = %d" % int(d.get("passes", 1)), False, fs * 0.95),
    ]
    for text, bold, sz in lines:
        out.append('<text x="%.1f" y="%.1f" font-size="%.1f" fill="#111" '
                   'font-family="SimSun, \'Noto Sans CJK SC\', \'Microsoft YaHei\', sans-serif"%s>%s</text>'
                   % (tx, y, sz, ' font-weight="bold"' if bold else "", _E(text)))
        y += lh if bold else lh * 0.92

    # 图例
    y += fs * 0.55
    legend = [
        ("line", col_shell, "最大外缘（壳体内径）"),
        ("line", col_limit, "排布外缘（管心极限）"),
        ("circle", col_tube, "列管"),
        ("dot", col_rod, "拉杆"),
    ]
    for kind, color, label in legend:
        if kind == "line":
            out.append('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="%s" '
                       'stroke-width="%.2f"/>' % (tx, y - fs * 0.3, tx + fs * 0.9, y - fs * 0.3,
                                                  color, sw_shell * 0.8))
        elif kind == "circle":
            out.append('<circle cx="%.1f" cy="%.1f" r="%.1f" fill="none" stroke="%s" '
                       'stroke-width="%.2f"/>' % (tx + fs * 0.45, y - fs * 0.3, fs * 0.28,
                                                  color, max(0.7, sw_tube * 1.1)))
        else:
            out.append('<circle cx="%.1f" cy="%.1f" r="%.1f" fill="%s"/>'
                       % (tx + fs * 0.45, y - fs * 0.3, fs * 0.22, color))
        out.append('<text x="%.1f" y="%.1f" font-size="%.1f" fill="#333" '
                   'font-family="SimSun, \'Noto Sans CJK SC\', \'Microsoft YaHei\', sans-serif">%s</text>'
                   % (tx + fs * 1.15, y, fs * 0.88, _E(label)))
        y += lh * 0.9

    if not d.get("count_ok", True):
        out.append('<text x="%.1f" y="%.1f" font-size="%.1f" fill="#c00000" '
                   'font-family="SimSun, \'Noto Sans CJK SC\', sans-serif">'
                   '注：手动列管数超出当前布置的最大列管数，请核对</text>'
                   % (tx, y, fs * 0.88))

    out.append('</svg>')
    return "".join(out)


# ---------------------------------------------------------------- 公式分行
_MATH_TOKEN = re.compile(r"\$([^$]+)\$")
_FORMULA_CHUNK = re.compile(r"=|<|>|\\leq|\\geq|\\le\b|\\ge\b")
_LABEL_ONLY = re.compile(r"^[^$]{1,8}[：:]$")


def _chunk_count(seg):
    n = 0
    for m in _MATH_TOKEN.finditer(seg):
        if _FORMULA_CHUNK.search(m.group(1)):
            n += 1
    return n


def _is_pure_math(seg):
    rest = _MATH_TOKEN.sub("", seg).strip()
    return rest == "" or bool(_LABEL_ONLY.match(rest))


def split_formula_lines(text):
    r"""把一行内的多个公式拆成多行：尽量一个公式一行，最多 2 个公式一行。

    与电脑版 docx_format.split_formula_lines 同规则：仅在 $...$ 之外、
    括号之外的 ，/； 处切分；一行最多 2 个公式块，只有两段均为
    "纯公式/短标签 + 短公式" 时才并排。
    """
    text = "" if text is None else str(text)
    segs = []
    buf = []
    in_math = False
    depth = 0
    for ch in text:
        if ch == "$":
            in_math = not in_math
            buf.append(ch)
            continue
        if not in_math:
            if ch in "（(【[":
                depth += 1
            elif ch in "）)】]":
                depth = max(0, depth - 1)
            elif depth == 0 and ch in "，；;":
                seg = "".join(buf).strip()
                if seg:
                    segs.append([seg, ch])
                buf = []
                continue
        buf.append(ch)
    tail = "".join(buf).strip()
    if tail:
        segs.append([tail, ""])

    lines, cur = [], []

    def flush():
        if cur:
            out = ""
            for i, (s, d) in enumerate(cur):
                out += s
                if i < len(cur) - 1:
                    out += d or "，"
            lines.append(out.strip())
            cur.clear()

    def cur_chunks():
        return sum(_chunk_count(s) for s, _ in cur)

    for seg, delim in segs:
        c = _chunk_count(seg)
        if c == 0 or not cur:
            cur.append([seg, delim])
            continue
        k = cur_chunks()
        cur_len = sum(len(s) for s, _ in cur)
        if k == 0:
            cur.append([seg, delim])
            continue
        cur_has_eq = any("=" in s for s, _ in cur)
        if k + c <= 2 and (not cur_has_eq or (
                k == 1 and c == 1 and _is_pure_math(seg) and _is_pure_math(cur[-1][0])
                and cur_len <= 28 and len(seg) <= 28 and cur_len + len(seg) <= 56)):
            cur.append([seg, delim])
            continue
        flush()
        cur.append([seg, delim])
    flush()
    return lines or [text]


# ---------------------------------------------------------------- HTML 文档
class _HtmlDoc:
    def __init__(self, title):
        self.title = title
        self.seq = {"sec": 0, "table": 0, "figure": 0}
        self.body = []
        self.toc = []

    # ---- 基本块
    def raw(self, s):
        self.body.append(s)

    def plain(self, text, cls=""):
        """不缩进段落（项目名称/设备名称等）。"""
        self.body.append('<p class="plain%s">%s</p>' % (
            (" " + cls) if cls else "", render_inline(text)))

    def h1(self, text):
        text = str(text)
        m = _SEC_PREFIX.match(text)
        if m:
            num = _next_seq(self, "sec")
            show = "%s、%s" % (_cn(num), text[m.end():])
        else:
            show = text
        anchor = "sec-%d" % (len(self.toc) + 1)
        self.toc.append((anchor, show))
        self.body.append('<h1 id="%s">%s</h1>' % (anchor, render_inline(show)))

    def h2(self, text):
        self.body.append('<h2>%s</h2>' % render_inline(str(text)))

    def para(self, text, bold=False):
        self.body.append('<p%s>%s</p>' % (
            ' class="bold"' if bold else "", render_inline(text)))

    def caption(self, text):
        self.body.append('<div class="caption">%s</div>' % render_inline(text))

    def table(self, headers, rows, caption=None, widths=None):
        parts = ['<div class="tbl-wrap">']
        if caption:
            parts.append('<div class="caption">%s</div>'
                         % render_inline(_renumber_caption(self, caption, "表")))
        parts.append('<table><thead><tr>')
        for h in headers:
            parts.append('<th>%s</th>' % render_inline(str(h)))
        parts.append('</tr></thead><tbody>')
        for row in rows:
            parts.append('<tr>')
            for i in range(len(headers)):
                val = row[i] if i < len(row) else ""
                parts.append('<td>%s</td>' % render_inline(
                    "" if val is None else str(val)))
            parts.append('</tr>')
        parts.append('</tbody></table></div>')
        self.body.append("".join(parts))

    def calc(self, title, formula, subst):
        parts = ['<div class="calc">',
                 '<p class="calc-title"><b>%s</b></p>' % render_inline(title + "：")]
        for line in split_formula_lines(formula):
            parts.append('<div class="formula">%s</div>' % render_inline(line))
        for i, line in enumerate(split_formula_lines(subst)):
            parts.append('<div class="calc-sub">%s</div>'
                         % render_inline(("代入：" if i == 0 else "") + line))
        parts.append('</div>')
        self.body.append("".join(parts))

    def figure(self, layout, caption):
        self.body.append(
            '<div class="figure-wrap">'
            '<div class="figure">%s</div>'
            '<div class="caption">%s</div>'
            '</div>' % (_svg_layout(layout),
                        render_inline(_renumber_caption(self, caption, "图"))))

    # ---- 组装
    def finish(self, toc=True, cover_info=""):
        title_html = '<div class="doc-title">%s</div>' % _E(self.title)
        info_html = ('<div class="cover-info">%s</div>' % cover_info) if cover_info else ""
        if toc:
            # 封面页：大标题 + 项目名称/设备名称/报告日期/计算人，同页；之后才是目录页
            cover = '<div class="page cover-page">%s%s</div>' % (title_html, info_html)
            lis = "".join('<li><a href="#%s">%s</a></li>'
                          % (a, render_inline(t)) for a, t in self.toc)
            toc_html = ('<div class="page toc-page"><div class="toc-title">目录</div>'
                        '<ul class="toc-list">%s</ul></div>' % lis)
            content = '<div class="page content-page">%s</div>' % "".join(self.body)
        else:
            # 与电脑版一致：不生成目录时不单独设封面页，大标题下直接接封面信息与正文
            cover = ""
            toc_html = ""
            content = ('<div class="page content-page">%s%s%s</div>'
                       % (title_html.replace('class="doc-title"',
                                             'class="doc-title doc-title-inline"'),
                          info_html, "".join(self.body)))
        return (_HTML_HEAD % _E(self.title)) + _TOOLBAR + cover + toc_html + content + \
            "</body></html>"


_HTML_HEAD = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>%s</title>
<style>
@page { size: A4; margin: 2.54cm 3.17cm; }
html { background: #e9ecef; }
body { margin: 0; color: #000; background: #e9ecef;
  font-family: "SimSun", "宋体", "Songti SC", "Noto Serif CJK SC",
               "Microsoft YaHei", serif;
  font-size: 12pt; line-height: 1.5; }
.page { background: #fff; max-width: 21cm; margin: 16px auto; padding: 2.54cm 3.17cm;
  box-sizing: border-box; box-shadow: 0 2px 12px rgba(0,0,0,.12); }
.cover-page { min-height: 24cm; }
.doc-title { font-size: 26pt; font-weight: bold; text-align: center; line-height: 1.5;
  padding-top: 3.5cm; }
.doc-title-inline { padding-top: 0; margin: 0 0 6pt; }
.cover-info { margin-top: 1.6em; }
.cover-info p { text-indent: 0; text-align: left; }
.doc-title-inline + .cover-info { margin-top: 6pt; }
h1 { font-size: 16pt; font-weight: bold; margin: 1.1em 0 0.45em; line-height: 1.5;
  break-after: avoid; }
h2 { font-size: 15pt; font-weight: bold; margin: 0.9em 0 0.35em; line-height: 1.5;
  break-after: avoid; }
p { margin: 0; text-indent: 2em; text-align: left; line-height: 1.5; }
p.plain { text-indent: 0; }
p.bold { font-weight: bold; }
.caption { font-size: 10.5pt; text-align: center; margin: 4pt 0 2pt; line-height: 1.5;
  text-indent: 0; }
.tbl-wrap { margin: 0 0 10pt; break-inside: avoid; }
table { width: 100%%; border-collapse: collapse; table-layout: auto;
  margin: 0 auto; font-size: 10.5pt; line-height: 1.4; }
th, td { padding: 3pt 4pt; text-align: center; vertical-align: middle; border: none; }
thead th { border-top: 1.5pt solid #000; border-bottom: 0.75pt solid #000;
  font-weight: bold; }
tbody tr:last-child td { border-bottom: 1.5pt solid #000; }
.calc { margin: 4pt 0 6pt; break-inside: avoid; }
.calc-title { text-indent: 2em; margin: 0; }
.formula { text-align: center; text-indent: 0; margin: 1pt 0; }
.calc-sub { text-align: center; text-indent: 0; margin: 1pt 0; }
math { font-family: "Cambria Math", "Times New Roman", "STIX Two Math", serif;
  font-size: 1em; }
math mi, math mn, math mo, math mtext { font-style: normal; }
.figure-wrap { margin: 8pt 0 6pt; text-align: center; break-inside: avoid; }
.figure { text-align: center; }
.figure svg { width: 14.5cm; max-width: 100%%; height: auto; }
.toc-page { min-height: 12cm; }
.toc-title { font-size: 16pt; font-weight: bold; text-align: center; margin: 0.5em 0 1em;
  letter-spacing: 0.5em; }
.toc-list { list-style: none; padding: 0; margin: 0; }
.toc-list li { margin: 4pt 0; }
.toc-list a { color: #000; text-decoration: none; }
@media print {
  html, body { background: #fff; }
  .page { max-width: none; margin: 0; padding: 0; box-shadow: none; }
  .cover-page { min-height: 0; height: 100vh; break-after: page; page-break-after: always; }
  .toc-page { min-height: 0; break-after: page; page-break-after: always; }
  .no-print { display: none !important; }
  a { color: #000; text-decoration: none; }
}
</style>
</head><body>
"""

_TOOLBAR = """<div class="no-print toolbar" style="position:sticky;top:0;z-index:99;background:#1e6fd9;
color:#fff;padding:8px 16px;display:flex;align-items:center;justify-content:space-between;
font-family:'Microsoft YaHei',sans-serif;font-size:13px">
<span>报告预览（A4 版式）</span>
<span><button onclick="window.print()" style="background:#fff;color:#1e6fd9;border:none;
border-radius:4px;padding:6px 14px;font-size:13px;cursor:pointer;font-weight:bold">
另存为 PDF / 打印</button></span>
</div>
"""


# ---------------------------------------------------------------- 兼容包装
def _h1(doc, text):
    return doc.h1(text)


def _h2(doc, text):
    return doc.h2(text)


def _para(doc, text="", size=12, bold=False, align=None, color=None,
          space_after=0, space_before=0):
    return doc.para(text, bold=bold)


def _table(doc, headers, rows, caption=None, widths=None):
    return doc.table(headers, rows, caption=caption)


def _calc(doc, title_latex, formula_latex, subst_latex):
    return doc.calc(title_latex, formula_latex, subst_latex)


def _figure(doc, layout, caption):
    return doc.figure(layout, caption)


# ---------------------------------------------------------------- 数值格式
def _fmt(v, nd=4):
    """纯文本数值格式化（用于普通叙述拼接）。"""
    if v is None:
        return "—"
    if isinstance(v, str):
        return v
    if isinstance(v, bool):
        return "是" if v else "否"
    if isinstance(v, float):
        s = ("%." + str(nd) + "f") % v
        return s.rstrip("0").rstrip(".") if "." in s else s
    return str(v)


def _nv(v, nd=4):
    """纯 LaTeX 数值片段（不含 $）：大数/极小数用 a\\times10^{n} 排成上标。
    用于嵌入已含 $...$ 的公式字符串中。"""
    if v is None:
        return "—"
    if isinstance(v, str):
        return v
    if isinstance(v, bool):
        return "是" if v else "否"
    if isinstance(v, (int, float)):
        fv = float(v)
        if fv != 0 and (abs(fv) >= 1e5 or abs(fv) < 1e-3):
            mant, exp = ("%.5e" % fv).split("e")
            mant = mant.rstrip("0").rstrip(".")
            return r"%s\times10^{%d}" % (mant, int(exp))
        return _fmt(v, nd)
    return str(v)


def _n(v, nd=4):
    """表格单元格数值：需要公式排版时自动包 $...$。"""
    s = _nv(v, nd)
    return "$%s$" % s if ("\\" in s or "^" in s or "_" in s) else s


def _fv(f, addr, nd=4):
    """从公式变量表取内核地址的值，返回纯 LaTeX 片段（供嵌入公式）。"""
    return _nv(f.get(addr), nd)


def _nusselt_expr(f):
    band = f.get("AUX.C13_band")
    if band == "laminar":
        return (r"$Re<2300$ 层流：$Gz=\dfrac{Re\,Pr\,d_i}{L}$，"
                r"$Nu=1.86\,Gz^{1/3}$（$Gz\leq10$ 取 $3.66$）")
    if band == "linear":
        return (r"$2300\leq Re\leq10000$ 端点线性插值："
                r"$w=\dfrac{Re-2300}{10000-2300}$，"
                r"$Nu=(1-w)Nu_{\mathrm{lam},2300}+w\,Nu_{\mathrm{turb},10000}$")
    return (r"$Re>10000$ 湍流（Gnielinski）：$f=(0.79\ln Re-1.64)^{-2}$，"
            r"$Nu=\dfrac{(f/8)(Re-1000)Pr}{1+12.7\sqrt{f/8}\,(Pr^{2/3}-1)}"
            r"\left[1+\left(\dfrac{d_i}{N_t}\right)^{2/3}\right]$")


def _nusselt_subst(f):
    band = f.get("AUX.C13_band")
    if band == "laminar":
        return (r"$Nu=%s$，$\alpha_i=\dfrac{Nu\,\lambda_i}{d_i}=%s\ \mathrm{W/(m^2\cdot K)}$"
                % (_fv(f, "AUX.C13_Nu", 2), _fv(f, "K.C13", 2)))
    if band == "linear":
        return (r"$w=%s$，$Nu_{\mathrm{lam},2300}=%s$，$Nu_{\mathrm{turb},10000}=%s$，"
                r"$Nu=%s$，$\alpha_i=\dfrac{Nu\,\lambda_i}{d_i}=%s\ \mathrm{W/(m^2\cdot K)}$"
                % (_fv(f, "AUX.C13_w", 3), _fv(f, "AUX.C13_Nu_lam_2300", 2),
                   _fv(f, "AUX.C13_Nu_turb_10000", 2), _fv(f, "AUX.C13_Nu", 2),
                   _fv(f, "K.C13", 2)))
    return (r"$f=%s$，$Nu=%s$，$\alpha_i=\dfrac{Nu\,\lambda_i}{d_i}=%s\ \mathrm{W/(m^2\cdot K)}$"
            % (_fv(f, "AUX.C13_f_re", 5), _fv(f, "AUX.C13_Nu", 2),
               _fv(f, "K.C13", 2)))


def _calc_heat(doc, case, f):
    _h2(doc, "计算过程与公式")
    if case == 2:
        _calc(doc, r"冷凝段放热量 $Q_{cond}$",
              r"$Q_{cond}=m_{cond}\left[r+c_{p,f}(T_1-t_2)\right]$"
              r"（$r$ 为汽化潜热，$\mathrm{J/kg}$；$c_{p,f}$ 按 $(T_1+t_2)/2$ 查取）",
              r"$%s\times\left[%s+%s\times(%s-%s)\right]=%s\ \mathrm{W}$"
              % (_fv(f, "S.D61", 5), _fv(f, "S.D56", 1),
                 _fv(f, "AUX.cp_film_cond", 3), _fv(f, "S.D12", 1),
                 _fv(f, "S.D15", 1), _fv(f, "S.D62", 2)))
        _calc(doc, r"显热段放热量 $Q_{sens}$",
              r"$Q_{sens}=(m_h-m_{cond})\,c_{p,mix}(T_1-T_2)$",
              r"$(%s-%s)\times%s\times(%s-%s)=%s\ \mathrm{W}$"
              % (_fv(f, "S.D11", 5), _fv(f, "S.D61", 5), _fv(f, "S.D48", 3),
                 _fv(f, "S.D12", 1), _fv(f, "S.D13", 1), _fv(f, "S.D63", 2)))
        _calc(doc, r"总换热量 $Q$", r"$Q=Q_{sens}+Q_{cond}$",
              r"$%s+%s=%s\ \mathrm{W}$"
              % (_fv(f, "S.D63", 2), _fv(f, "S.D62", 2), _fv(f, "S.D64", 2)))
    else:
        cpk = "S.D44" if case == 1 else "S.D48"
        _calc(doc, r"总换热量 $Q$", r"$Q=m_h\,c_{p,h}(T_1-T_{2,\mathrm{spec}})$",
              r"$%s\times%s\times(%s-%s)=%s\ \mathrm{W}$"
              % (_fv(f, "S.D11", 5), _fv(f, cpk, 3), _fv(f, "S.D12", 1),
                 _fv(f, "S.D13", 1), _fv(f, "S.D64", 2)))
    _calc(doc, r"冷却水质量流量 $W_c$",
          r"$W_c=\dfrac{Q}{c_{p,c}(t_2-t_1)}$",
          r"$\dfrac{%s}{%s\times(%s-%s)}=%s\ \mathrm{kg/s}$"
          % (_fv(f, "S.D64", 2), _fv(f, "S.D52", 3), _fv(f, "S.D15", 1),
             _fv(f, "S.D14", 1), _fv(f, "S.D65", 4)))


def _calc_lmtd(doc, f, inp):
    _h2(doc, "计算过程与公式")
    _calc(doc, r"端温差 $\Delta T_1$、$\Delta T_2$",
          r"逆流：$\Delta T_1=T_1-t_2$，$\Delta T_2=T_2-t_1$；"
          r"并流：$\Delta T_1=T_1-t_1$，$\Delta T_2=T_2-t_2$",
          r"$\Delta T_1=%s\ ^\circ\mathrm{C}$，$\Delta T_2=%s\ ^\circ\mathrm{C}$"
          % (_fv(f, "S.D66", 2), _fv(f, "S.D67", 2)))
    _calc(doc, r"逆流对数平均温差 $\Delta T_{lm}$",
          r"$\Delta T_{lm}=\dfrac{\Delta T_1-\Delta T_2}{\ln(\Delta T_1/\Delta T_2)}$"
          r"（$|\Delta T_1-\Delta T_2|<0.001$ 取 $\Delta T_1$）",
          r"$\dfrac{%s-%s}{\ln(%s/%s)}=%s\ ^\circ\mathrm{C}$"
          % (_fv(f, "S.D66", 2), _fv(f, "S.D67", 2),
             _fv(f, "S.D66", 2), _fv(f, "S.D67", 2), _fv(f, "S.D68", 3)))
    if _fmt(inp.get("passes")) == "2":
        _calc(doc, r"温差修正系数 $F$（双管程）",
              r"$R=\dfrac{T_1-T_2}{t_2-t_1}$，$P=\dfrac{t_2-t_1}{T_1-t_1}$，"
              r"$F=\dfrac{\dfrac{\sqrt{1+R^2}}{1-R}\ln\dfrac{1-RP}{1-P}}"
              r"{\ln\dfrac{2-P(1+R-\sqrt{1+R^2})}{2-P(1+R+\sqrt{1+R^2})}}$",
              r"$R=%s$，$P=%s$，$F=%s$"
              % (_fv(f, "AUX.LMTD_R", 4), _fv(f, "AUX.LMTD_P", 4),
                 _fv(f, "S.D69", 4)))
    else:
        _calc(doc, r"温差修正系数 $F$", r"单管程纯逆流基准 $F=1$",
              r"$F=%s$" % _fv(f, "S.D69", 4))
    _calc(doc, r"有效平均温差 $\Delta T_m$", r"$\Delta T_m=F\,\Delta T_{lm}$",
          r"$%s\times%s=%s\ ^\circ\mathrm{C}$"
          % (_fv(f, "S.D69", 4), _fv(f, "S.D68", 3), _fv(f, "S.D70", 3)))


def _calc_htc(doc, case, f, inp):
    _h2(doc, "计算过程与公式 · 雷诺数与传热系数")
    _calc(doc, r"管程流通面积 $A_t$ 与实际流速 $u_i$",
          r"$A_t=\dfrac{N_t\pi d_i^2}{4N_p}$，$u_i=\dfrac{m_t}{\rho_i A_t}$",
          r"$A_t=%s\ \mathrm{m^2}$，$u_i=\dfrac{%s}{%s\times%s}=%s\ \mathrm{m/s}$"
          % (_fv(f, "K.C4", 5), _fv(f, "K.C5", 4), _fv(f, "K.C6", 1),
             _fv(f, "K.C4", 5), _fv(f, "K.C10", 4)))
    _calc(doc, r"管程雷诺数 $Re_i$",
          r"$Re_i=\dfrac{\rho_i u_i d_i}{\mu_i}$",
          r"$\dfrac{%s\times%s\times%s}{%s}=%s$"
          % (_fv(f, "K.C6", 1), _fv(f, "K.C10", 4), _fv(f, "S.D24", 4),
             _fv(f, "K.C7", 6), _fv(f, "K.C11", 1)))
    _calc(doc, r"管程普朗特数 $Pr_i$",
          r"$Pr_i=\dfrac{c_{p,i}\mu_i}{\lambda_i}$",
          r"$\dfrac{%s\times%s}{%s}=%s$"
          % (_fv(f, "K.C9", 3), _fv(f, "K.C7", 6), _fv(f, "K.C8", 4),
             _fv(f, "K.C12", 3)))
    _calc(doc, r"管内努塞尔数 $Nu$ 与 $\alpha_i$",
          _nusselt_expr(f), _nusselt_subst(f))
    tri = _fmt(inp.get("arrangement")) == "1"
    de_expr = (r"$d_e=\dfrac{4\left(\frac{\sqrt{3}}{4}p_t^2-\frac{\pi}{8}d_o^2\right)}"
               r"{\frac{\pi}{2}d_o}$"
               if tri else r"$d_e=\dfrac{4\left(p_t^2-\frac{\pi}{4}d_o^2\right)}{\pi d_o}$")
    _calc(doc, r"壳程当量直径 $d_e$（%s）" % ("正三角形" if tri else "正方形"),
          de_expr, r"$d_e=%s\ \mathrm{m}$" % _fv(f, "K.C18", 4))
    _calc(doc, r"壳程流通面积 $A_s$ 与横流速度 $V$",
          r"$A_s=D_s B\left(1-\dfrac{d_o}{p_t}\right)$，$V=\dfrac{m_s}{\rho_s A_s}$",
          r"$A_s=%s\ \mathrm{m^2}$，$V=\dfrac{%s}{%s\times%s}=%s\ \mathrm{m/s}$"
          % (_fv(f, "K.C19", 5), _fv(f, "K.C20", 4), _fv(f, "K.C21", 1),
             _fv(f, "K.C19", 5), _fv(f, "K.C25", 4)))
    _calc(doc, r"壳程雷诺数 $Re_o$",
          r"$Re_o=\dfrac{\rho_s V d_e}{\mu_s}$",
          r"$\dfrac{%s\times%s\times%s}{%s}=%s$"
          % (_fv(f, "K.C21", 1), _fv(f, "K.C25", 4), _fv(f, "K.C18", 4),
             _fv(f, "K.C22", 6), _fv(f, "K.C26", 1)))
    _calc(doc, r"壳程普朗特数 $Pr_o$",
          r"$Pr_o=\dfrac{c_{p,s}\mu_s}{\lambda_s}$",
          r"$\dfrac{%s\times%s}{%s}=%s$"
          % (_fv(f, "K.C24", 3), _fv(f, "K.C22", 6), _fv(f, "K.C23", 4),
             _fv(f, "K.C27", 3)))
    kern = (r"$\alpha_o=0.36\,Re_o^{0.55}Pr_o^{1/3}\dfrac{\lambda_s}{d_e}$",
            r"$0.36\times%s^{0.55}\times%s^{1/3}\times\dfrac{%s}{%s}=%s\ \mathrm{W/(m^2\cdot K)}$"
            % (_fv(f, "K.C26", 1), _fv(f, "K.C27", 3), _fv(f, "K.C23", 4),
               _fv(f, "K.C18", 4), _fv(f, "K.C28", 2)))
    if case == 2:
        _calc(doc, r"壳侧 Kern 显热系数 $\alpha_{o,\mathrm{Kern}}$", *kern)
        ao, ao_val = r"\alpha_{o,CH}", _fv(f, "K.C32", 2)
    else:
        _calc(doc, r"壳侧对流换热系数 $\alpha_o$（Kern）", *kern)
        ao, ao_val = r"\alpha_o", _fv(f, "K.C28", 2)
    _calc(doc, r"总传热系数 $K$",
          r"$\dfrac{1}{K}=\dfrac{1}{\alpha_i}+R_{fi}\dfrac{d_o}{d_i}"
          r"+\dfrac{d_o\ln(d_o/d_i)}{2\lambda_w}+R_{fo}+\dfrac{1}{%s}$" % ao,
          r"$\dfrac{1}{%s}+%s\times\dfrac{%s}{%s}"
          r"+\dfrac{%s\ln(%s/%s)}{2\times%s}+%s+\dfrac{1}{%s}=\dfrac{1}{K}$，"
          r"$K=%s\ \mathrm{W/(m^2\cdot K)}$"
          % (_fv(f, "K.C13", 2), _fv(f, "S.D33", 5), _fv(f, "S.D23", 4),
             _fv(f, "S.D24", 4), _fv(f, "S.D23", 4), _fv(f, "S.D23", 4),
             _fv(f, "S.D24", 4), _fv(f, "K.C35", 1), _fv(f, "S.D34", 5),
             ao_val, _fv(f, "K.C36", 2)))


def _calc_area(doc, f):
    _h2(doc, "计算过程与公式")
    _calc(doc, r"理论所需换热面积 $A_{calc}$",
          r"$A_{calc}=\dfrac{Q}{K\,\Delta T_m}$",
          r"$\dfrac{%s}{%s\times%s}=%s\ \mathrm{m^2}$"
          % (_fv(f, "S.D64", 2), _fv(f, "K.C36", 2), _fv(f, "S.D70", 3),
             _fv(f, "S.D72", 3)))
    _calc(doc, r"实际换热面积 $A_d$ 与面积余量 $C_f$",
          r"$A_d=\pi d_o L N_t$，$C_f=\left(\dfrac{A_d}{A_{calc}}-1\right)\times100\%$",
          r"$\pi\times%s\times%s\times%s=%s\ \mathrm{m^2}$，"
          r"$C_f=\left(\dfrac{%s}{%s}-1\right)\times100\%%=%s\%%$"
          % (_fv(f, "S.D23", 4), _fv(f, "S.D36", 3), _fv(f, "S.D25", 0),
             _fv(f, "S.D73", 3), _fv(f, "S.D73", 3), _fv(f, "S.D72", 3),
             _fv(f, "S.D74", 2)))
    _para(doc, "说明：有效管长 $L$、折流板数量 $N_b$ 与端部净距 $g$ 按自洽关系 "
               "$L=(N_b-1)B+t_b+2g$ 确定（$g$ 为管板内表面至最近折流板边缘的净距，"
               "要求 $g\\ge 50\\ \\mathrm{mm}$，不足时逐块拆板）；以上直接列出最终设计成果。",
          size=10.5, space_after=3)


def _calc_temp(doc, case, f, inp):
    _h2(doc, r"出口温度反算（$\varepsilon$-NTU 法）")
    if case == 2:
        _para(doc, "工况 2 含冷凝相变，单相 $\\varepsilon$-NTU 反算不适用；"
                   "气相出口温度按下方冷凝计算节（等效 $C_{h,eff}$ + $\\varepsilon$-NTU）求得。",
              size=10.5, space_after=3)
        return
    cpk = "S.D44" if case == 1 else "S.D48"
    _calc(doc, r"两侧热容流率与热容比 $C_r$",
          r"$C_h=m_h c_{p,h}$，$C_c=W_c c_{p,c}$，$C_r=\dfrac{C_{\min}}{C_{\max}}$",
          r"$C_h=%s\times%s=%s\ \mathrm{W/K}$，$C_c=%s\times%s=%s\ \mathrm{W/K}$，"
          r"$C_r=%s$"
          % (_fv(f, "S.D11", 4), _fv(f, cpk, 3), _fv(f, "S.D81", 2),
             _fv(f, "S.D65", 4), _fv(f, "S.D52", 3), _fv(f, "S.D82", 2),
             _fv(f, "S.D85", 4)))
    _calc(doc, r"传热单元数 $NTU$", r"$NTU=\dfrac{K A_d}{C_{\min}}$",
          r"$\dfrac{%s\times%s}{%s}=%s$"
          % (_fv(f, "K.C36", 2), _fv(f, "S.D73", 3), _fv(f, "S.D83", 2),
             _fv(f, "S.D86", 4)))
    _calc(doc, r"换热器效能 $\varepsilon$",
          r"逆流：$\varepsilon=\dfrac{1-e^{-NTU(1-C_r)}}{1-C_r e^{-NTU(1-C_r)}}$"
          r"（$C_r=1$ 取 $\dfrac{NTU}{1+NTU}$）；"
          r"并流：$\varepsilon=\dfrac{1-e^{-NTU(1+C_r)}}{1+C_r}$",
          r"$\varepsilon=%s$" % _fv(f, "S.D87", 4))
    _calc(doc, r"换热量与热流体出口温度 $T_2'$",
          r"$Q_\varepsilon=\varepsilon C_{\min}(T_1-t_1)$，"
          r"$T_2'=T_1-\dfrac{Q_\varepsilon}{C_h}$，"
          r"$t_2'=t_1+\dfrac{Q_\varepsilon}{C_c}$",
          r"$Q_\varepsilon=%s\ \mathrm{W}$，$T_2'=%s-\dfrac{%s}{%s}=%s\ ^\circ\mathrm{C}$"
          r"（设计 $T_{2,\mathrm{spec}}=%s\ ^\circ\mathrm{C}$），$t_2'=%s\ ^\circ\mathrm{C}$"
          % (_fv(f, "S.D88", 2), _fv(f, "S.D12", 1), _fv(f, "S.D88", 2),
             _fv(f, "S.D81", 2), _fv(f, "S.D89", 2), _fv(f, "S.D13", 1),
             _fv(f, "S.D90", 2)))
    _calc(doc, r"热平衡误差 $\delta$",
          r"$\delta=\dfrac{|Q-W_c c_{p,c}(t_2-t_1)|}{Q}\times100\%$",
          r"$\dfrac{|%s-%s\times%s\times(%s-%s)|}{%s}\times100\%%=%s\%%$"
          % (_fv(f, "S.D64", 2), _fv(f, "S.D65", 4), _fv(f, "S.D52", 3),
             _fv(f, "S.D15", 1), _fv(f, "S.D14", 1), _fv(f, "S.D64", 2),
             _fv(f, "S.D91", 2)))


def _calc_condensation(doc, f):
    _h1(doc, r"冷凝计算过程与公式（Colburn-Hougen 法）")
    _para(doc, "以下为湿氢气冷凝的最终设计成果代入，界面温度 $T_i$ 与气相出口温度 "
               "$T_{g,out}$ 均由设计计算确定。",
          size=10.5, space_after=4)
    _calc(doc, r"混合气水蒸气摩尔分数 $y_v$ 与分压 $P_v$",
          r"$\bar{w}=\dfrac{w_{in}+w_{out}}{2}$，"
          r"$y_v=\dfrac{\bar{w}/M_{H_2O}}{\bar{w}/M_{H_2O}+(1-\bar{w})/M_{H_2}}$，"
          r"$P_v=y_v P$",
          r"$\bar{w}=%s$，$y_v=%s$，$P_v=%s\ \mathrm{Pa}$"
          % (_fv(f, "K.C45", 4), _fv(f, "K.C46", 4), _fv(f, "K.C47", 1)))
    _calc(doc, r"Antoine 饱和水蒸气压 $P_{vi}$（界面温度 $T_i$）",
          r"$P_{vi}=10^{8.07131-\frac{1730.63}{233.426+T_i}}\times133.322\ \mathrm{Pa}$",
          r"$T_i=%s\ ^\circ\mathrm{C}\ \rightarrow\ P_{vi}=%s\ \mathrm{Pa}$"
          % (_fv(f, "K.C50", 3), _fv(f, "K.C49", 1)))
    _calc(doc, r"传质系数 $k_c$（Lewis 关系）",
          r"$k_c=\dfrac{\alpha_{o,\mathrm{Kern}}}{\rho_{mix} c_{p,mix}}$",
          r"$\dfrac{%s}{%s\times%s}=%s\ \mathrm{m/s}$"
          % (_fv(f, "K.C28", 2), _fv(f, "K.C21", 2), _fv(f, "K.C24", 2),
             _fv(f, "K.C48", 6)))
    _calc(doc, r"Nusselt 膜冷凝系数 $h_{cond}$",
          r"$h_{cond}=0.725\left[\dfrac{\lambda_f^3\rho_f^2 g r}"
          r"{\mu_f d_e(T_i-T_w)}\right]^{1/4}$",
          r"$0.725\left[\dfrac{0.6^3\times1000^2\times9.81\times%s}"
          r"{0.0003\times%s\times(%s-%s)}\right]^{1/4}=%s\ \mathrm{W/(m^2\cdot K)}$"
          % (_fv(f, "S.D56", 1), _fv(f, "K.C18", 4), _fv(f, "K.C50", 3),
             _fv(f, "K.C43", 2), _fv(f, "K.C31", 2)))
    _calc(doc, r"界面温度 $T_i$（能量平衡）",
          r"$T_i=\dfrac{\alpha_{o,\mathrm{Kern}}T_g"
          r"+k_c M_w r(P_v-P_{vi})/(R T_{g,K})+h_{cond}T_w}"
          r"{\alpha_{o,\mathrm{Kern}}+h_{cond}}$，"
          r"并夹逼于 $[T_w+0.1,\ T_g-0.1]$",
          r"$T_g=%s\ ^\circ\mathrm{C}$，$T_w=%s\ ^\circ\mathrm{C}$，"
          r"$\rightarrow T_i=%s\ ^\circ\mathrm{C}$"
          r"（残余 $|q_{gas}-q_{film}|=%s\ \mathrm{W/m^2}$）"
          % (_fv(f, "K.C44", 2), _fv(f, "K.C43", 2), _fv(f, "K.C50", 3),
             _fv(f, "K.C58", 2)))
    _calc(doc, r"复合壳侧冷凝换热系数 $\alpha_{o,CH}$",
          r"$\alpha_{o,CH}=\dfrac{q_{gas}}{T_g-T_w}$，"
          r"$Re_o<2000$ 时乘 $0.7$ 折扣",
          r"$q_{gas}=%s\ \mathrm{W/m^2}$，$Re_o=%s$ "
          r"$\rightarrow\ \alpha_{o,CH}=%s\ \mathrm{W/(m^2\cdot K)}$"
          % (_fv(f, "K.C55", 1), _fv(f, "K.C26", 1), _fv(f, "K.C32", 2)))
    _calc(doc, r"气相出口温度 $T_{g,out}$（出口饱和含水率）",
          r"$P_{v,out}=\mathrm{Antoine}(T_{g,out})$，$y_{vo}=\dfrac{P_{v,out}}{P}$，"
          r"$w_{out}=\dfrac{y_{vo}M_{H_2O}}{y_{vo}M_{H_2O}+(1-y_{vo})M_{H_2}}$",
          r"$T_{g,out}=%s\ ^\circ\mathrm{C}\ \rightarrow\ P_{v,out}=%s\ \mathrm{Pa}$，"
          r"$y_{vo}=%s$，$w_{out}=%s$"
          % (_fv(f, "T.C16", 2), _fv(f, "T.C17", 1), _fv(f, "T.C18", 4),
             _fv(f, "T.C19", 4)))
    _calc(doc, r"冷凝量与总热负荷",
          r"$m_{cond}=m_{mix}w_{in}-\dfrac{m_{H_2}w_{out}}{1-w_{out}}$，"
          r"$Q=m_{mix}c_{p,mix}(T_1-T_{g,out})"
          r"+m_{cond}\left[r+c_{p,c}(T_{g,out}-t_2)\right]$",
          r"$m_{cond}=%s\ \mathrm{kg/s}$，$Q=%s\ \mathrm{W}$"
          % (_fv(f, "T.C22", 5), _fv(f, "T.C24", 2)))
    _calc(doc, r"气相出口温度 $\varepsilon$-NTU 校核",
          r"$C_{h,eff}=\dfrac{Q}{T_1-T_{g,out}}$，$NTU=\dfrac{K A_d}{C_{\min}}$，"
          r"$\varepsilon=f(NTU,C_r)$，$Q_{pred}=\varepsilon C_{\min}(T_1-t_1)$，"
          r"$T_{g,out}=T_1-\dfrac{Q_{pred}}{C_{h,eff}}$",
          r"$C_{h,eff}=%s\ \mathrm{W/K}$，$NTU=%s$，$\varepsilon=%s$，"
          r"$Q_{pred}=%s\ \mathrm{W}$，判据 $\dfrac{|Q-Q_{pred}|}{Q}=%s$"
          % (_fv(f, "T.C25", 2), _fv(f, "T.C31", 4), _fv(f, "T.C32", 4),
             _fv(f, "T.C33", 2), _fv(f, "T.C34", 5)))


def _section_margin(doc, m):
    """不同工况下冗余计算（锁定定稿换热器，两版口径，精简核心列）。"""
    if not m:
        return
    _h1(doc, "九、不同工况下冗余计算")
    _para(doc, "以定稿换热器（设计换热面积 $A_d=%s\\ \\mathrm{m^2}$、有效管长 "
               "$L=%s\\ \\mathrm{m}$、列管 $N_t=%s$ 根）为固定结构，按热负荷系数 "
               "$f$ 缩放工况，核算各档负荷下的面积冗余；基准 $f=%s$ 对应设计工况。"
          % (_nv(m["A_design"], 3), _nv(m["L_fixed"]), _fmt(m["Nt"]),
             _fmt(m["base_factor"])))
    _h2(doc, "计算过程与公式")
    _calc(doc, r"工况热负荷 $Q(f)$",
          r"$Q(f)=\dfrac{f}{f_0}\,Q_0$（$f_0=%s$ 为设计基准系数，$Q_0$ 为基准热负荷）"
          % _fmt(m["base_factor"]),
          r"基准 $Q_0=%s\ \mathrm{W}$"
          % _nv(m["modes"]["fixed_wc"]["rows"][0]["Q"], 2))
    _base_row = m["modes"]["fixed_wc"]["rows"][0]
    _calc(doc, r"所需换热面积 $A_{req}(f)$",
          r"$A_{req}(f)=\dfrac{Q(f)}{K(f)\,\Delta T_m}$，"
          r"$\Delta T_m$ 因进出口温度不变而取定稿值",
          r"基准 $f=%s$：$A_{req,0}=%s\ \mathrm{m^2}$；各档负荷代入下表"
          % (_fmt(_base_row["factor"]), _nv(_base_row["A_req"], 3)))
    _calc(doc, r"面积冗余 $C_f(f)$ 与判定",
          r"$C_f(f)=\left(\dfrac{A_d}{A_{req}(f)}-1\right)\times100\%$，"
          r"$C_f\geq5\%$ 合格，$C_f<0$ 面积不足",
          r"以 $A_d=%s\ \mathrm{m^2}$ 锁定，逐档负荷代入下表"
          % _nv(m["A_design"], 3))
    _para(doc, "两版口径：版A 固定冷却水流量（仅热流体侧换热系数随流量变化）；"
               "版B 冷却水流量随热负荷联动（管程与壳程换热系数均随流量重算）。",
          size=12)
    case = int(m.get("case", 1))
    t_col = (r"热流体计算温度 $T_{g,\mathrm{out}}$ (℃)" if case == 2
             else r"热流体计算温度 $T_2'$ (℃)")
    if case == 2:
        _para(doc, "表中热流体计算温度为各档负荷下按该版 $K(f)$、冷却水流量与设计面积，"
                   "由等效热容流率 $C_{h,\\mathrm{eff}}$ + $\\varepsilon$-NTU 迭代求得的气相出口温度。",
              size=10.5, space_after=3)
    else:
        _calc(doc, r"热流体计算温度 $T_2'(f)$",
              r"$NTU(f)=\dfrac{K(f)\,A_d}{C_{\min}}$，按逆流/并流 $\varepsilon$-NTU 关系求 $\varepsilon$，"
              r"$T_2'(f)=T_1-\dfrac{\varepsilon C_{\min}(T_1-t_1)}{C_h}$",
              r"按各版 $K(f)$ 与 $W_c$ 逐档代入下表"
              r"（$T_1$、$t_1$ 为设计值，基准行与第七章出口温度核验一致）")
    for ti, (mode, caption) in enumerate((
            ("fixed_wc", "表 9：不同工况下冗余（固定冷却水流量）"),
            ("linked", "表 10：不同工况下冗余（冷却水随热负荷联动）")), start=9):
        rows = m["modes"][mode]["rows"]
        _table(doc,
               [r"负荷系数 $f$", r"缩放 $f/f_0$", r"热负荷 $Q$ (W)", t_col,
                r"所需面积 $A_{req}$ (m²)", r"设计面积 $A_d$ (m²)",
                "面积冗余 (%)", "判定"],
               [[_n(r["factor"], 2), _n(r["scale"], 3), _n(r["Q"], 2),
                 _n(r["T2_calc"], 2), _n(r["A_req"], 3), _n(r["A_design"], 3),
                 _n(r["margin_pct"], 2), r["verdict"]] for r in rows],
               caption=caption)


# ---------------------------------------------------------------- 主渲染
def render_html(data, calc_by=None, calc_date=None):
    """把 build_report_data() 的返回渲染成完整 HTML 文档字符串。"""
    info = data["info"]
    title = info["title"]
    by = calc_by if calc_by is not None else info.get("calc_by", "")
    date = calc_date if calc_date is not None else info.get("calc_date", "")
    doc = _HtmlDoc(title)
    project = info.get("project_name") or title
    cover_info = "".join('<p class="plain">%s</p>' % render_inline(x) for x in (
        "项目名称：" + project,
        "设备名称：" + (info.get("device_name")
                          or info["case_name"].split("：")[-1]),
        "报告日期：" + str(date),
        "计算人：" + str(by)))

    st_raw = data["state"]
    f_raw = data.get("formulas") or {}
    case = int(info["case"])
    orig = data["original"]
    norm = data["normalize"]
    final = data.get("final")
    inp = {x["key"]: x["value"] for x in data["inputs"]}
    sel = data["selected"]

    # 规整启用且回代成功后：计算书全部章节（计算、公式代入、核验与最终规格）
    # 统一按规整后（含手动删减列管）的定稿几何书写，不展示规整前数值与对照过程。
    use_final = bool(norm.get("enabled") and final and final.get("state"))
    if use_final:
        st = final["state"]
        f = final.get("formulas") or f_raw
        rep = final
        b_show = norm["b"]["after"]
    else:
        st = st_raw
        f = f_raw
        rep = orig
        b_show = sel["b"]

    # ---------- 一、推荐方案 ----------
    top3 = data.get("top3") or []
    if top3:
        _h1(doc, "一、推荐方案")
        _para(doc, "对壳体直径与折流板间距的不同组合进行核算与比较，综合长径比、换热面积、"
                   "压降、壳程流速与金属耗量等工程指标，并满足强度与振动校核要求，"
                   "优选出以下 3 个方案；本次详细设计选用 DN%d、折流板间距 $%s\\ \\mathrm{m}$。"
              % (sel["dn"], _fmt(b_show)))
        _table(doc,
               ["序号", r"壳径 $DN$", r"折流板间距 $B$ (m)", r"换热面积 ($\mathrm{m^2}$)",
                r"折流板数 $N_b$", "综合指标"],
               [[r["rank"], "DN%d" % r["dn"], _n(r["b"]), _n(r["area"], 3),
                 r["nb"], _n(r["score"], 2)] for r in top3],
               caption="表 1：候选方案比较")

    # ---------- 二、设计输入参数 ----------
    _h1(doc, "二、设计输入参数")
    _para(doc, "%s；产量：%s Nm³/h。"
          % (info["case_name"], _fmt(info["production"])))
    _table(doc, ["参数名称", "数值", "单位"],
           [
               [r"热流体进口温度 $T_1$", _n(st.get("T1"), 1), r"$^\circ\mathrm{C}$"],
               [r"热流体出口温度 $T_{2,\mathrm{spec}}$", _n(st.get("T2_spec"), 1), r"$^\circ\mathrm{C}$"],
               [r"冷却水进口温度 $t_1$", _n(st.get("t1"), 1), r"$^\circ\mathrm{C}$"],
               [r"冷却水出口温度 $t_2$", _n(st.get("t2"), 1), r"$^\circ\mathrm{C}$"],
               [r"热流体质量流量 $m_h$", _n(st.get("m_h"), 5), r"$\mathrm{kg/s}$"],
           ], caption="表 2：流体设计参数")

    _table(doc, ["序号", "名称", "单位", "数值"],
           [
               [1, r"壳体内径 $D_s$", "m", _n(st.get("Ds"))],
               [2, r"壳体尺寸 $DN$", "DN", "DN%d" % sel["dn"]],
               [3, "壳体壁厚", "m", _n(sel["wall"])],
               [4, r"换热管外径 $d_o$", "m", _n(st.get("do"))],
               [5, r"换热管内径 $d_i$", "m", _n(st.get("di"))],
               [6, r"换热管尺寸 $DN$", "DN", "DN%s" % _fmt(inp.get("tube_dn"))],
               [7, r"管心距 $p_t$", "m", _n(inp.get("tube_pitch"))],
               [8, "边缘距离", "m", _n(inp.get("edge_distance"))],
               [9, r"折流板间距 $B$", "m", _n(b_show)],
               [10, r"折流板厚度 $t_b$", "m", _n(inp.get("baffle_thickness"))],
               [11, r"折流板缺口比例 $Z$", "%", _n(inp.get("baffle_cut"))],
               [12, "管子排列方式", "-", "正三角形" if _fmt(inp.get("arrangement")) == "1" else "正方形"],
               [13, "管束中心排布", "-", "中心空洞" if _fmt(inp.get("tube_center")) == "2" else "中心有管"],
               [14, "材质", "-", "316L" if _fmt(inp.get("material")) == "2" else "304"],
               [15, "传热管壁厚", "m", _n(inp.get("tube_wall"))],
               [16, "管程数", "-", _fmt(inp.get("passes"))],
               [17, "热流体走程", "-", "壳程" if _fmt(inp.get("hot_side")) == "2" else "管程"],
               [18, "流动方向", "-", "逆流" if _fmt(inp.get("flow_dir")) == "1" else "并流"],
           ], caption="表 3：换热器基础信息")

    # ---------- 三、总换热量与冷却水流量 ----------
    _h1(doc, "三、总换热量与冷却水流量")
    _para(doc, r"总换热量 $Q=%s\ \mathrm{W}$；冷却水质量流量 $W_c=%s\ \mathrm{kg/s}$。"
          % (_nv(st.get("Q_total"), 2), _nv(st.get("W_c"))))
    _table(doc, ["项目", "数值", "单位"],
           [["废热", _n(st.get("Q_cell_waste"), 2), "W"],
            [r"换热器热负荷 $Q$", _n(st.get("Q_exchanger"), 2), "W"],
            [r"总换热量 $Q_{total}$", _n(st.get("Q_total"), 2), "W"],
            [r"冷却水质量流量 $W_c$", _n(st.get("W_c")), "kg/s"]],
           caption="表 4：热负荷与冷却水流量")
    _calc_heat(doc, case, f)

    # ---------- 四、对数平均温差 ----------
    _h1(doc, "四、对数平均温差计算")
    _para(doc, r"布置方式：%s；对数平均温差 $\Delta T_m=%s\ ^\circ\mathrm{C}$。"
          % ("逆流" if _fmt(inp.get("flow_dir")) == "1" else "并流",
             _nv(st.get("dTm"))))
    _calc_lmtd(doc, f, inp)

    # ---------- 五、传热系数 ----------
    _h1(doc, "五、传热系数计算")
    _para(doc, r"管内对流换热系数 $\alpha_i=%s\ \mathrm{W/(m^2\cdot K)}$，"
               r"壳侧换热系数 $\alpha_o=%s\ \mathrm{W/(m^2\cdot K)}$，"
               r"总传热系数 $K=%s\ \mathrm{W/(m^2\cdot K)}$。"
          % (_nv(st.get("alpha_i"), 2), _nv(st.get("alpha_o"), 2),
             _nv(st.get("K"), 2)))
    _table(doc, ["项目", "数值", "单位"],
           [["管内 $\\alpha_i$", _n(st.get("alpha_i"), 2), "W/(m²·K)"],
            ["壳侧 $\\alpha_o$", _n(st.get("alpha_o"), 2), "W/(m²·K)"],
            ["总传热系数 $K$", _n(st.get("K"), 2), "W/(m²·K)"],
            [r"管程雷诺数 $Re_i$", _n(st.get("Re_i"), 1), "-"],
            [r"壳程雷诺数 $Re_o$", _n(st.get("Re_o"), 1), "-"]],
           caption="表 5：传热系数")
    _calc_htc(doc, case, f, inp)

    # ---------- 六、所需面积与实际排布 ----------
    _h1(doc, "六、换热面积计算与排布")
    _para(doc, r"理论所需换热面积 $A_{calc}=%s\ \mathrm{m^2}$；实际排布列管 $%s$ 根，"
               r"有效管长 $L=%s\ \mathrm{m}$，实际换热面积 $A_d=%s\ \mathrm{m^2}$，"
               r"面积余量 $%s\%%$。"
          % (_nv(st.get("A_calc"), 3), _fmt(st.get("Nt")), _nv(st.get("L")),
             _nv(st.get("A_design"), 3), _nv(st.get("margin_pct"))))
    _table(doc, ["项目", "数值", "单位"],
           [[r"理论所需面积 $A_{calc}$", _n(st.get("A_calc"), 3), "m²"],
            [r"列管数量 $N_t$", _fmt(st.get("Nt")), "根"],
            [r"有效管长 $L$", _n(st.get("L")), "m"],
            [r"折流板数量 $N_b$", _fmt(st.get("Nb")), "块"],
            [r"折流板厚度 $t_b$", _n(st.get("tb"), 4), "m"],
            [r"端部净距 $g$", _n(st.get("end_gap"), 4), "m"],
            [r"控制跨距 $\ell$", _n(st.get("control_span"), 4), "m"],
            [r"实际换热面积 $A_d$", _n(st.get("A_design"), 3), "m²"],
            [r"面积余量 $C_f$", _n(st.get("margin_pct")), "%"]],
           caption="表 6：面积与排布")
    _calc_area(doc, f)
    _calc(doc, r"端部净距 $g$ 与无支撑控制跨距 $\ell$",
          r"$g=\dfrac{L-(N_b-1)B-t_b}{2}$；"
          r"$g\le B$ 时 $\ell=2B$，$g>B$ 时 $\ell=B+g+0.5t_b$；"
          r"$N_b\le 1$ 时 $\ell=L$",
          r"$g=\dfrac{%s-(%s-1)\times%s-%s}{2}=%s\ \mathrm{m}$，"
          r"$\ell=%s\ \mathrm{m}$"
          % (_n(st.get("L"), 4), _fmt(st.get("Nb")),
             _n(st.get("B"), 4), _n(st.get("tb"), 4),
             _n(st.get("end_gap"), 4), _n(st.get("control_span"), 4)))
    if data.get("layout"):
        l = data["layout"]
        _figure(doc, l, "图 1：管板布管示意图（%s，最大外缘 Di=%g mm、"
                        "排布外缘 R=%.1f mm、列管 %d 根、拉杆 %d 根）"
                % ("中心空洞" if l.get("center_hole") else "中心有管",
                   l["Di"], l["R"], l["nt"], l["n_rods"]))

    # ---------- 七、核验结果 ----------
    _h1(doc, "七、核验结果")
    if use_final:
        _para(doc, "本计算书采用的定稿几何为：有效管长 $L=%s\\ \\mathrm{m}$、"
                   "列管 $N_t=%s$ 根、折流板间距 $B=%s\\ \\mathrm{m}$，"
                   "以下核验均按其核算。"
              % (_nv(st.get("L")), _fmt(st.get("Nt")), _nv(st.get("B"))))
    _para(doc, "总体结论：%s" % rep["summary_overall"],
          bold=True)
    _table(doc, ["核验项", "数值", "单位", "判定"],
           [[r["name"], _n(r["value"]), r["unit"], r["judge"]]
            for r in rep["verification"]],
           caption="表 7：设计核验结果")
    vib = rep["vibration"]
    _para(doc, r"振动校核（GB/T 151-2026 附录C）：%s；横流速度 $V/V_c=%s$，"
               r"无支撑跨距 $%s\ \mathrm{mm}$，最大允许震颤折流板间距 $%s\ \mathrm{m}$。"
          % (vib["summary"], _nv(vib["V_over_Vc"], 3),
             _nv(vib["inputs"]["l_unsupported_mm"], 1),
             _nv(rep["vib_pitch"]["b_vib_max"])))
    _calc_temp(doc, case, f, inp)
    if case == 2:
        _calc_condensation(doc, f)

    # ---------- 八、不同工况下冗余计算（编号器按实际顺序重排） ----------
    _section_margin(doc, data.get("margin_analysis"))

    # ---------- 九、最终输出 ----------
    _h1(doc, "十、最终输出（换热器规格）")
    fstate = final["state"] if final else st
    fjudge = final["judgements"]["不合格数"] if final else orig["judgements"]["不合格数"]
    fsummary = final["summary_overall"] if final else orig["summary_overall"]
    _table(doc, ["项目", "规格/数值", "单位"],
           [["壳体尺寸 $DN$", "DN%d" % sel["dn"], "DN"],
            ["壳体壁厚", _n(sel["wall"]), "m"],
            [r"换热管尺寸 $DN$", "DN%s" % _fmt(inp.get("tube_dn")), "DN"],
            [r"折流板间距 $B$", _n(fstate.get("B")), "m"],
            [r"折流板厚度 $t_b$", _n(fstate.get("tb"), 4), "m"],
            [r"折流板数量 $N_b$", _fmt(fstate.get("Nb")), "块"],
            [r"端部净距 $g$", _n(fstate.get("end_gap"), 4), "m"],
            [r"列管数量 $N_t$", _fmt(fstate.get("Nt")), "根"],
            [r"有效管长 $L$", _n(fstate.get("L")), "m"],
            [r"实际换热面积 $A_d$", _n(fstate.get("A_design"), 3), "m²"],
            ["面积余量", _n(fstate.get("margin_pct")), "%"],
            ["总传热系数 $K$", _n(fstate.get("K"), 2), "W/(m²·K)"],
            [r"管程压降 $\Delta P_i$", _n(fstate.get("dP_i"), 5), "kPa"],
            [r"壳程压降 $\Delta P_o$", _n(fstate.get("dP_o"), 5), "kPa"]],
           caption="表 11：换热器最终规格汇总")
    _para(doc, "最终判定：%s（不合格项 %d 项）"
          % (fsummary, fjudge), bold=True)

    return doc.finish(toc=bool(data.get("toc", True)), cover_info=cover_info)
