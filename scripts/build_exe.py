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
        "--noupx",
        "--windowed",
        "--onedir",
        "--name",
        "Terails",
        "--add-data",
        f"{web_src};terails/web",
        "--collect-all",
        "pythonnet",
        "--collect-all",
        "clr_loader",
        "--collect-all",
        "webview",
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
        "pyproj.datadir",
        "--hidden-import",
        "rasterio",
        "--hidden-import",
        "rasterio.sample",
        str(entry),
    ]
    print("[Terails Build] Running:", " ".join(cmd))
    res = subprocess.run(cmd, cwd=str(ROOT), check=False, timeout=600)
    if res.returncode == 0:
        dist_dir = ROOT / "dist" / "Terails"
        exe = dist_dir / "Terails.exe"
        # 清理 dist/Terails 下残留的 tmp* 临时目录
        import shutil

        for item in dist_dir.glob("tmp*"):
            if item.is_dir():
                shutil.rmtree(item, ignore_errors=True)
        # 自动写入可追溯构建戳（tools/stamp_build.py）
        stamp_script = ROOT / "tools" / "stamp_build.py"
        if stamp_script.exists():
            subprocess.run(
                [sys.executable, str(stamp_script), "--out", str(dist_dir / "build_info.json")],
                cwd=str(ROOT),
                check=False,
                timeout=30,
            )
        print(f"[Terails Build] 打包成功: {exe}")
    return res.returncode


if __name__ == "__main__":
    raise SystemExit(main())
