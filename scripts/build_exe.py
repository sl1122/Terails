"""一键打包 Terails.exe（PyInstaller windowed onedir，秒开无黑框）。"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    entry = ROOT / "run_terails.py"
    web_src = ROOT / "terails" / "web"
    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--windowed",
        "--onedir",
        "--name",
        "Terails",
        "--add-data",
        f"{web_src};terails/web",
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
        "terails.server",
        "--hidden-import",
        "terails.mcp_server",
        "--hidden-import",
        "matplotlib.backends.backend_agg",
        "--hidden-import",
        "matplotlib.backends.backend_pdf",
        "--hidden-import",
        "pyproj",
        "--hidden-import",
        "pyproj._datadir",
        "--hidden-import",
        "rasterio",
        "--hidden-import",
        "rasterio.sample",
        str(entry),
    ]
    print("[Terails Build] Running:", " ".join(cmd))
    res = subprocess.run(cmd, cwd=str(ROOT), check=False, timeout=600)
    if res.returncode == 0:
        exe = ROOT / "dist" / "Terails" / "Terails.exe"
        print(f"[Terails Build] 打包成功: {exe}")
    return res.returncode


if __name__ == "__main__":
    raise SystemExit(main())
