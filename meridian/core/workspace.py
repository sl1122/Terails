from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any

import pandas as pd

from .capabilities import detect_toolchain


RASTER_EXTS = {".tif", ".tiff", ".img", ".vrt", ".asc", ".jp2"}
VECTOR_EXTS = {".shp", ".gpkg", ".geojson", ".kml"}
TABLE_EXTS = {".csv", ".xlsx", ".xls"}
PROJECT_EXTS = {".aprx", ".mxd", ".pagx", ".qgz", ".qgs", ".qpt"}
DOC_EXTS = {".md", ".txt", ".pdf", ".docx"}
IGNORE_EXTS = {
    ".shx", ".prj", ".cpg", ".sbn", ".sbx", ".qix", ".fix",
    ".ovr", ".aux", ".xml", ".tfw", ".jgw", ".rrd", ".lock", ".adf",
}


@dataclass
class LayerItem:
    id: str
    name: str
    path: str
    kind: str  # vector | raster | table | project | gdb | document
    geom_type: str | None = None  # Polygon | LineString | Point | Raster | Table
    crs_name: str | None = None
    is_geographic: bool | None = None
    feature_count: int | None = None
    fields: list[dict[str, str]] = field(default_factory=list)
    alerts: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _run_json(exe: str, args: list[str], timeout: int = 18) -> dict[str, Any] | None:
    try:
        res = subprocess.run(
            [exe, *args], check=False, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout
        )
        if res.returncode != 0 or not res.stdout.strip():
            return None
        return json.loads(res.stdout)
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError):
        return None


def _extract_crs(coord: dict[str, Any]) -> tuple[str | None, bool | None]:
    wkt = (coord.get("wkt") or "").strip()
    projjson = coord.get("projjson") or {}
    name = projjson.get("name")
    if not name and wkt:
        m = re.search(r'"([^"]+)"', wkt.splitlines()[0])
        name = m.group(1).strip() if m else wkt.splitlines()[0][:60]
    is_geo = None
    if wkt:
        is_geo = ("GEOGCS[" in wkt or "GEOGCRS[" in wkt) and ("PROJCS[" not in wkt and "PROJCRS[" not in wkt)
    return name, is_geo


def scan_workspace(folder: str | Path, max_files: int = 300) -> dict[str, Any]:
    root = Path(folder).resolve()
    if not root.exists() or not root.is_dir():
        raise FileNotFoundError(f"目录不存在: {folder}")

    bins = detect_toolchain(fast=True)["binaries"]
    gdalinfo = bins.get("gdalinfo")
    ogrinfo = bins.get("ogrinfo")

    items: list[LayerItem] = []
    crs_set: set[str] = set()
    gdb_dirs: set[Path] = set()

    for gdb in sorted(root.rglob("*.gdb")):
        if gdb.is_dir():
            gdb_dirs.add(gdb)
            items.append(LayerItem(id=f"gdb_{len(items)}", name=gdb.name, path=str(gdb), kind="gdb", geom_type="GDB"))

    idx = 0
    deep_count = 0
    for path in sorted(root.rglob("*")):
        if idx >= max_files:
            break
        if path.is_dir() or any(p in gdb_dirs for p in path.parents):
            continue

        low = path.name.lower()
        suffix = path.suffix.lower()
        # 彻底过滤 Shapefile 伴随文件与栅格 .vat.dbf / .aux.xml 杂项
        if suffix in IGNORE_EXTS or low.endswith((".aux.xml", ".shp.xml", ".tif.xml", ".vat.dbf", ".vat.cpg")):
            continue
        if suffix == ".dbf":
            continue

        idx += 1
        if suffix in VECTOR_EXTS:
            crs_name, is_geo, gtype, fcount, fields, alerts = None, None, None, None, [], []
            if ogrinfo and deep_count < 25:
                raw = _run_json(ogrinfo, ["-json", "-so", str(path)])
                deep_count += 1
                if raw and raw.get("layers"):
                    lyr = raw["layers"][0]
                    fcount = lyr.get("featureCount")
                    gfs = lyr.get("geometryFields") or []
                    if gfs:
                        gtype = gfs[0].get("type")
                        crs_name, is_geo = _extract_crs(gfs[0].get("coordinateSystem") or {})
                    fields = [{"name": str(f.get("name")), "type": str(f.get("type"))} for f in (lyr.get("fields") or [])[:30]]
            if crs_name:
                crs_set.add(crs_name)
            if is_geo:
                alerts.append("地理坐标系（经纬度），距离/面积计算前建议投影")
            items.append(
                LayerItem(f"vec_{idx}", path.name, str(path), "vector", gtype, crs_name, is_geo, fcount, fields, alerts)
            )
        elif suffix in RASTER_EXTS:
            crs_name, is_geo, alerts = None, None, []
            if gdalinfo and deep_count < 25:
                raw = _run_json(gdalinfo, ["-json", str(path)])
                deep_count += 1
                if raw:
                    crs_name, is_geo = _extract_crs(raw.get("coordinateSystem") or {})
            if crs_name:
                crs_set.add(crs_name)
            if is_geo:
                alerts.append("地理坐标系栅格，坡度/距离分析前需投影栅格")
            items.append(LayerItem(f"ras_{idx}", path.name, str(path), "raster", "Raster", crs_name, is_geo, None, [], alerts))
        elif suffix in TABLE_EXTS:
            items.append(LayerItem(f"tbl_{idx}", path.name, str(path), "table", "Table"))
        elif suffix in PROJECT_EXTS:
            items.append(LayerItem(f"prj_{idx}", path.name, str(path), "project", suffix.upper()))
        elif suffix in DOC_EXTS:
            items.append(LayerItem(f"doc_{idx}", path.name, str(path), "document", suffix.upper()))

    # 排序：矢量、栅格、表格优先展示在资源树顶部
    order = {"vector": 0, "raster": 1, "table": 2, "gdb": 3, "project": 4, "document": 5}
    items.sort(key=lambda x: (order.get(x.kind, 9), x.name.lower()))

    return {
        "root": str(root),
        "count": len(items),
        "crs_list": sorted(crs_set),
        "crs_conflict": len(crs_set) > 1,
        "items": [i.to_dict() for i in items],
    }


def read_attribute_table(file_path: str | Path, limit: int = 100) -> dict[str, Any]:
    """透视任意表格（.csv/.xlsx）或矢量图层（通过 ogr2ogr 导出 GeoJSON 属性）的前 N 行属性表。"""
    p = Path(file_path)
    if not p.exists():
        raise FileNotFoundError(f"文件不存在: {file_path}")

    ext = p.suffix.lower()
    if ext in {".csv", ".xlsx", ".xls"}:
        df = pd.read_csv(p, nrows=limit) if ext == ".csv" else pd.read_excel(p, nrows=limit)
        return {
            "name": p.name,
            "columns": [str(c) for c in df.columns],
            "row_count": len(df),
            "rows": df.fillna("").astype(str).to_dict(orient="records"),
        }

    if ext in VECTOR_EXTS:
        bins = detect_toolchain(fast=True)["binaries"]
        ogr2ogr = bins.get("ogr2ogr")
        if not ogr2ogr:
            raise RuntimeError("未检测到 ogr2ogr，无法读取矢量属性表。")
        import tempfile

        with tempfile.TemporaryDirectory() as td:
            out_gj = Path(td) / "preview.geojson"
            res = subprocess.run(
                [ogr2ogr, "-f", "GeoJSON", "-limit", str(limit), str(out_gj), str(p)],
                check=False,
                capture_output=True,
                text=True,
                timeout=30,
            )
            if res.returncode != 0 or not out_gj.exists():
                raise RuntimeError(f"读取矢量属性失败: {res.stderr}")
            gj = json.loads(out_gj.read_text(encoding="utf-8", errors="replace"))
            feats = gj.get("features") or []
            rows = [f.get("properties") or {} for f in feats]
            cols = list(rows[0].keys()) if rows else []
            return {"name": p.name, "columns": cols, "row_count": len(rows), "rows": rows}

    raise ValueError(f"暂不支持属性表透视的文件类型: {ext}")
