/* Pyodide 适配层：包装 window.fetch，把 /api/* 请求转为浏览器内 Python 调用。
   正式界面 index.html 无需任何改动。 */
(function () {
  var ready = false, queue = [], py = null, dispatch = null;
  var nativeFetch = window.fetch.bind(window);

  window.__pwaReady = new Promise(function (resolve) {
    (async function () {
      py = await loadPyodide({ indexURL: "./pyodide/" });
      var files = ["tables.json", "config.py", "tables.py", "engine.py",
                   "iteration.py", "results.py", "cellmeta.py", "margin.py",
                   "matrix.py", "bridge.py", "step2_spec.json"];
      for (var f of files) {
        var r = await nativeFetch("./app/" + f);
        if (!r.ok) throw new Error("加载 " + f + " 失败 " + r.status);
        py.FS.writeFile("/home/pyodide/" + f, await r.text());
      }
      py.runPython("import sys; sys.path.insert(0, '/home/pyodide'); import bridge");
      dispatch = py.globals.get("bridge").dispatch_json;
      ready = true;
      resolve(true);
      queue.forEach(function (task) { task(); });
      queue = [];
    })().catch(function (e) {
      document.body.insertAdjacentHTML("afterbegin",
        '<div style="background:#fee2e2;color:#991b1b;padding:12px;font:14px monospace">' +
        'Pyodide 加载失败：' + String(e) + '</div>');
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
