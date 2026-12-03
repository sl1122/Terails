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

from .config import STATE_DIR
from .splash import enable_windows_dpi_awareness, start_splash

RUNTIME_FILE = STATE_DIR / "runtime.json"


def _write_runtime_info(port: int) -> None:
    """将当前桌面实例的真实监听地址写入 .terails/runtime.json，供 MCP Server 自动发现。"""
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


def _set_windows_titlebar_theme(theme: str = "dark", window_title: str = "Terails", bring_front: bool = False) -> bool:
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


def _apply_windows_dark_titlebar(window_title: str = "Terails") -> None:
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
    """暴露给前端的原生 Windows 系统对话框与启动生命周期桥接 API。"""

    def __init__(self, on_ready=None) -> None:
        self._window = None
        self._on_ready = on_ready
        self._ready_fired = False

    def attach(self, window) -> None:
        self._window = window

    def notify_ready(self) -> bool:
        if not self._ready_fired:
            self._ready_fired = True
            if self._on_ready:
                try:
                    self._on_ready()
                except Exception:
                    pass
        return True

    def pick_folder(self) -> str:
        if self._window is None:
            return ""
        import webview

        dialog_type = webview.FileDialog.FOLDER if hasattr(webview, "FileDialog") else webview.FOLDER_DIALOG
        result = self._window.create_file_dialog(dialog_type)
        if result and len(result) > 0:
            return str(result[0])
        return ""

    def pick_files(self) -> list[str]:
        if self._window is None:
            return []
        import webview

        dialog_type = webview.FileDialog.OPEN if hasattr(webview, "FileDialog") else webview.OPEN_DIALOG
        file_types = (
            "GIS 图层与表格 (*.shp;*.tif;*.tiff;*.img;*.gpkg;*.geojson;*.csv;*.xlsx)",
            "所有文件 (*.*)",
        )
        result = self._window.create_file_dialog(dialog_type, allow_multiple=True, file_types=file_types)
        if not result:
            return []
        return [str(p) for p in result if p]

    def set_titlebar_theme(self, theme: str = "dark") -> bool:
        return _set_windows_titlebar_theme("light" if theme == "light" else "dark", bring_front=False)


def _start_backend(port: int, splash=None) -> None:
    import uvicorn
    if splash:
        splash.set_progress(0.32, "正在挂载空间服务与工具箱...")
    from .server import app

    if splash:
        splash.set_progress(0.56, "正在启动本地工作台服务...")
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_config=None)
    server = uvicorn.Server(config)
    server.run()


_SPLASH_HTML = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8"/>
<style>
  html,body{margin:0;height:100%;background:#09090b;color:#e4e4e7;font-family:"Microsoft YaHei UI",system-ui,sans-serif;display:flex;align-items:center;justify-content:center;user-select:none;}
  .box{text-align:center;width:280px;}
  .logo{font-size:20px;font-weight:600;letter-spacing:.08em;color:#fafafa;margin-bottom:8px;}
  .sub{font-size:12px;color:#a1a1aa;margin-bottom:18px;}
  .bar{height:2px;width:100%;background:#27272a;border-radius:2px;overflow:hidden;position:relative;}
  .bar::after{content:"";position:absolute;left:-40%;width:40%;height:100%;background:#e4e4e7;animation:slide 1.1s ease-in-out infinite;}
  @keyframes slide{0%{left:-40%}100%{left:100%}}
</style>
</head>
<body>
  <div class="box">
    <div class="logo">Terails</div>
    <div class="sub">正在初始化空间分析引擎与工作台...</div>
    <div class="bar"></div>
  </div>
</body>
</html>"""


def _wait_and_load_main(win, port: int, url: str, splash=None, reveal_cb=None) -> None:
    if _wait_for_port(port, timeout=20.0):
        if splash:
            splash.set_progress(0.84, "正在渲染地图画布与工作台...")
        win.load_url(url)
        # 安全兜底：若前端未及时回调 notify_ready，2.0 秒后自动展示主窗口并结束开屏
        if reveal_cb:
            threading.Timer(2.0, reveal_cb).start()
    else:
        if splash:
            splash.close_now()
        try:
            win.show()
        except Exception:
            pass
        win.load_html(
            "<html><body style='background:#09090b;color:#f87171;font-family:sans-serif;padding:40px;'>"
            f"<h3>本地服务启动超时（端口 {port}）</h3><p>请检查 ~/.terails/desktop.log 获取详细日志。</p></body></html>"
        )


def main(argv: list[str] | None = None) -> int:
    _ensure_std_streams()
    parser = argparse.ArgumentParser(prog="terails", description="Terails Desktop GIS Studio")
    parser.add_argument("--web-only", action="store_true", help="仅启动本地 HTTP 服务，不拉起桌面窗口")
    parser.add_argument("--port", type=int, default=8766)
    args = parser.parse_args(argv)

    port = _find_free_port(args.port)
    url = f"http://127.0.0.1:{port}/"
    _write_runtime_info(port)
    atexit.register(_cleanup_runtime_info)

    if args.web_only:
        print(f"Terails running at {url}")
        _start_backend(port)
        return 0

    # 1. 主线程最优先开启 Per-Monitor DPI V2，再秒弹原生关键帧开屏动画
    enable_windows_dpi_awareness()
    splash = start_splash()
    splash.set_progress(0.18, "正在启动本地空间引擎...")

    # 2. 后台并发启动 FastAPI / Uvicorn 服务
    t = threading.Thread(target=_start_backend, args=(port, splash), daemon=True)
    t.start()

    splash.set_progress(0.45, "正在初始化桌面制图容器...")
    import webview

    revealed = threading.Event()
    win_holder: list = []

    def _show_main_window() -> None:
        if win_holder:
            try:
                win_holder[0].show()
            except Exception:
                pass
        threading.Thread(target=_apply_windows_dark_titlebar, args=("Terails",), daemon=True).start()

    def _reveal_once() -> None:
        if revealed.is_set():
            return
        revealed.set()
        splash.finish(on_done=_show_main_window)

    bridge = DesktopBridge(on_ready=_reveal_once)
    win = webview.create_window(
        title="Terails",
        html=_SPLASH_HTML,
        width=1460,
        height=920,
        min_size=(1100, 680),
        js_api=bridge,
        background_color="#09090b",
        hidden=True,
    )
    win_holder.append(win)
    bridge.attach(win)
    try:
        webview.start(
            func=_wait_and_load_main,
            args=(win, port, url, splash, _reveal_once),
            debug=False,
        )
    finally:
        splash.close_now()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
