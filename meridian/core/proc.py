from __future__ import annotations

import ctypes
import os
import platform
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any


NO_WINDOW_FLAGS: int = getattr(subprocess, "CREATE_NO_WINDOW", 0) if platform.system() == "Windows" else 0
_DLL_DIR_LOCK = threading.Lock()


def _build_clean_env(cmd: list[str]) -> dict[str, str]:
    """
    净化子进程环境变量，彻底修复 PyInstaller 打包态下 `_internal/sqlite3.dll` 污染
    QGIS / GDAL / ArcPy 动态链接库（sqlite3_column_table_name 入口缺失弹窗）的问题。
    """
    env = os.environ.copy()
    if getattr(sys, "frozen", False):
        meipass = str(getattr(sys, "_MEIPASS", "")).lower()
        exe_dir = str(Path(sys.executable).resolve().parent).lower()
        raw_path = env.get("PATH", "")
        cleaned = [
            p
            for p in raw_path.split(os.pathsep)
            if p and (not meipass or meipass not in p.lower()) and (exe_dir not in p.lower())
        ]
        env["PATH"] = os.pathsep.join(cleaned)
        for bad_var in ("PYTHONHOME", "PYTHONPATH", "_MEIPASS2", "QT_PLUGIN_PATH", "QT_QPA_PLATFORM_PLUGIN_PATH"):
            env.pop(bad_var, None)

    if cmd:
        first = Path(cmd[0])
        if first.is_absolute() and first.parent.exists():
            bin_dir = str(first.parent)
            cur_path = env.get("PATH", "")
            env["PATH"] = f"{bin_dir}{os.pathsep}{cur_path}" if cur_path else bin_dir
            # 调用 QGIS 下的 ogr2ogr/gdal* 时自动注入 GDAL_DATA 与 PROJ_LIB，消除警告与投影异常
            qgis_root = first.parent.parent
            gdal_data = qgis_root / "apps" / "gdal" / "share" / "gdal"
            if not gdal_data.exists():
                gdal_data = qgis_root / "share" / "gdal"
            if gdal_data.exists():
                env.setdefault("GDAL_DATA", str(gdal_data))
            proj_lib = qgis_root / "share" / "proj"
            if proj_lib.exists():
                env.setdefault("PROJ_LIB", str(proj_lib))
    return env


def run_silent(cmd: list[str], timeout: int = 60, cwd: str | None = None) -> subprocess.CompletedProcess[str]:
    """跨平台静默执行外部命令（Windows 下强制 CREATE_NO_WINDOW，并隔离打包态 DLL 污染）。"""
    kwargs: dict[str, Any] = {
        "check": False,
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "env": _build_clean_env(cmd),
    }
    if cwd:
        kwargs["cwd"] = cwd
    if NO_WINDOW_FLAGS:
        kwargs["creationflags"] = NO_WINDOW_FLAGS

    # PyInstaller 打包态会调用 SetDllDirectoryW(_MEIPASS) 并被子进程继承（优先级高于 PATH），
    # 导致 QGIS 的 gdal313.dll 误加载 _internal/sqlite3.dll 报入口缺失。创建子进程期间临时清空。
    if platform.system() == "Windows" and getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        popen_kwargs: dict[str, Any] = {
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "env": kwargs["env"],
        }
        if cwd:
            popen_kwargs["cwd"] = cwd
        if NO_WINDOW_FLAGS:
            popen_kwargs["creationflags"] = NO_WINDOW_FLAGS
        with _DLL_DIR_LOCK:
            try:
                ctypes.windll.kernel32.SetDllDirectoryW(None)
            except Exception:
                pass
            try:
                proc = subprocess.Popen(cmd, **popen_kwargs)
            finally:
                if meipass:
                    try:
                        ctypes.windll.kernel32.SetDllDirectoryW(str(meipass))
                    except Exception:
                        pass
        try:
            stdout, stderr = proc.communicate(timeout=timeout)
            return subprocess.CompletedProcess(cmd, proc.returncode, stdout, stderr)
        except subprocess.TimeoutExpired:
            proc.kill()
            stdout, stderr = proc.communicate()
            raise subprocess.TimeoutExpired(cmd, timeout, output=stdout, stderr=stderr)

    return subprocess.run(cmd, timeout=timeout, **kwargs)
