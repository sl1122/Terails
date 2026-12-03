from __future__ import annotations

import os
import platform
import subprocess
import sys
from pathlib import Path
from typing import Any


NO_WINDOW_FLAGS: int = getattr(subprocess, "CREATE_NO_WINDOW", 0) if platform.system() == "Windows" else 0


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
    return subprocess.run(cmd, timeout=timeout, **kwargs)
