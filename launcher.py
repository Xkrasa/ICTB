#!/usr/bin/env python3
"""统一启动器：Web 端 / 桌面端。

用法：
  python launcher.py web                 # 默认 127.0.0.1:8001，--host 0.0.0.0 供内网访问
  python launcher.py web --host 0.0.0.0 --port 8001
  python launcher.py desktop             # pywebview 原生窗口；未安装时回退系统浏览器
  python launcher.py desktop --browser   # 强制浏览器模式
  python launcher.py desktop --data-dir ~/ICTB-data

桌面端与 Web 端共用同一 FastAPI 应用与数据格式；桌面端仅多一个本地原生窗口与自动端口选择。
"""
from __future__ import annotations

import argparse
import os
import socket
import sys
import threading
import time
import webbrowser
from pathlib import Path

APP_TITLE = "AI 团播资产画布"


def _free_port(preferred: int = 8001) -> int:
    for port in (preferred, 0):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind(("127.0.0.1", port))
                return s.getsockname()[1]
            except OSError:
                continue
    raise RuntimeError("无法分配本地端口")


def _wait_healthy(url: str, timeout: float = 25.0) -> bool:
    import httpx
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            r = httpx.get(f"{url}/health", timeout=1.0)
            if r.status_code == 200:
                return True
        except Exception:  # noqa: BLE001
            pass
        time.sleep(0.15)
    return False


def _set_macos_dock_name() -> None:
    """尽量在 macOS 以普通应用形态显示（无原生 bundle 时生效有限，失败忽略）。"""
    if sys.platform != "darwin":
        return
    try:
        AppKit = __import__("AppKit")
        AppKit.NSApplication.sharedApplication().setActivationPolicy_(0)
    except Exception:  # noqa: BLE001
        pass


def run_web(args: argparse.Namespace) -> int:
    if args.data_dir:
        data_dir = Path(args.data_dir).expanduser().resolve()
        data_dir.mkdir(parents=True, exist_ok=True)
        os.chdir(data_dir)
    import uvicorn
    host = args.host or os.getenv("HOST", "127.0.0.1")
    port = args.port or int(os.getenv("PORT", "8001"))
    if host not in ("127.0.0.1", "localhost", "::1"):
        print(f"[安全提示] 正在监听 {host}:{port}，请确认已通过 .env 设置 API_KEY 并限制内网访问。")
    print(f"Web 端启动：http://{host if host != '0.0.0.0' else '127.0.0.1'}:{port}")
    uvicorn.run("main:app", host=host, port=port, log_level=args.log_level or "info",
                reload=bool(args.reload))
    return 0


def run_desktop(args: argparse.Namespace) -> int:
    if args.data_dir:
        data_dir = Path(args.data_dir).expanduser().resolve()
        data_dir.mkdir(parents=True, exist_ok=True)
        os.chdir(data_dir)

    port = _free_port(args.port or int(os.getenv("PORT", "8001")))
    url = f"http://127.0.0.1:{port}"

    try:
        import webview  # type: ignore
        has_webview = not args.browser
    except Exception:  # noqa: BLE001
        webview = None
        has_webview = False

    if not has_webview:
        # 回退：前台启动 uvicorn，同时打开系统默认浏览器；Ctrl+C 退出
        if not args.browser:
            print("[桌面端] 未安装 pywebview，回退为浏览器模式。")
            print("安装桌面窗口：pip install -r requirements-desktop.txt")
        import uvicorn
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
        print(f"桌面端（浏览器模式）启动：{url}")
        uvicorn.run("main:app", host="127.0.0.1", port=port, log_level=args.log_level or "info")
        return 0

    # 桌面原生窗口：uvicorn 跑后台线程，主线程持有 webview 事件循环
    import uvicorn

    class _Server(uvicorn.Server):
        def install_signal_handlers(self) -> None:  # 主线程不接管信号，交给窗口生命周期
            pass

    config = uvicorn.Config("main:app", host="127.0.0.1", port=port,
                            log_level=args.log_level or "warning")
    server = _Server(config)
    server_thread = threading.Thread(target=server.run, name="ictb-server", daemon=True)
    server_thread.start()

    if not _wait_healthy(url):
        print("本地服务启动超时，请查看日志。")
        return 1

    _set_macos_dock_name()
    print(f"桌面端启动：{url}")
    webview.create_window(
        APP_TITLE,
        url,
        width=1440,
        height=900,
        min_size=(1120, 700),
        confirm_close=True,
        text_select=True,
    )
    try:
        webview.start(debug=args.debug)
    finally:
        server.should_exit = True
        server_thread.join(timeout=5)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=f"{APP_TITLE} — Web / 桌面启动器")
    parser.add_argument("mode", nargs="?", default="web", choices=["web", "desktop"])
    parser.add_argument("--host", default=None, help="Web 模式监听地址（默认 127.0.0.1）")
    parser.add_argument("--port", type=int, default=None, help="端口（桌面模式端口被占时自动另选）")
    parser.add_argument("--data-dir", default=None, help="数据目录（assets/canvases/... 所在目录）")
    parser.add_argument("--browser", action="store_true", help="桌面模式强制使用系统浏览器")
    parser.add_argument("--debug", action="store_true", help="桌面窗口调试模式")
    parser.add_argument("--reload", action="store_true", help="Web 模式开发热重载")
    parser.add_argument("--log-level", default=None, help="日志级别 info/warning/debug")
    args = parser.parse_args(argv)
    if args.mode == "desktop":
        return run_desktop(args)
    return run_web(args)


if __name__ == "__main__":
    raise SystemExit(main())
