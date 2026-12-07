"""Terails 原生 Windows 秒弹开屏动画（Terra 闭合等高线 + Trails 空间轨迹）。

特性：
- 零第三方依赖（ctypes + 系统内置 user32 / gdi32 / gdiplus），不增大包体积；
- 主线程入口即启用 Per-Monitor DPI Aware V2，1:1 物理像素渲染，文字与细线零拉伸模糊；
- 卡片采用 100% 实底（alpha=255）彻底杜绝透出背后桌面文字；
- 右上角环境光使用 GDI+ 原生 PathGradientBrush 平滑径向渐变（零同心圆硬边），
  叠加 4 圈 GdipDrawClosedCurve2 闭合等高线环与平滑 Catmull-Rom 空间轨迹；
- 2.20s 完整关键帧节奏：
  KF0 (0.00-0.32s) 入场淡入 & 网格浮现
  KF1 (0.15-0.85s) 4 圈闭合等高线由内向外错峰展开 + Terails 字标从容渐显
  KF2 (0.50-1.85s) 空间轨迹沿峰脊推进，依次点亮 4 个测绘节点并扩散脉冲涟漪
  KF3 (1.85-2.20s) 终点微光定格呼吸
  KF4 (>=2.20s 且主窗就绪) 进度条满格 + 0.32s 优雅淡出无缝切换主窗口
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import json
import math
import os
import platform
import threading
import time
from pathlib import Path
from typing import Any, Callable


ENGINE_BADGE_ORDER: tuple[str, ...] = ("GDAL", "QGIS", "ArcPy", "MapEngine")

# 深曜石 / 晨曦白双主题精密测绘调色板（每项为 RGB 三元组）
SPLASH_PALETTES: dict[str, dict[str, Any]] = {
    "dark": {
        "card_bg": (11, 13, 18),
        "border": (255, 255, 255),
        "border_alpha": 42,
        "shadow_scale": 1.0,
        "glow": (52, 211, 153),
        "glow_alpha": 46,
        "grid": (228, 228, 235),
        "grid_alpha": 16,
        "arc": (110, 231, 183),
        "arc_alpha": 34,
        "contour_inner": (110, 231, 183),
        "contour_outer": (161, 166, 180),
        "trail_glow": (52, 211, 153),
        "trail_core": (167, 243, 208),
        "head_core": (248, 250, 252),
        "waypoint": (52, 211, 153),
        "title": (248, 249, 252),
        "sub": (161, 166, 178),
        "status": (168, 173, 185),
        "track": (40, 44, 54),
        "track_alpha": 118,
        "fill": (110, 231, 183),
        "badge_bg_off": (24, 28, 36),
        "badge_bg_on": (18, 46, 40),
        "badge_border_off": (76, 84, 98),
        "badge_border_on": (52, 211, 153),
        "badge_text_off": (122, 130, 146),
        "badge_text_on": (209, 250, 229),
        "badge_dot_off": (88, 96, 112),
        "badge_dot_on": (52, 211, 153),
        "window_bg_hex": "#0b0d12",
    },
    "light": {
        "card_bg": (248, 250, 252),
        "border": (15, 23, 42),
        "border_alpha": 28,
        "shadow_scale": 0.65,
        "glow": (13, 148, 136),
        "glow_alpha": 32,
        "grid": (15, 23, 42),
        "grid_alpha": 16,
        "arc": (13, 148, 136),
        "arc_alpha": 38,
        "contour_inner": (13, 148, 136),
        "contour_outer": (100, 116, 139),
        "trail_glow": (20, 184, 166),
        "trail_core": (15, 118, 110),
        "head_core": (255, 255, 255),
        "waypoint": (13, 148, 136),
        "title": (15, 23, 42),
        "sub": (71, 85, 105),
        "status": (71, 85, 105),
        "track": (203, 213, 225),
        "track_alpha": 180,
        "fill": (13, 148, 136),
        "badge_bg_off": (241, 245, 249),
        "badge_bg_on": (204, 251, 241),
        "badge_border_off": (203, 213, 225),
        "badge_border_on": (13, 148, 136),
        "badge_text_off": (100, 116, 139),
        "badge_text_on": (17, 94, 89),
        "badge_dot_off": (148, 163, 184),
        "badge_dot_on": (13, 148, 136),
        "window_bg_hex": "#f8fafc",
    },
}


def resolve_splash_theme(explicit: str | None = None, config_path: Path | None = None) -> str:
    """解析开屏主题（dark / light）：显式参数 > 环境变量 > ~/.terails/config.json > Windows 系统偏好 > dark。"""
    for candidate in (explicit, os.environ.get("TERAILS_THEME")):
        val = str(candidate or "").strip().lower()
        if val in ("dark", "light"):
            return val
    cfg_file = config_path or (Path.home() / ".terails" / "config.json")
    try:
        if cfg_file.exists():
            data = json.loads(cfg_file.read_text(encoding="utf-8"))
            for key in ("theme", "ui_theme"):
                val = str(data.get(key) or "").strip().lower()
                if val in ("dark", "light"):
                    return val
    except Exception:
        pass
    if platform.system() == "Windows":
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
            ) as key:
                val, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
                return "light" if int(val) == 1 else "dark"
        except Exception:
            pass
    return "dark"


def _clamp01(x: float) -> float:
    return 0.0 if x < 0.0 else (1.0 if x > 1.0 else x)


def _ease_out_cubic(t: float) -> float:
    t = _clamp01(t)
    return 1.0 - (1.0 - t) ** 3


def _ease_in_out_cubic(t: float) -> float:
    t = _clamp01(t)
    if t < 0.5:
        return 4.0 * t * t * t
    return 1.0 - ((-2.0 * t + 2.0) ** 3) / 2.0


def _ease_in_out_quad(t: float) -> float:
    t = _clamp01(t)
    if t < 0.5:
        return 2.0 * t * t
    return 1.0 - ((-2.0 * t + 2.0) ** 2) / 2.0


def _argb(a: int, r: int, g: int, b: int) -> int:
    a = max(0, min(255, int(a)))
    r = max(0, min(255, int(r)))
    g = max(0, min(255, int(g)))
    b = max(0, min(255, int(b)))
    return ((a & 0xFF) << 24) | ((r & 0xFF) << 16) | ((g & 0xFF) << 8) | (b & 0xFF)


def enable_windows_dpi_awareness() -> None:
    """在主线程创建任何窗口前启用 Per-Monitor DPI Aware V2，防止高分屏位图拉伸发糊。"""
    if platform.system() != "Windows":
        return
    try:
        user32 = ctypes.windll.user32
        user32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        user32.SetProcessDpiAwarenessContext.restype = wt.BOOL
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = (HANDLE)-4
        if user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            return
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
        return
    except Exception:
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


class _DummySplash:
    """非 Windows 或异常降级时的空实现。"""

    def __init__(self, theme: str = "dark") -> None:
        self.theme = resolve_splash_theme(theme)
        self._engines: dict[str, bool] = {name: False for name in ENGINE_BADGE_ORDER}

    def set_progress(self, value: float, status: str = "") -> None:
        pass

    def set_engine_status(self, name: str, ready: bool = True) -> None:
        key = str(name or "").strip()
        if key:
            self._engines[key] = bool(ready)

    def finish(self, on_done: Callable[[], None] | None = None) -> None:
        if on_done:
            try:
                on_done()
            except Exception:
                pass

    def close_now(self) -> None:
        pass


if platform.system() == "Windows":
    user32 = ctypes.windll.user32
    gdi32 = ctypes.windll.gdi32
    kernel32 = ctypes.windll.kernel32
    gdiplus = ctypes.windll.gdiplus

    WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_longlong, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)

    class _WNDCLASSEXW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wt.UINT),
            ("style", wt.UINT),
            ("lpfnWndProc", WNDPROC),
            ("cbClsExtra", ctypes.c_int),
            ("cbWndExtra", ctypes.c_int),
            ("hInstance", wt.HINSTANCE),
            ("hIcon", wt.HICON),
            ("hCursor", wt.HICON),
            ("hbrBackground", wt.HBRUSH),
            ("lpszMenuName", wt.LPCWSTR),
            ("lpszClassName", wt.LPCWSTR),
            ("hIconSm", wt.HICON),
        ]

    class _BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [
            ("biSize", wt.DWORD),
            ("biWidth", wt.LONG),
            ("biHeight", wt.LONG),
            ("biPlanes", wt.WORD),
            ("biBitCount", wt.WORD),
            ("biCompression", wt.DWORD),
            ("biSizeImage", wt.DWORD),
            ("biXPelsPerMeter", wt.LONG),
            ("biYPelsPerMeter", wt.LONG),
            ("biClrUsed", wt.DWORD),
            ("biClrImportant", wt.DWORD),
        ]

    class _BITMAPINFO(ctypes.Structure):
        _fields_ = [("bmiHeader", _BITMAPINFOHEADER), ("bmiColors", wt.DWORD * 3)]

    class _BLENDFUNCTION(ctypes.Structure):
        _fields_ = [
            ("BlendOp", ctypes.c_byte),
            ("BlendFlags", ctypes.c_byte),
            ("SourceConstantAlpha", ctypes.c_byte),
            ("AlphaFormat", ctypes.c_byte),
        ]

    class _POINT(ctypes.Structure):
        _fields_ = [("x", wt.LONG), ("y", wt.LONG)]

    class _SIZE(ctypes.Structure):
        _fields_ = [("cx", wt.LONG), ("cy", wt.LONG)]

    class _POINTF(ctypes.Structure):
        _fields_ = [("x", ctypes.c_float), ("y", ctypes.c_float)]

    class _RECTF(ctypes.Structure):
        _fields_ = [
            ("x", ctypes.c_float),
            ("y", ctypes.c_float),
            ("width", ctypes.c_float),
            ("height", ctypes.c_float),
        ]

    class _GdiplusStartupInput(ctypes.Structure):
        _fields_ = [
            ("GdiplusVersion", wt.UINT),
            ("DebugEventCallback", ctypes.c_void_p),
            ("SuppressBackgroundThread", wt.BOOL),
            ("SuppressExternalCodecs", wt.BOOL),
        ]

    user32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    user32.DefWindowProcW.restype = ctypes.c_longlong
    user32.RegisterClassExW.argtypes = [ctypes.POINTER(_WNDCLASSEXW)]
    user32.RegisterClassExW.restype = wt.ATOM
    user32.CreateWindowExW.argtypes = [
        wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID,
    ]
    user32.CreateWindowExW.restype = wt.HWND
    user32.UpdateLayeredWindow.argtypes = [
        wt.HWND, wt.HDC, ctypes.POINTER(_POINT), ctypes.POINTER(_SIZE),
        wt.HDC, ctypes.POINTER(_POINT), wt.COLORREF,
        ctypes.POINTER(_BLENDFUNCTION), wt.DWORD,
    ]
    user32.UpdateLayeredWindow.restype = wt.BOOL
    user32.GetDC.argtypes = [wt.HWND]
    user32.GetDC.restype = wt.HDC
    user32.ReleaseDC.argtypes = [wt.HWND, wt.HDC]
    user32.ReleaseDC.restype = ctypes.c_int
    user32.DestroyWindow.argtypes = [wt.HWND]
    user32.DestroyWindow.restype = wt.BOOL
    user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
    user32.ShowWindow.restype = wt.BOOL
    user32.PeekMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT, wt.UINT]
    user32.PeekMessageW.restype = wt.BOOL
    user32.TranslateMessage.argtypes = [ctypes.POINTER(wt.MSG)]
    user32.DispatchMessageW.argtypes = [ctypes.POINTER(wt.MSG)]
    user32.GetSystemMetrics.argtypes = [ctypes.c_int]
    user32.GetSystemMetrics.restype = ctypes.c_int

    gdi32.CreateCompatibleDC.argtypes = [wt.HDC]
    gdi32.CreateCompatibleDC.restype = wt.HDC
    gdi32.DeleteDC.argtypes = [wt.HDC]
    gdi32.CreateDIBSection.argtypes = [
        wt.HDC, ctypes.POINTER(_BITMAPINFO), wt.UINT,
        ctypes.POINTER(ctypes.c_void_p), wt.HANDLE, wt.DWORD,
    ]
    gdi32.CreateDIBSection.restype = wt.HBITMAP
    gdi32.SelectObject.argtypes = [wt.HDC, wt.HGDIOBJ]
    gdi32.SelectObject.restype = wt.HGDIOBJ
    gdi32.DeleteObject.argtypes = [wt.HGDIOBJ]
    gdi32.GetDeviceCaps.argtypes = [wt.HDC, ctypes.c_int]
    gdi32.GetDeviceCaps.restype = ctypes.c_int

    kernel32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
    kernel32.GetModuleHandleW.restype = wt.HMODULE

    # GDI+
    gdiplus.GdiplusStartup.argtypes = [ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(_GdiplusStartupInput), ctypes.c_void_p]
    gdiplus.GdiplusShutdown.argtypes = [ctypes.c_void_p]
    gdiplus.GdipCreateFromHDC.argtypes = [wt.HDC, ctypes.POINTER(ctypes.c_void_p)]
    gdiplus.GdipDeleteGraphics.argtypes = [ctypes.c_void_p]
    gdiplus.GdipSetSmoothingMode.argtypes = [ctypes.c_void_p, ctypes.c_int]
    gdiplus.GdipSetPixelOffsetMode.argtypes = [ctypes.c_void_p, ctypes.c_int]
    gdiplus.GdipSetTextRenderingHint.argtypes = [ctypes.c_void_p, ctypes.c_int]
    gdiplus.GdipGraphicsClear.argtypes = [ctypes.c_void_p, wt.DWORD]

    gdiplus.GdipCreateSolidFill.argtypes = [wt.DWORD, ctypes.POINTER(ctypes.c_void_p)]
    gdiplus.GdipDeleteBrush.argtypes = [ctypes.c_void_p]
    gdiplus.GdipCreatePathGradientFromPath.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    gdiplus.GdipSetPathGradientCenterColor.argtypes = [ctypes.c_void_p, wt.DWORD]
    gdiplus.GdipSetPathGradientSurroundColorsWithCount.argtypes = [
        ctypes.c_void_p, ctypes.POINTER(wt.DWORD), ctypes.POINTER(ctypes.c_int),
    ]
    gdiplus.GdipSetPathGradientFocusScales.argtypes = [ctypes.c_void_p, ctypes.c_float, ctypes.c_float]

    gdiplus.GdipCreatePen1.argtypes = [wt.DWORD, ctypes.c_float, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)]
    gdiplus.GdipSetPenLineCap197819.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int]
    gdiplus.GdipSetPenLineJoin.argtypes = [ctypes.c_void_p, ctypes.c_int]
    gdiplus.GdipDeletePen.argtypes = [ctypes.c_void_p]

    gdiplus.GdipCreatePath.argtypes = [ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)]
    gdiplus.GdipDeletePath.argtypes = [ctypes.c_void_p]
    gdiplus.GdipAddPathArc.argtypes = [
        ctypes.c_void_p, ctypes.c_float, ctypes.c_float,
        ctypes.c_float, ctypes.c_float, ctypes.c_float, ctypes.c_float,
    ]
    gdiplus.GdipAddPathEllipse.argtypes = [
        ctypes.c_void_p, ctypes.c_float, ctypes.c_float, ctypes.c_float, ctypes.c_float,
    ]
    gdiplus.GdipClosePathFigure.argtypes = [ctypes.c_void_p]
    gdiplus.GdipFillPath.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
    gdiplus.GdipDrawPath.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
    gdiplus.GdipSetClipPath.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int]
    gdiplus.GdipResetClip.argtypes = [ctypes.c_void_p]

    gdiplus.GdipDrawClosedCurve2.argtypes = [
        ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(_POINTF), ctypes.c_int, ctypes.c_float,
    ]
    gdiplus.GdipDrawCurve2.argtypes = [
        ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(_POINTF), ctypes.c_int, ctypes.c_float,
    ]
    gdiplus.GdipDrawLines.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(_POINTF), ctypes.c_int]
    gdiplus.GdipFillEllipse.argtypes = [
        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_float, ctypes.c_float, ctypes.c_float, ctypes.c_float,
    ]
    gdiplus.GdipDrawEllipse.argtypes = [
        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_float, ctypes.c_float, ctypes.c_float, ctypes.c_float,
    ]

    gdiplus.GdipCreateFontFamilyFromName.argtypes = [wt.LPCWSTR, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    gdiplus.GdipDeleteFontFamily.argtypes = [ctypes.c_void_p]
    gdiplus.GdipCreateFont.argtypes = [
        ctypes.c_void_p, ctypes.c_float, ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p),
    ]
    gdiplus.GdipDeleteFont.argtypes = [ctypes.c_void_p]
    gdiplus.GdipCreateStringFormat.argtypes = [ctypes.c_int, wt.WORD, ctypes.POINTER(ctypes.c_void_p)]
    gdiplus.GdipSetStringFormatAlign.argtypes = [ctypes.c_void_p, ctypes.c_int]
    gdiplus.GdipDeleteStringFormat.argtypes = [ctypes.c_void_p]
    gdiplus.GdipDrawString.argtypes = [
        ctypes.c_void_p, wt.LPCWSTR, ctypes.c_int, ctypes.c_void_p,
        ctypes.POINTER(_RECTF), ctypes.c_void_p, ctypes.c_void_p,
    ]


def _catmull_rom_sample(ctrl: list[tuple[float, float]], samples_per_seg: int = 28) -> list[tuple[float, float]]:
    """生成高密度平滑 Catmull-Rom 空间轨迹采样点。"""
    if len(ctrl) < 2:
        return list(ctrl)
    pts = [ctrl[0]] + list(ctrl) + [ctrl[-1]]
    out: list[tuple[float, float]] = []
    for i in range(1, len(pts) - 2):
        p0, p1, p2, p3 = pts[i - 1], pts[i], pts[i + 1], pts[i + 2]
        for s in range(samples_per_seg):
            t = s / samples_per_seg
            t2 = t * t
            t3 = t2 * t
            x = 0.5 * (
                (2.0 * p1[0])
                + (-p0[0] + p2[0]) * t
                + (2.0 * p0[0] - 5.0 * p1[0] + 4.0 * p2[0] - p3[0]) * t2
                + (-p0[0] + 3.0 * p1[0] - 3.0 * p2[0] + p3[0]) * t3
            )
            y = 0.5 * (
                (2.0 * p1[1])
                + (-p0[1] + p2[1]) * t
                + (2.0 * p0[1] - 5.0 * p1[1] + 4.0 * p2[1] - p3[1]) * t2
                + (-p0[1] + 3.0 * p1[1] - 3.0 * p2[1] + p3[1]) * t3
            )
            out.append((x, y))
    out.append(ctrl[-1])
    return out


class TerailsSplash:
    """2.2s 完整电影级关键帧时间轴的 Terails 原生分层启动窗。"""

    # 精确关键帧时间节点（秒）
    KF_FADE_IN_END = 0.32
    KF_TRAIL_START = 0.50
    KF_TRAIL_END = 1.85
    MIN_SHOW_S = 2.20
    FADE_OUT_S = 0.32
    MAX_ALIVE_S = 22.0

    def __init__(self, theme: str | None = None) -> None:
        self.theme = resolve_splash_theme(theme)
        self._palette = SPLASH_PALETTES[self.theme]
        self._lock = threading.Lock()
        self._target_progress = 0.14
        self._display_progress = 0.03
        self._status = "正在启动空间分析内核..."
        self._engines: dict[str, tuple[bool, float]] = {name: (False, 0.0) for name in ENGINE_BADGE_ORDER}
        self._finish_requested = False
        self._finish_callback: Callable[[], None] | None = None
        self._callback_fired = False
        self._force_close = False
        self._ready_event = threading.Event()
        self._thread = threading.Thread(target=self._run_loop, name="terails-splash", daemon=True)
        self._thread.start()
        self._ready_event.wait(timeout=0.30)

    def set_progress(self, value: float, status: str = "") -> None:
        with self._lock:
            self._target_progress = max(self._target_progress, _clamp01(value))
            if status:
                self._status = status

    def set_engine_status(self, name: str, ready: bool = True) -> None:
        """点亮或更新单个空间引擎微标（GDAL / QGIS / ArcPy / MapEngine）。"""
        key = str(name or "").strip()
        if not key:
            return
        with self._lock:
            prev_ready, prev_t = self._engines.get(key, (False, 0.0))
            if ready and not prev_ready:
                self._engines[key] = (True, time.monotonic())
            elif not ready:
                self._engines[key] = (False, 0.0)
            else:
                self._engines[key] = (prev_ready, prev_t)

    def finish(self, on_done: Callable[[], None] | None = None) -> None:
        with self._lock:
            self._target_progress = 1.0
            self._status = "工作台已就绪"
            self._finish_requested = True
            if on_done is not None:
                self._finish_callback = on_done

    def close_now(self) -> None:
        with self._lock:
            self._force_close = True

    def _make_round_rect_path(self, x: float, y: float, w: float, h: float, r: float) -> ctypes.c_void_p:
        path = ctypes.c_void_p()
        gdiplus.GdipCreatePath(0, ctypes.byref(path))
        d = r * 2.0
        gdiplus.GdipAddPathArc(path, x, y, d, d, 180.0, 90.0)
        gdiplus.GdipAddPathArc(path, x + w - d, y, d, d, 270.0, 90.0)
        gdiplus.GdipAddPathArc(path, x + w - d, y + h - d, d, d, 0.0, 90.0)
        gdiplus.GdipAddPathArc(path, x, y + h - d, d, d, 90.0, 90.0)
        gdiplus.GdipClosePathFigure(path)
        return path

    def _draw_radial_glow(self, g, cx: float, cy: float, radius: float, center_argb: int) -> None:
        """用 GDI+ 原生 PathGradientBrush 绘制零硬边平滑径向微光。"""
        p = ctypes.c_void_p()
        gdiplus.GdipCreatePath(0, ctypes.byref(p))
        gdiplus.GdipAddPathEllipse(p, cx - radius, cy - radius, radius * 2.0, radius * 2.0)
        brush = ctypes.c_void_p()
        if gdiplus.GdipCreatePathGradientFromPath(p, ctypes.byref(brush)) == 0 and brush.value:
            gdiplus.GdipSetPathGradientCenterColor(brush, center_argb)
            surr = wt.DWORD(0x00000000)
            cnt = ctypes.c_int(1)
            gdiplus.GdipSetPathGradientSurroundColorsWithCount(brush, ctypes.byref(surr), ctypes.byref(cnt))
            gdiplus.GdipSetPathGradientFocusScales(brush, ctypes.c_float(0.0), ctypes.c_float(0.0))
            gdiplus.GdipFillPath(g, brush, p)
            gdiplus.GdipDeleteBrush(brush)
        gdiplus.GdipDeletePath(p)

    def _get_dpi_scale(self, screen_dc) -> float:
        try:
            dpi = user32.GetDpiForSystem()
            if dpi >= 96:
                return max(1.0, min(2.5, dpi / 96.0))
        except Exception:
            pass
        try:
            # LOGPIXELSX = 88
            dpi = gdi32.GetDeviceCaps(screen_dc, 88)
            if dpi >= 96:
                return max(1.0, min(2.5, dpi / 96.0))
        except Exception:
            pass
        return 1.0

    def _run_loop(self) -> None:
        token = ctypes.c_void_p()
        si = _GdiplusStartupInput(1, None, False, False)
        if gdiplus.GdiplusStartup(ctypes.byref(token), ctypes.byref(si), None) != 0:
            self._ready_event.set()
            return

        hwnd = None
        mem_dc = None
        dib = None
        old_bmp = None
        screen_dc = None
        font_family_ui = ctypes.c_void_p()
        font_family_zh = ctypes.c_void_p()
        font_title = ctypes.c_void_p()
        font_sub = ctypes.c_void_p()
        font_status = ctypes.c_void_p()
        font_badge = ctypes.c_void_p()
        fmt_left = ctypes.c_void_p()
        fmt_right = ctypes.c_void_p()
        fmt_center = ctypes.c_void_p()

        try:
            screen_dc = user32.GetDC(None)
            scale = self._get_dpi_scale(screen_dc)
            pad = int(round(16 * scale))
            card_w = int(round(484 * scale))
            card_h = int(round(288 * scale))
            win_w = card_w + pad * 2
            win_h = card_h + pad * 2

            hinst = kernel32.GetModuleHandleW(None)
            cls_name = f"TerailsSplashWnd_{int(time.monotonic() * 1000)}"

            def _wnd_proc(h, msg, wp, lp):
                return user32.DefWindowProcW(h, msg, wp, lp)

            wnd_proc_cb = WNDPROC(_wnd_proc)
            wc = _WNDCLASSEXW()
            wc.cbSize = ctypes.sizeof(_WNDCLASSEXW)
            wc.lpfnWndProc = wnd_proc_cb
            wc.hInstance = hinst
            wc.lpszClassName = cls_name
            user32.RegisterClassExW(ctypes.byref(wc))

            sw = user32.GetSystemMetrics(0)
            sh = user32.GetSystemMetrics(1)
            pos_x = max(0, (sw - win_w) // 2)
            pos_y = max(0, (sh - win_h) // 2)

            WS_POPUP = 0x80000000
            WS_EX_TOPMOST = 0x00000008
            WS_EX_TOOLWINDOW = 0x00000080
            WS_EX_LAYERED = 0x00080000
            WS_EX_NOACTIVATE = 0x08000000

            hwnd = user32.CreateWindowExW(
                WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_LAYERED | WS_EX_NOACTIVATE,
                cls_name,
                "Terails Splash",
                WS_POPUP,
                pos_x, pos_y, win_w, win_h,
                None, None, hinst, None,
            )
            if not hwnd:
                self._ready_event.set()
                return

            mem_dc = gdi32.CreateCompatibleDC(screen_dc)
            bmi = _BITMAPINFO()
            bmi.bmiHeader.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
            bmi.bmiHeader.biWidth = win_w
            bmi.bmiHeader.biHeight = -win_h
            bmi.bmiHeader.biPlanes = 1
            bmi.bmiHeader.biBitCount = 32
            bmi.bmiHeader.biCompression = 0
            bits = ctypes.c_void_p()
            dib = gdi32.CreateDIBSection(screen_dc, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
            old_bmp = gdi32.SelectObject(mem_dc, dib)

            gdiplus.GdipCreateFontFamilyFromName("Segoe UI", None, ctypes.byref(font_family_ui))
            gdiplus.GdipCreateFontFamilyFromName("Microsoft YaHei UI", None, ctypes.byref(font_family_zh))
            ff_title = font_family_ui if font_family_ui.value else font_family_zh
            ff_zh = font_family_zh if font_family_zh.value else font_family_ui
            gdiplus.GdipCreateFont(ff_title, ctypes.c_float(27.0 * scale), 1, 2, ctypes.byref(font_title))
            gdiplus.GdipCreateFont(ff_title, ctypes.c_float(9.5 * scale), 0, 2, ctypes.byref(font_sub))
            gdiplus.GdipCreateFont(ff_zh, ctypes.c_float(11.0 * scale), 0, 2, ctypes.byref(font_status))
            gdiplus.GdipCreateFont(ff_title, ctypes.c_float(8.5 * scale), 1, 2, ctypes.byref(font_badge))
            gdiplus.GdipCreateStringFormat(0, 0, ctypes.byref(fmt_left))
            gdiplus.GdipCreateStringFormat(0, 0, ctypes.byref(fmt_right))
            gdiplus.GdipCreateStringFormat(0, 0, ctypes.byref(fmt_center))
            gdiplus.GdipSetStringFormatAlign(fmt_left, 0)
            gdiplus.GdipSetStringFormatAlign(fmt_right, 2)
            gdiplus.GdipSetStringFormatAlign(fmt_center, 1)

            # 预计算 4 圈由内峰向外围展开的闭合地形等高线环（Terra）
            cx0, cy0 = float(pad), float(pad)
            s = scale
            closed_contours = [
                # 内峰环（最先浮现，淡翠高亮）
                [
                    (cx0 + 344 * s, cy0 + 68 * s),
                    (cx0 + 382 * s, cy0 + 74 * s),
                    (cx0 + 394 * s, cy0 + 98 * s),
                    (cx0 + 368 * s, cy0 + 114 * s),
                    (cx0 + 334 * s, cy0 + 102 * s),
                ],
                # 第二环
                [
                    (cx0 + 308 * s, cy0 + 48 * s),
                    (cx0 + 378 * s, cy0 + 44 * s),
                    (cx0 + 422 * s, cy0 + 74 * s),
                    (cx0 + 418 * s, cy0 + 118 * s),
                    (cx0 + 366 * s, cy0 + 140 * s),
                    (cx0 + 304 * s, cy0 + 124 * s),
                    (cx0 + 286 * s, cy0 + 84 * s),
                ],
                # 第三环
                [
                    (cx0 + 266 * s, cy0 + 30 * s),
                    (cx0 + 360 * s, cy0 + 20 * s),
                    (cx0 + 444 * s, cy0 + 52 * s),
                    (cx0 + 454 * s, cy0 + 126 * s),
                    (cx0 + 386 * s, cy0 + 168 * s),
                    (cx0 + 288 * s, cy0 + 150 * s),
                    (cx0 + 244 * s, cy0 + 96 * s),
                ],
                # 最外山脊环
                [
                    (cx0 + 216 * s, cy0 + 16 * s),
                    (cx0 + 338 * s, cy0 - 2 * s),
                    (cx0 + 462 * s, cy0 + 28 * s),
                    (cx0 + 484 * s, cy0 + 132 * s),
                    (cx0 + 416 * s, cy0 + 196 * s),
                    (cx0 + 276 * s, cy0 + 184 * s),
                    (cx0 + 198 * s, cy0 + 114 * s),
                ],
            ]

            # 空间路径轨迹控制点（Trails：从左下山谷穿过鞍部攀升至主峰）
            trail_ctrl = [
                (cx0 + 36 * s, cy0 + 128 * s),
                (cx0 + 112 * s, cy0 + 92 * s),
                (cx0 + 202 * s, cy0 + 124 * s),
                (cx0 + 294 * s, cy0 + 86 * s),
                (cx0 + 366 * s, cy0 + 92 * s),
                (cx0 + 428 * s, cy0 + 54 * s),
            ]
            trail_pts = _catmull_rom_sample(trail_ctrl, samples_per_seg=28)
            waypoints = [
                (0.22, trail_ctrl[1]),
                (0.48, trail_ctrl[2]),
                (0.74, trail_ctrl[3]),
                (0.95, trail_ctrl[4]),
            ]

            user32.ShowWindow(hwnd, 8)  # SW_SHOWNA

            start_t = time.monotonic()
            fade_out_start: float | None = None
            msg = wt.MSG()
            first_frame = True

            while True:
                while user32.PeekMessageW(ctypes.byref(msg), hwnd, 0, 0, 1):
                    user32.TranslateMessage(ctypes.byref(msg))
                    user32.DispatchMessageW(ctypes.byref(msg))

                now = time.monotonic()
                elapsed = now - start_t

                with self._lock:
                    target_p = self._target_progress
                    status_txt = self._status
                    engines_snap = dict(self._engines)
                    fin_req = self._finish_requested
                    force_close = self._force_close
                    fin_cb = self._finish_callback
                    cb_fired = self._callback_fired

                if force_close or elapsed > self.MAX_ALIVE_S:
                    break

                # 平滑进度条插值：在动画演完前不抢跑满格，2.2s 落定后迅速补满
                time_cap = min(0.94, 0.12 + (elapsed / self.MIN_SHOW_S) * 0.82)
                effective_target = 1.0 if (fin_req and elapsed >= self.KF_TRAIL_END) else min(target_p, time_cap)
                lerp_rate = 0.22 if (fin_req and elapsed >= self.KF_TRAIL_END) else 0.08
                self._display_progress += (effective_target - self._display_progress) * lerp_rate
                if fin_req and elapsed >= self.MIN_SHOW_S and (1.0 - self._display_progress) < 0.012:
                    self._display_progress = 1.0

                if fin_req and elapsed >= self.MIN_SHOW_S and self._display_progress >= 0.99:
                    if fade_out_start is None:
                        fade_out_start = now
                        if fin_cb and not cb_fired:
                            with self._lock:
                                self._callback_fired = True
                            threading.Thread(target=fin_cb, daemon=True).start()

                if fade_out_start is not None:
                    fo_t = (now - fade_out_start) / self.FADE_OUT_S
                    if fo_t >= 1.0:
                        break
                    win_alpha = 1.0 - _ease_in_out_quad(fo_t)
                else:
                    win_alpha = _ease_out_cubic(elapsed / self.KF_FADE_IN_END)

                # ===== GDI+ 物理像素锐利帧渲染 =====
                g = ctypes.c_void_p()
                gdiplus.GdipCreateFromHDC(mem_dc, ctypes.byref(g))
                gdiplus.GdipSetSmoothingMode(g, 4)        # SmoothingModeAntiAlias
                gdiplus.GdipSetPixelOffsetMode(g, 4)      # PixelOffsetModeHighQuality
                gdiplus.GdipSetTextRenderingHint(g, 4)    # TextRenderingHintAntiAliasGridFit
                gdiplus.GdipGraphicsClear(g, 0x00000000)

                pal = self._palette

                # 1) 柔和环境投影
                sh_scale = float(pal["shadow_scale"])
                for off, sp, alpha_sh in [(5, 8, 42), (9, 14, 24), (13, 20, 12)]:
                    sh_path = self._make_round_rect_path(
                        cx0 - sp * 0.5 * s, cy0 + (off - sp * 0.35) * s,
                        card_w + sp * s, card_h + sp * s, 15.0 * s,
                    )
                    sh_brush = ctypes.c_void_p()
                    gdiplus.GdipCreateSolidFill(
                        _argb(int(alpha_sh * sh_scale * win_alpha), 0, 0, 0), ctypes.byref(sh_brush)
                    )
                    gdiplus.GdipFillPath(g, sh_brush, sh_path)
                    gdiplus.GdipDeleteBrush(sh_brush)
                    gdiplus.GdipDeletePath(sh_path)

                # 2) 100% 实底卡片（alpha=255 彻底杜绝透底发灰，自动适配深曜石 / 晨曦白）
                card_path = self._make_round_rect_path(cx0, cy0, float(card_w), float(card_h), 13.0 * s)
                bg_brush = ctypes.c_void_p()
                r_bg, g_bg, b_bg = pal["card_bg"]
                gdiplus.GdipCreateSolidFill(_argb(int(255 * win_alpha), r_bg, g_bg, b_bg), ctypes.byref(bg_brush))
                gdiplus.GdipFillPath(g, bg_brush, card_path)
                gdiplus.GdipDeleteBrush(bg_brush)

                gdiplus.GdipSetClipPath(g, card_path, 0)

                # 3) 真·平滑径向渐变微光（PathGradientBrush，零同心圆硬边）
                glow_t = _ease_out_cubic((elapsed - 0.12) / 0.70)
                glow_breath = 0.90 + 0.10 * math.sin(elapsed * 2.0)
                r_gl, g_gl, b_gl = pal["glow"]
                self._draw_radial_glow(
                    g,
                    cx0 + 362 * s,
                    cy0 + 88 * s,
                    195.0 * s,
                    _argb(int(pal["glow_alpha"] * glow_t * glow_breath * win_alpha), r_gl, g_gl, b_gl),
                )

                # 4) 极细经纬参考网 + 大地测量子午弧线与十字分划刻度（KF0）
                grid_t = _ease_out_cubic((elapsed - 0.05) / 0.35)
                grid_a = int(pal["grid_alpha"] * grid_t * win_alpha)
                if grid_a > 0:
                    r_gr, g_gr, b_gr = pal["grid"]
                    gp = ctypes.c_void_p()
                    gdiplus.GdipCreatePen1(_argb(grid_a, r_gr, g_gr, b_gr), ctypes.c_float(1.0), 2, ctypes.byref(gp))
                    for gx in (120, 242, 364):
                        arr = (_POINTF * 2)(_POINTF(cx0 + gx * s, cy0), _POINTF(cx0 + gx * s, cy0 + card_h))
                        gdiplus.GdipDrawLines(g, gp, arr, 2)
                    for gy in (90, 180):
                        arr = (_POINTF * 2)(_POINTF(cx0, cy0 + gy * s), _POINTF(cx0 + card_w, cy0 + gy * s))
                        gdiplus.GdipDrawLines(g, gp, arr, 2)
                    # 4 处精密十字测绘分划刻度 (+)
                    tick = 3.5 * s
                    for tx, ty in ((120, 90), (242, 90), (364, 90), (242, 180)):
                        px, py = cx0 + tx * s, cy0 + ty * s
                        h_arr = (_POINTF * 2)(_POINTF(px - tick, py), _POINTF(px + tick, py))
                        v_arr = (_POINTF * 2)(_POINTF(px, py - tick), _POINTF(px, py + tick))
                        gdiplus.GdipDrawLines(g, gp, h_arr, 2)
                        gdiplus.GdipDrawLines(g, gp, v_arr, 2)
                    gdiplus.GdipDeletePen(gp)

                # 4b) 大地测量经纬弧线（围绕主峰缓缓浮现，营造精密仪器罗盘质感）
                arc_t = _ease_out_cubic((elapsed - 0.16) / 0.72)
                if arc_t > 0.01:
                    r_ar, g_ar, b_ar = pal["arc"]
                    arc_a = int(pal["arc_alpha"] * arc_t * (0.88 + 0.12 * math.sin(elapsed * 1.6)) * win_alpha)
                    arc_path = ctypes.c_void_p()
                    gdiplus.GdipCreatePath(0, ctypes.byref(arc_path))
                    arc_r = 162.0 * s
                    acx, acy = cx0 + 364 * s, cy0 + 90 * s
                    gdiplus.GdipAddPathArc(
                        arc_path, acx - arc_r, acy - arc_r, arc_r * 2.0, arc_r * 2.0, 118.0, 138.0 * arc_t
                    )
                    p_arc = ctypes.c_void_p()
                    gdiplus.GdipCreatePen1(_argb(arc_a, r_ar, g_ar, b_ar), ctypes.c_float(1.1 * s), 2, ctypes.byref(p_arc))
                    gdiplus.GdipDrawPath(g, p_arc, arc_path)
                    gdiplus.GdipDeletePen(p_arc)
                    gdiplus.GdipDeletePath(arc_path)

                # 5) 4 圈闭合地形等高线环（KF1：0.15s - 0.85s 由内峰向外错峰浮现）
                r_ci, g_ci, b_ci = pal["contour_inner"]
                r_co, g_co, b_co = pal["contour_outer"]
                for ci, ring in enumerate(closed_contours):
                    ct = _ease_out_cubic((elapsed - (0.15 + ci * 0.11)) / 0.48)
                    if ct <= 0.01:
                        continue
                    base_a = 68 if ci == 0 else (48 if ci == 1 else (34 if ci == 2 else 24))
                    c_alpha = int(base_a * ct * win_alpha)
                    color_c = _argb(c_alpha, r_ci, g_ci, b_ci) if ci <= 1 else _argb(c_alpha, r_co, g_co, b_co)
                    pen_c = ctypes.c_void_p()
                    gdiplus.GdipCreatePen1(color_c, ctypes.c_float(1.0 * s), 2, ctypes.byref(pen_c))
                    arr = (_POINTF * len(ring))(*[_POINTF(px, py) for px, py in ring])
                    gdiplus.GdipDrawClosedCurve2(g, pen_c, arr, len(ring), ctypes.c_float(0.5))
                    gdiplus.GdipDeletePen(pen_c)

                # 6) 空间轨迹推进关键帧（KF2：0.50s - 1.85s）
                trail_prog = _ease_in_out_cubic(
                    (elapsed - self.KF_TRAIL_START) / (self.KF_TRAIL_END - self.KF_TRAIL_START)
                )
                if trail_prog > 0.005:
                    n_draw = max(2, int(round(trail_prog * (len(trail_pts) - 1))) + 1)
                    sub = trail_pts[:n_draw]
                    arr = (_POINTF * n_draw)(*[_POINTF(px, py) for px, py in sub])

                    # 柔光外描边
                    r_tg, g_tg, b_tg = pal["trail_glow"]
                    pen_glow = ctypes.c_void_p()
                    gdiplus.GdipCreatePen1(
                        _argb(int(48 * win_alpha), r_tg, g_tg, b_tg),
                        ctypes.c_float(5.2 * s), 2, ctypes.byref(pen_glow),
                    )
                    gdiplus.GdipSetPenLineCap197819(pen_glow, 2, 2, 0)
                    gdiplus.GdipSetPenLineJoin(pen_glow, 2)
                    gdiplus.GdipDrawLines(g, pen_glow, arr, n_draw)
                    gdiplus.GdipDeletePen(pen_glow)

                    # 锐利核心路径线
                    r_tc, g_tc, b_tc = pal["trail_core"]
                    pen_core = ctypes.c_void_p()
                    gdiplus.GdipCreatePen1(
                        _argb(int(242 * win_alpha), r_tc, g_tc, b_tc),
                        ctypes.c_float(1.75 * s), 2, ctypes.byref(pen_core),
                    )
                    gdiplus.GdipSetPenLineCap197819(pen_core, 2, 2, 0)
                    gdiplus.GdipSetPenLineJoin(pen_core, 2)
                    gdiplus.GdipDrawLines(g, pen_core, arr, n_draw)
                    gdiplus.GdipDeletePen(pen_core)

                    # 轨迹前端光晕（径向渐变 + 亮白核心）
                    hx, hy = sub[-1]
                    head_pulse = 1.0 + 0.14 * math.sin(elapsed * 5.2)
                    self._draw_radial_glow(
                        g, hx, hy, 12.0 * head_pulse * s,
                        _argb(int(120 * win_alpha), r_tg, g_tg, b_tg),
                    )
                    r_hc, g_hc, b_hc = pal["head_core"]
                    b_head = ctypes.c_void_p()
                    gdiplus.GdipCreateSolidFill(_argb(int(255 * win_alpha), r_hc, g_hc, b_hc), ctypes.byref(b_head))
                    cr = 2.6 * s
                    gdiplus.GdipFillEllipse(g, b_head, hx - cr, hy - cr, cr * 2, cr * 2)
                    gdiplus.GdipDeleteBrush(b_head)

                # 7) 4 个测绘控制点依次点亮 + 同心脉冲涟漪
                r_wp, g_wp, b_wp = pal["waypoint"]
                for wp_ratio, (wx, wy) in waypoints:
                    if trail_prog < wp_ratio:
                        continue
                    hit_t = self.KF_TRAIL_START + wp_ratio * (self.KF_TRAIL_END - self.KF_TRAIL_START)
                    dt = max(0.0, elapsed - hit_t)
                    rip_t = min(1.0, dt / 0.65)
                    if rip_t < 1.0:
                        rr = (3.5 + 15.0 * _ease_out_cubic(rip_t)) * s
                        ra = int(165 * (1.0 - rip_t) * win_alpha)
                        p_rip = ctypes.c_void_p()
                        gdiplus.GdipCreatePen1(_argb(ra, r_ci, g_ci, b_ci), ctypes.c_float(1.15 * s), 2, ctypes.byref(p_rip))
                        gdiplus.GdipDrawEllipse(g, p_rip, wx - rr, wy - rr, rr * 2, rr * 2)
                        gdiplus.GdipDeletePen(p_rip)

                    b_dot = ctypes.c_void_p()
                    gdiplus.GdipCreateSolidFill(_argb(int(240 * win_alpha), r_wp, g_wp, b_wp), ctypes.byref(b_dot))
                    dr = 3.0 * s
                    gdiplus.GdipFillEllipse(g, b_dot, wx - dr, wy - dr, dr * 2, dr * 2)
                    gdiplus.GdipDeleteBrush(b_dot)

                # 8) 品牌字标从容渐显（0.22s - 0.68s）
                title_t = _ease_out_cubic((elapsed - 0.22) / 0.46)
                title_dy = (1.0 - title_t) * 7.0 * s
                r_tt, g_tt, b_tt = pal["title"]
                b_title = ctypes.c_void_p()
                gdiplus.GdipCreateSolidFill(_argb(int(255 * title_t * win_alpha), r_tt, g_tt, b_tt), ctypes.byref(b_title))
                rc_title = _RECTF(cx0 + 30 * s, cy0 + 148 * s + title_dy, 260 * s, 40 * s)
                gdiplus.GdipDrawString(g, "Terails", -1, font_title, ctypes.byref(rc_title), fmt_left, b_title)
                gdiplus.GdipDeleteBrush(b_title)

                r_sb, g_sb, b_sb = pal["sub"]
                b_sub = ctypes.c_void_p()
                gdiplus.GdipCreateSolidFill(_argb(int(175 * title_t * win_alpha), r_sb, g_sb, b_sb), ctypes.byref(b_sub))
                rc_sub = _RECTF(cx0 + 31 * s, cy0 + 184 * s + title_dy, 330 * s, 18 * s)
                gdiplus.GdipDrawString(g, "SPATIAL CARTOGRAPHY WORKBENCH", -1, font_sub, ctypes.byref(rc_sub), fmt_left, b_sub)
                gdiplus.GdipDeleteBrush(b_sub)

                # 8b) 4 枚空间引擎就绪点亮微标胶囊（GDAL / QGIS / ArcPy / MapEngine）
                badge_y = cy0 + 208 * s
                badge_h = 19.0 * s
                bx = cx0 + 30 * s
                badge_widths = {"GDAL": 56.0, "QGIS": 54.0, "ArcPy": 58.0, "MapEngine": 84.0}
                for bi, eng_name in enumerate(ENGINE_BADGE_ORDER):
                    bt = _ease_out_cubic((elapsed - (0.30 + bi * 0.08)) / 0.36)
                    bw = badge_widths.get(eng_name, 62.0) * s
                    if bt > 0.02:
                        is_on, on_since = engines_snap.get(eng_name, (False, 0.0))
                        lit = _ease_out_cubic((now - on_since) / 0.28) if (is_on and on_since > 0) else (1.0 if is_on else 0.0)
                        p_pill = self._make_round_rect_path(bx, badge_y, bw, badge_h, badge_h * 0.5)
                        r_bo, g_bo, b_bo = pal["badge_bg_on"] if lit > 0.5 else pal["badge_bg_off"]
                        b_pill = ctypes.c_void_p()
                        gdiplus.GdipCreateSolidFill(
                            _argb(int(220 * bt * win_alpha), r_bo, g_bo, b_bo), ctypes.byref(b_pill)
                        )
                        gdiplus.GdipFillPath(g, b_pill, p_pill)
                        gdiplus.GdipDeleteBrush(b_pill)

                        r_bd, g_bd, b_bd = pal["badge_border_on"] if lit > 0.5 else pal["badge_border_off"]
                        p_bpen = ctypes.c_void_p()
                        gdiplus.GdipCreatePen1(
                            _argb(int((145 if lit > 0.5 else 75) * bt * win_alpha), r_bd, g_bd, b_bd),
                            ctypes.c_float(1.0), 2, ctypes.byref(p_bpen),
                        )
                        gdiplus.GdipDrawPath(g, p_bpen, p_pill)
                        gdiplus.GdipDeletePen(p_bpen)
                        gdiplus.GdipDeletePath(p_pill)

                        # 指示圆点
                        r_dt, g_dt, b_dt = pal["badge_dot_on"] if lit > 0.5 else pal["badge_dot_off"]
                        b_pdot = ctypes.c_void_p()
                        gdiplus.GdipCreateSolidFill(
                            _argb(int((245 if lit > 0.5 else 155) * bt * win_alpha), r_dt, g_dt, b_dt),
                            ctypes.byref(b_pdot),
                        )
                        pr = 2.4 * s
                        gdiplus.GdipFillEllipse(g, b_pdot, bx + 7.5 * s - pr, badge_y + badge_h * 0.5 - pr, pr * 2, pr * 2)
                        gdiplus.GdipDeleteBrush(b_pdot)

                        # 引擎名称
                        r_tx, g_tx, b_tx = pal["badge_text_on"] if lit > 0.5 else pal["badge_text_off"]
                        b_ptxt = ctypes.c_void_p()
                        gdiplus.GdipCreateSolidFill(
                            _argb(int((245 if lit > 0.5 else 190) * bt * win_alpha), r_tx, g_tx, b_tx),
                            ctypes.byref(b_ptxt),
                        )
                        rc_ptxt = _RECTF(bx + 12.5 * s, badge_y + 2.6 * s, bw - 14.0 * s, badge_h - 2.0 * s)
                        gdiplus.GdipDrawString(g, eng_name, -1, font_badge, ctypes.byref(rc_ptxt), fmt_left, b_ptxt)
                        gdiplus.GdipDeleteBrush(b_ptxt)
                    bx += bw + 7.0 * s

                # 9) 状态行与版本号
                r_st, g_st, b_st = pal["status"]
                b_st_brush = ctypes.c_void_p()
                gdiplus.GdipCreateSolidFill(_argb(int(205 * win_alpha), r_st, g_st, b_st), ctypes.byref(b_st_brush))
                rc_st = _RECTF(cx0 + 30 * s, cy0 + 240 * s, 350 * s, 20 * s)
                gdiplus.GdipDrawString(g, status_txt, -1, font_status, ctypes.byref(rc_st), fmt_left, b_st_brush)
                rc_ver = _RECTF(cx0 + 378 * s, cy0 + 240 * s, 76 * s, 20 * s)
                gdiplus.GdipDrawString(g, "v2.0", -1, font_status, ctypes.byref(rc_ver), fmt_right, b_st_brush)
                gdiplus.GdipDeleteBrush(b_st_brush)

                # 10) 底部极细圆角进度条
                bar_x = cx0 + 30 * s
                bar_y = cy0 + 264 * s
                bar_w = card_w - 60 * s
                bar_h = max(2.0, 2.2 * s)
                p_track = self._make_round_rect_path(bar_x, bar_y, bar_w, bar_h, bar_h * 0.5)
                r_tk, g_tk, b_tk = pal["track"]
                b_track = ctypes.c_void_p()
                gdiplus.GdipCreateSolidFill(
                    _argb(int(pal["track_alpha"] * win_alpha), r_tk, g_tk, b_tk), ctypes.byref(b_track)
                )
                gdiplus.GdipFillPath(g, b_track, p_track)
                gdiplus.GdipDeleteBrush(b_track)
                gdiplus.GdipDeletePath(p_track)

                fill_w = max(bar_h * 2.0, bar_w * _clamp01(self._display_progress))
                p_fill = self._make_round_rect_path(bar_x, bar_y, fill_w, bar_h, bar_h * 0.5)
                r_fl, g_fl, b_fl = pal["fill"]
                b_fill = ctypes.c_void_p()
                gdiplus.GdipCreateSolidFill(_argb(int(242 * win_alpha), r_fl, g_fl, b_fl), ctypes.byref(b_fill))
                gdiplus.GdipFillPath(g, b_fill, p_fill)
                gdiplus.GdipDeleteBrush(b_fill)
                gdiplus.GdipDeletePath(p_fill)

                gdiplus.GdipResetClip(g)

                # 11) 卡片 1px 锐利微光描边
                r_br, g_br, b_br = pal["border"]
                pen_border = ctypes.c_void_p()
                gdiplus.GdipCreatePen1(
                    _argb(int(pal["border_alpha"] * win_alpha), r_br, g_br, b_br),
                    ctypes.c_float(1.0), 2, ctypes.byref(pen_border),
                )
                gdiplus.GdipDrawPath(g, pen_border, card_path)
                gdiplus.GdipDeletePen(pen_border)
                gdiplus.GdipDeletePath(card_path)
                gdiplus.GdipDeleteGraphics(g)

                pt_dst = _POINT(pos_x, pos_y)
                sz = _SIZE(win_w, win_h)
                pt_src = _POINT(0, 0)
                blend = _BLENDFUNCTION(0, 0, 255, 1)
                user32.UpdateLayeredWindow(
                    hwnd, screen_dc, ctypes.byref(pt_dst), ctypes.byref(sz),
                    mem_dc, ctypes.byref(pt_src), 0, ctypes.byref(blend), 2,
                )

                if first_frame:
                    first_frame = False
                    self._ready_event.set()

                frame_cost = time.monotonic() - now
                sleep_s = 0.016 - frame_cost
                if sleep_s > 0.001:
                    time.sleep(sleep_s)
        except Exception:
            self._ready_event.set()
        finally:
            self._ready_event.set()
            with self._lock:
                cb = self._finish_callback if not self._callback_fired else None
                self._callback_fired = True
            if cb:
                try:
                    cb()
                except Exception:
                    pass
            for ptr, fn in [
                (fmt_left, gdiplus.GdipDeleteStringFormat),
                (fmt_right, gdiplus.GdipDeleteStringFormat),
                (fmt_center, gdiplus.GdipDeleteStringFormat),
                (font_title, gdiplus.GdipDeleteFont),
                (font_sub, gdiplus.GdipDeleteFont),
                (font_status, gdiplus.GdipDeleteFont),
                (font_badge, gdiplus.GdipDeleteFont),
                (font_family_ui, gdiplus.GdipDeleteFontFamily),
                (font_family_zh, gdiplus.GdipDeleteFontFamily),
            ]:
                if ptr.value:
                    fn(ptr)
            if mem_dc and old_bmp:
                gdi32.SelectObject(mem_dc, old_bmp)
            if dib:
                gdi32.DeleteObject(dib)
            if mem_dc:
                gdi32.DeleteDC(mem_dc)
            if screen_dc:
                user32.ReleaseDC(None, screen_dc)
            if hwnd:
                user32.DestroyWindow(hwnd)
            gdiplus.GdiplusShutdown(token)


def start_splash(theme: str | None = None) -> TerailsSplash | _DummySplash:
    """在 Windows 下立即拉起原生 Terails 双主题开屏动画窗；其他平台返回空实现。"""
    resolved = resolve_splash_theme(theme)
    if platform.system() != "Windows":
        return _DummySplash(theme=resolved)
    try:
        return TerailsSplash(theme=resolved)
    except Exception:
        return _DummySplash(theme=resolved)
