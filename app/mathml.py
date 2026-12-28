# -*- coding: utf-8 -*-
r"""
换热器设计计算表 V4 · LaTeX → MathML 转换器（PWA 报告预览用，纯 Python）
=====================================================================
与电脑端 omml.py 使用同一套 LaTeX 语法子集，但输出浏览器原生 MathML
（Chrome 109+ / Firefox / Safari 均支持），不依赖 lxml / python-docx。

支持语法：
  _{...} / _x  下标       ^{...} / ^x  上标
  \frac{a}{b}  分式       \sqrt[n]{a}  根号（[n] 可省）
  \bar{x} / \overline{x} 上划线
  \mathrm{...} / \text{...} 正体文本
  \left( \right) 定界符   \\, \\; \\quad 间距
  希腊字母 / 常用运算符 / 函数名（同 omml._SYMBOLS）
公式统一正体（CSS 强制 font-style: normal，与报告“正文无斜体”一致）。
"""
from __future__ import annotations

import html as _html
import re

__all__ = ["latex_to_mathml", "render_math", "render_inline"]

_ESC = lambda s: _html.escape(s, quote=False)

_SYMBOLS = {
    "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "Delta": "Δ",
    "epsilon": "ε", "varepsilon": "ε", "zeta": "ζ", "eta": "η",
    "theta": "θ", "Theta": "Θ", "lambda": "λ", "Lambda": "Λ",
    "mu": "μ", "nu": "ν", "xi": "ξ", "pi": "π", "Pi": "Π",
    "rho": "ρ", "sigma": "σ", "Sigma": "Σ", "tau": "τ",
    "phi": "φ", "Phi": "Φ", "chi": "χ", "psi": "ψ", "omega": "ω",
    "Omega": "Ω",
    "times": "×", "cdot": "·", "div": "÷", "pm": "±", "mp": "∓",
    "leq": "≤", "le": "≤", "geq": "≥", "ge": "≥", "neq": "≠",
    "approx": "≈", "sim": "∼", "equiv": "≡", "to": "→",
    "rightarrow": "→", "Rightarrow": "⇒", "Leftarrow": "⇐",
    "propto": "∝", "in": "∈", "notin": "∉", "subset": "⊂",
    "sum": "∑", "prod": "∏", "int": "∫", "partial": "∂",
    "infty": "∞", "degree": "°", "circ": "°", "angle": "∠",
    "ell": "ℓ", "prime": "′",
    "sqrt": None, "ln": "ln", "log": "log", "exp": "exp",
    "sin": "sin", "cos": "cos", "tan": "tan", "max": "max", "min": "min",
    "abs": "abs", "nd": None,
    "%": "%", "_": "_", "&": "&", "#": "#", "$": "$", "{": "{", "}": "}",
    ",": "", ";": "", ":": "", "!": "", "quad": " ", "qquad": "  ",
    " ": " ",
}

_GREEK = set("αβγδεζηθλμνξπρστφχψωΔΘΛΠΣΦΩ")
_FUNCS = {"ln", "log", "exp", "sin", "cos", "tan", "max", "min", "abs"}
_OPS = set("×·÷±∓≤≥≠≈∼≡→⇒⇐∝∈∉⊂∑∏∫∂∞∠°+-−=<>()[]|/,;:!%")
_SPACES = {",": "0.17em", ";": "0.28em", ":": "0.28em", "!": "-0.17em",
           " ": "0.25em", "quad": "1em", "qquad": "2em"}


def _txt(s):
    """普通文本 → MathML token（希腊字母/函数名 → mi，运算符 → mo，数字 → mn）。"""
    s = _ESC(s)
    if not s:
        return ""
    if s in _GREEK or s in _FUNCS:
        return '<mi mathvariant="normal">%s</mi>' % s
    if all((c.isdigit() or c == ".") for c in s):
        return "<mn>%s</mn>" % s
    if all(c in _OPS for c in s):
        return "<mo>%s</mo>" % s
    return '<mi mathvariant="normal">%s</mi>' % s


class _Parser:
    def __init__(self, s):
        self.s = s
        self.i = 0
        self.buf = ""

    def peek(self):
        return self.s[self.i] if self.i < len(self.s) else ""

    def skip_spaces(self):
        while self.i < len(self.s) and self.s[self.i] == " ":
            self.i += 1

    def _flush(self, nodes):
        if self.buf:
            nodes.append(_txt(self.buf))
            self.buf = ""

    def parse(self):
        nodes = []
        while self.i < len(self.s):
            self._parse_token(nodes)
        self._flush(nodes)
        return "".join(nodes)

    def _read_group(self):
        if self.peek() not in ("{", "["):
            return ""
        op = self.s[self.i]
        cl = "}" if op == "{" else "]"
        self.i += 1
        nodes, depth = [], 1
        while self.i < len(self.s) and depth > 0:
            if self.s[self.i] == op:
                depth += 1
                self._flush(nodes)
                nodes.append(_txt(self.s[self.i]))
                self.i += 1
            elif self.s[self.i] == cl:
                depth -= 1
                self.i += 1
            else:
                self._parse_token(nodes)
        self._flush(nodes)
        return "".join(nodes)

    def _read_command(self):
        self.i += 1
        if self.i >= len(self.s):
            return ""
        ch = self.s[self.i]
        if not ch.isalpha():
            self.i += 1
            return ch
        j = self.i
        while j < len(self.s) and self.s[j].isalpha():
            j += 1
        name = self.s[self.i:j]
        self.i = j
        return name

    def _read_script_arg(self):
        self.skip_spaces()
        if self.peek() in ("{", "["):
            return self._read_group()
        if self.peek() == "\\":
            nodes = []
            self._parse_token(nodes)
            return "".join(nodes)
        if self.peek():
            ch = self.s[self.i]
            self.i += 1
            return _txt(ch)
        return ""

    def _parse_token(self, nodes):
        ch = self.peek()
        if not ch:
            return
        if ch == "$":
            self._flush(nodes)
            self.i += 1
            return
        if ch == "\\":
            self._flush(nodes)
            cmd = self._read_command()
            if cmd in ("frac", "dfrac", "tfrac"):
                num = self._read_group()
                den = self._read_group()
                nodes.append("<mfrac><mrow>%s</mrow><mrow>%s</mrow></mfrac>"
                             % (num, den))
                return
            if cmd == "sqrt":
                deg = None
                if self.peek() == "[":
                    deg = self._read_group()
                body = self._read_group()
                if deg:
                    nodes.append("<mroot><mrow>%s</mrow><mrow>%s</mrow></mroot>"
                                 % (body, deg))
                else:
                    nodes.append("<msqrt><mrow>%s</mrow></msqrt>" % body)
                return
            if cmd in ("bar", "overline"):
                body = self._read_group()
                nodes.append('<mover accent="true"><mrow>%s</mrow>'
                             '<mo>‾</mo></mover>' % body)
                return
            if cmd in ("mathrm", "text", "operatorname", "mathbf"):
                body = self._read_group()
                nodes.append("<mrow>%s</mrow>" % body)
                return
            if cmd in ("left", "right", "big", "Big", "bigg", "Bigg"):
                return
            if cmd in _SPACES:
                w = _SPACES[cmd]
                if w.startswith("-"):
                    nodes.append('<mspace width="-0.17em"/>')
                else:
                    nodes.append('<mspace width="%s"/>' % w)
                return
            sym = _SYMBOLS.get(cmd, cmd)
            if sym:
                nodes.append(_txt(sym))
            return
        if ch in ("_", "^"):
            self._flush(nodes)
            self.i += 1
            arg = self._read_script_arg()
            tag = "msub" if ch == "_" else "msup"
            # 同时存在另一标时合并
            if nodes and self.peek() in ("_", "^") and self.peek() != ch:
                self.i += 1
                arg2 = self._read_script_arg()
                sub, sup = (arg, arg2) if ch == "_" else (arg2, arg)
                nodes[-1] = "<msubsup>%s<mrow>%s</mrow><mrow>%s</mrow></msubsup>" \
                            % (nodes[-1], sub, sup)
            elif nodes:
                nodes[-1] = "<%s>%s<mrow>%s</mrow></%s>" % (
                    tag, nodes[-1], arg, tag)
            else:
                nodes.append(arg)
            return
        if ch == " ":
            self._flush(nodes)
            self.i += 1
            return
        if ch.isalnum() or ch == ".":
            if self.buf and not (self.buf[-1].isalnum() or self.buf[-1] == "."):
                self._flush(nodes)
            self.buf += ch
        else:
            self._flush(nodes)
            nodes.append(_txt(ch))
        self.i += 1


def latex_to_mathml(latex, display=False):
    """LaTeX 片段 → <math> 元素字符串（正体）。"""
    body = _Parser(str(latex)).parse()
    d = ' display="block"' if display else ' display="inline"'
    return "<math%s>%s</math>" % (d, body)


def render_math(latex, display=False):
    return latex_to_mathml(latex, display=display)


def render_inline(text):
    """把含 $...$ 行内公式的文本渲染为 HTML（非公式部分转义）。"""
    if text is None:
        return "—"
    s = str(text)
    parts = s.split("$")
    out = []
    for i, seg in enumerate(parts):
        if i % 2 == 1:
            out.append(latex_to_mathml(seg))
        else:
            out.append(_ESC(seg))
    return "".join(out)


def has_math(text):
    return isinstance(text, str) and "$" in text


def render_formula(latex):
    """独立居中公式块。"""
    return '<div class="formula">%s</div>' % latex_to_mathml(latex, display=True)


def clean_latex_in_text(text):
    """判断字符串是否含需要数学排版的片段。"""
    return bool(re.search(r"\$[^$]+\$", str(text or "")))
