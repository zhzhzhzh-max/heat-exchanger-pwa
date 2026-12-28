/* 换热器计算设计工具 · Service Worker
 *
 * 版本策略（按需求）：优先从 GitHub 读取新版本；读取不到再用浏览器缓存版本。
 *
 * 实现要点：
 *   1) 每次打开/刷新页面（导航请求），先 no-store 拉取 GitHub 上的 version.json；
 *   2) 与缓存中的版本比对：
 *        - app 变了 → 重新拉取全部「业务文件」并更新缓存；
 *        - runtime 变了 → 才重新拉取 14MB 的 Pyodide 运行时（平时跳过，避免重复下载）；
 *        - 版本一致 → 直接用缓存，秒开；
 *   3) 拉取失败（离线 / GitHub 不可达）→ 静默回退到缓存版本，页面照常可用；
 *   4) 页面内资源走缓存优先，因为导航时已确保缓存是最新版本。
 *
 * 所有 URL 都基于 self.registration.scope 构造，兼容 GitHub Pages 仓库子路径
 * （https://<用户>.github.io/<仓库>/）与本地静态服务器两种部署。
 */

const CACHE = "hx-pwa-v11";
const BASE = new URL("./", self.registration.scope);
const VERSION_URL = new URL("./version.json", BASE);
const INDEX_URL = new URL("./index.html", BASE);

/* 业务文件：app 版本变化时更新（总量约 340 KB） */
const APP_FILES = [
  "index.html", "manifest.webmanifest", "version.json", "logo.png",
  "app/adapter.js", "app/bridge.py", "app/config.py", "app/tables.py",
  "app/tables.json", "app/engine.py", "app/iteration.py", "app/results.py",
  "app/cellmeta.py", "app/margin.py", "app/matrix.py", "app/vibration.py",
  "app/scoring.py", "app/mathml.py", "app/tube_layout_fig.py", "app/report.py",
  "app/report_html.py", "app/preview.js", "app/step2_spec.json",
  "icons/icon-192.png", "icons/icon-512.png"
];

/* 运行时文件：路径带 Pyodide 版本号，只有 runtime 版本变化时才更新（约 14 MB） */
const RUNTIME_FILES = [
  "pyodide/pyodide.js", "pyodide/pyodide.asm.js", "pyodide/pyodide.asm.wasm",
  "pyodide/pyodide-lock.json", "pyodide/python_stdlib.zip"
];

/* ---------- 安装：首次预缓存全部资源 ---------- */
self.addEventListener("install", function (e) {
  e.waitUntil((async function () {
    const cache = await caches.open(CACHE);
    // 【关键】只预缓存业务文件（约 340 KB），绝不在此下载 14MB 运行时。
    // 原因：install 若与页面 loadPyodide 并发下载同一份 wasm，两份 14MB 抢带宽，
    // 慢网络下会把内核加载拖到 90 秒超时（表现为「计算内核加载超时」）。
    // 运行时改由 loadPyodide 独占下载，并经下方 fetch 处理器顺手缓存。
    await Promise.all(APP_FILES.map(async function (p) {
      const u = new URL(p, BASE);
      try {
        const r = await fetch(u, { cache: "no-store" });
        if (r && r.ok) await cache.put(u, r.clone());
      } catch (err) {
        /* 单个资源失败不阻断安装；后续 fetch 命中不到会自动补拉 */
      }
    }));
    await self.skipWaiting();
  })());
});

/* ---------- 激活：清理旧版本缓存 ---------- */
self.addEventListener("activate", function (e) {
  e.waitUntil((async function () {
    const keys = await caches.keys();
    await Promise.all(keys
      .filter(function (k) { return k.indexOf("hx-pwa-") === 0 && k !== CACHE; })
      .map(function (k) { return caches.delete(k); }));
    await self.clients.claim();
  })());
});

/* ---------- 版本探测：GitHub 优先，失败用缓存 ---------- */
let lastCheck = 0;
let checking = null;

async function cacheJson(cache, url) {
  const r = await cache.match(url);
  if (!r) return null;
  try { return await r.json(); } catch (err) { return null; }
}

async function prefetch(files, cache) {
  await Promise.all(files.map(async function (p) {
    const u = new URL(p, BASE);
    try {
      const r = await fetch(u, { cache: "no-store" });
      if (r && r.ok) await cache.put(u, r.clone());
    } catch (err) {
      /* 某个文件拉取失败就保留旧缓存，不覆盖成坏数据 */
    }
  }));
}

async function doCheckUpdate() {
  const cache = await caches.open(CACHE);
  let remote = null;
  try {
    const r = await fetch(VERSION_URL, { cache: "no-store" });
    if (r && r.ok) remote = await r.json();
  } catch (err) {
    return false; // 离线 / GitHub 不可达 → 用缓存
  }
  if (!remote || !remote.app) return false;

  const local = await cacheJson(cache, VERSION_URL);
  if (local && local.app === remote.app && local.runtime === remote.runtime) {
    return false; // 已是最新，无需重新下载
  }

  // 业务文件有变则更新缓存（约 340 KB，很快）
  await prefetch(APP_FILES, cache);

  // runtime 变化：只清除旧运行时缓存，不在这里下载 14MB。
  // 由页面 loadPyodide 独占下载，经下方 fetch 处理器按需写入缓存，
  // 避免与内核加载并发下载同一份大文件导致超时。
  if (!local || local.runtime !== remote.runtime) {
    await Promise.all(RUNTIME_FILES.map(function (p) {
      return cache.delete(new URL(p, BASE));
    }));
  }
  return true;
}

function checkUpdate() {
  const now = Date.now();
  if (checking) return checking;
  if (now - lastCheck < 15000) return Promise.resolve(false); // 15 秒内不重复探测
  lastCheck = now;
  checking = doCheckUpdate().then(
    function (v) { checking = null; return v; },
    function () { checking = null; return false; }
  );
  return checking;
}

/* ---------- 请求分发 ---------- */
async function networkFirst(req) {
  const cache = await caches.open(CACHE);
  try {
    const r = await fetch(req, { cache: "no-store" });
    if (r && r.ok) await cache.put(req, r.clone());
    return r;
  } catch (err) {
    const c = await cache.match(req);
    if (c) return c; // GitHub 读不到 → 回退缓存
    throw err;
  }
}

self.addEventListener("fetch", function (e) {
  const req = e.request;
  if (req.method !== "GET") return;
  let url;
  try { url = new URL(req.url); } catch (err) { return; }
  if (url.origin !== self.location.origin) return;

  // 版本文件：严格网络优先，读不到回缓存（供页面/验收随时探测）
  if (url.href === VERSION_URL.href) {
    e.respondWith(networkFirst(req));
    return;
  }

  // 页面导航：立即给出页面（网络优先、缓存兜底），绝不阻塞在 14MB 运行时下载上。
  // 版本检查放到后台异步执行：首次访问时旧逻辑会 await checkUpdate() → prefetch
  // 14MB 运行时，导致 HTML 迟迟不返回，用户以为「卡在初始化 / 打不开」。
  if (req.mode === "navigate") {
    e.respondWith((async function () {
      // 后台更新缓存，不 await、不阻塞本次导航；失败静默回退
      checkUpdate().catch(function () {});
      // 页面本体：网络优先（拿到 GitHub 最新版），失败回缓存
      try {
        const r = await fetch(req);
        if (r && r.ok) {
          const cache = await caches.open(CACHE);
          await cache.put(INDEX_URL, r.clone());
          return r;
        }
      } catch (err) { /* 离线 / 网络失败 → 走缓存 */ }
      const cache = await caches.open(CACHE);
      const idx = await cache.match(INDEX_URL);
      if (idx) return idx;
      return new Response("页面离线且无缓存，请联网后重试。", {
        status: 503, headers: { "Content-Type": "text/plain; charset=utf-8" }
      });
    })());
    return;
  }

  // 其它资源：缓存优先（导航时已确保最新）；未命中才走网络
  e.respondWith((async function () {
    const cache = await caches.open(CACHE);
    const cached = await cache.match(req, { ignoreSearch: true });
    if (cached) return cached;
    try {
      const r = await fetch(req);
      if (r && r.ok) await cache.put(req, r.clone());
      return r;
    } catch (err) {
      if (cached) return cached;
      throw err;
    }
  })());
});

/* 主动检查更新：页面可 postMessage({type:'CHECK_UPDATE'}) 绕过节流触发探测，
   结果以 {type:'UPDATE_RESULT', updated} 广播给所有页面。 */
self.addEventListener("message", function (e) {
  if (!e.data || e.data.type !== "CHECK_UPDATE") return;
  lastCheck = 0;
  checking = null;
  e.waitUntil(doCheckUpdate().then(function (updated) {
    return self.clients.matchAll().then(function (clients) {
      clients.forEach(function (c) {
        c.postMessage({ type: "UPDATE_RESULT", updated: updated });
      });
    });
  }));
});
