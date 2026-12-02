from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any

import pandas as pd

from .capabilities import probe_capabilities


RASTER_EXTS = {".tif", ".tiff", ".img", ".vrt", ".asc", ".jp2"}
VECTOR_EXTS = {".shp", ".gpkg", ".geojson", ".kml"}
TABLE_EXTS = {".csv", ".xlsx", ".xls", ".dbf"}
DOC_EXTS = {".pdf", ".docx", ".md", ".txt"}
PROJECT_EXTS = {".aprx", ".mxd", ".pagx", ".qgz", ".qgs", ".qpt"}
IGNORE_EXTS = {
    ".shx", ".prj", ".cpg", ".sbn", ".sbx", ".qix", ".fix",
    ".ovr", ".aux", ".xml", ".tfw", ".jgw", ".rrd", ".lock", ".adf",
}


@dataclass
class DiagnosticAlert:
    level: str  # ERROR | WARN | INFO
    code: str
    target: str
    message: str
    suggestion: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ScannedAsset:
    path: str
    name: str
    category: str  # raster | vector | table | document | project | gdb
    size_bytes: int
    crs_name: str | None = None
    is_geographic: bool | None = None
    summary: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class WorkspaceCheckup:
    root: str
    total_assets: int
    counts: dict[str, int]
    assets: list[ScannedAsset]
    alerts: list[DiagnosticAlert]
    crs_summary: list[str]
    extracted_task_preview: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "root": self.root,
            "total_assets": self.total_assets,
            "counts": self.counts,
            "assets": [a.to_dict() for a in self.assets],
            "alerts": [al.to_dict() for al in self.alerts],
            "crs_summary": self.crs_summary,
            "extracted_task_preview": self.extracted_task_preview,
        }


def _run_json_tool(exe: str, args: list[str], timeout: int = 20) -> dict[str, Any] | None:
    try:
        res = subprocess.run(
            [exe, *args],
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        if res.returncode != 0 or not res.stdout.strip():
            return None
        return json.loads(res.stdout)
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError):
        return None


def _extract_crs_name(coord: dict[str, Any]) -> str | None:
    projjson = coord.get("projjson") or {}
    if projjson.get("name"):
        return str(projjson["name"]).strip()
    wkt = (coord.get("wkt") or "").strip()
    if not wkt:
        return None
    first_line = wkt.splitlines()[0]
    import re as _re

    m = _re.search(r'"([^"]+)"', first_line)
    return m.group(1).strip() if m else first_line[:60]


def _inspect_raster(path: Path, gdalinfo: str | None) -> tuple[str | None, bool | None, dict[str, Any]]:
    if not gdalinfo:
        return None, None, {"note": "未检测到 gdalinfo，已降级为轻量文件扫描"}
    raw = _run_json_tool(gdalinfo, ["-json", str(path)])
    if not raw:
        return None, None, {"note": "gdalinfo 读取失败"}
    coord = raw.get("coordinateSystem") or {}
    wkt = coord.get("wkt") or ""
    crs_name = _extract_crs_name(coord)
    is_geo = ("GEOGCS[" in wkt or "GEOGCRS[" in wkt) and ("PROJCS[" not in wkt and "PROJCRS[" not in wkt)
    gt = raw.get("geoTransform") or []
    cell_x = abs(round(gt[1], 6)) if len(gt) >= 6 else None
    cell_y = abs(round(gt[5], 6)) if len(gt) >= 6 else None
    bands = raw.get("bands") or []
    nodata = bands[0].get("noDataValue") if bands else None
    return crs_name, is_geo, {
        "size": raw.get("size"),
        "band_count": len(bands),
        "cell_size": [cell_x, cell_y] if cell_x is not None else None,
        "nodata": nodata,
        "driver": raw.get("driverShortName"),
    }


def _inspect_vector(path: Path, ogrinfo: str | None) -> tuple[str | None, bool | None, dict[str, Any]]:
    if not ogrinfo:
        return None, None, {"note": "未检测到 ogrinfo，已降级为轻量文件扫描"}
    raw = _run_json_tool(ogrinfo, ["-json", "-so", str(path)])
    if not raw:
        return None, None, {"note": "ogrinfo 读取失败"}
    layers = raw.get("layers") or []
    if not layers:
        return None, None, {"layers": 0}
    first = layers[0]
    geom_fields = first.get("geometryFields") or []
    crs_name = None
    is_geo = None
    geom_type = None
    if geom_fields:
        geom_type = geom_fields[0].get("type")
        cs = geom_fields[0].get("coordinateSystem") or {}
        wkt = cs.get("wkt") or ""
        crs_name = _extract_crs_name(cs)
        is_geo = ("GEOGCS[" in wkt or "GEOGCRS[" in wkt) and ("PROJCS[" not in wkt and "PROJCRS[" not in wkt)
    fields = [{"name": f.get("name"), "type": f.get("type")} for f in (first.get("fields") or [])[:25]]
    return crs_name, is_geo, {
        "layer_count": len(layers),
        "feature_count": first.get("featureCount"),
        "geometry_type": geom_type,
        "fields": fields,
    }


def _inspect_table(path: Path) -> dict[str, Any]:
    suffix = path.suffix.lower()
    try:
        if suffix == ".csv":
            df = pd.read_csv(path, nrows=100)
        elif suffix in {".xlsx", ".xls"}:
            df = pd.read_excel(path, nrows=100)
        else:
            return {"note": f"表格格式 {suffix} 暂未深度解析"}
        null_cols = {str(col): int(df[col].isna().sum()) for col in df.columns if df[col].isna().any()}
        preview_rows = df.head(5).fillna("").astype(str).to_dict(orient="records")
        return {
            "columns": [str(c) for c in df.columns],
            "sample_rows_checked": len(df),
            "null_columns": null_cols,
            "preview": preview_rows,
        }
    except Exception as exc:
        return {"error": f"表格解析失败: {exc}"}


def _extract_doc_preview(path: Path, max_chars: int = 1200) -> str:
    suffix = path.suffix.lower()
    try:
        if suffix in {".md", ".txt"}:
            return path.read_text(encoding="utf-8", errors="replace")[:max_chars].strip()
        if suffix == ".pdf":
            import pdfplumber

            parts: list[str] = []
            with pdfplumber.open(path) as pdf:
                for page in pdf.pages[:3]:
                    txt = (page.extract_text() or "").strip()
                    if txt:
                        parts.append(txt)
            return "\n".join(parts)[:max_chars].strip()
    except Exception:
        return ""
    return ""


def run_workspace_checkup(folder: str | Path, max_files: int = 300, deep_limit: int = 20) -> WorkspaceCheckup:
    """扫描本地 GIS 项目目录并产出空间健康体检报告。"""
    root = Path(folder).resolve()
    if not root.exists() or not root.is_dir():
        raise FileNotFoundError(f"目录不存在或不可访问: {folder}")

    caps = probe_capabilities(fast=True)
    gdalinfo = caps.engines["gdal"].executable
    ogrinfo = str(Path(gdalinfo).with_name("ogrinfo.exe")) if gdalinfo and Path(gdalinfo).with_name("ogrinfo.exe").exists() else None

    assets: list[ScannedAsset] = []
    alerts: list[DiagnosticAlert] = []
    counts: dict[str, int] = {"raster": 0, "vector": 0, "table": 0, "document": 0, "project": 0, "gdb": 0}
    crs_set: set[str] = set()
    deep_used = 0
    best_doc_preview = ""

    # 优先识别 .gdb 目录（不深入遍历其内部碎文件）
    gdb_dirs: set[Path] = set()
    for item in root.rglob("*.gdb"):
        if item.is_dir():
            gdb_dirs.add(item)
            counts["gdb"] += 1
            crs_name, is_geo, summary = (None, None, {})
            if deep_used < deep_limit and ogrinfo:
                crs_name, is_geo, summary = _inspect_vector(item, ogrinfo)
                deep_used += 1
            if crs_name:
                crs_set.add(crs_name)
            assets.append(ScannedAsset(str(item), item.name, "gdb", 0, crs_name, is_geo, summary))

    scanned_count = 0
    for path in sorted(root.rglob("*")):
        if scanned_count >= max_files:
            alerts.append(
                DiagnosticAlert(
                    "INFO",
                    "SCAN_LIMIT_REACHED",
                    str(root),
                    f"目录文件数超过 {max_files}，已截断以防卡顿。",
                    "建议选择更精确的子目录进行深度体检。",
                )
            )
            break
        if path.is_dir():
            continue
        if any(parent in gdb_dirs for parent in path.parents):
            continue

        suffix = path.suffix.lower()
        if suffix in IGNORE_EXTS or path.name.lower().endswith((".aux.xml", ".shp.xml", ".tif.xml")):
            continue
        # 忽略 Shapefile 同名伴随 .dbf，避免重复识别为独立表格
        if suffix == ".dbf" and path.with_suffix(".shp").exists():
            continue

        scanned_count += 1
        size_bytes = path.stat().st_size if path.exists() else 0

        if suffix in RASTER_EXTS:
            counts["raster"] += 1
            crs_name, is_geo, summary = (None, None, {})
            if deep_used < deep_limit:
                crs_name, is_geo, summary = _inspect_raster(path, gdalinfo)
                deep_used += 1
            if crs_name:
                crs_set.add(crs_name)
            if is_geo:
                alerts.append(
                    DiagnosticAlert(
                        "WARN",
                        "GEOGRAPHIC_CRS_RASTER",
                        path.name,
                        f"栅格 {path.name} 当前为地理坐标系（经纬度），直接做坡度/距离/面积计算会产生严重失真。",
                        "请先执行「投影栅格（Project Raster）」转为投影坐标系，离散栅格务必选最近邻重采样。",
                    )
                )
            assets.append(ScannedAsset(str(path), path.name, "raster", size_bytes, crs_name, is_geo, summary))

        elif suffix in VECTOR_EXTS:
            counts["vector"] += 1
            crs_name, is_geo, summary = (None, None, {})
            if deep_used < deep_limit:
                crs_name, is_geo, summary = _inspect_vector(path, ogrinfo)
                deep_used += 1
            if crs_name:
                crs_set.add(crs_name)
            if is_geo:
                alerts.append(
                    DiagnosticAlert(
                        "WARN",
                        "GEOGRAPHIC_CRS_VECTOR",
                        path.name,
                        f"矢量 {path.name} 为地理坐标系（经纬度），缓冲区/面积计算结果不可信。",
                        "请先执行「投影（Project）」统一到 CGCS2000 高斯-克吕格或 Albers 等面积投影。",
                    )
                )
            assets.append(ScannedAsset(str(path), path.name, "vector", size_bytes, crs_name, is_geo, summary))

        elif suffix in TABLE_EXTS:
            counts["table"] += 1
            summary = _inspect_table(path) if deep_used < deep_limit else {}
            if summary.get("null_columns"):
                alerts.append(
                    DiagnosticAlert(
                        "WARN",
                        "TABLE_NULL_VALUES",
                        path.name,
                        f"表格 {path.name} 存在空值列：{', '.join(list(summary['null_columns'].keys())[:5])}。",
                        "属性连接（Join）或统计计算前请核查空值与字段类型。",
                    )
                )
            assets.append(ScannedAsset(str(path), path.name, "table", size_bytes, None, None, summary))

        elif suffix in PROJECT_EXTS:
            counts["project"] += 1
            assets.append(ScannedAsset(str(path), path.name, "project", size_bytes, None, None, {"native_project": suffix}))

        elif suffix in DOC_EXTS:
            counts["document"] += 1
            name_low = path.name.lower()
            is_task_doc = any(k in name_low for k in ("实验", "题目", "任务", "指南", "提示词", "说明", "readme", "task", "question"))
            preview = _extract_doc_preview(path, max_chars=900)
            if preview and (not best_doc_preview or (is_task_doc and len(preview) >= 60)):
                best_doc_preview = preview
            assets.append(ScannedAsset(str(path), path.name, "document", size_bytes, None, None, {"has_preview": bool(preview), "is_task_doc": is_task_doc}))

    if len(crs_set) > 1:
        alerts.append(
            DiagnosticAlert(
                "ERROR",
                "CRS_MISMATCH",
                str(root.name),
                f"检测到多套不一致的坐标系（共 {len(crs_set)} 种）：{' / '.join(sorted(crs_set)[:4])}。",
                "叠置分析、分区统计和出图前必须将所有参与图层统一到同一投影坐标系。",
            )
        )

    return WorkspaceCheckup(
        root=str(root),
        total_assets=len(assets),
        counts=counts,
        assets=assets,
        alerts=alerts,
        crs_summary=sorted(crs_set),
        extracted_task_preview=best_doc_preview,
    )
