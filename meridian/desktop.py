from __future__ import annotations

import argparse
import os
import socket
import sys
import threading
import time

import uvicorn

from .config import STATE_DIR


def _ensure_std_streams() -> None:
    """pythonw 无控制台时 stdout/stderr 为 None，重定向到本地日志文件防止 uvicorn 崩溃。"""
    if sys.stdout is None or sys.stderr is None:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        log_file = open(STATE_DIR / "desktop.log", "a", encoding="utf-8")
        if sys.stdout is None:
            sys.stdout = log_file
        if sys.stderr is None:
            sys.stderr = log_file


def _find_free_port(preferred: int = 8766) -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        if s.connect_ex(("127.0.0.1", preferred)) != 0:
            return preferred
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _wait_for_port(port: int, timeout: float = 15.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if s.connect_ex(("127.0.0.1", port)) == 0:
                return True
        time.sleep(0.15)
    return False


class DesktopBridge:
    """暴露给前端的原生 Windows 系统对话框桥接 API。"""

    def __init__(self) -> None:
        self._window = None

    def attach(self, window) -> None:
        self._window = window

    def pick_folder(self) -> str:
        if self._window is None:
            return ""
        import webview

        result = self._window.create_file_dialog(webview.FOLDER_DIALOG)
        if result and len(result) > 0:
            return str(result[0])
        return ""


def _start_backend(port: int) -> None:
    from .server import app

    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_config=None)
    server = uvicorn.Server(config)
    server.run()


def main(argv: list[str] | None = None) -> int:
    _ensure_std_streams()
    parser = argparse.ArgumentParser(prog="meridian", description="Meridian Desktop GIS Studio")
    parser.add_argument("--web-only", action="store_true", help="仅启动本地 HTTP 服务，不拉起桌面窗口")
    parser.add_argument("--port", type=int, default=8766)
    args = parser.parse_args(argv)

    port = _find_free_port(args.port)
    url = f"http://127.0.0.1:{port}/"

    if args.web_only:
        print(f"Meridian running at {url}")
        _start_backend(port)
        return 0

    t = threading.Thread(target=_start_backend, args=(port,), daemon=True)
    t.start()

    if not _wait_for_port(port, timeout=15.0):
        print(f"[Meridian] 后台服务在 15 秒内未能监听端口 {port}", file=sys.stderr)
        return 1

    import webview

    bridge = DesktopBridge()
    win = webview.create_window(
        title="Meridian",
        url=url,
        width=1440,
        height=900,
        min_size=(1080, 680),
        js_api=bridge,
        background_color="#0d1016",
    )
    bridge.attach(win)
    webview.start(debug=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
