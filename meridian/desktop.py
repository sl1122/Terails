from __future__ import annotations

import argparse
import atexit
import ctypes
import json
import os
import platform
import socket
import sys
import threading
import time
from datetime import datetime

import uvicorn

from .config import STATE_DIR

RUNTIME_FILE = STATE_DIR / "runtime.json"


def _write_runtime_info(port: int) -> None:
    """将当前桌面实例的真实监听地址写入 .meridian/runtime.json，供 MCP Server 自动发现。"""
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    payload = {
        "url": f"http://127.0.0.1:{port}",
        "port": port,
        "pid": os.getpid(),
        "updated_at": datetime.now().isoformat(timespec="seconds"),
    }
    RUNTIME_FILE.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _cleanup_runtime_info() -> None:
    try:
        if RUNTIME_FILE.exists():
            data = json.loads(RUNTIME_FILE.read_text(encoding="utf-8"))
            if data.get("pid") == os.getpid():
                RUNTIME_FILE.unlink(missing_ok=True)
    except Exception:
        pass


def _ensure_std_streams() -> None:
    """pythonw / windowed exe 无控制台时 stdout/stderr 为 None，重定向到本地日志文件防止 uvicorn 崩溃。"""
    if sys.stdout is None or sys.stderr is None:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        log_file = open(STATE_DIR / "desktop.log", "a", encoding="utf-8")
        if sys.stdout is None:
            sys.stdout = log_file
        if sys.stderr is None:
            sys.stderr = log_file


def _set_windows_titlebar_theme(theme: str = "dark", window_title: str = "Meridian", bring_front: bool = False) -> bool:
    """调用 Windows 10/11 DWM API 动态同步原生标题栏深浅色，彻底消除切换割裂感。"""
    if platform.system() != "Windows":
        return False
    try:
        user32 = ctypes.windll.user32
        dwmapi = ctypes.windll.dwmapi
        is_dark = 1 if theme == "dark" else 0
        # BGR: dark=#111113 (0x00131111), light=#ffffff (0x00ffffff)
        cap_bgr = 0x00131111 if is_dark else 0x00FFFFFF
        tries = 25 if bring_front else 5
        for _ in range(tries):
            hwnd = user32.FindWindowW(None, window_title)
            if hwnd:
                dark = ctypes.c_int(is_dark)
                dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(dark), ctypes.sizeof(dark))
                cap_color = ctypes.c_int(cap_bgr)
                dwmapi.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(cap_color), ctypes.sizeof(cap_color))
                if bring_front:
                    user32.ShowWindow(hwnd, 9)  # SW_RESTORE
                    user32.SetForegroundWindow(hwnd)
                return True
            time.sleep(0.12)
    except Exception:
        pass
    return False


def _apply_windows_dark_titlebar(window_title: str = "Meridian") -> None:
    _set_windows_titlebar_theme("dark", window_title=window_title, bring_front=True)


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

        dialog_type = webview.FileDialog.FOLDER if hasattr(webview, "FileDialog") else webview.FOLDER_DIALOG
        result = self._window.create_file_dialog(dialog_type)
        if result and len(result) > 0:
            return str(result[0])
        return ""

    def set_titlebar_theme(self, theme: str = "dark") -> bool:
        return _set_windows_titlebar_theme("light" if theme == "light" else "dark", bring_front=False)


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
    _write_runtime_info(port)
    atexit.register(_cleanup_runtime_info)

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
        width=1460,
        height=920,
        min_size=(1100, 680),
        js_api=bridge,
        background_color="#09090b",
    )
    bridge.attach(win)
    threading.Thread(target=_apply_windows_dark_titlebar, args=("Meridian",), daemon=True).start()
    webview.start(debug=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
