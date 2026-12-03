from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path
from typing import Any

import httpx

from ..config import STATE_DIR, load_config
from .capabilities import detect_toolchain
from .proc import run_silent
from .workspace import split_layer_spec


def _ensure_out_dir() -> Path:
    out = Path(load_config().output_root) / "toolbox"
    out.mkdir(parents=True, exist_ok=True)
    return out


def _get_bin(name: str) -> str:
    bins = detect_toolchain(fast=True)["binaries"]
    if name in bins and bins[name]:
        return str(bins[name])
    ogr2ogr = bins.get("ogr2ogr")
    if ogr2ogr:
        sibling = Path(ogr2ogr).with_name(f"{name}.exe")
        if sibling.exists():
            return str(sibling)
    return name


def layer_to_wgs84_geojson(file_path: str | Path) -> dict[str, Any]:
    """
    将任意本地矢量(.shp/.gpkg/.geojson)、.gdb|layername=xxx 子图层或含 X/Y 列的表格(.csv/.xlsx)
    实时转为 WGS84 (EPSG:4326) GeoJSON，供中央 MapLibre GL JS 交互地图画布渲染。
    """
    src, gdb_layer = split_layer_spec(str(file_path))
    if not src.exists():
        raise FileNotFoundError(f"文件不存在: {file_path}")

    ext = src.suffix.lower()
    if ext in {".csv", ".xlsx", ".xls"}:
        import pandas as pd

        df = pd.read_csv(src) if ext == ".csv" else pd.read_excel(src)
        x_cands = [c for c in df.columns if c.strip().upper() in {"X", "POINT_X", "LON", "LONGITUDE", "经度"}]
        y_cands = [c for c in df.columns if c.strip().upper() in {"Y", "POINT_Y", "LAT", "LATITUDE", "纬度"}]
        if not x_cands or not y_cands:
            raise ValueError("表格中未找到 X/Y 或经纬度列。")
        xc, yc = x_cands[0], y_cands[0]
        xs = pd.to_numeric(df[xc], errors="coerce")
        ys = pd.to_numeric(df[yc], errors="coerce")
        valid = df[xs.notna() & ys.notna()].copy()
        # 判断是否为投影米制坐标（如 EPSG:4547），若是则经 ogr2ogr 重投影至 WGS84
        sample_x = float(xs.dropna().iloc[0]) if not xs.dropna().empty else 0.0
        if abs(sample_x) > 180.0:
            tmp_gj = STATE_DIR / "geojson_cache" / f"{src.stem}_proj.geojson"
            tmp_gj.parent.mkdir(parents=True, exist_ok=True)
            feats = []
            for _, row in valid.head(1500).iterrows():
                props = {str(k): ("" if pd.isna(v) else str(v)) for k, v in row.items()}
                feats.append(
                    {
                        "type": "Feature",
                        "properties": props,
                        "geometry": {"type": "Point", "coordinates": [float(row[xc]), float(row[yc])]},
                    }
                )
            tmp_gj.write_text(json.dumps({"type": "FeatureCollection", "features": feats}, ensure_ascii=False), encoding="utf-8")
            out_wgs = tmp_gj.with_name(f"{src.stem}_wgs84.geojson")
            ogr2ogr = _get_bin("ogr2ogr")
            res = run_silent([ogr2ogr, "-f", "GeoJSON", "-s_srs", "EPSG:4547", "-t_srs", "EPSG:4326", str(out_wgs), str(tmp_gj)], timeout=30)
            if res.returncode == 0 and out_wgs.exists():
                return json.loads(out_wgs.read_text(encoding="utf-8", errors="replace"))
        feats = []
        for _, row in valid.head(1500).iterrows():
            props = {str(k): ("" if pd.isna(v) else str(v)) for k, v in row.items()}
            feats.append(
                {
                    "type": "Feature",
                    "properties": props,
                    "geometry": {"type": "Point", "coordinates": [float(row[xc]), float(row[yc])]},
                }
            )
        return {"type": "FeatureCollection", "features": feats}

    cache_dir = STATE_DIR / "wgs84_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    sig_key = f"{src.resolve()}|{gdb_layer or ''}|{src.stat().st_mtime_ns}"
    sig = hashlib.md5(sig_key.encode("utf-8")).hexdigest()[:12]
    dst = cache_dir / f"{src.stem}_{sig}_4326.geojson"
    if not dst.exists():
        ogr2ogr = _get_bin("ogr2ogr")
        cmd = [ogr2ogr, "-f", "GeoJSON", "-t_srs", "EPSG:4326", str(dst), str(src)]
        if gdb_layer:
            cmd.append(gdb_layer)
        res = run_silent(cmd, timeout=45)
        if res.returncode != 0 or not dst.exists():
            raise RuntimeError(f"矢量转 WGS84 GeoJSON 失败: {res.stderr}")
    return json.loads(dst.read_text(encoding="utf-8", errors="replace"))


def run_reproject(input_path: str, target_epsg: str = "EPSG:4547") -> dict[str, Any]:
    """确定性工具：矢量/栅格重投影（无需大模型）。"""
    src = Path(input_path)
    if not src.exists():
        raise FileNotFoundError(f"输入文件不存在: {input_path}")
    out_dir = _ensure_out_dir()
    code = target_epsg.replace(":", "_")
    ext = src.suffix.lower()
    if ext in {".tif", ".tiff", ".img"}:
        dst = out_dir / f"{src.stem}_{code}.tif"
        cmd = [_get_bin("gdalwarp"), "-overwrite", "-t_srs", target_epsg, str(src), str(dst)]
    else:
        dst = out_dir / f"{src.stem}_{code}.gpkg"
        cmd = [_get_bin("ogr2ogr"), "-overwrite", "-t_srs", target_epsg, str(dst), str(src)]
    res = run_silent(cmd, timeout=180)
    if res.returncode != 0:
        raise RuntimeError(f"重投影失败: {res.stderr or res.stdout}")
    return {"ok": True, "tool": "reproject", "output": str(dst), "target_epsg": target_epsg}


def run_buffer(input_path: str, distance_m: float = 500.0) -> dict[str, Any]:
    """确定性工具：矢量缓冲区分析（基于 SpatiaLite/OGR，零依赖大模型）。"""
    src = Path(input_path)
    if not src.exists():
        raise FileNotFoundError(f"输入文件不存在: {input_path}")
    out_dir = _ensure_out_dir()
    dst = out_dir / f"{src.stem}_buf_{int(distance_m)}m.gpkg"
    sql = f'SELECT ST_Buffer(geometry, {float(distance_m)}) AS geometry, * FROM "{src.stem}"'
    cmd = [_get_bin("ogr2ogr"), "-overwrite", "-dialect", "sqlite", "-sql", sql, str(dst), str(src)]
    res = run_silent(cmd, timeout=180)
    if res.returncode != 0:
        raise RuntimeError(f"缓冲区分析失败: {res.stderr or res.stdout}")
    return {"ok": True, "tool": "buffer", "output": str(dst), "distance_m": distance_m}


def run_clip(input_path: str, clip_mask_path: str) -> dict[str, Any]:
    """确定性工具：按边界裁剪矢量或栅格。"""
    src, mask = Path(input_path), Path(clip_mask_path)
    if not src.exists() or not mask.exists():
        raise FileNotFoundError("输入图层或裁剪边界文件不存在。")
    out_dir = _ensure_out_dir()
    ext = src.suffix.lower()
    if ext in {".tif", ".tiff", ".img"}:
        dst = out_dir / f"{src.stem}_clipped.tif"
        cmd = [_get_bin("gdalwarp"), "-overwrite", "-cutline", str(mask), "-crop_to_cutline", str(src), str(dst)]
    else:
        dst = out_dir / f"{src.stem}_clipped.gpkg"
        cmd = [_get_bin("ogr2ogr"), "-overwrite", "-clipsrc", str(mask), str(dst), str(src)]
    res = run_silent(cmd, timeout=180)
    if res.returncode != 0:
        raise RuntimeError(f"空间裁剪失败: {res.stderr or res.stdout}")
    return {"ok": True, "tool": "clip", "output": str(dst)}


def run_dem_terrain(dem_path: str, mode: str = "slope") -> dict[str, Any]:
    """确定性工具：DEM 地形分析（slope / aspect / hillshade）。"""
    if mode not in {"slope", "aspect", "hillshade"}:
        raise ValueError("mode 必须为 slope / aspect / hillshade")
    src = Path(dem_path)
    if not src.exists():
        raise FileNotFoundError(f"DEM 文件不存在: {dem_path}")
    out_dir = _ensure_out_dir()
    dst = out_dir / f"{src.stem}_{mode}.tif"
    cmd = [_get_bin("gdaldem"), mode, str(src), str(dst)]
    res = run_silent(cmd, timeout=180)
    if res.returncode != 0:
        raise RuntimeError(f"DEM {mode} 分析失败: {res.stderr or res.stdout}")
    return {"ok": True, "tool": f"dem_{mode}", "output": str(dst)}


def fetch_osm_features(bbox: list[float], category: str = "parks") -> dict[str, Any]:
    """
    联网公开地理服务（无需大模型）：通过 Overpass API 按当前地图视口 bbox=[west, south, east, north]
    直接拉取开放公园/路网/水系/建筑轮廓并落盘为标准 GeoJSON。
    """
    if len(bbox) != 4:
        raise ValueError("bbox 必须为 [west, south, east, north]")
    west, south, east, north = [float(v) for v in bbox]
    if abs(east - west) > 0.35 or abs(north - south) > 0.35:
        raise ValueError("当前地图视口范围过大，请放大至单个城区/街道尺度（跨度 < 0.35°）再拉取开放地理数据。")

    tag_map = {
        "parks": 'way["leisure"="park"]',
        "roads": 'way["highway"~"primary|secondary|tertiary|residential"]',
        "water": 'way["natural"="water"]',
        "buildings": 'way["building"]',
    }
    selector = tag_map.get(category, tag_map["parks"])
    query = f"[out:json][timeout:25];({selector}({south},{west},{north},{east}););out body;>;out skel qt;"

    with httpx.Client(timeout=30.0) as client:
        resp = client.post("https://overpass-api.de/api/interpreter", data={"data": query})
        if resp.status_code != 200:
            raise RuntimeError(f"Overpass API 返回错误 ({resp.status_code})")
        raw = resp.json()

    nodes = {el["id"]: (el["lon"], el["lat"]) for el in raw.get("elements", []) if el.get("type") == "node"}
    features = []
    for el in raw.get("elements", []):
        if el.get("type") != "way":
            continue
        coords = [nodes[nid] for nid in el.get("nodes", []) if nid in nodes]
        if len(coords) < 2:
            continue
        is_closed = len(coords) >= 4 and coords[0] == coords[-1] and category != "roads"
        geom = {"type": "Polygon", "coordinates": [coords]} if is_closed else {"type": "LineString", "coordinates": coords}
        features.append({"type": "Feature", "properties": el.get("tags") or {"osm_id": el["id"]}, "geometry": geom})

    out_dir = _ensure_out_dir()
    dst = out_dir / f"osm_{category}.geojson"
    fc = {"type": "FeatureCollection", "features": features}
    dst.write_text(json.dumps(fc, ensure_ascii=False), encoding="utf-8")
    return {"ok": True, "category": category, "feature_count": len(features), "output": str(dst), "geojson": fc}


def test_provider_connection(base_url: str, api_key: str) -> dict[str, Any]:
    """轻量连通性测试：检测模型服务商延迟与认证状态。"""
    if not base_url:
        return {"ok": False, "message": "Base URL 不能为空"}
    url = base_url.rstrip("/") + "/models"
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    import time

    t0 = time.monotonic()
    try:
        with httpx.Client(timeout=10.0) as client:
            r = client.get(url, headers=headers)
            ms = int((time.monotonic() - t0) * 1000)
            if r.status_code < 400:
                return {"ok": True, "latency_ms": ms, "message": f"连接成功 ({ms} ms)"}
            return {"ok": False, "latency_ms": ms, "message": f"HTTP {r.status_code}: {r.text[:160]}"}
    except Exception as exc:
        return {"ok": False, "message": f"连接失败: {exc}"}


_RASTER_MEM_CACHE: dict[str, dict[str, Any]] = {}
_TRANSPARENT_1X1_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
    b"\x00\x00\x00\rIDATx\x9cc`\x00\x00\x00\x02\x00\x01\xe2!\xbc3\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _tile_xyz_to_mercator_bbox(z: int, x: int, y: int) -> tuple[float, float, float, float]:
    """将标准 Web Mercator (XYZ) 瓦片坐标转为 EPSG:3857 米制范围 (minx, miny, maxx, maxy)。"""
    origin = 20037508.342789244
    n = 1 << z
    span = (2.0 * origin) / n
    minx = -origin + x * span
    maxx = minx + span
    maxy = origin - y * span
    miny = maxy - span
    return minx, miny, maxx, maxy


def raster_to_wgs84_overlay(tif_path: str | Path, cmap_name: str = "viridis") -> dict[str, Any]:
    """
    为任意本地栅格 (.tif) 构建轻量 EPSG:3857 VRT 虚拟视图与动态 XYZ 瓦片元数据：
    - 毫秒级生成 VRT，不复制原栅格像素；
    - 配合 render_raster_xyz_tile() 实现放大到 30m 单像元级别永不模糊的专业 GIS 渲染。
    """
    src = Path(tif_path)
    if not src.exists():
        raise FileNotFoundError(f"栅格文件不存在: {tif_path}")

    cache_dir = STATE_DIR / "raster_overlays"
    cache_dir.mkdir(parents=True, exist_ok=True)
    sig = hashlib.md5(f"{src.resolve()}|{src.stat().st_mtime_ns}|{cmap_name}|tile_v3".encode("utf-8")).hexdigest()[:12]
    if sig in _RASTER_MEM_CACHE:
        return _RASTER_MEM_CACHE[sig]

    meta_json = cache_dir / f"{sig}_meta.json"
    vrt_3857 = cache_dir / f"{sig}_3857.vrt"
    if meta_json.exists() and vrt_3857.exists():
        payload = json.loads(meta_json.read_text(encoding="utf-8"))
        _RASTER_MEM_CACHE[sig] = payload
        return payload

    # 1. 毫秒级创建 EPSG:3857 VRT 虚拟重投影视图（支持任意缩放级别按需真分辨率切片）
    res_vrt = run_silent(
        [_get_bin("gdalwarp"), "-overwrite", "-of", "VRT", "-t_srs", "EPSG:3857", "-r", "near", str(src), str(vrt_3857)],
        timeout=30,
    )
    if res_vrt.returncode != 0 or not vrt_3857.exists():
        raise RuntimeError(f"创建栅格动态瓦片视图失败: {res_vrt.stderr[:240]}")

    # 2. 获取原始统计值域与 EPSG:3857 / WGS84 范围
    info_src_res = run_silent([_get_bin("gdalinfo"), "-json", "-stats", str(src)], timeout=25)
    info_vrt_res = run_silent([_get_bin("gdalinfo"), "-json", str(vrt_3857)], timeout=15)
    if info_src_res.returncode != 0 or info_vrt_res.returncode != 0:
        raise RuntimeError("读取栅格统计或投影范围失败")

    info_src = json.loads(info_src_res.stdout)
    info_vrt = json.loads(info_vrt_res.stdout)

    # WGS84 经纬度四角与 bounds（供 MapLibre fitBounds 与瓦片边界裁剪）
    wgs_ext = info_vrt.get("wgs84Extent") or {}
    ring = ((wgs_ext.get("coordinates") or [[]])[0]) if isinstance(wgs_ext.get("coordinates"), list) else []
    if ring:
        lons = [float(pt[0]) for pt in ring]
        lats = [float(pt[1]) for pt in ring]
        west, east, south, north = min(lons), max(lons), min(lats), max(lats)
    else:
        west, south, east, north = 73.0, 18.0, 135.0, 54.0
    coords = [[west, north], [east, north], [east, south], [west, south]]

    c3857 = info_vrt.get("cornerCoordinates") or {}
    ul3857 = c3857.get("upperLeft") or [-20037508.0, 20037508.0]
    lr3857 = c3857.get("lowerRight") or [20037508.0, -20037508.0]
    bounds_3857 = [float(ul3857[0]), float(lr3857[1]), float(lr3857[0]), float(ul3857[1])]

    band0 = (info_src.get("bands") or [{}])[0]
    bmin = band0.get("minimum")
    bmax = band0.get("maximum")
    btype = str(band0.get("type") or "")
    nodata = band0.get("noDataValue")
    is_five_lv = (
        btype in {"Byte", "Int16", "UInt16", "Int32", "UInt32"}
        and bmin is not None
        and bmax is not None
        and 1.0 <= float(bmin) <= 5.0
        and 1.0 <= float(bmax) <= 5.0
    )

    from .symbology import DISCRETE_PALETTES

    eff_cmap = cmap_name
    if is_five_lv and eff_cmap not in DISCRETE_PALETTES:
        low_n = src.name.lower()
        eff_cmap = "water_cap_lv" if ("水" in low_n or "water" in low_n) else "dual_eval_lv"

    payload = {
        "ok": True,
        "sig": sig,
        "name": src.name,
        "path": str(src),
        "vrt_path": str(vrt_3857),
        "tile_url": f"/api/map/raster-tile/{sig}/{{z}}/{{x}}/{{y}}.png",
        "bounds": [west, south, east, north],
        "bounds_3857": bounds_3857,
        "coordinates": coords,
        "vmin": float(bmin) if bmin is not None else 0.0,
        "vmax": float(bmax) if bmax is not None else 1.0,
        "nodata": nodata,
        "is_discrete_lv": is_five_lv,
        "effective_cmap": eff_cmap,
    }
    meta_json.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    if len(_RASTER_MEM_CACHE) > 48:
        _RASTER_MEM_CACHE.clear()
    _RASTER_MEM_CACHE[sig] = payload
    return payload


def render_raster_xyz_tile(sig: str, z: int, x: int, y: int) -> bytes:
    """按需切出 256×256 Web Mercator 透明着色瓦片并落盘缓存，任意缩放级别永不模糊。"""
    safe_sig = "".join(ch for ch in sig if ch.isalnum())[:16]
    cache_dir = STATE_DIR / "raster_overlays"
    meta = _RASTER_MEM_CACHE.get(safe_sig)
    if meta is None:
        meta_json = cache_dir / f"{safe_sig}_meta.json"
        if not meta_json.exists():
            return _TRANSPARENT_1X1_PNG
        meta = json.loads(meta_json.read_text(encoding="utf-8"))
        _RASTER_MEM_CACHE[safe_sig] = meta

    # 1. 快速包络框相交过滤：不在栅格范围内的瓦片 0.1ms 返回透明图
    tx0, ty0, tx1, ty1 = _tile_xyz_to_mercator_bbox(z, x, y)
    bx0, by0, bx1, by1 = meta["bounds_3857"]
    if tx1 <= bx0 or tx0 >= bx1 or ty1 <= by0 or ty0 >= by1:
        return _TRANSPARENT_1X1_PNG

    # 2. 命中磁盘瓦片缓存直接毫秒级返回
    tile_dir = STATE_DIR / "raster_tiles" / safe_sig
    tile_dir.mkdir(parents=True, exist_ok=True)
    tile_png = tile_dir / f"{z}_{x}_{y}.png"
    if tile_png.exists():
        return tile_png.read_bytes()

    vrt_path = meta["vrt_path"]
    if not Path(vrt_path).exists():
        return _TRANSPARENT_1X1_PNG

    gray_png = tile_dir / f"{z}_{x}_{y}_g.png"
    is_five_lv = bool(meta.get("is_discrete_lv"))
    vmin = float(meta.get("vmin", 0.0))
    vmax = float(meta.get("vmax", 1.0))
    if vmax <= vmin:
        vmax = vmin + 1.0

    # 3. 仅切当前 256×256 瓦片窗口（projwin 顺序：ulx uly lrx lry）
    if is_five_lv:
        cmd = [
            _get_bin("gdal_translate"),
            "-of", "PNG",
            "-projwin", str(tx0), str(ty1), str(tx1), str(ty0),
            "-outsize", "256", "256",
            "-r", "nearest",
            "-scale", "0", "5", "0", "250",
            "-ot", "Byte",
            vrt_path, str(gray_png),
        ]
    else:
        cmd = [
            _get_bin("gdal_translate"),
            "-of", "PNG",
            "-projwin", str(tx0), str(ty1), str(tx1), str(ty0),
            "-outsize", "256", "256",
            "-r", "bilinear",
            "-scale", str(vmin), str(vmax), "1", "255",
            "-ot", "Byte",
            vrt_path, str(gray_png),
        ]

    res = run_silent(cmd, timeout=20)
    if res.returncode != 0 or not gray_png.exists():
        return _TRANSPARENT_1X1_PNG

    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np
    from .symbology import get_matplotlib_cmap

    arr = plt.imread(str(gray_png))
    gray_png.unlink(missing_ok=True)
    # 顺手清理 gdal_translate 生成的 .aux.xml
    Path(str(gray_png) + ".aux.xml").unlink(missing_ok=True)

    if arr.ndim == 3:
        val = arr[:, :, 0]
        alpha = arr[:, :, 3] if arr.shape[2] >= 4 else (val > 0.002).astype(float)
    else:
        val = arr
        alpha = (val > 0.002).astype(float)

    if not np.any(alpha > 0.01):
        tile_png.write_bytes(_TRANSPARENT_1X1_PNG)
        return _TRANSPARENT_1X1_PNG

    cmap = get_matplotlib_cmap(meta.get("effective_cmap") or "viridis")
    if is_five_lv:
        lv = np.clip(np.round(val * 255.0 / 50.0).astype(int), 0, 5)
        norm_v = np.where(lv >= 1, (lv - 1) / 4.0, 0.0)
        rgba = cmap(norm_v)
        rgba[:, :, 3] = np.where((alpha > 0.01) & (lv >= 1), 0.90, 0.0)
    else:
        rgba = cmap(val)
        rgba[:, :, 3] = np.where(alpha > 0.01, 0.86, 0.0)

    plt.imsave(str(tile_png), rgba)
    return tile_png.read_bytes()
