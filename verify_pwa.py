#!/usr/bin/env python3.11
"""PWA 版验收：静态资源 / 界面零改动 / 浏览器端到端 / 网络优先与离线兜底。"""
import json
import os
import re
import subprocess
import sys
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
    check("SW 实现网络优先 + 缓存兜底",
          all(k in sw for k in ("doCheckUpdate", "networkFirst", "APP_FILES",
                                "RUNTIME_FILES", "cache.match", "no-store",
                                "CHECK_UPDATE")),
          "%d 字符" % len(sw))

    print("\n【② 界面零改动】")
    if SRC.exists():
        a = SRC.read_text(encoding="utf-8")
        b = (ROOT / "index.html").read_text(encoding="utf-8")
        ja = re.findall(r"<script>(.*?)</script>", a, re.S)
        jb = re.findall(r"<script>(.*?)</script>", b, re.S)
        css_a = re.search(r"<style>(.*?)</style>", a, re.S).group(1)
        css_b = re.search(r"<style>(.*?)</style>", b, re.S).group(1)
        check("业务脚本逐字一致", len(ja) == 1 and jb[-1] == ja[0],
              "原版 %d 块 / PWA %d 块" % (len(ja), len(jb)))
        check("CSS 与 body 逐字一致",
              css_a == css_b and a[a.find("<body>"):] == b[b.find("<body>"):])
    else:
        print("  [SKIP] 未找到电脑版原版 index.html（非开发机），跳过逐字对比")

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

            pg.locator("#margin-fold summary").click()
            pg.wait_for_selector("#margin-body table", timeout=60000)
            check("单结果页「不同工况下冗余」5 行",
                  pg.locator("#margin-body tbody tr").count() == 5)

            pg.locator("#matrix-on").check()
            pg.locator("#btn-calc").click()
            pg.wait_for_selector("table.matrix", timeout=120000)
            ncell = pg.locator("table.matrix td.cell").count()
            check("DN×B 矩阵 27 格", ncell == 27, "%d 格" % ncell)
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

            real_errs = [e for e in errs if "favicon" not in e]
            check("浏览器无 JS 错误", not real_errs,
                  str([e[:90] for e in real_errs[:3]]))

            pg.evaluate("async () => { await navigator.serviceWorker.ready; return true; }")
            cached = pg.evaluate("""async () => {
              const c = await caches.open('hx-pwa-v1');
              return (await c.keys()).map(r => new URL(r.url).pathname);
            }""")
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
                  const c = await caches.open('hx-pwa-v1');
                  const r = await c.match('./version.json');
                  return r ? (await r.json()).app : null;
                }""")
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

    print("\n" + "=" * 92)
    print("验收结果：%d 通过 / %d 失败" % (passed, failed))
    print("=" * 92)
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
