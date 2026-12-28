/* PWA 报告预览：调用浏览器内 /api/report_html 生成独立 HTML 报告，
   在新窗口打开；预览页右上角「另存为 PDF / 打印」调 window.print()，
   浏览器打印对话框选择「另存为 PDF」即可保存 PDF。
   独立文件，不修改主界面业务脚本（与电脑版界面保持同源）。 */
(function () {
  function $(id) { return document.querySelector(id); }

  function previewReport() {
    if (!window.LAST || !window.LAST.j) {
      alert("请先点「计算」生成结果，再预览报告。");
      return;
    }
    var p = window.currentParams();
    var stepRaw = $("#rep-step").value;
    var step = (stepRaw === "" || isNaN(Number(stepRaw))) ? 0 : Number(stepRaw);
    var enabled = $("#rep-norm").checked;
    var ntRaw = $("#rep-nt").value, LRaw = $("#rep-L").value;
    var manualNt = (ntRaw === "" || isNaN(Number(ntRaw))) ? null : Math.round(Number(ntRaw));
    var manualL = (LRaw === "" || isNaN(Number(LRaw))) ? null : Number(LRaw);
    var body = {
      case: p.case, params: p.params, constants: {},
      weights: window.collectWeights(),
      selected: window.SELECTED_CELL,
      normalize_step: enabled ? step : 0,
      normalize_mode: $("#rep-mode").value,
      manual_nt: manualNt, manual_L: manualL,
      calc_by: $("#rep-by").value.trim(),
      calc_date: $("#rep-date") ? $("#rep-date").value : "",
      report_title: $("#rep-title") ? $("#rep-title").value.trim() : "",
      project_name: $("#rep-proj") ? $("#rep-proj").value.trim() : "",
      device_name: $("#rep-dev") ? $("#rep-dev").value.trim() : "",
      toc: $("#rep-toc").checked,
      with_matrix: !!(window.LAST && window.LAST.matrix)
    };

    /* 先同步打开新窗口占位，避免异步计算后被浏览器拦截弹窗 */
    var win = null;
    try { win = window.open("", "_blank"); } catch (e) { win = null; }
    if (win) {
      try {
        win.document.open();
        win.document.write('<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">' +
          '<title>正在生成报告预览…</title></head><body style="margin:0;font-family:' +
          "'Microsoft YaHei',sans-serif;background:#e9ecef\">" +
          '<div style="max-width:720px;margin:80px auto;background:#fff;padding:36px 40px;' +
          'border-radius:6px;color:#333;line-height:1.8">正在生成报告预览，请稍候…' +
          '<div style="margin-top:8px;color:#888;font-size:13px">' +
          '首次生成（含布局与核验）约需数秒，请勿关闭本页。</div></div></body></html>');
        win.document.close();
      } catch (e) { win = null; }
    }
    window.setStatus("生成报告预览中…");
    fetch("/api/report_html", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body)
    }).then(function (r) { return r.json(); }).then(function (j) {
      if (!j || !j.ok) {
        window.setStatus("预览失败", "err");
        if (win) { try { win.close(); } catch (e) {} }
        alert("生成报告预览失败：" + ((j && j.error) || "未知错误"));
        return;
      }
      if (win) {
        win.document.open();
        win.document.write(j.html);
        win.document.close();
        try { win.document.title = j.title || "换热器计算书"; } catch (e) {}
        window.setStatus("报告预览已打开（点右上角「另存为 PDF / 打印」）", "");
      } else {
        /* 弹窗被拦截：下载 HTML 文件，浏览器打开后同样可另存为 PDF */
        var blob = new Blob([j.html], { type: "text/html;charset=utf-8" });
        var url = URL.createObjectURL(blob);
        var a = document.createElement("a");
        a.href = url;
        a.download = (j.title || "换热器计算书") + ".html";
        document.body.appendChild(a);
        a.click();
        document.body.removeChild(a);
        setTimeout(function () { URL.revokeObjectURL(url); }, 2000);
        window.setStatus("弹窗被拦截，已下载报告 HTML 文件（打开后可另存为 PDF）", "");
      }
    }).catch(function (e) {
      window.setStatus("预览失败", "err");
      if (win) { try { win.close(); } catch (e2) {} }
      alert("生成报告预览失败：" + e);
    });
  }

  window.previewReport = previewReport;

  function bind() {
    var d = $("#rep-date");
    if (d && !d.value) {
      var n = new Date();
      var mm = String(n.getMonth() + 1), dd = String(n.getDate());
      d.value = n.getFullYear() + "-" + (mm.length < 2 ? "0" + mm : mm) +
        "-" + (dd.length < 2 ? "0" + dd : dd);
    }
    var b = $("#btn-report");
    if (b) { b.addEventListener("click", previewReport); }
  }
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", bind);
  } else {
    bind();
  }
})();
