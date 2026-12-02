from __future__ import annotations

import platform
import subprocess
from typing import Any


NO_WINDOW_FLAGS: int = getattr(subprocess, "CREATE_NO_WINDOW", 0) if platform.system() == "Windows" else 0


def run_silent(cmd: list[str], timeout: int = 60, cwd: str | None = None) -> subprocess.CompletedProcess[str]:
    """跨平台静默执行外部命令（Windows 下强制 CREATE_NO_WINDOW，彻底杜绝黑框弹窗）。"""
    kwargs: dict[str, Any] = {
        "check": False,
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
    }
    if cwd:
        kwargs["cwd"] = cwd
    if NO_WINDOW_FLAGS:
        kwargs["creationflags"] = NO_WINDOW_FLAGS
    return subprocess.run(cmd, timeout=timeout, **kwargs)
