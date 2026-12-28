# 换热器计算设计工具 · PWA 版

纯前端离线应用：**不需要 Python 后端、不需要 Flask、不需要原 Excel 表**。计算内核由浏览器内的 Pyodide（WebAssembly 版 Python）运行，计算口径与 Windows 电脑版**完全一致**；界面同步更新，并支持**在线预览计算书并另存为 PDF / 打印**（电脑版导出 Word，PWA 生成 HTML 报告后经浏览器打印为 PDF）。

## 一、两种使用方式

### 方式 A：本地双击启动

双击 `start_pwa.bat`，会自动打开 `http://127.0.0.1:8100/index.html`。需要换端口时执行 `start_pwa.bat 8080`。

> 必须通过本地服务器访问，**不能直接双击 `index.html`**。Service Worker 只在 HTTPS 或 localhost 下注册，直接用 `file://` 打开浏览器不会启用离线能力。

### 方式 B：挂到 GitHub Pages（推荐）

1. 在 GitHub 新建一个仓库（例如 `heat-exchanger-pwa`）。
2. 把本目录**全部文件**上传到仓库根目录（含 `.nojekyll`，它确保 GitHub 不改写静态文件）。
3. 仓库 → Settings → Pages → Build and deployment → Source 选 **Deploy from a branch**，分支选 `main`、目录选 `/ (root)`，保存。
4. 等待几分钟后访问 `https://<你的用户名>.github.io/<仓库名>/index.html`。
5. 首次用 Chrome / Edge 打开后，地址栏会出现「安装应用」图标，可安装到桌面/主屏幕；安装后离线也能打开。

仓库名带子路径（`/<仓库名>/`）也完全支持——所有资源地址都是相对路径，Service Worker 按部署目录自动定位，无需改代码。

## 二、版本与缓存策略（网络优先，缓存兜底）

这是本版的核心设计，完全按「**优先从 GitHub 读取新版本，读不到再用浏览器缓存版本**」实现：

| 场景                      | 行为                                              |
| ----------------------- | ----------------------------------------------- |
| 打开/刷新页面                 | 先向 GitHub 拉取 `version.json`（`no-store`，不读浏览器缓存） |
| GitHub 上 `app` 版本变了     | 自动重新下载全部**业务文件**（界面、内核、表格，约 340 KB）并更新缓存        |
| GitHub 上 `runtime` 版本变了 | 才重新下载 14 MB 的 Pyodide 运行时（平时不动它，避免浪费流量）         |
| 版本一致                    | 直接用缓存，秒开                                        |
| 离线 / GitHub 不可达         | 静默回退到缓存版本，页面照常可用，数据不出本机                         |

也就是说：**你更新代码后，用户只要能联网，打开一次就能拿到新版；断网时仍能用上次缓存的版本。**

### 如何发布新版本

1. 修改代码文件（例如 `app/engine.py` 或 `index.html`）。
2. 编辑 `version.json`，把 `app` 字段递增，例如 `"1.0.0"` → `"1.0.1"`。
3. 提交推送到 GitHub。用户下次打开页面就会自动拿到更新。

> 只有在**升级 Pyodide 运行时**（替换 `pyodide/` 目录里的文件）时，才需要同时递增 `runtime` 字段。单纯改业务代码不要动它，否则用户会白白重下 14 MB。

> GitHub Pages 的 CDN 可能有几分钟刷新延迟，推送后若没立刻生效，稍等再试。

## 三、文件结构

```
heat_exchanger_pwa/
├── index.html              界面（与电脑版逐字一致，仅在 head 注入 3 个标签）
├── manifest.webmanifest    PWA 安装清单
├── sw.js                   Service Worker：网络优先 + 缓存兜底
├── version.json            版本标记（发布新版本时改这里）
├── serve.py                本地静态服务器
├── start_pwa.bat           本地双击启动脚本
├── .nojekyll               告诉 GitHub Pages 不做 Jekyll 处理
├── app/                    浏览器内 fetch 拦截层 + API 桥 + 计算内核 + 报告渲染（HTML/SVG/MathML）+ 表格数据
│   └── preview.js          「预览报告」按钮逻辑（新窗口打开 HTML 报告并另存为 PDF）
├── pyodide/                Pyodide 运行时（Python 3.12.7 / v0.27.7）
└── icons/                  安装图标（192 / 512）
```

## 四、技术说明

- 计算内核 `config / tables / engine / iteration / results / cellmeta / margin / matrix / vibration / scoring` 仅依赖 Python 标准库，Pyodide 原生支持。
- **预览报告 / 另存为 PDF（2.2.0 新增）**：填好输入并「计算」后点「预览报告」，浏览器内用 `report.py + report_html.py + mathml.py + tube_layout_fig.py` 生成完整 HTML 计算书并在新窗口打开；点预览页右上角「另存为 PDF / 打印」，在浏览器打印对话框中选择「另存为 PDF」即可保存（A4 版式，页边距 2.54×3.17 cm，打印时自动隐藏按钮栏）。报告选项可设置规整步长/方向、手动列管数量与列管总长度、计算人、是否包含目录；未勾选矩阵计算时报告不出现推荐方案与候选方案表。布管示意图以内联 SVG 绘制（无需 matplotlib），公式为浏览器原生 MathML（正体、居中）。
- 当前内核为 **2.2.0**（计算内核同 2.1.0：2026-12-28 同步电脑版计算方法）：新增折流板厚度 $t_b$（半自动按 DN 分档并校验 GB/T 151 表 7-29 最小厚度）、端部净距 $g$ 与自洽式 $L=(N_b-1)B+t_b+2g$、控制跨距判据（$g\le B\Rightarrow 2B$，$g>B\Rightarrow B+g+0.5t_b$）、管束中心排布（中心有管 / 中心空洞）、手动列管数上限校验；判定格 19 个、核验区 9 行。
- `app/adapter.js` 包装 `window.fetch`，把正式界面的 `/api/...` 请求转成浏览器内 Python 函数调用，所以**界面业务代码一行没改**。
- 首次加载需下载约 14 MB 的 Pyodide 运行时，本地约 1~2 秒；安装为 PWA 或缓存后秒开。
- 无服务端状态：每次计算都是纯函数，与 Flask 版口径完全一致。
