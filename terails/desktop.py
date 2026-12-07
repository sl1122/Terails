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
import urllib.request
from datetime import datetime
from pathlib import Path

from .config import STATE_DIR
from .splash import SPLASH_PALETTES, enable_windows_dpi_awareness, resolve_splash_theme, start_splash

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
    """pythonw / windowed exe 无控制台时 stdout/stderr 为 None，重定向到本地日志文件防止 uvicorn 崩溃。
    当主日志文件被杀毒扫描或双开实例短暂占用时，按 desktop.log -> desktop_<pid>.log -> os.devnull 三层降级，绝不闪退。
    """
    if sys.stdout is None or sys.stderr is None:
        log_file = None
        candidates = [
            STATE_DIR / "desktop.log",
            STATE_DIR / f"desktop_{os.getpid()}.log",
        ]
        try:
            STATE_DIR.mkdir(parents=True, exist_ok=True)
        except OSError:
            candidates = []
        for path in candidates:
            try:
                log_file = open(path, "a", encoding="utf-8")
                break
            except OSError:
                continue
        if log_file is None:
            log_file = open(os.devnull, "w", encoding="utf-8")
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


def _terails_alive(port: int, timeout: float = 0.6) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return bool(data.get("ok")) and data.get("app") == "Terails"
    except Exception:
        return False


def _resolve_port(preferred: int = 8766) -> tuple[int, bool]:
    """固定优先端口，避免重启后随机漂移断链。

    返回 (port, reuse_existing)：
    - 8766 空闲 → 自己启动；
    - 8766 上已有 Terails → 复用现有实例；
    - 被其他程序占用 → 按 8767.. 固定顺序探测，仍无可用则明确报错，不再随机挑端口。
    """
    for port in range(preferred, preferred + 5):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if s.connect_ex(("127.0.0.1", port)) != 0:
                return port, False
        if _terails_alive(port):
            return port, True
    raise RuntimeError(f"端口 {preferred}..{preferred + 4} 均被占用，请先关闭占用程序")


def _find_free_port(preferred: int = 8766) -> int:
    return _resolve_port(preferred)[0]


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


def _probe_splash_engines(splash) -> None:
    """后台轻量探测本机 GIS 引擎并逐一点亮开屏微标，绝不阻塞服务启动。"""
    if splash is None or not hasattr(splash, "set_engine_status"):
        return
    try:
        splash.set_engine_status("MapEngine", True)
        from .core.engines import detect_engines

        info = detect_engines()
        mapping = {
            "gdal": "GDAL",
            "qgis": "QGIS",
            "arcpy": "ArcPy",
            "arcgis": "ArcPy",
        }
        if isinstance(info, dict):
            for k, val in info.items():
                label = mapping.get(str(k).lower())
                if not label:
                    continue
                avail = bool(val.get("available")) if isinstance(val, dict) else bool(val)
                if avail:
                    splash.set_engine_status(label, True)
    except Exception:
        try:
            splash.set_engine_status("MapEngine", True)
        except Exception:
            pass


def _start_backend(port: int, splash=None) -> None:
    import uvicorn
    if splash:
        splash.set_progress(0.32, "正在挂载空间服务与工具箱...")
    from .server import app

    if splash:
        threading.Thread(target=_probe_splash_engines, args=(splash,), daemon=True).start()
        splash.set_progress(0.56, "正在启动本地工作台服务...")
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_config=None)
    server = uvicorn.Server(config)
    server.run()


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


def _focus_existing_window(window_title: str = "Terails") -> bool:
    """单实例护栏：仅当桌面端主窗口确实可见或最小化存在时，才还原置顶并返回 True；
    若后台只是无窗口/隐藏实例，必须返回 False 让新启动的桌面端正常拉起可见窗口。
    """
    if platform.system() != "Windows":
        return False
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.FindWindowW(None, window_title)
        if not hwnd:
            return False
        if not (user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd)):
            return False
        SW_RESTORE = 9
        user32.ShowWindow(hwnd, SW_RESTORE)
        user32.SetForegroundWindow(hwnd)
        return True
    except Exception:
        return False


def _import_webview_with_retry(retries: int = 2, delay_s: float = 0.6):
    """导入 pywebview，遇到 Defender/杀毒瞬时锁住 Python.Runtime.dll 时自动重试。"""
    import importlib

    last_err: Exception | None = None
    for attempt in range(max(1, retries)):
        try:
            return importlib.import_module("webview")
        except (RuntimeError, OSError, ImportError) as exc:
            last_err = exc
            print(f"[Terails] 加载桌面容器失败（第 {attempt + 1} 次）：{exc}")
            if attempt + 1 < max(1, retries):
                time.sleep(delay_s)
    assert last_err is not None
    raise last_err


def _ensure_wake_bridge_running(port: int = 8788) -> None:
    """在真实交互桌面会话中自动伴随启动本地唤醒桥（tools/wake_bridge.py），
    使点击「⚡ 唤醒」拉起的 GUI 程序继承用户前台桌面会话而真正弹出可见。
    """
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if s.connect_ex(("127.0.0.1", port)) == 0:
                return
        candidates = [
            Path(__file__).resolve().parent.parent / "tools" / "wake_bridge.py",
            Path.cwd() / "tools" / "wake_bridge.py",
        ]
        bridge = next((p for p in candidates if p.exists()), None)
        if bridge is None:
            return
        import shutil
        import subprocess

        py_exe = sys.executable
        if getattr(sys, "frozen", False):
            py_exe = shutil.which("pythonw") or shutil.which("python") or ""
            if not py_exe:
                return
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if platform.system() == "Windows" else 0
        subprocess.Popen(
            [py_exe, str(bridge), "--port", str(port)],
            cwd=str(bridge.parent.parent),
            creationflags=flags,
        )
    except Exception as exc:
        print(f"[Terails] 自动伴随启动唤醒桥失败：{exc}")


def main(argv: list[str] | None = None) -> int:
    _ensure_std_streams()
    parser = argparse.ArgumentParser(prog="terails", description="Terails Desktop GIS Studio")
    parser.add_argument("--web-only", action="store_true", help="仅启动本地 HTTP 服务，不拉起桌面窗口")
    parser.add_argument("--port", type=int, default=8766)
    args = parser.parse_args(argv)

    port, reuse_existing = _resolve_port(args.port)
    url = f"http://127.0.0.1:{port}/"
    if not reuse_existing:
        _write_runtime_info(port)
        atexit.register(_cleanup_runtime_info)
    else:
        print(f"复用已运行的 Terails 实例：{url}")

    if args.web_only:
        print(f"Terails running at {url}")
        if not reuse_existing:
            _start_backend(port)
        return 0

    if reuse_existing and _focus_existing_window("Terails"):
        return 0

    _ensure_wake_bridge_running()

    # 1. 主线程最优先开启 Per-Monitor DPI V2，再秒弹双主题原生关键帧开屏动画
    enable_windows_dpi_awareness()
    theme = resolve_splash_theme()
    bg_hex = str(SPLASH_PALETTES.get(theme, SPLASH_PALETTES["dark"])["window_bg_hex"])
    try:
        splash = start_splash(theme=theme)
    except TypeError:
        splash = start_splash()
    splash.set_progress(0.18, "正在启动本地空间引擎...")

    # 2. 后台并发启动 FastAPI / Uvicorn 服务；复用已有实例时跳过
    backend_thread: threading.Thread | None = None
    if not reuse_existing:
        backend_thread = threading.Thread(target=_start_backend, args=(port, splash), daemon=True)
        backend_thread.start()

    splash.set_progress(0.45, "正在初始化桌面制图容器...")
    try:
        webview = _import_webview_with_retry(retries=2, delay_s=0.6)
    except Exception as exc:
        print(f"[Terails] 桌面容器初始化失败，降级为浏览器打开 {url}：{exc}")
        splash.close_now()
        if _wait_for_port(port, timeout=15.0):
            import webbrowser

            webbrowser.open(url)
        if backend_thread is not None:
            backend_thread.join()
        return 0

    revealed = threading.Event()
    win_holder: list = []

    def _show_main_window() -> None:
        if win_holder:
            try:
                win_holder[0].show()
            except Exception:
                pass
        threading.Thread(
            target=_set_windows_titlebar_theme, args=(theme, "Terails", True), daemon=True
        ).start()

    def _reveal_once() -> None:
        if revealed.is_set():
            return
        revealed.set()
        splash.finish(on_done=_show_main_window)

    bridge = DesktopBridge(on_ready=_reveal_once)
    win = webview.create_window(
        title="Terails",
        html=f"<html><body style='margin:0;background:{bg_hex}'></body></html>",
        width=1460,
        height=920,
        min_size=(1100, 680),
        js_api=bridge,
        background_color=bg_hex,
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
    except Exception as exc:
        print(f"[Terails] 桌面窗口启动失败，自动降级为浏览器打开 {url}：{exc}")
        splash.close_now()
        if _wait_for_port(port, timeout=15.0):
            import webbrowser

            webbrowser.open(url)
        if backend_thread is not None:
            backend_thread.join()
    finally:
        splash.close_now()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
