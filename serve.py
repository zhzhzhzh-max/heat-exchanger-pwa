"""本地静态服务器：为 PWA 提供正确的 MIME 类型与 localhost 安全上下文。

Service Worker 只能在 HTTPS 或 localhost 下注册，所以本地访问请用本脚本，
不要直接双击 index.html（file:// 协议下浏览器不会注册 Service Worker）。
"""
import http.server
import os
import sys

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8100
ROOT = os.path.dirname(os.path.abspath(__file__))


class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=ROOT, **kwargs)

    def guess_type(self, path):
        if path.endswith(".webmanifest"):
            return "application/manifest+json"
        if path.endswith(".wasm"):
            return "application/wasm"
        if path.endswith(".js"):
            return "text/javascript"
        if path.endswith(".py"):
            return "text/plain"
        return super().guess_type(path)

    def end_headers(self):
        if self.path.split("?")[0].endswith("sw.js"):
            self.send_header("Cache-Control", "no-store, max-age=0")
        super().end_headers()

    def log_message(self, fmt, *args):
        pass


if __name__ == "__main__":
    print("换热器计算设计工具 · PWA 本地服务")
    print("访问地址: http://127.0.0.1:%d/index.html" % PORT)
    print("按 Ctrl+C 停止服务")
    http.server.ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
