"""构建信息（build stamp）。

`tools/stamp_build.py` 在打包前把 commit / 分支 / 是否带未提交改动写进仓库根的
`build_info.json`，PyInstaller 再把它打进 `_MEIPASS`。运行端 `/api/health` 读它，
这样"哪个 exe 对应哪个 commit"不再靠文件时间戳猜。

找不到文件就当开发态，`commit` 返回 `dev` 占位，字段始终存在，调用方不必判空。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

FILENAME = "build_info.json"


def _search_paths() -> list[Path]:
    paths: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        paths.append(Path(meipass) / FILENAME)
    here = Path(__file__).resolve().parent
    paths.append(here / FILENAME)
    paths.append(here.parent / FILENAME)
    if getattr(sys, "frozen", False):
        paths.append(Path(sys.executable).resolve().parent / FILENAME)
    return paths


def read_build_info() -> dict[str, Any]:
    for path in _search_paths():
        try:
            if path.is_file():
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return data
        except (OSError, ValueError):
            continue
    return {}


def health_fields() -> dict[str, Any]:
    """/api/health 需要的三个字段，任何情况下都返回。"""
    info = read_build_info()
    return {
        "commit": str(info.get("commit") or "dev"),
        "built_at": str(info.get("built_at") or ""),
        "dirty": bool(info.get("dirty", False)),
    }