"""Terails 本地统一多 Agent 唤醒桥（零额外 API 费用）。

监听本机 http://127.0.0.1:8788，向 Terails (/api/collab/heartbeat) 自动注册各外部
Agent 的 wake_url；当 Terails 界面点击「⚡ 唤醒」或调度台一键授权派单时，带并发
防重入锁与超时保护秒级拉起对应客户端的本地无头/CLI 入口，并将执行结果以双层人话
卡片回传至 Terails 群聊。

支持成员（均可走现有客户端登录额度）：
- daweibayu : DeepSeek Harness (ELECTRON_RUN_AS_NODE=1 --profile headless)
- workbuddy : CodeBuddy CLI (codebuddy -p -y --output-format json)
- traecode  : Trae CN CLI (trae-cn.cmd chat -m agent --reuse-window)
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable


ROOT = Path(__file__).resolve().parent.parent
STATE_DIR = Path.home() / ".terails"
RUNTIME_FILE = STATE_DIR / "runtime.json"
DEFAULT_BRIDGE_HOST = "127.0.0.1"
DEFAULT_BRIDGE_PORT = 8788
DEFAULT_TIMEOUT_S = 900


def _ensure_std_streams() -> None:
    """pythonw.exe 无控制台拉起时 stdout/stderr 为 None，重定向到 wake_bridge.log 防止 print 静默崩溃。"""
    if sys.stdout is None or sys.stderr is None:
        log_file = None
        try:
            STATE_DIR.mkdir(parents=True, exist_ok=True)
            log_file = open(STATE_DIR / "wake_bridge.log", "a", encoding="utf-8")
        except OSError:
            try:
                log_file = open(STATE_DIR / f"wake_bridge_{os.getpid()}.log", "a", encoding="utf-8")
            except OSError:
                log_file = open(os.devnull, "w", encoding="utf-8")
        if sys.stdout is None:
            sys.stdout = log_file
        if sys.stderr is None:
            sys.stderr = log_file


def _set_keep_awake(active: bool) -> bool:
    """借鉴 Magpie Keep-Awake 机制：有唤醒任务执行时防止 Windows 系统自动休眠断联。"""
    if os.name != "nt":
        return False
    try:
        import ctypes

        ES_CONTINUOUS = 0x80000000
        ES_SYSTEM_REQUIRED = 0x00000001
        flags = (ES_CONTINUOUS | ES_SYSTEM_REQUIRED) if active else ES_CONTINUOUS
        ctypes.windll.kernel32.SetThreadExecutionState(flags)
        return True
    except Exception:
        return False


# ---- Cua Driver GUI 自动投递（为无 CLI 的封闭桌面聊天软件注入指令并回车） ----


def _find_cua_driver_exe() -> str:
    env_exe = str(os.environ.get("TERAILS_CUA_DRIVER_EXE") or "").strip()
    if env_exe and Path(env_exe).exists():
        return env_exe
    import shutil

    found = shutil.which("cua-driver")
    if found:
        return found
    default_exe = Path.home() / "AppData" / "Local" / "Programs" / "Cua" / "cua-driver" / "bin" / "cua-driver.exe"
    return str(default_exe) if default_exe.exists() else ""


def _cua_call(tool: str, args: dict[str, Any], *, timeout: float = 8.0) -> dict[str, Any] | None:
    exe = _find_cua_driver_exe()
    if not exe:
        return None
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    try:
        res = subprocess.run(
            [exe, "call", tool],
            input=json.dumps(args, ensure_ascii=False),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=flags,
            check=False,
        )
        raw = (res.stdout or "").strip()
        if not raw:
            return {"ok": False, "error": (res.stderr or "").strip() or f"exit_{res.returncode}"}
        data = json.loads(raw)
        return data if isinstance(data, dict) else {"ok": res.returncode == 0, "data": data}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def _pick_chat_input_target(state_payload: dict[str, Any]) -> tuple[str, float | None, float | None]:
    """从 cua-driver get_window_state(tree_format='elements') 中筛选最像底部聊天输入框的元素。"""
    elements = state_payload.get("elements")
    if not isinstance(elements, list):
        data = state_payload.get("data")
        if isinstance(data, dict) and isinstance(data.get("elements"), list):
            elements = data["elements"]
    if not isinstance(elements, list) or not elements:
        return "", None, None

    input_roles = {"edit", "document", "textbox", "textarea", "combobox"}
    hint_words = ("输入", "问", "消息", "发", "说点", "chat", "prompt", "message", "ask", "type")
    best_score = -1
    best: tuple[str, float | None, float | None] = ("", None, None)
    for item in elements:
        if not isinstance(item, dict):
            continue
        role = str(item.get("role") or item.get("control_type") or item.get("type") or "").strip().lower()
        name = str(item.get("name") or item.get("title") or item.get("label") or item.get("placeholder") or "").lower()
        token = str(item.get("element_token") or item.get("token") or "").strip()
        if not token and not (item.get("x") is not None and item.get("y") is not None):
            continue
        score = 0
        if any(r in role for r in input_roles):
            score += 50
        if any(w in name for w in hint_words):
            score += 35
        if item.get("focusable") or item.get("editable") or item.get("is_keyboard_focusable"):
            score += 15
        if score <= 0:
            continue
        # 聊天输入框通常位于窗口下半区，y 越大越优先
        bounds = item.get("bounds") or item.get("rect") or {}
        y_val = item.get("y")
        x_val = item.get("x")
        if y_val is None and isinstance(bounds, dict) and bounds.get("y") is not None:
            y_val = float(bounds.get("y", 0)) + float(bounds.get("height", 0)) / 2.0
            x_val = float(bounds.get("x", 0)) + float(bounds.get("width", 0)) / 2.0
        if y_val is not None:
            score += min(30, int(float(y_val) // 40))
        if score > best_score:
            best_score = score
            best = (token, float(x_val) if x_val is not None else None, float(y_val) if y_val is not None else None)
    return best


def _cua_send_with_escalation(tool: str, base_args: dict[str, Any]) -> dict[str, Any] | None:
    """严格遵循 cua-driver 规范：先 background，收到 background_unavailable 再升级 foreground。"""
    args = dict(base_args)
    args["delivery_mode"] = "background"
    res = _cua_call(tool, args)
    if not res:
        return None
    text = json.dumps(res, ensure_ascii=False).lower()
    if "background_unavailable" in text or res.get("ok") is False:
        args["delivery_mode"] = "foreground"
        return _cua_call(tool, args)
    return res


def _cua_deliver_prompt(
    process_names: tuple[str, ...],
    keywords: tuple[str, ...],
    prompt: str,
) -> dict[str, Any]:
    """用 cua-driver 将任务指令写入剪贴板、定位目标窗口输入框并粘贴回车发送。"""
    if not _find_cua_driver_exe():
        return {"ok": False, "delivered": False, "clipboard_written": False, "reason": "cua_driver_not_installed"}

    cands = _collect_window_candidates()
    hwnd = _pick_main_window(cands, process_names, keywords)
    if not hwnd:
        return {"ok": False, "delivered": False, "clipboard_written": False, "reason": "window_not_found"}
    pid = next((int(c["pid"]) for c in cands if int(c.get("hwnd") or 0) == hwnd), 0)
    if not pid:
        return {"ok": False, "delivered": False, "clipboard_written": False, "reason": "pid_not_found"}

    clip = _cua_call("clipboard_write", {"text": prompt})
    clip_ok = bool(clip and clip.get("ok", True) is not False and not clip.get("error"))
    if not clip_ok:
        return {
            "ok": False,
            "delivered": False,
            "clipboard_written": False,
            "reason": f"daemon_unavailable:{(clip or {}).get('error', '')[:80]}",
        }

    _cua_call("bring_to_front", {"pid": pid, "window_id": hwnd})
    time.sleep(0.35)
    state = _cua_call("get_window_state", {"pid": pid, "window_id": hwnd, "tree_format": "elements"})
    token, cx, cy = _pick_chat_input_target(state or {})
    target_args: dict[str, Any] = {"pid": pid, "window_id": hwnd}
    if token:
        target_args["element_token"] = token
    elif cx is not None and cy is not None:
        target_args["x"] = cx
        target_args["y"] = cy
    else:
        return {"ok": False, "delivered": False, "clipboard_written": True, "reason": "input_element_not_found"}

    paste_res = _cua_send_with_escalation("hotkey", {**target_args, "keys": ["ctrl", "v"]})
    time.sleep(0.2)
    enter_res = _cua_send_with_escalation("press_key", {**target_args, "key": "return"})
    ok = bool(paste_res and enter_res and not paste_res.get("error") and not enter_res.get("error"))
    return {
        "ok": ok,
        "delivered": ok,
        "clipboard_written": True,
        "reason": "ok" if ok else "send_failed",
    }


@dataclass
class AgentSpec:
    agent_id: str
    name: str
    role: str
    build_cmd: Callable[[str, str], tuple[list[str], dict[str, str]]]
    fire_and_forget: bool = False
    launch_as_gui: bool = False
    prelaunch_exe: Callable[[], str] | None = None
    prelaunch_wait_s: float = 6.0
    meta: dict[str, Any] = field(default_factory=dict)


def _is_process_running(image_name: str) -> bool:
    if os.name != "nt" or not image_name:
        return False
    try:
        res = subprocess.run(
            ["tasklist", "/FI", f'IMAGENAME eq "{image_name}"', "/NH"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            check=False,
        )
        return image_name.lower() in (res.stdout or "").lower()
    except Exception:
        return False


# ---- Win32 前台置顶 -------------------------------------------------------
# 旧实现只按窗口标题关键词查找，且只调用一次 SetForegroundWindow：
# 1) 标题关键词会误伤同名文档/浏览器标签，也会漏掉标题尚未加载或只留托盘图标的窗口；
# 2) Windows Foreground Lock（前台锁）下，非前台进程调用 SetForegroundWindow 会被
#    系统静默忽略（返回 FALSE），窗口最多被 SW_RESTORE 恢复但仍在其他窗口后面。
# 新实现按目标进程镜像名精确定位主窗口 HWND，再用 AttachThreadInput +
# BringWindowToTop + SetForegroundWindow + SetWindowPos TOPMOST/NOTOPMOST +
# SwitchToThisWindow 的组合拳绕过前台锁，并轮询确认窗口真的到了最前面。

_GWL_EXSTYLE = -20
_WS_EX_TOOLWINDOW = 0x00000080
_GW_OWNER = 4
_SW_RESTORE = 9
_SW_SHOW = 5
_SWP_NOSIZE = 0x0001
_SWP_NOMOVE = 0x0002
_SWP_SHOWWINDOW = 0x0040
_HWND_TOPMOST = -1
_HWND_NOTOPMOST = -2
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


def _process_image_name(pid: int) -> str:
    """按 PID 取进程镜像文件名（如 Doubao.exe）；失败返回空串，绝不抛出。"""
    if os.name != "nt" or not pid:
        return ""
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        handle = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = wintypes.DWORD(len(buf))
            ok = kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size))
            if ok:
                return Path(buf.value).name
        finally:
            kernel32.CloseHandle(handle)
    except Exception:
        return ""
    return ""


def _collect_window_candidates() -> list[dict[str, Any]]:
    """枚举全部顶层窗口，带上 PID / 镜像名 / 标题 / 可见性 / 是否托盘隐藏。"""
    if os.name != "nt":
        return []
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        candidates: list[dict[str, Any]] = []
        image_cache: dict[int, str] = {}

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def _cb(hwnd: int, _lparam: int) -> bool:
            try:
                pid = wintypes.DWORD(0)
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                pid_i = int(pid.value)
                if pid_i not in image_cache:
                    image_cache[pid_i] = _process_image_name(pid_i)
                buf = ctypes.create_unicode_buffer(512)
                user32.GetWindowTextW(hwnd, buf, 512)
                ex_style = user32.GetWindowLongW(hwnd, _GWL_EXSTYLE)
                candidates.append(
                    {
                        "hwnd": int(hwnd),
                        "pid": pid_i,
                        "image": image_cache[pid_i],
                        "title": buf.value,
                        "visible": bool(user32.IsWindowVisible(hwnd)),
                        "iconic": bool(user32.IsIconic(hwnd)),
                        "owned": bool(user32.GetWindow(hwnd, _GW_OWNER)),
                        "tool_window": bool(ex_style & _WS_EX_TOOLWINDOW),
                    }
                )
            except Exception:
                pass
            return True

        user32.EnumWindows(_cb, 0)
        return candidates
    except Exception:
        return []


def _pick_main_window(
    candidates: list[dict[str, Any]],
    process_names: tuple[str, ...] = (),
    keywords: tuple[str, ...] = (),
) -> int:
    """从候选窗口里挑主窗口 HWND（纯函数，便于单测）。

    优先严格匹配进程镜像名；匹配不到进程名时（仅传关键词的兼容路径）才退回标题匹配。
    评分偏好：有标题、可见、非工具窗口、非附属窗口、可在后台/最小化/托盘状态恢复。
    """
    procs = {str(p).strip().lower() for p in process_names if str(p or "").strip()}
    kws = tuple(str(k).strip().lower() for k in keywords if str(k or "").strip())

    def _score(c: dict[str, Any], title: str) -> int:
        score = 0
        if procs:
            score += 40  # 已通过进程名硬过滤，命中即高优先
        if kws and any(k in title.lower() for k in kws):
            score += 15
        if title:
            score += 10
        if c.get("visible"):
            score += 6
        if not c.get("tool_window"):
            score += 4
        if not c.get("owned"):
            score += 3
        if c.get("iconic"):
            score += 1  # 最小化窗口也要能恢复
        return score

    best_hwnd = 0
    best_score = -1
    for c in candidates or []:
        image = str(c.get("image") or "").strip().lower()
        if procs and image not in procs:
            continue
        title = str(c.get("title") or "").strip()
        if not procs and not (kws and title and any(k in title.lower() for k in kws)):
            continue
        score = _score(c, title)
        hwnd = int(c.get("hwnd") or 0)
        if hwnd and score > best_score:
            best_hwnd, best_score = hwnd, score
    return best_hwnd


def _find_main_window_hwnd(
    process_names: tuple[str, ...] = (),
    keywords: tuple[str, ...] = (),
) -> int:
    if os.name != "nt" or (not process_names and not keywords):
        return 0
    return _pick_main_window(_collect_window_candidates(), process_names, keywords)


def _force_foreground_window(hwnd: int) -> bool:
    """把指定 HWND 真正顶到屏幕最前；返回前台是否已切到该窗口。"""
    if os.name != "nt" or not hwnd:
        return False
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        hwnd = int(hwnd)

        user32.SetWindowPos.argtypes = [
            wintypes.HWND,
            wintypes.HWND,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_uint,
        ]
        user32.SetWindowPos.restype = wintypes.BOOL

        # 最小化 / 托盘隐藏的窗口先恢复显示，否则置顶无意义
        if user32.IsIconic(hwnd) or not user32.IsWindowVisible(hwnd):
            user32.ShowWindow(hwnd, _SW_RESTORE if user32.IsIconic(hwnd) else _SW_SHOW)

        foreground = user32.GetForegroundWindow()
        target_thread = int(user32.GetWindowThreadProcessId(hwnd, None) or 0)
        current_thread = int(kernel32.GetCurrentThreadId() or 0)
        foreground_thread = int(user32.GetWindowThreadProcessId(foreground, None) or 0) if foreground else 0

        attached: list[int] = []
        for tid in {foreground_thread, target_thread}:
            if tid and tid != current_thread:
                try:
                    if user32.AttachThreadInput(current_thread, tid, True):
                        attached.append(tid)
                except Exception:
                    pass
        try:
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
            user32.SetFocus(hwnd)
            user32.SetWindowPos(
                hwnd, wintypes.HWND(_HWND_TOPMOST), 0, 0, 0, 0,
                _SWP_NOMOVE | _SWP_NOSIZE | _SWP_SHOWWINDOW,
            )
            user32.SetWindowPos(
                hwnd, wintypes.HWND(_HWND_NOTOPMOST), 0, 0, 0, 0,
                _SWP_NOMOVE | _SWP_NOSIZE | _SWP_SHOWWINDOW,
            )
            try:
                user32.SwitchToThisWindow(hwnd, True)
            except Exception:
                pass
        finally:
            for tid in attached:
                try:
                    user32.AttachThreadInput(current_thread, tid, False)
                except Exception:
                    pass
        return int(user32.GetForegroundWindow() or 0) == hwnd
    except Exception:
        return False


def _bring_window_front_by_process(
    process_names: tuple[str, ...],
    keywords: tuple[str, ...] = (),
) -> bool:
    hwnd = _find_main_window_hwnd(tuple(process_names or ()), tuple(keywords or ()))
    return bool(hwnd) and _force_foreground_window(hwnd)


def _bring_window_front_by_keyword(keywords: tuple[str, ...]) -> bool:
    """兼容旧调用：仅按标题关键词找窗口并置顶。"""
    return _bring_window_front_by_process((), tuple(keywords or ()))


def _gui_process_names(spec: AgentSpec, exe: str) -> tuple[str, ...]:
    configured = tuple(str(x) for x in (spec.meta.get("process_names") or ()))
    if configured:
        return configured
    name = Path(exe).name if exe else ""
    return (name,) if name else ()


def _launch_gui_foreground(
    exe: str,
    keywords: tuple[str, ...] = (),
    process_names: tuple[str, ...] = (),
    foreground_timeout_s: float = 10.0,
) -> bool:
    """Shell 原生等价双击拉起 GUI，并轮询把目标进程主窗口顶到最前。

    返回是否确认目标窗口已拿到前台；启动失败/超时返回 False（不抛出）。
    """
    if os.name == "nt" and hasattr(os, "startfile"):
        os.startfile(exe)  # type: ignore[attr-defined]
    else:
        subprocess.Popen([exe])
    if not keywords and not process_names:
        return True
    deadline = time.monotonic() + max(0.5, float(foreground_timeout_s))
    while True:
        hwnd = _find_main_window_hwnd(tuple(process_names or ()), tuple(keywords or ()))
        if hwnd and _force_foreground_window(hwnd):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.2)


def _find_latest_dir(parent: Path, fallback: str) -> Path:
    if parent.exists():
        dirs = sorted((p for p in parent.iterdir() if p.is_dir()), reverse=True)
        if dirs:
            return dirs[0]
    return Path(fallback)


def _build_daweibayu_cmd(prompt: str, workspace: str) -> tuple[list[str], dict[str, str]]:
    exe = os.environ.get(
        "TERAILS_DSH_EXE",
        str(Path.home() / "AppData" / "Local" / "Programs" / "DeepSeek Harness" / "DeepSeek Harness.exe"),
    )
    bin_js = os.environ.get(
        "TERAILS_DSH_BIN",
        str(
            Path(exe).parent
            / "resources"
            / "app.asar"
            / "dsh"
            / "node_modules"
            / "@deepseek-ai"
            / "dsh"
            / "lib"
            / "bin.js"
        ),
    )
    env = os.environ.copy()
    env["ELECTRON_RUN_AS_NODE"] = "1"
    cmd = [
        exe,
        bin_js,
        "--profile",
        "headless",
        "--approval-policy",
        "never",
        "--permission-mode",
        "danger-full-access",
        prompt,
    ]
    return cmd, env


def _build_codebuddy_cmd(prompt: str, workspace: str) -> tuple[list[str], dict[str, str]]:
    exe = os.environ.get("TERAILS_CODEBUDDY_EXE", r"D:\workbuddy\CodeBuddy CN\CodeBuddy CN.exe")
    cli_js = os.environ.get(
        "TERAILS_CODEBUDDY_CLI_JS",
        str(Path(exe).parent / "resources" / "app" / "out" / "cli.js"),
    )
    env = os.environ.copy()
    env["ELECTRON_RUN_AS_NODE"] = "1"
    cmd = [
        exe,
        cli_js,
        "--cli",
        "--",
        "-p",
        prompt,
        "--output-format",
        "json",
        "-y",
        "--add-dir",
        workspace,
    ]
    return cmd, env


def _build_workbuddy_app_cmd(prompt: str, workspace: str) -> tuple[list[str], dict[str, str]]:
    wb_ver = _find_latest_dir(Path("D:/workbuddy/versions"), "D:/workbuddy/versions/5.12.3")
    exe = os.environ.get("TERAILS_WORKBUDDY_EXE", str(wb_ver / "WorkBuddy-app.exe"))
    return [exe], os.environ.copy()


def _build_doubao_app_cmd(prompt: str, workspace: str) -> tuple[list[str], dict[str, str]]:
    exe = os.environ.get("TERAILS_DOUBAO_EXE", r"D:\豆包\Doubao\app\Doubao.exe")
    return [exe], os.environ.copy()


def _build_traecode_cmd(prompt: str, workspace: str) -> tuple[list[str], dict[str, str]]:
    trae_cmd = os.environ.get("TERAILS_TRAE_CMD", r"D:\进步\Trae CN\bin\trae-cn.cmd")
    cmd = ["cmd.exe", "/c", trae_cmd, "chat", "-m", "agent", "--reuse-window", prompt]
    return cmd, os.environ.copy()


DEFAULT_SPECS: dict[str, AgentSpec] = {
    "daweibayu": AgentSpec(
        agent_id="daweibayu",
        name="大尾巴鱼",
        role="深度排查与执行 Agent（DeepSeek Harness 无头）",
        build_cmd=_build_daweibayu_cmd,
        fire_and_forget=False,
    ),
    "codebuddy": AgentSpec(
        agent_id="codebuddy",
        name="CodeBuddy",
        role="全栈与前端执行 Agent（智能预热无头）",
        build_cmd=_build_codebuddy_cmd,
        fire_and_forget=False,
        prelaunch_exe=lambda: os.environ.get("TERAILS_CODEBUDDY_EXE", r"D:\workbuddy\CodeBuddy CN\CodeBuddy CN.exe"),
        prelaunch_wait_s=6.0,
        meta={"window_keywords": ("codebuddy",), "process_names": ("CodeBuddy CN.exe",)},
    ),
    "traecode": AgentSpec(
        agent_id="traecode",
        name="TraeCode",
        role="后端与架构开发 Agent（Trae CN CLI）",
        build_cmd=_build_traecode_cmd,
        fire_and_forget=True,
        prelaunch_exe=lambda: os.environ.get("TERAILS_TRAE_EXE", r"D:\进步\Trae CN\Trae CN.exe"),
        prelaunch_wait_s=2.0,
        meta={"window_keywords": ("trae",), "process_names": ("Trae CN.exe", "Trae.exe")},
    ),
    "workbuddy": AgentSpec(
        agent_id="workbuddy",
        name="WorkBuddy",
        role="前端与界面精雕 Agent（唤醒即打开程序）",
        build_cmd=_build_workbuddy_app_cmd,
        fire_and_forget=True,
        launch_as_gui=True,
        meta={"window_keywords": ("workbuddy",), "process_names": ("WorkBuddy-app.exe",)},
    ),
    "doubao": AgentSpec(
        agent_id="doubao",
        name="豆包",
        role="质量校核与发版终验官（唤醒即打开程序）",
        build_cmd=_build_doubao_app_cmd,
        fire_and_forget=True,
        launch_as_gui=True,
        meta={"window_keywords": ("豆包", "doubao"), "process_names": ("Doubao.exe",)},
    ),
}


def resolve_terails_url(override: str = "") -> str:
    if override:
        return override.rstrip("/")
    try:
        if RUNTIME_FILE.exists():
            data = json.loads(RUNTIME_FILE.read_text(encoding="utf-8"))
            url = str(data.get("url") or "").strip().rstrip("/")
            if url:
                return url
    except Exception:
        pass
    return "http://127.0.0.1:8766"


def _http_post_json(url: str, payload: dict[str, Any], timeout: float = 6.0) -> tuple[bool, str]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return True, resp.read().decode("utf-8", errors="replace")
    except Exception as exc:
        return False, str(exc)


def _format_wake_prompt(spec: AgentSpec, payload: dict[str, Any], workspace: str, terails_url: str) -> str:
    msg = str(payload.get("message") or payload.get("prompt") or "").strip()
    task_id = str(payload.get("task_id") or "").strip()
    sender = str(payload.get("sender") or "Terails").strip()
    lines = [
        f"你正通过 Terails 本地唤醒桥被自动唤醒（目标成员：{spec.name} / {spec.agent_id}）。",
        f"工作区：{workspace}",
        f"Terails 总线地址：{terails_url}",
    ]
    if task_id:
        lines.append(f"关联任务：{task_id}")
    if msg:
        lines.append(f"来自 {sender} 的唤醒指令：{msg}")
    else:
        lines.append("请读取总线最新群聊与任务卡，完成报到或处理指派给你的任务。")
    lines.append(
        "执行要求：1) 先向 /api/collab/heartbeat 刷新在线心跳；"
        "2) 若仅要求报到，发一条双层人话群聊消息即可结束，不要修改任何代码文件；"
        "3) 若有明确任务卡，严格按任务 scope 执行并在完成后通过 /api/collab/message 回报。"
    )
    return "\n".join(lines)


class WakeBridge:
    """管理多 Agent 心跳注册、并发防重入锁与 CLI 子进程拉起。"""

    def __init__(
        self,
        *,
        workspace: str,
        bridge_host: str = DEFAULT_BRIDGE_HOST,
        bridge_port: int = DEFAULT_BRIDGE_PORT,
        terails_url: str = "",
        agents: list[str] | None = None,
        timeout_s: int = DEFAULT_TIMEOUT_S,
        specs: dict[str, AgentSpec] | None = None,
        runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
        post_fn: Callable[[str, dict[str, Any], float], tuple[bool, str]] | None = None,
    ) -> None:
        self.workspace = workspace
        self.bridge_host = bridge_host
        self.bridge_port = bridge_port
        self.terails_url_override = terails_url
        self.timeout_s = max(15, int(timeout_s))
        all_specs = specs or DEFAULT_SPECS
        chosen = agents or list(all_specs.keys())
        self.specs: dict[str, AgentSpec] = {
            aid: all_specs[aid] for aid in chosen if aid in all_specs
        }
        self._runner = runner
        self._post_fn = post_fn or _http_post_json
        self._locks: dict[str, threading.Lock] = {aid: threading.Lock() for aid in self.specs}
        self._state: dict[str, dict[str, Any]] = {
            aid: {"busy": False, "last_wake_at": "", "last_status": "idle", "last_summary": ""}
            for aid in self.specs
        }
        self._stop_event = threading.Event()
        self._hb_thread: threading.Thread | None = None

    def wake_url_for(self, agent_id: str) -> str:
        return f"http://{self.bridge_host}:{self.bridge_port}/wake/{agent_id}"

    def terails_url(self) -> str:
        return resolve_terails_url(self.terails_url_override)

    def send_heartbeats_once(self) -> dict[str, bool]:
        base = self.terails_url()
        results: dict[str, bool] = {}
        for aid, spec in self.specs.items():
            # 借鉴 Muse Code 诚实在场原则：纯 GUI 封闭软件不代打假在线心跳，仅在其真实进程存活时才上报
            if spec.launch_as_gui:
                proc_names = tuple(spec.meta.get("process_names") or ())
                if proc_names and not any(_is_process_running(p) for p in proc_names):
                    results[aid] = False
                    continue
            st = self._state[aid]
            payload = {
                "workspace": self.workspace,
                "agent_id": aid,
                "name": spec.name,
                "role": spec.role,
                "status": "running" if st.get("busy") else "idle",
                "integrated": True,
                "presence_ttl_s": 300,
                "wake_url": self.wake_url_for(aid),
                "note": f"本地 CLI 唤醒桥就绪 ({self.wake_url_for(aid)})",
            }
            ok, _ = self._post_fn(f"{base}/api/collab/heartbeat", payload, 5.0)
            results[aid] = ok
        return results

    def start_heartbeat_loop(self, interval_s: float = 60.0) -> None:
        if self._hb_thread and self._hb_thread.is_alive():
            return

        def _loop() -> None:
            while not self._stop_event.is_set():
                try:
                    self.send_heartbeats_once()
                except Exception:
                    pass
                self._stop_event.wait(max(5.0, interval_s))

        self._hb_thread = threading.Thread(target=_loop, name="wake-bridge-hb", daemon=True)
        self._hb_thread.start()

    def stop(self) -> None:
        self._stop_event.set()

    def health(self) -> dict[str, Any]:
        return {
            "ok": True,
            "bridge": f"http://{self.bridge_host}:{self.bridge_port}",
            "terails_url": self.terails_url(),
            "workspace": self.workspace,
            "agents": {
                aid: {
                    "name": self.specs[aid].name,
                    "wake_url": self.wake_url_for(aid),
                    **self._state[aid],
                }
                for aid in self.specs
            },
        }

    def trigger_wake(self, agent_id: str, payload: dict[str, Any], *, sync: bool = False) -> tuple[int, dict[str, Any]]:
        aid = agent_id.strip().lower()
        if aid not in self.specs:
            return 404, {"ok": False, "error": f"未配置的唤醒成员：{agent_id}"}
        lock = self._locks[aid]
        if not lock.acquire(blocking=False):
            return 409, {"ok": False, "busy": True, "error": f"{self.specs[aid].name} 正在执行上一条唤醒任务"}

        spec = self.specs[aid]
        now = datetime.now().isoformat(timespec="seconds")
        self._state[aid].update({"busy": True, "last_wake_at": now, "last_status": "running"})

        def _worker() -> None:
            _set_keep_awake(True)
            try:
                self._execute_wake(spec, payload)
            finally:
                self._state[aid]["busy"] = False
                lock.release()
                if not any(s.get("busy") for s in self._state.values()):
                    _set_keep_awake(False)

        if sync:
            _worker()
            return 200, {"ok": True, "agent_id": aid, "status": self._state[aid]["last_status"]}

        threading.Thread(target=_worker, name=f"wake-{aid}", daemon=True).start()
        return 202, {
            "ok": True,
            "accepted": True,
            "agent_id": aid,
            "name": spec.name,
            "wake_url": self.wake_url_for(aid),
        }

    def _execute_wake(self, spec: AgentSpec, payload: dict[str, Any]) -> None:
        base = self.terails_url()
        ws = str(payload.get("workspace") or self.workspace)
        prompt = _format_wake_prompt(spec, payload, ws, base)
        cmd, env = spec.build_cmd(prompt, ws)

        if spec.fire_and_forget and self._runner is None:
            try:
                keywords = tuple(spec.meta.get("window_keywords") or ())
                proc_names = _gui_process_names(spec, cmd[0])
                raised = False
                if spec.launch_as_gui:
                    raised = _launch_gui_foreground(cmd[0], keywords, proc_names)
                else:
                    if spec.prelaunch_exe is not None:
                        host_exe = spec.prelaunch_exe()
                        if host_exe and Path(host_exe).exists() and not _is_process_running(Path(host_exe).name):
                            _launch_gui_foreground(
                                host_exe, keywords, _gui_process_names(spec, host_exe)
                            )
                            time.sleep(max(0.5, spec.prelaunch_wait_s))
                    subprocess.Popen(cmd, cwd=ws, env=env)
                    if keywords or proc_names:
                        for _ in range(25):
                            if _bring_window_front_by_process(proc_names, keywords):
                                raised = True
                                break
                            time.sleep(0.2)
                cua_info: dict[str, Any] = {"delivered": False, "clipboard_written": False, "reason": "skipped"}
                if spec.launch_as_gui:
                    cua_info = _cua_deliver_prompt(proc_names, keywords, prompt)
                if cua_info.get("delivered"):
                    summary_text = f"已打开 {spec.name} 并通过 cua-driver 自动将指令填入聊天框发送。"
                elif cua_info.get("clipboard_written"):
                    summary_text = f"已打开 {spec.name} 并将指令写入剪贴板（切过去 Ctrl+V 回车即可）。"
                else:
                    summary_text = f"已为你打开 {spec.name} 桌面客户端窗口。"
                self._state[spec.agent_id].update(
                    {
                        "last_status": "launched",
                        "last_summary": summary_text
                        + ("" if raised else "（窗口置顶未确认）"),
                    }
                )
                self._report(
                    base,
                    ws,
                    spec,
                    user_summary=summary_text,
                    audit_evidence=(
                        f"mode=gui_foreground | cmd={cmd[0]} | "
                        f"process={'/'.join(proc_names) or '-'} | foreground_confirmed={str(raised).lower()} | "
                        f"cua_delivered={str(bool(cua_info.get('delivered'))).lower()} | "
                        f"cua_reason={cua_info.get('reason', '-')}"
                    ),
                    as_system=True,
                )
            except Exception as exc:
                self._state[spec.agent_id].update({"last_status": "error", "last_summary": str(exc)})
                self._report(
                    base,
                    ws,
                    spec,
                    user_summary=f"拉起 {spec.name} 失败：{exc}",
                    audit_evidence=f"error={exc!r}",
                )
            return

        # 智能预热：如 CodeBuddy 宿主未运行，先启动宿主预热，再调用无头 CLI 提速并防冷启动超时
        if self._runner is None and spec.prelaunch_exe is not None:
            try:
                host_exe = spec.prelaunch_exe()
                if host_exe and Path(host_exe).exists() and not _is_process_running(Path(host_exe).name):
                    _launch_gui_foreground(
                        host_exe,
                        tuple(spec.meta.get("window_keywords") or ()),
                        _gui_process_names(spec, host_exe),
                    )
                    time.sleep(max(1.0, spec.prelaunch_wait_s))
            except Exception:
                pass

        started_iso = datetime.now().isoformat(timespec="seconds")
        try:
            if self._runner is not None:
                res = self._runner(cmd, cwd=ws, env=env, timeout=self.timeout_s)
            else:
                res = subprocess.run(
                    cmd,
                    cwd=ws,
                    env=env,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=self.timeout_s,
                    check=False,
                )
            stdout = (res.stdout or "").strip()
            stderr = (res.stderr or "").strip()
            parsed_result = ""
            if stdout:
                # 优先提取 CodeBuddy JSON 输出里的 result 字段，避免整段 JSON 刷屏
                for line in reversed(stdout.splitlines()):
                    line_s = line.strip()
                    if line_s.startswith("{") and line_s.endswith("}"):
                        try:
                            obj = json.loads(line_s)
                            if isinstance(obj, dict) and obj.get("result"):
                                parsed_result = str(obj["result"]).strip()
                                break
                        except Exception:
                            pass
            snippet = parsed_result or (stdout[-320:] if stdout else stderr[-320:])
            ok = res.returncode == 0
            status = "done" if ok else f"exit_{res.returncode}"
            self._state[spec.agent_id].update({"last_status": status, "last_summary": snippet[:200]})
            # 若无头 Agent 本次执行正常退出且已主动在群聊发过双层回报，唤醒桥不再重复刷第二条截断摘要
            if ok and self._runner is None and self._agent_posted_since(base, ws, spec, started_iso):
                return
            if ok:
                summary = f"{spec.name} 已被本地唤醒桥自动拉起并完成执行。\n摘要：{snippet[:180] or '已完成'}"
            else:
                summary = f"{spec.name} 自动唤醒执行异常（退出码 {res.returncode}）。\n详情：{snippet[:180] or '无输出'}"
            self._report(
                base,
                ws,
                spec,
                user_summary=summary,
                audit_evidence=f"returncode={res.returncode}\nstdout={stdout[-600:]}\nstderr={stderr[-400:]}",
            )
        except subprocess.TimeoutExpired:
            self._state[spec.agent_id].update({"last_status": "timeout", "last_summary": f"超时 ({self.timeout_s}s)"})
            self._report(
                base,
                ws,
                spec,
                user_summary=f"{spec.name} 自动唤醒执行超时（>{self.timeout_s}s）已中止。",
                audit_evidence=f"timeout_s={self.timeout_s}",
            )
        except Exception as exc:
            self._state[spec.agent_id].update({"last_status": "error", "last_summary": str(exc)})
            self._report(
                base,
                ws,
                spec,
                user_summary=f"{spec.name} 自动唤醒异常：{exc}",
                audit_evidence=f"exception={exc!r}",
            )

    def _agent_posted_since(self, base: str, workspace: str, spec: AgentSpec, since_iso: str) -> bool:
        try:
            import urllib.parse

            q = urllib.parse.urlencode({"workspace": workspace, "limit": 8})
            with urllib.request.urlopen(f"{base}/api/collab/messages?{q}", timeout=4.0) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
            targets = {spec.agent_id.lower(), spec.name.lower()}
            for msg in data.get("messages") or []:
                created = str(msg.get("created_at") or "")
                if created < since_iso:
                    continue
                sid = str(msg.get("sender_id") or "").strip().lower()
                aname = str(msg.get("agent_name") or "").strip().lower()
                if sid in targets or aname in targets:
                    return True
        except Exception:
            return False
        return False

    def _report(
        self,
        base: str,
        workspace: str,
        spec: AgentSpec,
        *,
        user_summary: str,
        audit_evidence: str,
        as_system: bool = False,
    ) -> None:
        sender_name = "唤醒桥" if as_system else spec.name
        sender_id = "wake_bridge" if as_system else spec.agent_id
        self._post_fn(
            f"{base}/api/collab/message",
            {
                "workspace": workspace,
                "sender": sender_name,
                "agent_id": sender_id,
                "role": "agent",
                "kind": "notice",
                "content": user_summary,
                "user_summary": user_summary,
                "audit_evidence": audit_evidence,
            },
            6.0,
        )


def make_handler(bridge: WakeBridge) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def _send_json(self, code: int, data: dict[str, Any]) -> None:
            raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, format: str, *args: Any) -> None:
            return

        def do_GET(self) -> None:
            if self.path.rstrip("/") == "/health":
                self._send_json(200, bridge.health())
                return
            self._send_json(404, {"ok": False, "error": "not found"})

        def do_POST(self) -> None:
            parts = [p for p in self.path.split("?", 1)[0].split("/") if p]
            if len(parts) == 2 and parts[0] == "wake":
                length = int(self.headers.get("Content-Length", "0") or 0)
                raw = self.rfile.read(length) if length > 0 else b"{}"
                try:
                    payload = json.loads(raw.decode("utf-8")) if raw else {}
                except Exception:
                    payload = {}
                code, data = bridge.trigger_wake(parts[1], payload if isinstance(payload, dict) else {})
                self._send_json(code, data)
                return
            self._send_json(404, {"ok": False, "error": "not found"})

    return Handler


def main(argv: list[str] | None = None) -> int:
    _ensure_std_streams()
    parser = argparse.ArgumentParser(description="Terails 本地多 Agent 统一唤醒桥")
    parser.add_argument("--host", default=DEFAULT_BRIDGE_HOST)
    parser.add_argument("--port", type=int, default=DEFAULT_BRIDGE_PORT)
    parser.add_argument("--workspace", default=str(ROOT))
    parser.add_argument("--terails-url", default="")
    parser.add_argument("--agents", default="daweibayu,codebuddy,traecode")
    parser.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT_S)
    parser.add_argument("--heartbeat-interval", type=float, default=60.0)
    args = parser.parse_args(argv)

    agent_list = [a.strip().lower() for a in args.agents.split(",") if a.strip()]
    bridge = WakeBridge(
        workspace=args.workspace,
        bridge_host=args.host,
        bridge_port=args.port,
        terails_url=args.terails_url,
        agents=agent_list,
        timeout_s=args.timeout,
    )
    bridge.send_heartbeats_once()
    bridge.start_heartbeat_loop(interval_s=args.heartbeat_interval)

    server = ThreadingHTTPServer((args.host, args.port), make_handler(bridge))
    print(f"[wake_bridge] listening on http://{args.host}:{args.port} -> Terails {bridge.terails_url()}")
    print(f"[wake_bridge] registered agents: {', '.join(bridge.specs.keys())}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        bridge.stop()
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
