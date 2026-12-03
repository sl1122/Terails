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


def raster_to_wgs84_overlay(tif_path: str | Path, cmap_name: str = "viridis") -> dict[str, Any]:
    """
    将任意本地栅格 (.tif) 转为 WGS84 透明伪彩色 PNG + 四角经纬度坐标，
    供 MapLibre GL JS image source 实时叠加预览（支持 DEM/坡度/核密度/双评价栅格）。
    """
    src = Path(tif_path)
    if not src.exists():
        raise FileNotFoundError(f"栅格文件不存在: {tif_path}")

    cache_dir = STATE_DIR / "raster_overlays"
    cache_dir.mkdir(parents=True, exist_ok=True)
    sig = hashlib.md5(f"{src.resolve()}|{src.stat().st_mtime_ns}|{cmap_name}".encode("utf-8")).hexdigest()[:12]
    warped_tif = cache_dir / f"{src.stem}_{sig}_4326.tif"
    out_png = cache_dir / f"{src.stem}_{sig}.png"
    meta_json = cache_dir / f"{src.stem}_{sig}.json"

    if out_png.exists() and meta_json.exists():
        return json.loads(meta_json.read_text(encoding="utf-8"))

    # 1. 重投影并降采样至最长边 640px 保证交互流畅
    res = run_silent(
        [_get_bin("gdalwarp"), "-overwrite", "-t_srs", "EPSG:4326", "-ts", "640", "0", "-r", "near", str(src), str(warped_tif)],
        timeout=60,
    )
    if res.returncode != 0 or not warped_tif.exists():
        raise RuntimeError(f"栅格重投影预览失败: {res.stderr[:240]}")

    # 2. 获取 WGS84 四角坐标
    info_res = run_silent([_get_bin("gdalinfo"), "-json", str(warped_tif)], timeout=20)
    if info_res.returncode != 0:
        raise RuntimeError("读取栅格范围失败")
    info = json.loads(info_res.stdout)
    corners = info.get("cornerCoordinates") or {}
    ul = corners.get("upperLeft")
    ur = corners.get("upperRight")
    lr = corners.get("lowerRight")
    ll = corners.get("lowerLeft")
    if not all([ul, ur, lr, ll]):
        raise RuntimeError("无法提取栅格 WGS84 四角坐标")
    coords = [ul, ur, lr, ll]

    # 3. 用 gdaldem color-relief 或 PIL/matplotlib 生成透明 PNG（优先用 gdal_translate 转 RGBA/PNG 轻量方案）
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np

    # 通过 gdal_translate 输出 8-bit 灰度预览再着色（零 rasterio 依赖！）
    gray_png = cache_dir / f"{src.stem}_{sig}_gray.png"
    tr = run_silent(
        [_get_bin("gdal_translate"), "-of", "PNG", "-scale", "-ot", "Byte", str(warped_tif), str(gray_png)],
        timeout=30,
    )
    if tr.returncode != 0 or not gray_png.exists():
        raise RuntimeError(f"栅格转预览图失败: {tr.stderr[:200]}")

    arr = plt.imread(str(gray_png))
    if arr.ndim == 3:
        val = arr[:, :, 0]
        alpha = arr[:, :, 3] if arr.shape[2] >= 4 else (val > 0).astype(float)
    else:
        val = arr
        alpha = (val > 0).astype(float)
    cmap = plt.get_cmap(cmap_name)
    rgba = cmap(val)
    rgba[:, :, 3] = np.where(alpha > 0.01, 0.78, 0.0)
    plt.imsave(str(out_png), rgba)

    payload = {
        "ok": True,
        "name": src.name,
        "path": str(src),
        "png_file": out_png.name,
        "image_url": f"/api/map/raster-overlay/{out_png.name}",
        "coordinates": coords,
    }
    meta_json.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return payload
