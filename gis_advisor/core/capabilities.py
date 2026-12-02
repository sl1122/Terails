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
class EngineCapability:
    name: str
    available: bool
    executable: str | None = None
    version_text: str | None = None
    features: list[str] = field(default_factory=list)
    upgrade_advice: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class CapabilityMatrix:
    os_info: str
    python_version: str
    engines: dict[str, EngineCapability]
    recommended_primary: str
    degradation_notices: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "os_info": self.os_info,
            "python_version": self.python_version,
            "engines": {k: v.to_dict() for k, v in self.engines.items()},
            "recommended_primary": self.recommended_primary,
            "degradation_notices": self.degradation_notices,
        }


def _safe_version_probe(cmd: list[str], timeout: int = 12) -> str | None:
    try:
        completed = subprocess.run(
            cmd,
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        out = (completed.stdout or completed.stderr or "").strip()
        if not out:
            return None
        for line in out.splitlines():
            clean = line.strip()
            if clean:
                return clean[:120]
        return None
    except (OSError, subprocess.TimeoutExpired):
        return None


def _discover_arcgis_python() -> str | None:
    """动态发现本机 ArcGIS Pro Python 环境（向上兼容任意 Pro 3.x+ 版本，不硬编码小版本）。"""
    env_override = os.environ.get("ARCGIS_PRO_PYTHON")
    if env_override and Path(env_override).exists():
        return env_override

    # Windows 注册表动态读取 InstallDir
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

    # 通用标准安装根目录扫描（不写死小版本号）
    standard_roots = [
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "ArcGIS" / "Pro",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "ArcGIS" / "Pro",
    ]
    for root in standard_roots:
        cand = root / "bin" / "Python" / "envs" / "arcgispro-py3" / "python.exe"
        if cand.exists():
            return str(cand)
    return None


def _discover_qgis_bins() -> dict[str, str | None]:
    """动态发现 QGIS Processing、GDAL、OGR（向上兼容任意 QGIS 3.x / 4.x 版本）。"""
    found: dict[str, str | None] = {
        "qgis_process": shutil.which("qgis_process") or shutil.which("qgis_process-qgis-ltr"),
        "gdalinfo": shutil.which("gdalinfo"),
        "ogrinfo": shutil.which("ogrinfo"),
    }
    if all(found.values()):
        return found

    candidate_roots: list[Path] = []
    env_qgis = os.environ.get("QGIS_ROOT")
    if env_qgis:
        candidate_roots.append(Path(env_qgis))

    if platform.system() == "Windows":
        pf = Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
        if pf.exists():
            # 按版本号倒序扫描，优先向上靠齐最新版本
            candidate_roots.extend(sorted(pf.glob("QGIS*"), reverse=True))
        for drive in ("C:", "D:", "E:"):
            for folder in ("QGIS", "OSGeo4W", "OSGeo4W64"):
                p = Path(f"{drive}\\{folder}")
                if p.exists():
                    candidate_roots.append(p)

    for root in candidate_roots:
        bin_dir = root / "bin"
        if not bin_dir.exists():
            continue
        if not found["qgis_process"]:
            for name in ("qgis_process.exe", "qgis_process-qgis-ltr.bat", "qgis_process.bat"):
                cand = bin_dir / name
                if cand.exists():
                    found["qgis_process"] = str(cand)
                    break
        if not found["gdalinfo"]:
            cand = bin_dir / "gdalinfo.exe"
            if cand.exists():
                found["gdalinfo"] = str(cand)
        if not found["ogrinfo"]:
            cand = bin_dir / "ogrinfo.exe"
            if cand.exists():
                found["ogrinfo"] = str(cand)
    return found


def _discover_whitebox() -> str | None:
    direct = shutil.which("whitebox_tools")
    if direct:
        return direct
    try:
        import whitebox  # type: ignore

        pkg = Path(whitebox.__file__).resolve().parent
        for rel in ("whitebox_tools.exe", "WBT/whitebox_tools.exe", "whitebox_tools", "WBT/whitebox_tools"):
            cand = pkg / rel
            if cand.exists():
                return str(cand)
    except ImportError:
        return None
    return None


def probe_capabilities(fast: bool = False) -> CapabilityMatrix:
    """探测本地 GIS 全工具链能力矩阵（按能力分级，不绑定死版本号）。"""
    degradation: list[str] = []

    # 1. ArcGIS Pro (arcpy)
    arcpy_py = _discover_arcgis_python()
    arcpy_ver = None
    arcpy_features: list[str] = []
    if arcpy_py:
        arcpy_features = ["arcpy_gp", "native_aprx_layout", "cim_cartography", "high_dpi_export"]
        if not fast:
            arcpy_ver = _safe_version_probe([arcpy_py, "--version"], timeout=8)
    else:
        degradation.append("未检测到本地 ArcGIS Pro Python 环境：原生 .aprx 布局将自动降级为 QGIS / Matplotlib 出版级矢量引擎。")

    # 2. QGIS / GDAL / OGR
    qbins = _discover_qgis_bins()
    qgis_exe = qbins["qgis_process"]
    gdal_exe = qbins["gdalinfo"]
    ogr_exe = qbins["ogrinfo"]
    qgis_ver = None if (fast or not qgis_exe) else _safe_version_probe([qgis_exe, "--version"], timeout=12)
    gdal_ver = None if (fast or not gdal_exe) else _safe_version_probe([gdal_exe, "--version"], timeout=8)

    if not qgis_exe:
        degradation.append("未检测到 qgis_process：QGIS 免费替代自动执行与 .qpt 渲染将降级为纯指导 + Python 引擎。")
    if not gdal_exe and not ogr_exe:
        degradation.append("未检测到 gdalinfo/ogrinfo：深度空间元数据体检将自动降级为纯 Python 轻量解析。")

    # 3. WhiteboxTools
    wbt_exe = _discover_whitebox()
    wbt_ver = None if (fast or not wbt_exe) else _safe_version_probe([wbt_exe, "--version"], timeout=8)

    # 4. Python 科学计算栈
    py_features = ["pandas_stats", "matplotlib_vector_export", "pdf_extraction", "sandbox_diff"]

    engines = {
        "arcgis_pro": EngineCapability(
            name="ArcGIS Pro (arcpy)",
            available=bool(arcpy_py),
            executable=arcpy_py,
            version_text=arcpy_ver or ("ArcGIS Pro Python Ready" if arcpy_py else None),
            features=arcpy_features,
            upgrade_advice=None if arcpy_py else "安装 ArcGIS Pro 3.x+ 或设置环境变量 ARCGIS_PRO_PYTHON 可解锁原生 .aprx CIM 科研出图。",
        ),
        "qgis": EngineCapability(
            name="QGIS Processing",
            available=bool(qgis_exe),
            executable=qgis_exe,
            version_text=qgis_ver,
            features=["qgis_processing", "native_qpt_layout"] if qgis_exe else [],
            upgrade_advice=None if qgis_exe else "安装最新 QGIS LTR 或设置环境变量 QGIS_ROOT 可解锁开源免费自动执行。",
        ),
        "gdal": EngineCapability(
            name="GDAL / OGR",
            available=bool(gdal_exe or ogr_exe),
            executable=gdal_exe or ogr_exe,
            version_text=gdal_ver,
            features=["raster_metadata", "vector_schema_inspect", "crs_validation"] if (gdal_exe or ogr_exe) else [],
            upgrade_advice=None if (gdal_exe or ogr_exe) else "安装 QGIS 或 GDAL 命令行工具以启用完整空间数据体检。",
        ),
        "whitebox": EngineCapability(
            name="WhiteboxTools",
            available=bool(wbt_exe),
            executable=wbt_exe,
            version_text=wbt_ver,
            features=["hydrology_terrain_fast"] if wbt_exe else [],
            upgrade_advice=None if wbt_exe else "可选安装 `pip install whitebox` 以获得高速地形水文备选引擎。",
        ),
        "python_sci": EngineCapability(
            name="Python Scientific Stack",
            available=True,
            executable=sys.executable,
            version_text=f"Python {platform.python_version()}",
            features=py_features,
        ),
    }

    if engines["arcgis_pro"].available:
        primary = "arcgis_pro"
    elif engines["qgis"].available:
        primary = "qgis"
    else:
        primary = "python_sci"

    return CapabilityMatrix(
        os_info=f"{platform.system()} {platform.release()}",
        python_version=platform.python_version(),
        engines=engines,
        recommended_primary=primary,
        degradation_notices=degradation,
    )
