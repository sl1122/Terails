"""一键打包 Meridian.exe（PyInstaller windowed onedir，秒开无黑框）。"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    entry = ROOT / "run_meridian.py"
    web_src = ROOT / "meridian" / "web"
    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--windowed",
        "--onedir",
        "--name",
        "Meridian",
        "--add-data",
        f"{web_src};meridian/web",
        "--hidden-import",
        "uvicorn.logging",
        "--hidden-import",
        "uvicorn.loops.auto",
        "--hidden-import",
        "uvicorn.protocols.http.auto",
        "--hidden-import",
        "uvicorn.protocols.websockets.auto",
        "--hidden-import",
        "uvicorn.protocols.websockets.websockets_impl",
        "--hidden-import",
        "websockets",
        "--hidden-import",
        "uvicorn.lifespan.on",
        "--hidden-import",
        "meridian.server",
        "--hidden-import",
        "meridian.mcp_server",
        str(entry),
    ]
    print("[Meridian Build] Running:", " ".join(cmd))
    res = subprocess.run(cmd, cwd=str(ROOT), check=False, timeout=600)
    if res.returncode == 0:
        exe = ROOT / "dist" / "Meridian" / "Meridian.exe"
        print(f"[Meridian Build] 打包成功: {exe}")
    return res.returncode


if __name__ == "__main__":
    raise SystemExit(main())
