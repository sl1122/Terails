from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any

from .capabilities import detect_toolchain
from .proc import run_silent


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
    geom_type: str | None = None
    crs_name: str | None = None
    is_geographic: bool | None = None
    feature_count: int | None = None
    fields: list[dict[str, str]] = field(default_factory=list)
    alerts: list[str] = field(default_factory=list)
    source_group: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _run_json(exe: str, args: list[str], timeout: int = 18) -> dict[str, Any] | None:
    try:
        res = run_silent([exe, *args], timeout=timeout)
        if res.returncode != 0 or not res.stdout.strip():
            return None
        return json.loads(res.stdout)
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError):
        return None


def _clean_crs_name(name: str | None) -> str | None:
    if not name:
        return None
    # 修复老旧国产 .prj GBK 编码在 UTF-8 读取时产生的  乱码
    if "\ufffd" in name:
        return "未知/旧版中文自定义坐标系 (建议重投影至 EPSG:4547)"
    return name.strip()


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
    return _clean_crs_name(name), is_geo


def _expand_gdb_layers(gdb_path: Path, ogrinfo: str | None, start_idx: int) -> list[LayerItem]:
    """直接展开 .gdb 文件地理数据库内部的所有要素类，使用标准 `gdb|layername=name` 路径语法。"""
    if not ogrinfo:
        return [LayerItem(f"gdb_{start_idx}", gdb_path.name, str(gdb_path), "gdb", "GDB")]
    raw = _run_json(ogrinfo, ["-json", "-so", str(gdb_path)], timeout=25)
    layers = (raw or {}).get("layers") or []
    if not layers:
        return [LayerItem(f"gdb_{start_idx}", gdb_path.name, str(gdb_path), "gdb", "GDB")]

    out: list[LayerItem] = []
    for j, lyr in enumerate(layers[:40]):
        lname = str(lyr.get("name") or f"layer_{j}")
        fcount = lyr.get("featureCount")
        gfs = lyr.get("geometryFields") or []
        gtype, crs_name, is_geo = None, None, None
        if gfs:
            gtype = gfs[0].get("type")
            crs_name, is_geo = _extract_crs(gfs[0].get("coordinateSystem") or {})
        fields = [{"name": str(f.get("name")), "type": str(f.get("type"))} for f in (lyr.get("fields") or [])[:30]]
        kind = "vector" if gtype else "table"
        out.append(
            LayerItem(
                id=f"gdb_{start_idx}_{j}",
                name=f"{gdb_path.stem}/{lname}",
                path=f"{gdb_path}|layername={lname}",
                kind=kind,
                geom_type=gtype or "Table",
                crs_name=crs_name,
                is_geographic=is_geo,
                feature_count=fcount,
                fields=fields,
                source_group=gdb_path.name,
            )
        )
    return out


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

    # 展开所有 .gdb 内部图层，彻底解决实验七等纯 GDB 项目加载为空的问题
    for g_idx, gdb in enumerate(sorted(root.rglob("*.gdb"))):
        if gdb.is_dir():
            gdb_dirs.add(gdb)
            expanded = _expand_gdb_layers(gdb, ogrinfo, g_idx)
            for it in expanded:
                if it.crs_name:
                    crs_set.add(it.crs_name)
                items.append(it)

    idx = 0
    deep_count = 0
    for path in sorted(root.rglob("*")):
        if idx >= max_files:
            break
        if path.is_dir() or any(p in gdb_dirs for p in path.parents):
            continue

        low = path.name.lower()
        suffix = path.suffix.lower()
        if suffix in IGNORE_EXTS or low.endswith((".aux.xml", ".shp.xml", ".tif.xml", ".vat.dbf", ".vat.cpg")):
            continue
        if suffix == ".dbf":
            continue

        idx += 1
        if suffix in VECTOR_EXTS:
            crs_name, is_geo, gtype, fcount, fields, alerts = None, None, None, None, [], []
            if ogrinfo and deep_count < 30:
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
            if gdalinfo and deep_count < 30:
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

    order = {"vector": 0, "raster": 1, "table": 2, "gdb": 3, "project": 4, "document": 5}
    items.sort(key=lambda x: (order.get(x.kind, 9), x.name.lower()))

    def _item_sort_key(it: LayerItem) -> tuple[int, int, int, str]:
        low_name = it.name.lower()
        is_internal = 1 if ("dirtyareas" in low_name or "dirtyobjects" in low_name or "nd_junctions" in low_name or "/n_1_" in low_name) else 0
        is_aux_grid = 1 if ("格网" in low_name or "grid" in low_name or "fishnet" in low_name) else 0
        is_gdb = 1 if "|layername=" in it.path else 0
        return (is_internal, is_aux_grid, is_gdb, low_name)

    items.sort(key=_item_sort_key)

    return {
        "root": str(root),
        "count": len(items),
        "crs_list": sorted(crs_set),
        "crs_conflict": len(crs_set) > 1,
        "items": [i.to_dict() for i in items],
    }


def split_layer_spec(spec_path: str) -> tuple[Path, str | None]:
    """拆分 `xxx.gdb|layername=foo` 为 `(Path(xxx.gdb), 'foo')`。"""
    if "|layername=" in spec_path:
        base, lname = spec_path.split("|layername=", 1)
        return Path(base), lname.strip()
    return Path(spec_path), None


def read_attribute_table(file_path: str | Path, limit: int = 100) -> dict[str, Any]:
    """透视任意表格、矢量图层或 `.gdb|layername=xxx` 子图层的前 N 行属性表。"""
    p, layer_name = split_layer_spec(str(file_path))
    if not p.exists():
        raise FileNotFoundError(f"文件不存在: {file_path}")

    ext = p.suffix.lower()
    if ext in {".csv", ".xlsx", ".xls"}:
        import pandas as pd

        df = pd.read_csv(p, nrows=limit) if ext == ".csv" else pd.read_excel(p, nrows=limit)
        return {
            "name": p.name,
            "columns": [str(c) for c in df.columns],
            "row_count": len(df),
            "rows": df.fillna("").astype(str).to_dict(orient="records"),
        }

    if ext in VECTOR_EXTS or ext == ".gdb":
        bins = detect_toolchain(fast=True)["binaries"]
        ogr2ogr = bins.get("ogr2ogr")
        if not ogr2ogr:
            raise RuntimeError("未检测到 ogr2ogr，无法读取矢量属性表。")
        import tempfile

        with tempfile.TemporaryDirectory() as td:
            out_gj = Path(td) / "preview.geojson"
            cmd = [ogr2ogr, "-f", "GeoJSON", "-limit", str(limit), str(out_gj), str(p)]
            if layer_name:
                cmd.append(layer_name)
            res = run_silent(cmd, timeout=30)
            if res.returncode != 0 or not out_gj.exists():
                raise RuntimeError(f"读取矢量属性失败: {res.stderr}")
            gj = json.loads(out_gj.read_text(encoding="utf-8", errors="replace"))
            feats = gj.get("features") or []
            rows = [f.get("properties") or {} for f in feats]
            cols = list(rows[0].keys()) if rows else []
            return {"name": f"{p.stem}/{layer_name}" if layer_name else p.name, "columns": cols, "row_count": len(rows), "rows": rows}

    raise ValueError(f"暂不支持属性表透视的文件类型: {ext}")
