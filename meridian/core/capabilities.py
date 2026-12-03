from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any


@dataclass
class EngineInfo:
    name: str
    available: bool
    executable: str | None = None
    version: str | None = None
    features: list[str] = field(default_factory=list)
    note: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


from .proc import run_silent


def _probe_ver(cmd: list[str], timeout: int = 10) -> str | None:
    try:
        res = run_silent(cmd, timeout=timeout)
        out = (res.stdout or res.stderr or "").strip()
        return out.splitlines()[0].strip()[:100] if out else None
    except (OSError, subprocess.TimeoutExpired):
        return None


def _find_arcgis_python() -> str | None:
    env_py = os.environ.get("ARCGIS_PRO_PYTHON")
    if env_py and Path(env_py).exists():
        return env_py
    if platform.system() == "Windows":
        try:
            import winreg  # type: ignore

            for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
                for subkey in (r"SOFTWARE\ESRI\ArcGISPro", r"SOFTWARE\WOW6432Node\ESRI\ArcGISPro"):
                    try:
                        with winreg.OpenKey(hive, subkey) as key:
                            install_dir, _ = winreg.QueryValueEx(key, "InstallDir")
                            cand = Path(install_dir) / "bin" / "Python" / "envs" / "arcgispro-py3" / "python.exe"
                            if cand.exists():
                                return str(cand)
                    except OSError:
                        continue
        except ImportError:
            pass
    pf = Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
    cand = pf / "ArcGIS" / "Pro" / "bin" / "Python" / "envs" / "arcgispro-py3" / "python.exe"
    return str(cand) if cand.exists() else None


def _find_qgis_gdal() -> dict[str, str | None]:
    found: dict[str, str | None] = {
        "qgis_process": shutil.which("qgis_process") or shutil.which("qgis_process-qgis-ltr"),
        "gdalinfo": shutil.which("gdalinfo"),
        "ogrinfo": shutil.which("ogrinfo"),
        "ogr2ogr": shutil.which("ogr2ogr"),
    }
    if all(found.values()):
        return found

    roots: list[Path] = []
    if os.environ.get("QGIS_ROOT"):
        roots.append(Path(os.environ["QGIS_ROOT"]))
    if platform.system() == "Windows":
        pf = Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
        if pf.exists():
            roots.extend(sorted(pf.glob("QGIS*"), reverse=True))
        for drive in ("C:", "D:", "E:"):
            for folder in ("QGIS", "OSGeo4W", "OSGeo4W64"):
                p = Path(f"{drive}\\{folder}")
                if p.exists():
                    roots.append(p)

    for root in roots:
        b = root / "bin"
        if not b.exists():
            continue
        if not found["qgis_process"]:
            for n in ("qgis_process.exe", "qgis_process-qgis-ltr.bat", "qgis_process.bat"):
                if (b / n).exists():
                    found["qgis_process"] = str(b / n)
                    break
        for tool in ("gdalinfo", "ogrinfo", "ogr2ogr"):
            if not found[tool] and (b / f"{tool}.exe").exists():
                found[tool] = str(b / f"{tool}.exe")
    return found


def _find_invest_and_wbt() -> dict[str, str | None]:
    """向上兼容探测本机 InVEST CLI 与 WhiteboxTools（不硬编码单一版本号）。"""
    invest = shutil.which("invest")
    wbt = shutil.which("whitebox_tools")
    if platform.system() == "Windows":
        if not invest:
            for base in (
                Path(os.environ.get("ProgramFiles", r"C:\Program Files")),
                Path(os.environ.get("LOCALAPPDATA", "")),
                Path("C:\\"),
                Path("D:\\"),
            ):
                if not base.exists():
                    continue
                for cand in sorted(base.glob("*InVEST*"), reverse=True):
                    for exe in cand.rglob("invest.exe"):
                        invest = str(exe)
                        break
                    if invest:
                        break
                if invest:
                    break
        if not wbt:
            for cand in (
                Path.home() / ".whitebox" / "whitebox_tools.exe",
                Path(r"C:\WhiteboxTools\whitebox_tools.exe"),
                Path(r"D:\WhiteboxTools\whitebox_tools.exe"),
            ):
                if cand.exists():
                    wbt = str(cand)
                    break
    return {"invest": invest, "whitebox_tools": wbt}


def detect_toolchain(fast: bool = True) -> dict[str, Any]:
    arcpy_py = _find_arcgis_python()
    qg = _find_qgis_gdal()
    ext_bins = _find_invest_and_wbt()
    engines = {
        "arcgis_pro": EngineInfo(
            "ArcGIS Pro",
            bool(arcpy_py),
            arcpy_py,
            None if (fast or not arcpy_py) else _probe_ver([arcpy_py, "--version"]),
            ["arcpy", "cim_aprx_layout"] if arcpy_py else [],
        ).to_dict(),
        "qgis": EngineInfo(
            "QGIS",
            bool(qg["qgis_process"]),
            qg["qgis_process"],
            None if (fast or not qg["qgis_process"]) else _probe_ver([qg["qgis_process"], "--version"]),
            ["qgis_processing", "qpt_layout"] if qg["qgis_process"] else [],
        ).to_dict(),
        "gdal": EngineInfo(
            "GDAL/OGR",
            bool(qg["gdalinfo"] or qg["ogr2ogr"]),
            qg["ogr2ogr"] or qg["gdalinfo"],
            None if (fast or not qg["gdalinfo"]) else _probe_ver([qg["gdalinfo"], "--version"]),
            ["gdalinfo", "ogrinfo", "ogr2ogr"] if qg["ogr2ogr"] else [],
        ).to_dict(),
        "invest": EngineInfo(
            "InVEST",
            bool(ext_bins["invest"]),
            ext_bins["invest"],
            None if (fast or not ext_bins["invest"]) else _probe_ver([ext_bins["invest"], "--version"]),
            ["habitat_quality", "annual_water_yield", "sdr"] if ext_bins["invest"] else [],
        ).to_dict(),
        "whitebox": EngineInfo(
            "WhiteboxTools",
            bool(ext_bins["whitebox_tools"]),
            ext_bins["whitebox_tools"],
            None if (fast or not ext_bins["whitebox_tools"]) else _probe_ver([ext_bins["whitebox_tools"], "--version"]),
            ["fill_depressions", "breach_depressions"] if ext_bins["whitebox_tools"] else [],
        ).to_dict(),
        "python": EngineInfo(
            "Python",
            True,
            sys.executable,
            platform.python_version(),
            ["pandas", "numpy", "matplotlib", "sandbox"],
        ).to_dict(),
    }
    return {
        "os": f"{platform.system()} {platform.release()}",
        "engines": engines,
        "binaries": {"arcgis_python": arcpy_py, **qg, **ext_bins},
    }
