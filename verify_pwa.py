#!/usr/bin/env python3.11
"""PWA 版验收：静态资源 / 界面零改动 / 浏览器端到端 / 网络优先与离线兜底。"""
import datetime
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PORT = 8100
BASE = "http://127.0.0.1:%d" % PORT
SRC = Path("/workspace/heat_exchanger/templates/index.html")

passed = failed = 0


def check(name, ok, detail=""):
    global passed, failed
    if ok:
        passed += 1
    else:
        failed += 1
    print("  [%s] %s%s" % ("OK" if ok else "FAIL", name,
                           (" — " + detail) if detail else ""))


def main():
    print("=" * 92)
    print("换热器计算设计工具 · PWA 版验收")
    print("=" * 92)

    print("\n【① 静态资源与清单】")
    required = [
        "index.html", "manifest.webmanifest", "sw.js", "version.json", "logo.png",
        "serve.py", "start_pwa.bat", ".nojekyll", "README.md",
        "app/adapter.js", "app/bridge.py", "app/config.py", "app/tables.py",
        "app/tables.json", "app/engine.py", "app/iteration.py", "app/results.py",
        "app/cellmeta.py", "app/margin.py", "app/matrix.py", "app/step2_spec.json",
        "app/report.py", "app/report_html.py", "app/mathml.py",
        "app/tube_layout_fig.py", "app/preview.js",
        "icons/icon-192.png", "icons/icon-512.png",
        "pyodide/pyodide.js", "pyodide/pyodide.asm.js", "pyodide/pyodide.asm.wasm",
        "pyodide/pyodide-lock.json", "pyodide/python_stdlib.zip",
    ]
    missing = [f for f in required if not (ROOT / f).exists()]
    check("全部必需文件齐全", not missing,
          "缺 %s" % missing if missing else "%d 个文件" % len(required))

    mf = json.loads((ROOT / "manifest.webmanifest").read_text(encoding="utf-8"))
    check("manifest 名称与图标正确",
          mf.get("name") == "换热器计算设计工具"
          and len(mf.get("icons", [])) == 2
          and mf.get("start_url") == "./index.html",
          "%s / %d 图标" % (mf.get("name"), len(mf.get("icons", []))))

    ver = json.loads((ROOT / "version.json").read_text(encoding="utf-8"))
    check("version.json 含 app / runtime",
          "app" in ver and "runtime" in ver,
          "app=%s runtime=%s" % (ver.get("app"), ver.get("runtime")))

    sw = (ROOT / "sw.js").read_text(encoding="utf-8")
    cache_name = re.search(r'const CACHE\s*=\s*"([^"]+)"', sw).group(1)
    check("SW 实现网络优先 + 缓存兜底",
          all(k in sw for k in ("doCheckUpdate", "networkFirst", "APP_FILES",
                                "RUNTIME_FILES", "cache.match", "no-store",
                                "CHECK_UPDATE")),
          "%d 字符" % len(sw))

    print("\n【② 界面同源（PWA 界面同步电脑版；PWA 为预览报告/PDF，电脑版导出 Word）】")
    if SRC.exists():
        a = SRC.read_text(encoding="utf-8")
        b = (ROOT / "index.html").read_text(encoding="utf-8")
        ja = re.findall(r"<script>(.*?)</script>", a, re.S)
        jb = re.findall(r"<script>(.*?)</script>", b, re.S)

        def _lines(txt):
            return [x.strip() for x in txt.splitlines() if x.strip()]

        norm = lambda s: s
        js_a = set(x for x in _lines(ja[-1]))
        js_b = _lines(jb[-1])
        miss_js = [x for x in js_b if x not in js_a]
        check("PWA 业务脚本行全部来自电脑版（仅省去 Word 导出函数）",
              not miss_js and "exportReport" not in jb[-1],
              "缺 %d 行：%s" % (len(miss_js), miss_js[:2]))
        css_a = re.search(r"<style>(.*?)</style>", a, re.S).group(1)
        css_b = re.search(r"<style>(.*?)</style>", b, re.S).group(1)
        miss_css = [x for x in _lines(css_b) if x not in set(_lines(css_a))]
        check("PWA CSS 行全部来自电脑版", not miss_css, str(miss_css[:2]))
        check("PWA 页面含预览报告按钮与完整报告选项",
              'id="btn-report"' in b and '预览报告' in b
              and all(('id="%s"' % k) in b for k in
                      ("report-opts", "rep-title", "rep-proj", "rep-dev", "rep-date", "rep-by", "rep-step", "rep-mode",
                       "rep-nt", "rep-L", "rep-norm", "rep-toc"))
              and 'src="./app/preview.js"' in b
              and "previewReport" not in jb[-1])
        check("其余界面结构（输入 / 矩阵 / 弹层）与电脑版一致",
              all(('id="%s"' % k) in a and ('id="%s"' % k) in b
                  for k in ("sec-input", "sec-output", "matrix-on",
                            "btn-calc", "modal", "output", "help")))
        check("新增界面选项已同步（管束中心排布 / 折流板厚度提示）",
              'tube_center:{"1":"1 · 中心有管（默认）","2":"2 · 中心空洞"}' in b
              and 'baffle_thickness:"范围：' in b)
    else:
        print("  [SKIP] 未找到电脑版原版 index.html（非开发机），跳过同源对比")

    print("\n【③ 本地服务与浏览器端到端（无 Flask）】")
    try:
        subprocess.run(["fuser", "-k", "%d/tcp" % PORT], capture_output=True)
    except FileNotFoundError:
        pass  # Windows 无 fuser；端口被占用时 serve.py 会自行报错
    srv = subprocess.Popen([sys.executable, "serve.py", str(PORT)], cwd=ROOT,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        ready = False
        for _ in range(60):
            try:
                urllib.request.urlopen(BASE + "/index.html", timeout=1).read()
                ready = True
                break
            except Exception:
                time.sleep(0.25)
        check("本地静态服务就绪", ready, BASE)
        if not ready:
            return 1

        from playwright.sync_api import sync_playwright

        exe = next((p for p in ("/usr/bin/chromium", "/usr/bin/google-chrome")
                    if os.path.exists(p)), None)
        with sync_playwright() as pw:
            br = pw.chromium.launch(
                executable_path=exe, headless=True,
                args=["--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage"])
            ctx = br.new_context(viewport={"width": 1280, "height": 1050})
            pg = ctx.new_page()
            errs = []
            pg.on("pageerror", lambda e: errs.append(str(e)))

            t0 = time.time()
            pg.goto(BASE + "/index.html", wait_until="domcontentloaded", timeout=30000)
            pg.wait_for_selector("#output table", timeout=180000)
            check("纯浏览器出结果（无 Flask 后端）",
                  pg.locator("#output table").first.locator("tbody tr").count() > 0,
                  "%.1f s" % (time.time() - t0))

            check("首屏 31 项输入（含折流板厚度 / 管束中心排布）",
                  pg.locator("#form [data-key]").count() == 31,
                  "%d 项" % pg.locator("#form [data-key]").count())
            _tc = pg.locator('#form [data-key="tube_center"] option').all_inner_texts()
            check("管束中心排布下拉标签正确（中心有管 / 中心空洞）",
                  len(_tc) == 2 and "中心有管" in _tc[0] and "中心空洞" in _tc[1],
                  str(_tc))
            _tb = pg.eval_on_selector('#form [data-key="baffle_thickness"]', "e => e.value")
            check("折流板厚度默认 0.006 m（DN450 推荐 6mm）", _tb in ("0.006", "0.0060"), _tb)
            _rows = pg.eval_on_selector_all(
                "#output table tr", 'els => els.map(e => e.innerText.replace(/\\s+/g, " "))')
            check("核验表含折流板厚度行且判定合格",
                  any("折流板厚度" in r and "合格" in r for r in _rows)
                  and any("端部距离" in r and "合格" in r for r in _rows))

            pg.locator("#margin-fold summary").click()
            pg.wait_for_selector("#margin-body table", timeout=60000)
            check("单结果页「不同工况下冗余」5 行",
                  pg.locator("#margin-body tbody tr").count() == 5)

            pg.locator("#matrix-on").check()
            pg.locator("#btn-calc").click()
            pg.wait_for_selector("table.matrix", timeout=120000)
            ncell = pg.locator("table.matrix td.cell").count()
            check("DN×B 矩阵 27 格", ncell == 27, "%d 格" % ncell)
            _nok = pg.locator("table.matrix td.cell.ok").count()
            _nbad = pg.locator("table.matrix td.cell.bad").count()
            check("默认矩阵 27 格全部合格（含板厚核验）",
                  _nok == 27 and _nbad == 0, "ok=%d bad=%d" % (_nok, _nbad))
            check("矩阵总结果页无全局冗余表",
                  pg.locator("#output #margin-fold").count() == 0)

            pg.locator("table.matrix td.cell").first.click()
            pg.wait_for_selector("#modal-body table", timeout=60000)
            check("弹层无三工况对照",
                  pg.locator("#modal-body #case-fold").count() == 0)
            pg.locator("#modal-body #cell-margin-fold summary").click()
            pg.wait_for_selector("#cell-margin-body table", timeout=60000)
            check("格子专属冗余 5 行",
                  pg.locator("#cell-margin-body tbody tr").count() == 5)
            hint = pg.locator("#cell-margin-body .hint").first.inner_text()
            check("弹层标注被点选换热器", "当前换热器" in hint and "DN" in hint,
                  hint[:70])
            pg.evaluate("closeModal()")

            # ---- 预览报告 + 另存为 PDF（浏览器端到端）----
            with ctx.expect_page(timeout=180000) as _pi:
                pg.click("#btn-report")
            rp = _pi.value
            rp.wait_for_selector(".toolbar button", timeout=180000)
            _h1n = rp.locator("h1").count()
            check("预览报告：浏览器内生成并打开（含封面 / 目录 / 正文）",
                  "计算书" in rp.title() and _h1n >= 8,
                  "%s / %d 个一级标题" % (rp.title(), _h1n))
            _ri = rp.evaluate("""() => ({
              rec: document.body.innerText.indexOf('一、推荐方案') >= 0,
              cand: document.body.innerText.indexOf('候选方案比较') >= 0,
              math: document.querySelectorAll('math').length,
              frac: document.querySelectorAll('mfrac').length,
              svg: document.querySelectorAll('svg').length,
              circ: document.querySelectorAll('svg circle').length,
              tables: document.querySelectorAll('table').length,
              toc: document.body.innerText.indexOf('目录') >= 0,
              printBtn: !!document.querySelector('.toolbar button')
            })""")
            check("报告含推荐方案与候选方案表（矩阵开启时）",
                  _ri["rec"] and _ri["cand"] and _ri["toc"])
            check("公式用 MathML 渲染（分式正常，全部正体）",
                  _ri["math"] > 80 and _ri["frac"] > 30,
                  "math=%d mfrac=%d" % (_ri["math"], _ri["frac"]))
            check("布管示意图以内联 SVG 绘制",
                  _ri["svg"] == 1 and _ri["circ"] > 100,
                  "svg=%d circles=%d" % (_ri["svg"], _ri["circ"]))
            check("报告表格齐全（三线表）", _ri["tables"] >= 9,
                  "%d 张" % _ri["tables"])
            rp.emulate_media(media="print")
            _disp = rp.eval_on_selector(".no-print", "e => getComputedStyle(e).display")
            check("打印媒体下自动隐藏工具栏（可直接打印/存 PDF）",
                  _disp == "none", _disp)
            _pdf = os.path.join(tempfile.gettempdir(), "pwa_report_check.pdf")
            rp.pdf(path=_pdf, format="A4", print_background=True)
            _kb = os.path.getsize(_pdf) / 1024.0 if os.path.exists(_pdf) else 0
            _pages = ""
            try:
                _pinfo = subprocess.run(["pdfinfo", _pdf], capture_output=True,
                                        text=True, timeout=30).stdout
                _m = re.search(r"Pages:\s+(\d+)", _pinfo)
                _pages = _m.group(1) if _m else ""
            except Exception:
                _pages = ""
            check("另存为 PDF 可生成 A4 多页 PDF（打印路径可用）",
                  _kb > 40 and (not _pages or int(_pages) >= 8),
                  "%.0f KB / %s 页" % (_kb, _pages or "?"))
            rp.close()

            real_errs = [e for e in errs if "favicon" not in e]
            check("浏览器无 JS 错误", not real_errs,
                  str([e[:90] for e in real_errs[:3]]))

            pg.evaluate("async () => { await navigator.serviceWorker.ready; return true; }")
            cached = pg.evaluate("""async () => {
              const c = await caches.open(%s);
              return (await c.keys()).map(r => new URL(r.url).pathname);
            }""" % json.dumps(cache_name))
            check("SW 已缓存核心资源",
                  any(x.endswith("/index.html") for x in cached)
                  and any(x.endswith("/version.json") for x in cached)
                  and any(x.endswith("/pyodide.asm.wasm") for x in cached),
                  "%d 条缓存" % len(cached))

            print("\n【④ 网络优先 / 缓存兜底】")
            vf = ROOT / "version.json"
            orig = vf.read_text(encoding="utf-8")
            cur_app = json.loads(orig)["app"]
            new_app = cur_app.rsplit(".", 1)[0] + "." + str(int(cur_app.rsplit(".", 1)[1]) + 1)
            try:
                vf.write_text(orig.replace('"app": "%s"' % cur_app,
                                           '"app": "%s"' % new_app, 1),
                              encoding="utf-8")
                updated = pg.evaluate("""async () => {
                  const reg = await navigator.serviceWorker.ready;
                  return new Promise(resolve => {
                    navigator.serviceWorker.addEventListener('message', function h(e) {
                      if (e.data && e.data.type === 'UPDATE_RESULT') {
                        navigator.serviceWorker.removeEventListener('message', h);
                        resolve(e.data.updated);
                      }
                    });
                    reg.active.postMessage({ type: 'CHECK_UPDATE' });
                  });
                }""")
                cached_app = pg.evaluate("""async () => {
                  const c = await caches.open(%s);
                  const r = await c.match('./version.json');
                  return r ? (await r.json()).app : null;
                }""" % json.dumps(cache_name))
                check("GitHub 新版本被拉取并写入缓存",
                      updated is True and cached_app == new_app,
                      "updated=%s cached=%s" % (updated, cached_app))
            finally:
                vf.write_text(orig, encoding="utf-8")

            ctx.set_offline(True)
            pg2 = ctx.new_page()
            pg2.goto(BASE + "/index.html", wait_until="domcontentloaded", timeout=30000)
            pg2.wait_for_selector("#output table", timeout=60000)
            check("离线打开仍可用（缓存兜底）",
                  pg2.locator("#output table").first.locator("tbody tr").count() > 0)
            ctx.set_offline(False)
            br.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except Exception:
            srv.kill()

    print("\n【⑤ 内核口径直测（新版计算方法）】")
    import importlib
    app_dir = str(ROOT / "app")
    if app_dir not in sys.path:
        sys.path.insert(0, app_dir)
    bridge = importlib.import_module("bridge")

    h = bridge.health()
    check("参数 34 项 / 元数据 1206 条", h["params"] == 34 and h["cells"] == 1206,
          "params=%s cells=%s" % (h["params"], h["cells"]))
    sg = bridge.schema()
    _pk = {p["key"]: p for p in sg["params"]}
    check("schema 含折流板厚度与管束中心排布（半自动 20 项）",
          "baffle_thickness" in _pk and "tube_center" in _pk
          and len(sg["semi_auto_keys"]) == 20
          and _pk["baffle_thickness"]["derived"] and _pk["tube_center"]["choices"] == [1, 2])
    check("DN 下游联动键含折流板厚度",
          sg["dn_downstream_keys"] == ["shell_wall", "baffle_pitch", "baffle_thickness"])
    _dv = bridge.dispatch("/api/derive", {"case": 1, "params": {}})
    check("折流板厚度推荐值随 DN 分档（DN450→6mm）",
          abs(_dv["values"]["baffle_thickness"] - 0.006) < 1e-9,
          str(_dv["values"].get("baffle_thickness")))

    cd = bridge.dispatch("/api/result", {"case": 1, "params": {}})
    _names = [r["name"] for r in cd["verification"]]
    check("核验区 9 行含端部距离 / 折流板中心间距 / 折流板厚度",
          len(cd["verification"]) == 9 and "折流板厚度" in _names
          and "端部距离" in _names and "折流板中心间距" in _names)
    _c1 = bridge.dispatch("/api/calc", {"case": 1, "params": {}})["report"]
    _st = _c1["state"]
    _g = _st["S.D38"]; _B = _st["S.D27"]; _tb = _st["H.H26"]; _span = _st["AUX.control_span_m"]
    _nb = _st["S.D37"]
    check("端部净距 g≥0.05 m 且 L=(Nb−1)B+tb+2g 自洽",
          _g >= 0.05 - 1e-9
          and abs((_nb - 1) * _B + _tb + 2 * _g - _st["S.D36"]) < 1e-6,
          "g=%.4f B=%.4f tb=%.4f Nb=%s" % (_g, _B, _tb, _nb))
    _span_exp = (2 * _B) if _g <= _B else (_B + _g + 0.5 * _tb)
    check("控制跨距 ℓ：g≤B 取 2B、g>B 取 B+g+0.5tb", abs(_span - _span_exp) < 1e-9,
          "ℓ=%.4f（期望 %.4f）" % (_span, _span_exp))
    check("折流板厚度核验格 H.E49 合格", "✅" in _st.get("H.E49", ""), _st.get("H.E49"))
    _vib = cd["vibration"]["inputs"]
    check("振动读取实际 tb 并采用新版无支撑跨距",
          abs(_vib["tb_mm"] - _tb * 1000.0) < 1e-6
          and abs(_vib["l_unsupported_mm"] / 1000.0 - _span) < 1e-6,
          "tb=%.1f mm  l_unsupported=%.1f mm" % (_vib["tb_mm"], _vib["l_unsupported_mm"]))

    _ch = bridge.dispatch("/api/calc", {"case": 1, "params": {"tube_center": 2}})["report"]["state"]
    check("中心空洞排布：Nt 减少且中心无管",
          _ch["S.D25"] < _st["S.D25"] and bool(_ch.get("AUX.center_hole"))
          and _ch.get("AUX.Nt_max") == _ch["S.D25"],
          "中心有管 %s → 中心空洞 %s" % (_st["S.D25"], _ch["S.D25"]))
    _thin = bridge.dispatch("/api/calc", {"case": 1, "params": {"baffle_thickness": 0.002}})["report"]["state"]
    check("手动板厚小于国标最小值判不合格", "❌" in _thin.get("H.E49", ""), _thin.get("H.E49"))
    _m = bridge.dispatch("/api/matrix", {"case": 1, "params": {}})
    check("默认矩阵 27 格全部合格", _m["stats"]["ok"] == 27 and _m["stats"]["bad"] == 0,
          "ok=%s bad=%s" % (_m["stats"]["ok"], _m["stats"]["bad"]))
    _cm = bridge.dispatch("/api/cell_margin", {"case": 1, "dn": 450, "b": 0.305})
    check("单格冗余接口可用（5 行）", len(_cm["rows"]) == 5)

    _rh = bridge.dispatch("/api/report_html", {"case": 1, "params": {}, "constants": {},
                                               "toc": True, "with_matrix": False})
    check("/api/report_html 无矩阵：生成成功且不含推荐方案",
          _rh["ok"] and "推荐方案" not in _rh["html"]
          and "候选方案" not in _rh["html"]
          and "<svg" in _rh["html"] and _rh["html"].count("<math") > 100,
          "%d 字符 / %d 个公式" % (len(_rh["html"]), _rh["html"].count("<math")))
    check("报告 HTML 自带打印按钮与 A4 打印样式",
          "window.print()" in _rh["html"] and "@page" in _rh["html"]
          and "A4" in _rh["html"] and "no-print" in _rh["html"])
    _rh2 = bridge.dispatch("/api/report_html", {"case": 1, "params": {}, "constants": {},
                                                "toc": False, "with_matrix": True})
    check("矩阵开启时报告含推荐方案与候选方案表",
          "一、推荐方案" in _rh2["html"] and "候选方案比较" in _rh2["html"]
          and '<div class="page toc-page">' not in _rh2["html"])
    check("不生成目录时大标题与正文同页（无独立封面页）",
          '<div class="page cover-page">' not in _rh2["html"]
          and '<div class="doc-title doc-title-inline">' in _rh2["html"]
          and '<div class="page content-page"><div class="doc-title doc-title-inline">'
              in _rh2["html"])
    check("有目录时保留封面页与目录页",
          '<div class="page cover-page">' in _rh["html"]
          and '<div class="page toc-page">' in _rh["html"]
          and '<div class="page content-page">' in _rh["html"])
    _rh3 = bridge.dispatch("/api/report_html", {
        "case": 1, "params": {"shell_dn": 300}, "constants": {},
        "selected": {"dn": 300, "b": 0.16, "wall": None},
        "manual_nt": 72, "normalize_step": 0.01, "toc": False})
    check("手动扣管（Nt=72）写入报告并仅按定稿几何书写",
          _rh3["ok"] and _rh3.get("nt") == 72 and "<td>72</td>" in _rh3["html"])
    check("报告数据与 Word 版同口径（含折流板厚度 / 端部距离 / 控制跨距）",
          all(k in _rh["html"] for k in
              ("折流板厚度", "端部距离", "控制跨距", "最大允许震颤折流板间距")))
    _rhd = bridge.dispatch("/api/report_html", {
        "case": 1, "params": {}, "constants": {}, "calc_date": "2026-12-31",
        "toc": False, "with_matrix": False})
    check("报告日期可选项（默认当天 / 可指定）",
          "报告日期：2026-12-31" in _rhd["html"]
          and "报告日期：" + datetime.date.today().isoformat() in _rh["html"])
    _rht = bridge.dispatch("/api/report_html", {
        "case": 1, "params": {}, "constants": {}, "calc_date": "2026-12-31",
        "report_title": "自定义大标题", "project_name": "自定义项目名称",
        "toc": True, "with_matrix": False})
    check("大标题与项目名称可单独指定（网页报告）",
          _rht["title"] == "自定义大标题"
          and "项目名称：自定义项目名称" in _rht["html"]
          and '<div class="doc-title">自定义大标题</div>' in _rht["html"])
    _chtml = _rht["html"]
    _ci = _chtml.find('<div class="page cover-page">')
    _ce = _chtml.find('<div class="page toc-page">')
    _cb = _chtml.find('<div class="page content-page">')
    check("有目录时封面信息与大标题同页（位于目录页之前）",
          0 <= _ci < _ce < _cb
          and "项目名称：自定义项目名称" in _chtml[_ci:_ce]
          and "报告日期：2026-12-31" in _chtml[_ci:_ce]
          and "项目名称：" not in _chtml[_cb:_cb + 600])
    _rhdev = bridge.dispatch("/api/report_html", {
        "case": 1, "params": {}, "constants": {}, "toc": True,
        "device_name": "自定义设备名称", "with_matrix": False})
    check("设备名称可单独指定（网页报告，缺省按工况自动生成）",
          "设备名称：自定义设备名称" in _rhdev["html"]
          and "设备名称：碱液 - 冷却水（单相显热）" in _rh["html"])
    _rht2 = bridge.dispatch("/api/report_html", {
        "case": 1, "params": {}, "constants": {}, "toc": False,
        "report_title": "自定义大标题", "with_matrix": False})
    check("无目录时大标题与封面信息直接接正文",
          '<div class="page cover-page">' not in _rht2["html"]
          and '<div class="cover-info">' in _rht2["html"]
          and "项目名称：自定义大标题" in _rht2["html"],
          "缺省项目名称随大标题")
    check("冗余表含热流体计算温度列与公式",
          _rh["html"].count("热流体计算温度") >= 3
          and 'NTU' in _rh["html"] and 'mtext' in _rh["html"])
    _ncalc = _rh["html"].count('<div class="calc">')
    _nform = _rh["html"].count('<div class="formula">')
    _nsub = _rh["html"].count('<div class="calc-sub">')
    check("公式排版：尽量一公式一行、最多两式一行",
          _ncalc >= 25 and _nform > _ncalc * 1.25 and _nsub > _ncalc * 1.2
          and '<div class="formula">逆流：' in _rh["html"]
          and '<div class="formula">并流：' in _rh["html"],
          "calc=%d formula=%d sub=%d" % (_ncalc, _nform, _nsub))

    print("\n" + "=" * 92)
    print("验收结果：%d 通过 / %d 失败" % (passed, failed))
    print("=" * 92)
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
