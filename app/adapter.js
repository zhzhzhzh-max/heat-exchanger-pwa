/* Pyodide 适配层：包装 window.fetch，把 /api/* 请求转为浏览器内 Python 调用。
   正式界面 index.html 无需任何改动。
   【兼容加固】加载过程分阶段提示 + 失败兜底 + WebAssembly 兼容检测，
   避免个别浏览器加载缓慢/失败时页面永远停在「正在初始化」而无反馈。 */
(function () {
  var ready = false, queue = [], py = null, dispatch = null;
  var nativeFetch = window.fetch.bind(window);
  var SLOW_MS = 20000;   // 超过 20 秒仍就绪时，给出「仍在加载」的软提示

  function $(id) { return document.getElementById(id); }
  function esc(s) {
    return String(s === null || s === undefined ? "" : s)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
  }
  function show(msg) {
    var f = $("form");
    if (f) f.innerHTML = '<div class="loading">' + esc(msg) + '</div>';
  }
  function fatal(msg) {
    var box = '<div class="banner bad">计算内核加载失败：' + esc(msg) +
      '<div class="hint" style="margin-top:8px;text-align:left">' +
      '可依次尝试：① 刷新页面重试；② 换用最新版 Chrome / Edge / Safari；' +
      '③ 首次打开需下载约 14 MB 运行内核，请保持网络畅通并耐心等待；' +
      '④ 若在微信/QQ内置浏览器打开，请点右上角「在浏览器打开」。</div>' +
      '<div style="margin-top:10px"><button onclick="location.reload()" ' +
      'style="background:#4CAF50;color:#fff;padding:6px 14px;border:none;' +
      'border-radius:4px;cursor:pointer;font-size:14px">重试加载</button></div></div>';
    var f = $("form");
    if (f) f.innerHTML = box;
    else document.body.insertAdjacentHTML("afterbegin", box);
  }

  window.__pwaReady = new Promise(function (resolve) {
    (async function () {
      // 0) 兼容性预检：Pyodide 依赖 WebAssembly，老内核浏览器直接给出明确提示
      if (typeof WebAssembly === "undefined") {
        throw new Error("当前浏览器不支持 WebAssembly，无法运行计算内核。请更新浏览器或改用 Chrome / Edge / Safari 最新版。");
      }
      show("正在加载计算内核（首次需下载约 14 MB，约需数秒…）");

      // 等 Service Worker 接管本页，确保后续 wasm/stdlib 下载请求能被 SW 拦截并缓存，
      // 这样「一次下载」同时供内核加载与离线使用，避免 install 阶段再并发下载 14 MB 抢带宽。
      // SW 不可用时静默跳过（内核仍可用，仅离线能力受影响）。
      if ('serviceWorker' in navigator) {
        try {
          await navigator.serviceWorker.ready;
          if (!navigator.serviceWorker.controller) {
            await new Promise(function (res) {
              var done = false;
              var finish = function () { if (!done) { done = true; res(); } };
              var t = setTimeout(finish, 3000); // 最多等 3 秒，避免接管失败时卡住
              navigator.serviceWorker.addEventListener('controllerchange', function () {
                clearTimeout(t); finish();
              }, { once: true });
            });
          }
        } catch (e) { /* SW 不可用：继续加载内核 */ }
      }

      var soft = setTimeout(function () {
        if (!ready) show("内核加载时间较长，仍在继续… 若长时间无响应请刷新重试。");
      }, SLOW_MS);

      // 硬超时：个别浏览器 loadPyodide 既不成也不失败、一直挂起，
      // 用 Promise.race 兜底，超时即给出明确失败提示与重试入口，避免永久卡死。
      var timeoutId = null;
      var timeoutPromise = new Promise(function (_, reject) {
        timeoutId = setTimeout(function () {
          reject(new Error("计算内核加载超时（超过 180 秒）。首次打开需从网络下载约 14 MB 运行内核，国内访问 GitHub Pages 可能较慢。请刷新重试，或用下方「电脑版」离线运行。"));
        }, 180000);
      });
      py = await Promise.race([
        loadPyodide({ indexURL: "./pyodide/" }),
        timeoutPromise
      ]);
      clearTimeout(timeoutId);

      show("正在加载计算程序…");
      var files = ["tables.json", "config.py", "tables.py", "engine.py",
                   "iteration.py", "results.py", "cellmeta.py", "margin.py",
                   "matrix.py", "vibration.py", "scoring.py", "bridge.py",
                   "mathml.py", "tube_layout_fig.py", "report.py",
                   "report_html.py", "step2_spec.json"];
      for (var i = 0; i < files.length; i++) {
        var f = files[i];
        var r = await nativeFetch("./app/" + f);
        if (!r.ok) throw new Error("加载 " + f + " 失败（HTTP " + r.status + "）");
        py.FS.writeFile("/home/pyodide/" + f, await r.text());
      }

      show("正在初始化计算内核…");
      py.runPython("import sys; sys.path.insert(0, '/home/pyodide'); import bridge");
      dispatch = py.globals.get("bridge").dispatch_json;
      clearTimeout(soft);
      ready = true;
      resolve(true);
      queue.forEach(function (task) { task(); });
      queue = [];
    })().catch(function (e) {
      fatal(e && e.message ? e.message : String(e));
      console.error(e);
    });
  });

  window.fetch = function (url, opts) {
    opts = opts || {};
    var u = String(url);
    if (u.charAt(0) !== "/" || u.indexOf("/api/") !== 0) {
      return nativeFetch(url, opts);
    }
    var path = u.split("?")[0];
    var body = {};
    try { body = opts.body ? JSON.parse(opts.body) : {}; } catch (e) { body = {}; }
    return new Promise(function (resolve) {
      var task = function () {
        var txt;
        try { txt = dispatch(path, JSON.stringify(body)); }
        catch (e) { txt = JSON.stringify({ ok: false, error: String(e) }); }
        resolve(new Response(txt, {
          status: 200,
          headers: { "Content-Type": "application/json; charset=utf-8" }
        }));
      };
      if (ready) task(); else queue.push(task);
    });
  };
})();
