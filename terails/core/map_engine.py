from __future__ import annotations

import hashlib
import json
import math
import subprocess
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.collections import LineCollection, PatchCollection
from matplotlib.lines import Line2D
from matplotlib.patches import Patch, Polygon as MplPolygon
from matplotlib.ticker import FuncFormatter
import numpy as np
import pandas as pd

from ..config import STATE_DIR, load_config
from .capabilities import detect_toolchain
from .proc import run_silent
from .workspace import split_layer_spec


JOURNAL_PRESETS: dict[str, dict[str, Any]] = {
    "nature_double": {
        "id": "nature_double",
        "name": "SCI 双栏 (175 × 125 mm)",
        "width_mm": 175,
        "height_mm": 125,
        "title_pt": 10.0,
        "label_pt": 6.5,
    },
    "nature_single": {
        "id": "nature_single",
        "name": "SCI 单栏 (85 × 75 mm)",
        "width_mm": 85,
        "height_mm": 75,
        "title_pt": 8.0,
        "label_pt": 5.5,
    },
    "acta_geographica": {
        "id": "acta_geographica",
        "name": "地理学报标准 (155 × 118 mm)",
        "width_mm": 155,
        "height_mm": 118,
        "title_pt": 10.0,
        "label_pt": 6.8,
    },
    "planning_a4": {
        "id": "planning_a4",
        "name": "规划汇报横版 (210 × 148 mm)",
        "width_mm": 210,
        "height_mm": 148,
        "title_pt": 11.5,
        "label_pt": 7.5,
    },
}

PALETTES: dict[str, dict[str, Any]] = {
    "eco_atlas": {
        "id": "eco_atlas",
        "name": "生态图集（松绿 + 赭红）",
        "polygon_base": "#F3F1EA",
        "polygon_accent": "#79B791",
        "polygon_edge": "#2F6F5E",
        "line": "#CBD5E1",
        "point_primary": "#B85038",
        "point_secondary": "#2F6F5E",
    },
    "prussian_academic": {
        "id": "prussian_academic",
        "name": "普鲁士蓝（经典地学）",
        "polygon_base": "#F4F6F8",
        "polygon_accent": "#7FB2C9",
        "polygon_edge": "#1E4D6B",
        "line": "#CBD5E1",
        "point_primary": "#1E4D6B",
        "point_secondary": "#B85038",
    },
    "terracotta_relief": {
        "id": "terracotta_relief",
        "name": "瑞士等高线（暖褐 + 炭灰）",
        "polygon_base": "#FAF7F2",
        "polygon_accent": "#D7A678",
        "polygon_edge": "#8C4A27",
        "line": "#D6CFC2",
        "point_primary": "#9E2A2B",
        "point_secondary": "#335C67",
    },
    "monochrome_sci": {
        "id": "monochrome_sci",
        "name": "极简黑白灰（顶刊印刷）",
        "polygon_base": "#F8FAFC",
        "polygon_accent": "#94A3B8",
        "polygon_edge": "#334155",
        "line": "#CBD5E1",
        "point_primary": "#0F172A",
        "point_secondary": "#475569",
    },
}


@dataclass
class MapLayerSpec:
    path: str
    label: str = ""
    color: str = ""
    cmap: str = ""
    marker: str = "o"
    size: float = 24.0
    alpha: float = 0.85
    visible: bool = True
    label_field: str = ""
    value_field: str = ""
    discrete_labels: list[str] = field(default_factory=list)
    discrete_colors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class MapRenderSpec:
    title: str = "研究区空间分布专题图"
    subtitle: str = ""
    author_info: str = ""
    preset_id: str = "nature_double"
    palette_id: str = "eco_atlas"
    layout_mode: str = "1x1"
    panel_paths: list[str] = field(default_factory=list)
    layers: list[MapLayerSpec] = field(default_factory=list)
    show_graticule: bool = True
    show_north_arrow: bool = True
    show_scalebar: bool = True
    show_legend: bool = True
    export_dpi: int = 300
    journal_style: str = "nature_minimal"   # nature_minimal | geog_acta | elsevier_modern
    graticule_mode: str = "lonlat_ticks"    # lonlat_ticks | lonlat_grid | proj_grid | none
    graticule_density: int = 4              # 3 | 4 | 6
    legend_loc: str = "inside_br"           # inside_br | inside_bl | inside_tr | outside_right | outside_bottom
    north_style: str = "classic_swallow"    # classic_swallow | minimal_arrow | compass_star
    north_loc: str = "tr"                   # tr | tl | br | bl
    scale_style: str = "alternating"        # alternating | line_ticks | dual_bar
    scale_loc: str = "bl"                   # bl | br | tl | tr
    legend_xy: list[float] | None = None    # 归一化图框坐标 [x, y] in [0, 1]
    north_xy: list[float] | None = None
    scale_xy: list[float] | None = None
    fast_preview: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            **asdict(self),
            "layers": [l.to_dict() for l in self.layers],
        }


JOURNAL_STYLES: dict[str, dict[str, Any]] = {
    "nature_minimal": {
        "id": "nature_minimal",
        "name": "Nature / Science 极简科研",
        "bg": "#FFFFFF",
        "ink": "#111827",
        "muted": "#4B5563",
        "grid": "#94A3B8",
        "spine_lw": 0.85,
        "double_frame": False,
        "fonts": ["Microsoft YaHei", "Arial", "DejaVu Sans"],
        "legend_bg": "#FFFFFF",
        "legend_edge": "#D1D5DB",
    },
    "geog_acta": {
        "id": "geog_acta",
        "name": "《地理学报》经典双线图框",
        "bg": "#FFFFFF",
        "ink": "#0F172A",
        "muted": "#334155",
        "grid": "#64748B",
        "spine_lw": 0.95,
        "double_frame": True,
        "fonts": ["SimSun", "NSimSun", "Microsoft YaHei", "DejaVu Sans"],
        "legend_bg": "#FFFFFF",
        "legend_edge": "#334155",
    },
    "elsevier_modern": {
        "id": "elsevier_modern",
        "name": "Elsevier 现代浅灰科研",
        "bg": "#FAF9F6",
        "ink": "#1E293B",
        "muted": "#475569",
        "grid": "#94A3B8",
        "spine_lw": 0.80,
        "double_frame": False,
        "fonts": ["Microsoft YaHei", "Arial", "DejaVu Sans"],
        "legend_bg": "#FAF9F6",
        "legend_edge": "#CBD5E1",
    },
}


def _styles_plugin_dir() -> Path:
    from .. import config as _cfg_mod

    d = _cfg_mod.STATE_DIR / "styles"
    d.mkdir(parents=True, exist_ok=True)
    return d


def load_all_journal_styles() -> dict[str, dict[str, Any]]:
    """合并内置期刊风格与 ~/.terails/styles/*.json 声明式扩展风格（零代码侵入热加载）。"""
    merged = dict(JOURNAL_STYLES)
    sdir = _styles_plugin_dir()
    for jf in sorted(sdir.glob("*.json")):
        try:
            raw = json.loads(jf.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                continue
            sid = str(raw.get("id") or jf.stem).strip()
            if not sid:
                continue
            base = dict(JOURNAL_STYLES["nature_minimal"])
            base.update(raw)
            base["id"] = sid
            base["name"] = str(base.get("name") or sid)
            merged[sid] = base
        except Exception:
            continue
    return merged


def register_custom_journal_style(style_def: dict[str, Any]) -> dict[str, Any]:
    """将 Agent 调研出的新期刊/学科出图风格以声明式 JSON 持久化至 ~/.terails/styles/。"""
    import os
    import re

    sid = re.sub(r"[^a-zA-Z0-9_\-]+", "_", str(style_def.get("id") or "").strip()).strip("_").lower()
    if not sid:
        raise ValueError("风格 id 不能为空且需为英文/数字标识")
    base = dict(JOURNAL_STYLES["nature_minimal"])
    base.update({k: v for k, v in style_def.items() if v is not None})
    base["id"] = sid
    base["name"] = str(base.get("name") or sid)
    target = _styles_plugin_dir() / f"{sid}.json"
    tmp = target.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(base, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, target)
    return {"ok": True, "style": base, "file_path": str(target)}


def get_map_catalog() -> dict[str, Any]:
    styles_all = load_all_journal_styles()
    return {
        "presets": list(JOURNAL_PRESETS.values()),
        "palettes": list(PALETTES.values()),
        "journal_styles": list(styles_all.values()),
        "styles_dir": str(_styles_plugin_dir()),
        "layout_modes": ["1x1", "1x2", "2x2"],
        "graticule_modes": [
            {"id": "lonlat_ticks", "name": "经纬度外刻度 (极简)"},
            {"id": "lonlat_grid", "name": "经纬网虚线 + 度分"},
            {"id": "proj_grid", "name": "投影米网格"},
            {"id": "none", "name": "关闭坐标网"},
        ],
        "graticule_densities": [3, 4, 6],
        "legend_locs": [
            {"id": "inside_br", "name": "图内右下 (Nature 推荐)"},
            {"id": "inside_bl", "name": "图内左下"},
            {"id": "inside_tr", "name": "图内右上"},
            {"id": "outside_right", "name": "图外右侧 (防裁切)"},
            {"id": "outside_bottom", "name": "图外底部横排"},
        ],
        "north_styles": [
            {"id": "classic_swallow", "name": "双色燕尾针"},
            {"id": "minimal_arrow", "name": "极简细箭头"},
            {"id": "compass_star", "name": "四向指南星"},
        ],
        "north_locs": ["tr", "tl", "br", "bl"],
        "scale_styles": [
            {"id": "alternating", "name": "黑白交替杆"},
            {"id": "line_ticks", "name": "极简刻度线"},
            {"id": "dual_bar", "name": "双色学术杆"},
        ],
        "scale_locs": ["bl", "br", "tl", "tr"],
    }


def _to_cached_geojson(spec_path: str, ogr2ogr: str) -> Path:
    src_path, gdb_layer = split_layer_spec(spec_path)
    cache_dir = STATE_DIR / "geojson_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    sig = hashlib.md5(f"{src_path.resolve()}|{gdb_layer or ''}|{src_path.stat().st_mtime_ns}".encode("utf-8")).hexdigest()[:12]
    dst = cache_dir / f"{src_path.stem}_{sig}.geojson"
    if not dst.exists():
        cmd = [ogr2ogr, "-f", "GeoJSON", str(dst), str(src_path)]
        if gdb_layer:
            cmd.append(gdb_layer)
        res = run_silent(cmd, timeout=45)
        if res.returncode != 0 or not dst.exists():
            raise RuntimeError(f"ogr2ogr 转换 {src_path.name} 失败: {res.stderr}")
    return dst


def _nice_scale_length(span_m: float) -> tuple[float, str, str]:
    """按地图真实跨度严格计算偶数整刻度比例尺（如 0-1-2 km、0-2-4 km、0-5-10 km），绝不出现 0-2-5 km 错误。"""
    target = max(span_m * 0.22, 200.0)
    nice_meters = [200, 400, 1000, 2000, 4000, 10000, 20000, 40000, 100000, 200000]
    val = min(nice_meters, key=lambda x: abs(x - target))
    half = val // 2
    if val >= 2000:
        return float(val), f"{half // 1000}", f"{val // 1000} km"
    return float(val), f"{half}", f"{val} m"


def _write_native_aprx_script(spec: MapRenderSpec, out_dir: Path) -> Path:
    preset = JOURNAL_PRESETS.get(spec.preset_id, JOURNAL_PRESETS["nature_double"])
    layer_paths = [l.path for l in spec.layers if l.visible]
    script_path = out_dir / "terails_native_layout_aprx.py"
    code = f'''# -*- coding: utf-8 -*-
"""
Terails — ArcGIS Pro 原生科研布局构建脚本 (CIM V3)
版面尺寸: {preset["width_mm"]} mm × {preset["height_mm"]} mm | 导出分辨率: {spec.export_dpi} DPI
"""
import arcpy
from pathlib import Path

OUT_DIR = Path(r"{out_dir}")
OUT_DIR.mkdir(parents=True, exist_ok=True)
LAYERS = {json.dumps(layer_paths, ensure_ascii=False, indent=4)}

def build(base_aprx: str | None = None):
    aprx = arcpy.mp.ArcGISProject(base_aprx or "CURRENT")
    m = aprx.listMaps()[0]
    for lp in LAYERS:
        p = Path(lp)
        if p.exists() and p.suffix.lower() in {{".shp", ".tif", ".tiff", ".gpkg", ".geojson"}}:
            m.addDataFromPath(str(p))
    lyt = aprx.createLayout(
        page_width={preset["width_mm"]},
        page_height={preset["height_mm"]},
        page_units="MILLIMETER",
        name="Terails_Publication_Layout",
    )
    mf = lyt.createMapFrame(
        arcpy.Extent(10, 12, {preset["width_mm"] - 10}, {preset["height_mm"] - 16}),
        m,
        "MainMapFrame",
    )
    cim = lyt.getDefinition("V3")
    lyt.setDefinition(cim)
    out_aprx = OUT_DIR / "terails_layout.aprx"
    out_pdf = OUT_DIR / "terails_publication_{spec.export_dpi}dpi.pdf"
    aprx.saveACopy(str(out_aprx))
    lyt.exportToPDF(str(out_pdf), resolution={spec.export_dpi}, image_quality="BEST", embed_fonts=True)
    print(f"[Terails] 原生工程已保存: {{out_aprx}}")
    print(f"[Terails] 矢量 PDF 已导出: {{out_pdf}}")

if __name__ == "__main__":
    build()
'''
    script_path.write_text(code, encoding="utf-8")
    return script_path


def _read_raster_for_map(tif_path: Path, bins: dict[str, Any]) -> tuple[Any, list[float], float, float] | None:
    """读取栅格用于出版成图（严格 masked=True 保护真 NoData 与合法负高程，无 rasterio 时自动降级 GDAL）。"""
    try:
        import rasterio

        with rasterio.open(tif_path) as src:
            # 超大栅格降采样至最长边 1400px 兼顾 600 DPI 清晰度与内存安全
            scale = max(src.width, src.height) / 1400.0
            if scale > 1.0:
                out_h = max(1, int(src.height / scale))
                out_w = max(1, int(src.width / scale))
                arr = src.read(1, out_shape=(out_h, out_w), masked=True)
            else:
                arr = src.read(1, masked=True)
            valid = arr.compressed()
            if valid.size == 0:
                return None
            # 过滤 U16/S8 假 NoData 哨兵值（如 65535 / -128 / >1e30），保留合法海岸负高程
            finite = valid[np.isfinite(valid) & (np.abs(valid) < 1e20)]
            if finite.size == 0:
                return None
            vmin = float(np.percentile(finite, 2))
            vmax = float(np.percentile(finite, 98))
            if vmax <= vmin:
                vmin, vmax = float(finite.min()), float(finite.max())
            if vmax <= vmin:
                vmax = vmin + 1.0
            b = src.bounds
            return arr, [b.left, b.right, b.bottom, b.top], vmin, vmax
    except Exception:
        pass

    gdalinfo = bins.get("gdalinfo")
    gdal_translate = bins.get("gdal_translate")
    if not gdal_translate and gdalinfo:
        sib = Path(gdalinfo).with_name("gdal_translate.exe")
        if sib.exists():
            gdal_translate = str(sib)
    if not gdalinfo or not gdal_translate:
        return None
    try:
        info_res = run_silent([gdalinfo, "-json", "-stats", str(tif_path)], timeout=25)
        if info_res.returncode != 0:
            return None
        info = json.loads(info_res.stdout)
        corners = info.get("cornerCoordinates") or {}
        ul, lr = corners.get("upperLeft"), corners.get("lowerRight")
        if not ul or not lr:
            return None
        extent = [float(ul[0]), float(lr[0]), float(lr[1]), float(ul[1])]
        band = (info.get("bands") or [{}])[0]
        vmin = float(band.get("minimum", 0.0))
        vmax = float(band.get("maximum", 1.0))
        if vmax <= vmin:
            vmax = vmin + 1.0
        cache_dir = STATE_DIR / "raster_pub_cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        sig = hashlib.md5(f"{tif_path.resolve()}|{tif_path.stat().st_mtime_ns}".encode("utf-8")).hexdigest()[:12]
        out_png = cache_dir / f"{tif_path.stem}_{sig}.png"
        if not out_png.exists():
            run_silent([gdal_translate, "-of", "PNG", "-outsize", "1200", "0", "-scale", "-ot", "Byte", str(tif_path), str(out_png)], timeout=45)
        if not out_png.exists():
            return None
        img = plt.imread(str(out_png))
        if img.ndim == 3:
            gray = img[:, :, 0]
            mask = img[:, :, 3] < 0.01 if img.shape[2] >= 4 else (gray <= 0.0)
        else:
            gray = img
            mask = gray <= 0.0
        vals = vmin + gray * (vmax - vmin)
        return np.ma.masked_array(vals, mask=mask), extent, vmin, vmax
    except Exception:
        return None


def _build_lonlat_transformer(layer_paths: list[str], bins: dict[str, Any] | None = None) -> Any:
    """从首个有效图层的 .prj 或栅格 CRS（rasterio 优先，gdalinfo 兜底）构建到 WGS84 经纬度的坐标转换器。"""
    try:
        from pyproj import CRS, Transformer
    except Exception:
        return None
    gdalinfo_bin = (bins or {}).get("gdalinfo")
    if not gdalinfo_bin:
        try:
            gdalinfo_bin = detect_binaries().get("gdalinfo")
        except Exception:
            gdalinfo_bin = None
    for raw in layer_paths:
        src_path, _ = split_layer_spec(raw)
        if not src_path.exists():
            continue
        prj = src_path.with_suffix(".prj")
        if prj.exists():
            try:
                crs = CRS.from_wkt(prj.read_text(encoding="utf-8", errors="ignore"))
                if not crs.is_geographic:
                    return Transformer.from_crs(crs, CRS.from_epsg(4326), always_xy=True)
                return "GEOGRAPHIC"
            except Exception:
                continue
        if src_path.suffix.lower() in {".tif", ".tiff", ".img"}:
            try:
                import rasterio

                with rasterio.open(src_path) as ds:
                    if ds.crs and not ds.crs.is_geographic:
                        return Transformer.from_crs(ds.crs, CRS.from_epsg(4326), always_xy=True)
                    if ds.crs and ds.crs.is_geographic:
                        return "GEOGRAPHIC"
            except Exception:
                pass
            if gdalinfo_bin:
                try:
                    info_res = run_silent([gdalinfo_bin, "-json", str(src_path)], timeout=12)
                    if info_res.returncode == 0:
                        info = json.loads(info_res.stdout)
                        wkt = (info.get("coordinateSystem") or {}).get("wkt") or ""
                        if wkt.strip():
                            crs = CRS.from_wkt(wkt)
                            if not crs.is_geographic:
                                return Transformer.from_crs(crs, CRS.from_epsg(4326), always_xy=True)
                            return "GEOGRAPHIC"
                except Exception:
                    continue
    return None


def _format_dm(val_deg: float, is_lon: bool) -> str:
    """按《地理学报》与 Nature 规范格式化为度分（不精确到秒）：如 114°12′E / 30°32′N。"""
    hemi = ("E" if val_deg >= 0 else "W") if is_lon else ("N" if val_deg >= 0 else "S")
    av = abs(float(val_deg))
    deg = int(av)
    mins = int(round((av - deg) * 60.0))
    if mins == 60:
        deg += 1
        mins = 0
    return f"{deg}°{mins:02d}′{hemi}"


def _draw_north_arrow(
    ax: Any,
    style: str,
    loc: str,
    label_pt: float,
    ink: str,
    xy: list[float] | None = None,
) -> None:
    """绘制 3 种科研矢量指北针，支持四角预设或任意归一化图框坐标 xy=[x, y]。"""
    from matplotlib.patches import Polygon as MplPoly

    pos_map = {
        "tr": (0.935, 0.90),
        "tl": (0.065, 0.90),
        "br": (0.935, 0.13),
        "bl": (0.065, 0.13),
    }
    if xy and len(xy) >= 2:
        cx = max(0.05, min(0.95, float(xy[0])))
        cy = max(0.08, min(0.92, float(xy[1])))
    else:
        cx, cy = pos_map.get(loc, (0.935, 0.90))
    tr = ax.transAxes
    s = 0.042

    if style == "minimal_arrow":
        ax.annotate(
            "",
            xy=(cx, cy + s * 1.15),
            xytext=(cx, cy - s * 1.15),
            xycoords="axes fraction",
            arrowprops=dict(arrowstyle="-|>", color=ink, lw=1.05, mutation_scale=10),
            zorder=24,
        )
        ax.text(cx, cy + s * 1.48, "N", transform=tr, ha="center", va="center", fontsize=label_pt + 1.0, fontweight="bold", color=ink, zorder=25)
    elif style == "compass_star":
        # 四向星（北向实心深色，其余细线）
        r_big, r_mid = s * 1.05, s * 0.28
        pts_n = [(cx, cy + r_big), (cx - r_mid, cy), (cx, cy)]
        pts_nr = [(cx, cy + r_big), (cx + r_mid, cy), (cx, cy)]
        pts_s = [(cx, cy - r_big * 0.85), (cx + r_mid, cy), (cx - r_mid, cy)]
        pts_e = [(cx + r_big * 0.85, cy), (cx, cy + r_mid), (cx, cy - r_mid)]
        pts_w = [(cx - r_big * 0.85, cy), (cx, cy + r_mid), (cx, cy - r_mid)]
        ax.add_patch(MplPoly(pts_n, closed=True, facecolor=ink, edgecolor=ink, lw=0.6, transform=tr, zorder=24))
        ax.add_patch(MplPoly(pts_nr, closed=True, facecolor="#FFFFFF", edgecolor=ink, lw=0.6, transform=tr, zorder=24))
        for poly in (pts_s, pts_e, pts_w):
            ax.add_patch(MplPoly(poly, closed=True, facecolor="#FFFFFF", edgecolor=ink, lw=0.55, transform=tr, zorder=23))
        ax.text(cx, cy + r_big + 0.028, "N", transform=tr, ha="center", va="center", fontsize=label_pt + 0.8, fontweight="bold", color=ink, zorder=25)
    else:
        # classic_swallow：学术出版最常用的左右黑白双色燕尾指北针
        top = (cx, cy + s * 1.2)
        bot = (cx, cy - s * 0.45)
        left = (cx - s * 0.55, cy - s * 1.05)
        right = (cx + s * 0.55, cy - s * 1.05)
        ax.add_patch(MplPoly([top, left, bot], closed=True, facecolor=ink, edgecolor=ink, lw=0.7, transform=tr, zorder=24))
        ax.add_patch(MplPoly([top, right, bot], closed=True, facecolor="#FFFFFF", edgecolor=ink, lw=0.7, transform=tr, zorder=24))
        ax.text(cx, cy + s * 1.55, "N", transform=tr, ha="center", va="center", fontsize=label_pt + 1.0, fontweight="bold", color=ink, zorder=25)


def _draw_north_arrow_outside_header(ax: Any, style: str, label_pt: float, ink: str) -> None:
    """在子图图框上方右端（与 (a) 标题同行）绘制紧凑指北针，100% 避免压盖满幅栅格数据。"""
    from matplotlib.patches import Polygon as MplPoly

    tr = ax.transAxes
    cx, cy = 0.965, 1.045
    s = 0.028
    if style == "minimal_arrow":
        ax.annotate(
            "",
            xy=(cx, cy + s * 1.35),
            xytext=(cx, cy - s * 0.7),
            xycoords="axes fraction",
            arrowprops=dict(arrowstyle="-|>", color=ink, lw=0.95, mutation_scale=8.5),
            annotation_clip=False,
            zorder=24,
        )
        ax.text(cx - 0.028, cy + s * 0.3, "N", transform=tr, ha="right", va="center", fontsize=max(5.5, label_pt - 0.3), fontweight="bold", color=ink, clip_on=False, zorder=25)
    else:
        top = (cx, cy + s * 1.35)
        bot = (cx, cy - s * 0.35)
        left = (cx - s * 0.55, cy - s * 0.85)
        right = (cx + s * 0.55, cy - s * 0.85)
        ax.add_patch(MplPoly([top, left, bot], closed=True, facecolor=ink, edgecolor=ink, lw=0.6, transform=tr, clip_on=False, zorder=24))
        ax.add_patch(MplPoly([top, right, bot], closed=True, facecolor="#FFFFFF", edgecolor=ink, lw=0.6, transform=tr, clip_on=False, zorder=24))
        ax.text(cx - 0.026, cy + s * 0.25, "N", transform=tr, ha="right", va="center", fontsize=max(5.5, label_pt - 0.3), fontweight="bold", color=ink, clip_on=False, zorder=25)


def _resolve_discrete_raster(
    valid_vals: np.ndarray,
    lyr: MapLayerSpec,
    raw_name: str,
    file_name: str,
) -> tuple[bool, Any, Any, list[tuple[str, str]]]:
    """统一判断并构造离散分类栅格的 (is_discrete, cmap_obj, norm, [(hex, label), ...])。
    支持：
    1) 显式传入 discrete_labels / discrete_colors 的任意 N 类专题栅格；
    2) 经典 1–5 级双评价/环境容量栅格；
    3) 唯一整数值在 2–12 个之间的分类栅格（自动启用 Okabe-Ito 科研离散色块，不退化为连续数字色条）。
    """
    from matplotlib.colors import BoundaryNorm, ListedColormap
    from .symbology import (
        DISCRETE_PALETTES,
        OKABE_ITO_COLORS,
        get_discrete_legend_entries,
        get_matplotlib_cmap,
        is_discrete_five_level,
    )

    low_n = (raw_name + " " + file_name).lower()
    finite = valid_vals[np.isfinite(valid_vals)]
    if finite.size == 0:
        return False, None, None, []

    is_int_like = bool(np.all(np.abs(finite - np.round(finite)) < 1e-3))
    uniq_ints = sorted({int(round(x)) for x in np.unique(finite)}) if is_int_like else []

    # 1) 显式自定义离散标签或颜色（支持任意 N 类，如 6 类植被、5 类土地利用）
    if (lyr.discrete_labels or lyr.discrete_colors) and uniq_ints and len(uniq_ints) <= 16:
        base_cols = list(lyr.discrete_colors) if lyr.discrete_colors else list(OKABE_ITO_COLORS) + ["#94a3b8", "#14b8a6", "#f43f5e", "#6366f1", "#a3e635", "#fb923c"]
        colors = [base_cols[i % len(base_cols)] for i in range(len(uniq_ints))]
        labels = [
            lyr.discrete_labels[i] if i < len(lyr.discrete_labels) else f"类别 {v}"
            for i, v in enumerate(uniq_ints)
        ]
        bounds = [uniq_ints[0] - 0.5] + [(uniq_ints[i] + uniq_ints[i + 1]) / 2.0 for i in range(len(uniq_ints) - 1)] + [uniq_ints[-1] + 0.5]
        cm_obj = ListedColormap(colors)
        cm_obj.set_bad(alpha=0.0)
        norm = BoundaryNorm(bounds, cm_obj.N)
        return True, cm_obj, norm, list(zip(colors, labels))

    # 2) 经典 1–5 级双评价 / 环境容量栅格
    if is_discrete_five_level(finite) or (lyr.cmap.strip() in DISCRETE_PALETTES and uniq_ints and max(uniq_ints) <= 5 and min(uniq_ints) >= 1):
        def_cm = "water_cap_lv" if ("水" in low_n or "water" in low_n) else "dual_eval_lv"
        cm_name = lyr.cmap.strip() if lyr.cmap.strip() in DISCRETE_PALETTES else def_cm
        cm_obj = get_matplotlib_cmap(cm_name).copy()
        cm_obj.set_bad(alpha=0.0)
        norm = BoundaryNorm([0.5, 1.5, 2.5, 3.5, 4.5, 5.5], cm_obj.N)
        present = {v for v in uniq_ints if 1 <= v <= 5}
        entries = get_discrete_legend_entries(cm_name, present or None)
        return True, cm_obj, norm, entries

    # 3) 通用 N 类（2–12 类）整型分类栅格，避免画成无意义的连续 1.0–6.0 色条
    if is_int_like and 2 <= len(uniq_ints) <= 12 and (uniq_ints[-1] - uniq_ints[0] <= 20):
        palette_ext = list(OKABE_ITO_COLORS) + ["#14b8a6", "#f43f5e", "#6366f1", "#84cc16", "#94a3b8"]
        colors = [palette_ext[i % len(palette_ext)] for i in range(len(uniq_ints))]
        labels = [f"类别 {v}" for v in uniq_ints]
        bounds = [uniq_ints[0] - 0.5] + [(uniq_ints[i] + uniq_ints[i + 1]) / 2.0 for i in range(len(uniq_ints) - 1)] + [uniq_ints[-1] + 0.5]
        cm_obj = ListedColormap(colors)
        cm_obj.set_bad(alpha=0.0)
        norm = BoundaryNorm(bounds, cm_obj.N)
        return True, cm_obj, norm, list(zip(colors, labels))

    return False, None, None, []


def _draw_scalebar(
    ax: Any,
    xmin: float,
    xmax: float,
    ymin: float,
    ymax: float,
    style: str,
    loc: str,
    label_pt: float,
    bg_color: str,
    ink: str,
    xy: list[float] | None = None,
) -> None:
    """绘制 3 种科研比例尺，支持四角预设或任意归一化图框坐标 xy=[x, y]，单位严格小写 km/m。"""
    from matplotlib.patches import FancyBboxPatch, Rectangle

    span_x = xmax - xmin
    span_y = ymax - ymin
    total_len, mid_lbl, unit_label = _nice_scale_length(span_x)
    half = total_len / 2.0
    qtr = total_len / 4.0

    margin_x_l = span_x * 0.045
    margin_x_r = span_x * 0.095
    margin_y = span_y * 0.055
    if xy and len(xy) >= 2:
        fx = max(0.04, min(0.92, float(xy[0])))
        fy = max(0.05, min(0.92, float(xy[1])))
        bx = xmin + span_x * fx - total_len * 0.5
        bx = max(xmin + margin_x_l, min(xmax - margin_x_r - total_len, bx))
        by = ymin + span_y * fy
        by = max(ymin + margin_y * 0.8, min(ymax - margin_y * 1.4, by))
    else:
        bx = (xmin + margin_x_l) if loc in {"bl", "tl"} else (xmax - margin_x_r - total_len)
        by = (ymin + margin_y) if loc in {"bl", "br"} else (ymax - margin_y - span_y * 0.035)
    bar_h = span_y * 0.014

    pad_x = total_len * 0.14
    pad_y = span_y * 0.018
    sb_bg = FancyBboxPatch(
        (bx - pad_x * 0.55, by - pad_y * 0.85),
        total_len + pad_x * 1.85,
        bar_h + pad_y * 3.1,
        boxstyle="round,pad=0.01,rounding_size=0.005",
        facecolor=bg_color,
        edgecolor="#CBD5E1",
        linewidth=0.45,
        alpha=0.86,
        zorder=19,
    )
    ax.add_patch(sb_bg)

    if style == "line_ticks":
        ax.plot([bx, bx + total_len], [by, by], color=ink, lw=1.1, zorder=21)
        for off, txt in [(0.0, "0"), (half, mid_lbl), (total_len, unit_label)]:
            ax.plot([bx + off, bx + off], [by, by + bar_h * 0.95], color=ink, lw=0.85, zorder=21)
            ax.text(bx + off, by + bar_h * 1.35, txt, ha="center", va="bottom", fontsize=label_pt - 0.2, color=ink, zorder=22)
    elif style == "dual_bar":
        ax.add_patch(Rectangle((bx, by), half, bar_h, facecolor=ink, edgecolor=ink, lw=0.6, zorder=21))
        ax.add_patch(Rectangle((bx + half, by), half, bar_h, facecolor="#94A3B8", edgecolor=ink, lw=0.6, zorder=21))
        for off, txt in [(0.0, "0"), (half, mid_lbl), (total_len, unit_label)]:
            ax.text(bx + off, by + bar_h * 1.35, txt, ha="center", va="bottom", fontsize=label_pt - 0.2, color=ink, zorder=22)
    else:
        # alternating：顶刊经典四段黑白交替分节杆
        for i in range(4):
            fc = ink if i % 2 == 0 else "#FFFFFF"
            ax.add_patch(Rectangle((bx + i * qtr, by), qtr, bar_h, facecolor=fc, edgecolor=ink, lw=0.65, zorder=21))
        for off, txt in [(0.0, "0"), (half, mid_lbl), (total_len, unit_label)]:
            ax.text(bx + off, by + bar_h * 1.35, txt, ha="center", va="bottom", fontsize=label_pt - 0.2, color=ink, zorder=22)


def _apply_journal_frame_and_graticule(
    ax: Any,
    spec: MapRenderSpec,
    preset: dict[str, Any],
    theme: dict[str, Any],
    transformer: Any,
    is_deg: bool,
) -> None:
    """应用期刊边框（含《地理学报》经典双线外框）与经纬网/投影网格实时密度与模式。"""
    from matplotlib.patches import Rectangle
    from matplotlib.ticker import MaxNLocator

    mode = spec.graticule_mode if spec.show_graticule else "none"
    density = max(2, min(8, int(spec.graticule_density or 4)))
    xmin, xmax = ax.get_xlim()
    ymin, ymax = ax.get_ylim()
    mid_x = (xmin + xmax) / 2.0
    mid_y = (ymin + ymax) / 2.0

    for sp in ax.spines.values():
        sp.set_linewidth(theme["spine_lw"])
        sp.set_color(theme["ink"])

    if theme.get("double_frame"):
        # 《地理学报》经典内外双线学术图框
        outer = Rectangle(
            (-0.012, -0.016),
            1.024,
            1.032,
            transform=ax.transAxes,
            fill=False,
            edgecolor=theme["ink"],
            linewidth=1.35,
            clip_on=False,
            zorder=30,
        )
        ax.add_patch(outer)

    if mode == "none":
        ax.set_xticks([])
        ax.set_yticks([])
        ax.grid(False)
        return

    ax.xaxis.set_major_locator(MaxNLocator(nbins=density, prune="both"))
    ax.yaxis.set_major_locator(MaxNLocator(nbins=density, prune="both"))

    use_lonlat = mode in {"lonlat_ticks", "lonlat_grid"} and (is_deg or transformer is not None)
    if use_lonlat:
        if is_deg or transformer == "GEOGRAPHIC":
            ax.xaxis.set_major_formatter(FuncFormatter(lambda v, _: _format_dm(v, True)))
            ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: _format_dm(v, False)))
        else:
            def _fmt_x(v: float, _: Any) -> str:
                try:
                    lon, _ = transformer.transform(v, mid_y)
                    return _format_dm(lon, True)
                except Exception:
                    return f"{int(round(v))}"

            def _fmt_y(v: float, _: Any) -> str:
                try:
                    _, lat = transformer.transform(mid_x, v)
                    return _format_dm(lat, False)
                except Exception:
                    return f"{int(round(v))}"

            ax.xaxis.set_major_formatter(FuncFormatter(_fmt_x))
            ax.yaxis.set_major_formatter(FuncFormatter(_fmt_y))
    else:
        fmt = (lambda v, _: f"{v:.2f}°") if is_deg else (lambda v, _: f"{int(round(v))}")
        ax.xaxis.set_major_formatter(FuncFormatter(fmt))
        ax.yaxis.set_major_formatter(FuncFormatter(fmt))

    show_grid_lines = mode in {"lonlat_grid", "proj_grid"}
    if show_grid_lines:
        ax.grid(True, linestyle="--", linewidth=0.35, color=theme["grid"], alpha=0.45)
    else:
        ax.grid(False)

    ax.tick_params(
        direction="out",
        top=True,
        right=True,
        labeltop=False,
        labelright=False,
        labelsize=max(5.5, preset["label_pt"] - 0.3),
        length=3.0,
        width=0.6,
        colors=theme["ink"],
        pad=3.0 if not theme.get("double_frame") else 5.5,
    )


def render_real_map(spec: MapRenderSpec, output_dir: Path | None = None) -> dict[str, Any]:
    """
    真实多图层科研出图渲染引擎：
    支持 Nature / 《地理学报》 / Elsevier 科研样式、经纬网实时密度调整、
    多样式指北针/比例尺/图例摆位与快速预览模式。
    """
    cfg = load_config()
    out_dir = output_dir or (Path(cfg.output_root) / "maps")
    out_dir.mkdir(parents=True, exist_ok=True)

    preset = JOURNAL_PRESETS.get(spec.preset_id, JOURNAL_PRESETS["nature_double"])
    pal = PALETTES.get(spec.palette_id, PALETTES["eco_atlas"])
    all_styles = load_all_journal_styles()
    theme = all_styles.get(spec.journal_style, JOURNAL_STYLES["nature_minimal"])
    bins = detect_toolchain(fast=True)["binaries"]
    ogr2ogr = bins.get("ogr2ogr")

    visible_layers = [l for l in spec.layers if l.visible and split_layer_spec(l.path)[0].exists()]
    if not visible_layers:
        raise ValueError("请先在左侧资源树中勾选至少一个真实矢量或点位图层。")

    plt.rcParams["font.sans-serif"] = theme["fonts"]
    plt.rcParams["axes.unicode_minus"] = False

    w_in = preset["width_mm"] / 25.4
    h_in = preset["height_mm"] / 25.4
    fig = plt.figure(figsize=(w_in, h_in), dpi=140 if spec.fast_preview else 220, facecolor="#FFFFFF")
    if spec.show_legend and spec.legend_loc == "outside_right":
        ax = fig.add_axes([0.10, 0.12, 0.62, 0.74])
    elif spec.show_legend and spec.legend_loc == "outside_bottom":
        ax = fig.add_axes([0.10, 0.21, 0.84, 0.65])
    else:
        ax = fig.add_axes([0.10, 0.11, 0.85, 0.76])
    ax.set_facecolor(theme["bg"])
    ax.set_facecolor("#FAF9F5")

    legend_handles: list[Any] = []
    poly_count = 0
    point_count = 0
    rendered_names: list[str] = []
    # 多专题面自动循环学术对比色，避免所有专题面糊成同一种颜色
    accent_cycle = [pal["polygon_accent"], "#E07A5F", "#5B8FB9", "#D4A373", "#8E7DBE"]

    parsed_layers: list[tuple[int, MapLayerSpec, str, Any]] = []
    skipped_layers: list[str] = []
    for lyr in visible_layers:
        p, gdb_layer = split_layer_spec(lyr.path)
        ext = p.suffix.lower()
        try:
            if ext in {".tif", ".tiff", ".img"}:
                raster_payload = _read_raster_for_map(p, bins)
                if raster_payload is not None:
                    parsed_layers.append((-1, lyr, "Raster", raster_payload))
                else:
                    skipped_layers.append(f"{p.name} (栅格读取为空)")
            elif ext in {".csv", ".xlsx", ".xls"}:
                df = pd.read_csv(p) if ext == ".csv" else pd.read_excel(p)
                x_cands = [c for c in df.columns if c.strip().upper() in {"X", "POINT_X", "LON", "LONGITUDE", "经度"}]
                y_cands = [c for c in df.columns if c.strip().upper() in {"Y", "POINT_Y", "LAT", "LATITUDE", "纬度"}]
                if not x_cands or not y_cands:
                    skipped_layers.append(f"{p.name} (缺少 X/Y 列)")
                    continue
                pts = df[[x_cands[0], y_cands[0]]].dropna().values.astype(float)
                parsed_layers.append((3, lyr, "PointTable", (pts, df)))
            elif ext in {".shp", ".gpkg", ".geojson", ".kml", ".gdb"}:
                gj_path = p if (ext == ".geojson" and not gdb_layer) else _to_cached_geojson(lyr.path, ogr2ogr or "ogr2ogr")
                gj = json.loads(gj_path.read_text(encoding="utf-8", errors="replace"))
                feats = gj.get("features") or []
                if not feats:
                    skipped_layers.append(f"{p.name} (无矢量要素)")
                    continue
                gtype = (feats[0].get("geometry") or {}).get("type", "")
                if "Polygon" in gtype:
                    z_rank = 0 if len(feats) <= 10 else 1
                    parsed_layers.append((z_rank, lyr, "Polygon", feats))
                elif "Line" in gtype:
                    parsed_layers.append((2, lyr, "Line", feats))
                elif "Point" in gtype:
                    parsed_layers.append((3, lyr, "Point", feats))
        except Exception as exc:
            skipped_layers.append(f"{p.name} ({str(exc)[:80]})")

    if not parsed_layers:
        plt.close(fig)
        raise ValueError("所选文件中没有可渲染的栅格、矢量几何或含 X/Y 坐标的点位表。")

    parsed_layers.sort(key=lambda x: x[0])

    # ===== 多子图科研组图模式（1x2 双图并列 / 2x2 四联组图） =====
    if spec.layout_mode in {"1x2", "2x2"}:
        n_rows, n_cols = (1, 2) if spec.layout_mode == "1x2" else (2, 2)
        max_panels = n_rows * n_cols
        rasters = [it for it in parsed_layers if it[2] == "Raster"]
        overlays = [it for it in parsed_layers if it[2] != "Raster"]
        # 优先使用用户显式指定的子图映射 panel_paths，其次按栅格/专题层自动分配
        explicit_panels = [p for p in (spec.panel_paths or []) if p]
        if len(explicit_panels) >= 2:
            by_path = {it[1].path: it for it in parsed_layers}
            chosen = [by_path[p] for p in explicit_panels[:max_panels] if p in by_path]
            chosen_set = {id(x) for x in chosen}
            shared = [it for it in parsed_layers if id(it) not in chosen_set and it[2] != "Raster"]
            panel_items = [(c, shared) for c in chosen]
        elif len(rasters) >= 2:
            panel_items = [(r, overlays) for r in rasters[:max_panels]]
        else:
            base_bounds = [it for it in parsed_layers if it[2] == "Polygon" and it[0] == 0]
            thematic = [it for it in parsed_layers if it not in base_bounds]
            if len(thematic) >= 2:
                panel_items = [(t, base_bounds) for t in thematic[:max_panels]]
            else:
                panel_items = []

        if len(panel_items) >= 2:
            plt.close(fig)
            from .symbology import get_matplotlib_cmap

            # 预估首个子图真实数据长宽比，动态反算画布总高以彻底消除标题下方大面积死白
            data_aspect = 1.25
            try:
                _, _, k0, d0 = panel_items[0][0]
                if k0 == "Raster":
                    ext0 = d0[1]
                    data_aspect = max(0.55, min(2.2, (ext0[1] - ext0[0]) / max(ext0[3] - ext0[2], 1e-6)))
            except Exception:
                pass

            fig_w = max(w_in, 9.0 if spec.layout_mode == "1x2" else 9.4)
            col_w = (fig_w * 0.84) / n_cols
            row_h = max(2.4, min(4.2, col_w / max(data_aspect, 0.65)))
            header_h = 1.05 if spec.subtitle else 0.72
            footer_h = 0.82 if spec.show_legend else 0.42
            fig_h = max(3.9, header_h + row_h * n_rows + footer_h)

            mfig, axes = plt.subplots(n_rows, n_cols, figsize=(fig_w, fig_h), dpi=200 if spec.fast_preview else 240, facecolor="#FFFFFF")
            axes_flat = list(np.ravel(axes))
            panel_tags = ["(a)", "(b)", "(c)", "(d)"]
            transformer_m = _build_lonlat_transformer([l.path for l in visible_layers], bins=bins)

            shared_discrete_entries: list[tuple[str, str]] = []
            all_panels_same_discrete = True
            per_panel_handles: list[list[Any]] = []

            for p_idx, ax_p in enumerate(axes_flat):
                if p_idx >= len(panel_items):
                    ax_p.axis("off")
                    per_panel_handles.append([])
                    continue
                main_item, shared_list = panel_items[p_idx]
                _, m_lyr, m_kind, m_data = main_item
                p_obj, gdb_lyr = split_layer_spec(m_lyr.path)
                p_name = m_lyr.label.strip() or (gdb_lyr or p_obj.stem)
                rendered_names.append(p_name)

                ax_p.set_facecolor(theme["bg"])
                p_handles = []
                if m_kind == "Raster":
                    arr_m, ext_m, vmin, vmax = m_data
                    low_n = (p_name + " " + p_obj.name).lower()
                    valid_v = arr_m.compressed()
                    is_disc, cm_obj, norm, disc_entries = _resolve_discrete_raster(valid_v, m_lyr, p_name, p_obj.name)
                    if is_disc and cm_obj is not None:
                        ax_p.imshow(arr_m, extent=ext_m, cmap=cm_obj, norm=norm, alpha=min(max(m_lyr.alpha, 0.1), 1.0), origin="upper", interpolation="nearest", zorder=1)
                        for col_hex, lvl_lbl in disc_entries:
                            p_handles.append(Patch(facecolor=col_hex, edgecolor="#334155", linewidth=0.45, label=lvl_lbl))
                        if not shared_discrete_entries:
                            shared_discrete_entries = list(disc_entries)
                        elif [lbl for _, lbl in disc_entries] != [lbl for _, lbl in shared_discrete_entries]:
                            # 合并同源色板中各自出现的类别
                            seen_lbls = {lbl for _, lbl in shared_discrete_entries}
                            for col_hex, lvl_lbl in disc_entries:
                                if lvl_lbl not in seen_lbls:
                                    shared_discrete_entries.append((col_hex, lvl_lbl))
                                    seen_lbls.add(lvl_lbl)
                    else:
                        all_panels_same_discrete = False
                        def_cm = "terrain" if ("dem" in low_n or "高程" in low_n) else "viridis"
                        cm_obj_c = get_matplotlib_cmap(m_lyr.cmap.strip() or def_cm).copy()
                        cm_obj_c.set_bad(alpha=0.0)
                        im = ax_p.imshow(arr_m, extent=ext_m, cmap=cm_obj_c, vmin=vmin, vmax=vmax, alpha=min(max(m_lyr.alpha, 0.1), 1.0), origin="upper", interpolation="nearest", zorder=1)
                        mfig.colorbar(im, ax=ax_p, fraction=0.036, pad=0.03)
                else:
                    all_panels_same_discrete = False
                if m_kind == "Polygon":
                    ps = []
                    for feat in m_data:
                        g = feat.get("geometry")
                        if not g:
                            continue
                        polys = [g["coordinates"]] if g["type"] == "Polygon" else g["coordinates"]
                        for poly in polys:
                            if poly and len(poly[0]) >= 3:
                                ps.append(MplPolygon(np.array(poly[0])[:, :2], closed=True))
                    if ps:
                        fc = m_lyr.color or pal["polygon_accent"]
                        ax_p.add_collection(PatchCollection(ps, facecolor=fc, edgecolor="#334155", linewidth=0.55, alpha=m_lyr.alpha, zorder=2))
                        ax_p.autoscale_view()
                elif m_kind == "Line":
                    segs = []
                    for feat in m_data:
                        g = feat.get("geometry")
                        if not g:
                            continue
                        lines = [g["coordinates"]] if g["type"] == "LineString" else g["coordinates"]
                        for ln in lines:
                            if len(ln) >= 2:
                                segs.append(np.array(ln)[:, :2])
                    if segs:
                        ax_p.add_collection(LineCollection(segs, colors=m_lyr.color or "#1E4D6B", linewidths=1.0, alpha=m_lyr.alpha, zorder=3))
                        ax_p.autoscale_view()
                elif m_kind == "Point":
                    pts = np.array([f["geometry"]["coordinates"][:2] for f in m_data if f.get("geometry") and f["geometry"].get("coordinates")])
                    if len(pts):
                        ax_p.scatter(pts[:, 0], pts[:, 1], s=14, c=m_lyr.color or "#B85038", edgecolors="#FFFFFF", linewidths=0.4, zorder=4)

                # 叠加共享行政/研究区边界
                for _, s_lyr, s_kind, s_data in shared_list:
                    if s_kind == "Polygon":
                        ps = []
                        for feat in s_data:
                            g = feat.get("geometry")
                            if not g:
                                continue
                            polys = [g["coordinates"]] if g["type"] == "Polygon" else g["coordinates"]
                            for poly in polys:
                                if poly and len(poly[0]) >= 3:
                                    ps.append(MplPolygon(np.array(poly[0])[:, :2], closed=True))
                        if ps:
                            ax_p.add_collection(PatchCollection(ps, facecolor="none", edgecolor="#1E293B", linewidth=0.65, alpha=0.88, zorder=5))
                    elif s_kind == "Point":
                        pts = np.array([f["geometry"]["coordinates"][:2] for f in s_data if f.get("geometry") and f["geometry"].get("coordinates")])
                        if len(pts):
                            ax_p.scatter(pts[:, 0], pts[:, 1], s=10, c="#0F172A", edgecolors="#FFFFFF", linewidths=0.4, zorder=6)

                ax_p.autoscale()
                px0, px1 = ax_p.get_xlim()
                py0, py1 = ax_p.get_ylim()
                psx, psy = max(px1 - px0, 1e-6), max(py1 - py0, 1e-6)
                # 末图底部预留充足纯白安全槽给比例尺，彻底杜绝压盖满幅矩形栅格左下角
                pad_b_p = 0.22 if (spec.show_scalebar and p_idx == len(panel_items) - 1) else 0.08
                ax_p.set_xlim(px0 - psx * 0.06, px1 + psx * 0.06)
                ax_p.set_ylim(py0 - psy * pad_b_p, py1 + psy * 0.07)
                ax_p.set_aspect("equal", adjustable="box")

                is_deg_p = abs(px1 - px0) < 10.0 and abs(py1 - py0) < 10.0
                _apply_journal_frame_and_graticule(ax_p, spec, preset, theme, transformer_m, is_deg_p)
                ax_p.set_title(
                    f"{panel_tags[p_idx]} {p_name}",
                    loc="left",
                    fontsize=preset["label_pt"] + 1.2,
                    fontweight="normal" if theme.get("double_frame") else "bold",
                    color=theme["ink"],
                    pad=7 if theme.get("double_frame") else 5,
                )
                if spec.show_north_arrow and p_idx == 0:
                    # 指北针置于 (a) 图框上方右端安全位，100% 不压盖子图内部数据
                    _draw_north_arrow_outside_header(ax_p, spec.north_style, preset["label_pt"], theme["ink"])
                if spec.show_scalebar and not is_deg_p and p_idx == len(panel_items) - 1:
                    cx0, cx1 = ax_p.get_xlim()
                    cy0, cy1 = ax_p.get_ylim()
                    _draw_scalebar(ax_p, cx0, cx1, cy0, cy1, spec.scale_style, "bl", max(5.4, preset["label_pt"] - 0.6), theme["legend_bg"], theme["ink"])
                per_panel_handles.append(p_handles)

            # 同源离散专题栅格：合并为 1 条底部居中横向共享图例（彻底消除重复色条与内部遮挡）
            use_shared_bottom_legend = bool(spec.show_legend and all_panels_same_discrete and shared_discrete_entries)
            if use_shared_bottom_legend:
                shared_handles = [
                    Patch(facecolor=col_hex, edgecolor="#334155", linewidth=0.45, label=lvl_lbl)
                    for col_hex, lvl_lbl in shared_discrete_entries
                ]
                leg_shared = mfig.legend(
                    handles=shared_handles,
                    loc="lower center",
                    bbox_to_anchor=(0.5, 0.045 if (spec.author_info and spec.author_info.strip()) else 0.018),
                    ncol=min(len(shared_handles), 6),
                    frameon=True,
                    facecolor=theme["legend_bg"],
                    edgecolor=theme["legend_edge"],
                    framealpha=0.95,
                    fontsize=max(6.2, preset["label_pt"] - 0.4),
                    handlelength=1.25,
                    columnspacing=1.2,
                )
                leg_shared.get_frame().set_linewidth(0.55)
            elif spec.show_legend:
                for p_idx, p_handles in enumerate(per_panel_handles):
                    if p_handles and p_idx < len(axes_flat):
                        leg_p = axes_flat[p_idx].legend(
                            handles=p_handles,
                            loc="upper center",
                            bbox_to_anchor=(0.5, -0.14),
                            ncol=min(len(p_handles), 4),
                            frameon=True,
                            facecolor=theme["legend_bg"],
                            edgecolor=theme["legend_edge"],
                            framealpha=0.92,
                            fontsize=max(5.4, preset["label_pt"] - 1.0),
                            handlelength=1.1,
                            labelspacing=0.36,
                        )
                        leg_p.get_frame().set_linewidth(0.55)

            top_margin = max(0.76, 1.0 - (header_h / fig_h))
            bot_margin = min(0.24, (footer_h / fig_h) + (0.04 if (spec.author_info and spec.author_info.strip()) else 0.0))
            mfig.subplots_adjust(left=0.08, right=0.97, bottom=bot_margin, top=top_margin, wspace=0.22, hspace=0.28)
            title_y = min(0.965, top_margin + (0.105 if spec.subtitle else 0.075))
            mfig.suptitle(
                spec.title,
                fontsize=preset["title_pt"] + 0.5,
                fontweight="normal" if theme.get("double_frame") else "bold",
                color=theme["ink"],
                y=title_y,
            )
            if spec.subtitle:
                mfig.text(0.5, title_y - 0.048, spec.subtitle, ha="center", fontsize=preset["label_pt"], color=theme["muted"])
            if spec.author_info and spec.author_info.strip():
                mfig.text(
                    0.97, 0.008, spec.author_info.strip(),
                    ha="right", va="bottom",
                    fontsize=max(6.2, preset["label_pt"] - 0.6),
                    color=theme["muted"], linespacing=1.3,
                )

            from .recipes import sanitize_output_stem, unique_output_path

            if spec.fast_preview:
                out_png = out_dir / "_live_preview.png"
                mfig.savefig(out_png, dpi=220, facecolor="#FFFFFF", bbox_inches="tight", pad_inches=0.14)
                plt.close(mfig)
                return {
                    "ok": True,
                    "fast_preview": True,
                    "layout_mode": spec.layout_mode,
                    "panel_count": len(panel_items),
                    "preview_png": str(out_png),
                    "publication_pdf": "",
                    "native_aprx_script": "",
                    "rendered_layers": rendered_names,
                    "skipped_layers": skipped_layers,
                    "preset": preset,
                }

            base_stem = sanitize_output_stem(spec.title, fallback="科研组图")
            out_png = unique_output_path(out_dir, f"{base_stem}_{spec.layout_mode}", ".png")
            out_pdf = unique_output_path(out_dir, f"{base_stem}_{spec.layout_mode}_{spec.export_dpi}dpi", ".pdf")
            mfig.savefig(out_png, dpi=360, facecolor="#FFFFFF", bbox_inches="tight", pad_inches=0.14)
            mfig.savefig(out_pdf, dpi=spec.export_dpi, facecolor="#FFFFFF", bbox_inches="tight", pad_inches=0.14)
            plt.close(mfig)
            aprx_script = _write_native_aprx_script(spec, out_dir)
            return {
                "ok": True,
                "layout_mode": spec.layout_mode,
                "panel_count": len(panel_items),
                "preview_png": str(out_png),
                "publication_pdf": str(out_pdf),
                "native_aprx_script": str(aprx_script),
                "rendered_layers": rendered_names,
                "skipped_layers": skipped_layers,
                "preset": preset,
            }

    cbar_drawn = False

    for z_idx, (rank, lyr, kind, data) in enumerate(parsed_layers, start=1):
        p_obj, gdb_lyr = split_layer_spec(lyr.path)
        raw_name = lyr.label.strip() or (gdb_lyr or p_obj.stem)
        short_label = raw_name if len(raw_name) <= 16 else f"{raw_name[:15]}…"
        rendered_names.append(raw_name)

        if kind == "Raster":
            from .symbology import get_matplotlib_cmap

            arr_masked, extent, vmin, vmax = data
            low_n = (raw_name + " " + p_obj.name).lower()
            valid_vals = arr_masked.compressed()
            is_disc, cmap_disc, norm_disc, disc_entries = _resolve_discrete_raster(valid_vals, lyr, raw_name, p_obj.name)

            if is_disc and cmap_disc is not None:
                ax.imshow(
                    arr_masked,
                    extent=extent,
                    cmap=cmap_disc,
                    norm=norm_disc,
                    alpha=min(max(lyr.alpha, 0.1), 1.0),
                    origin="upper",
                    interpolation="nearest",
                    zorder=z_idx,
                )
                if spec.show_legend:
                    for col_hex, lvl_lbl in disc_entries:
                        lbl_txt = lvl_lbl if lyr.discrete_labels else f"{short_label} · {lvl_lbl}"
                        legend_handles.append(
                            Patch(facecolor=col_hex, edgecolor="#334155", linewidth=0.45, label=lbl_txt)
                        )
            else:
                default_cmap = "terrain" if ("dem" in low_n or "高程" in low_n) else ("YlOrRd" if ("slope" in low_n or "坡度" in low_n) else "viridis")
                cmap_name = lyr.cmap.strip() or default_cmap
                cmap_obj = get_matplotlib_cmap(cmap_name).copy()
                cmap_obj.set_bad(alpha=0.0)
                im = ax.imshow(
                    arr_masked,
                    extent=extent,
                    cmap=cmap_obj,
                    vmin=vmin,
                    vmax=vmax,
                    alpha=min(max(lyr.alpha, 0.1), 1.0),
                    origin="upper",
                    interpolation="nearest",
                    zorder=z_idx,
                )
                if not cbar_drawn and spec.show_legend:
                    cax = fig.add_axes([0.77, 0.16, 0.018, 0.26])
                    cb = fig.colorbar(im, cax=cax)
                    cb.ax.tick_params(labelsize=preset["label_pt"] - 0.5, length=2.5)
                    cb.set_label(short_label, fontsize=preset["label_pt"], color="#1F2937")
                    cbar_drawn = True
            continue

        if kind == "Polygon":
            patches = []
            label_anchors = []
            for feat in data:
                geom = feat.get("geometry")
                if not geom:
                    continue
                polys = [geom["coordinates"]] if geom["type"] == "Polygon" else geom["coordinates"]
                all_pts = []
                for poly in polys:
                    if poly and len(poly[0]) >= 3:
                        arr = np.array(poly[0])[:, :2]
                        patches.append(MplPolygon(arr, closed=True))
                        all_pts.append(arr)
                if lyr.label_field and all_pts:
                    val = (feat.get("properties") or {}).get(lyr.label_field)
                    if val:
                        cat = np.vstack(all_pts)
                        label_anchors.append((float(cat[:, 0].mean()), float(cat[:, 1].mean()), str(val)))
            if not patches:
                continue
            is_base = (poly_count == 0 and rank == 0)
            has_raster = any(k == "Raster" for _, _, k, _ in parsed_layers)
            face = lyr.color or (pal["polygon_base"] if is_base else accent_cycle[(poly_count - (1 if poly_count > 0 else 0)) % len(accent_cycle)])
            edge = "#334155" if is_base else "#2D3748"
            lw = 0.95 if is_base else 0.5
            # 若存在底图栅格或调用方明确设置了低透明度（如边界层 alpha<=0.25），严格保留低填充透明并独立绘清晰边线
            if lyr.alpha <= 0.25 or (is_base and has_raster):
                fill_alpha = min(lyr.alpha, 0.12) if (is_base and has_raster) else lyr.alpha
                if fill_alpha > 0.01:
                    ax.add_collection(PatchCollection(patches, facecolor=face, edgecolor="none", alpha=fill_alpha, zorder=z_idx))
                ax.add_collection(PatchCollection(patches, facecolor="none", edgecolor=edge, linewidths=lw, alpha=0.95, zorder=z_idx + 0.5))
                legend_handles.append(Patch(facecolor="none" if fill_alpha <= 0.12 else face, edgecolor=edge, linewidth=1.0, alpha=0.95, label=f"{short_label} ({len(data)})"))
            else:
                # 若面图层包含数值评价/统计字段且要素>=5，自动启用五分位分级填色（Choropleth）
                choro_field = None
                choro_vals = None
                if len(data) >= 5 and len(patches) == len(data):
                    cands = ([lyr.value_field.strip()] if lyr.value_field.strip() else []) + [
                        "N_score", "score", "Score", "density", "Density", "value", "VALUE", "index", "GDP", "pop", "指数", "密度", "容量", "得分"
                    ]
                    p0 = (data[0].get("properties") or {})
                    for cf in cands:
                        if cf in p0:
                            try:
                                vs = np.array([float((f.get("properties") or {}).get(cf)) for f in data], dtype=float)
                                if np.all(np.isfinite(vs)) and len(np.unique(np.round(vs, 4))) >= 3:
                                    choro_field, choro_vals = cf, vs
                                    break
                            except (TypeError, ValueError):
                                pass
                alpha_val = min(lyr.alpha, 0.72) if poly_count >= 2 else min(lyr.alpha, 0.85)
                if choro_field and choro_vals is not None:
                    q_edges = np.quantile(choro_vals, [0.0, 0.2, 0.4, 0.6, 0.8, 1.0])
                    q_cols = ["#f7fbff", "#c6dbef", "#6baed6", "#2171b5", "#084594"] if lyr.cmap == "cividis_lv" else ["#eff3ff", "#bdd7e7", "#6baed6", "#3182bd", "#08519c"]
                    q_tags = ["低", "较低", "一般", "较高", "高"]
                    bins_idx = np.clip(np.digitize(choro_vals, q_edges[1:-1], right=True), 0, 4)
                    f_colors = [q_cols[i] for i in bins_idx]
                    ax.add_collection(PatchCollection(patches, facecolor=f_colors, edgecolor=edge, linewidths=max(lw, 0.45), alpha=alpha_val, zorder=z_idx))
                    for ci in range(5):
                        legend_handles.append(
                            Patch(facecolor=q_cols[ci], edgecolor=edge, linewidth=0.5, alpha=alpha_val, label=f"{choro_field}: {q_edges[ci]:.1f}–{q_edges[ci+1]:.1f} ({q_tags[ci]})")
                        )
                else:
                    ax.add_collection(PatchCollection(patches, facecolor=face, edgecolor=edge, linewidths=lw, alpha=alpha_val, zorder=z_idx))
                    legend_handles.append(Patch(facecolor=face, edgecolor=edge, linewidth=0.7, alpha=alpha_val, label=f"{short_label} ({len(data)})"))
            for lx, ly, ltxt in label_anchors[:25]:
                ax.text(
                    lx, ly, ltxt, fontsize=preset["label_pt"] + 1.0, fontweight="bold", color="#1E3A5F",
                    ha="center", va="center",
                    bbox=dict(boxstyle="round,pad=0.15", facecolor="#FAF9F5", edgecolor="none", alpha=0.72),
                    zorder=z_idx + 12,
                )
            poly_count += 1

        elif kind == "Line":
            lines = []
            line_weights = []
            w_field = None
            if len(data) >= 5:
                p0 = data[0].get("properties") or {}
                line_cands = ([lyr.value_field.strip()] if lyr.value_field.strip() else []) + [
                    "grid_code", "GRID_CODE", "flow", "weight", "grade", "level", "rank", "CLASS", "WIDTH", "流量", "等级", "权重"
                ]
                for cf in line_cands:
                    if cf in p0:
                        try:
                            ws = [float((f.get("properties") or {}).get(cf)) for f in data]
                            if all(np.isfinite(ws)) and len(set(round(x, 3) for x in ws)) >= 3 and min(ws) >= 0:
                                w_field = cf
                                break
                        except (TypeError, ValueError):
                            pass
            for feat in data:
                geom = feat.get("geometry")
                if not geom:
                    continue
                wv = float((feat.get("properties") or {}).get(w_field, 1.0)) if w_field else 1.0
                if geom["type"] == "LineString":
                    lines.append(np.array(geom["coordinates"])[:, :2])
                    line_weights.append(wv)
                elif geom["type"] == "MultiLineString":
                    for seg in geom["coordinates"]:
                        lines.append(np.array(seg)[:, :2])
                        line_weights.append(wv)
            if not lines:
                continue
            color = lyr.color or pal["line"]
            if w_field and line_weights:
                wa = np.asarray(line_weights, dtype=float)
                wmin, wmax = float(wa.min()), float(wa.max())
                lws = 0.45 + 1.35 * (wa - wmin) / max(wmax - wmin, 1e-6)
                ax.add_collection(LineCollection(lines, colors=color, linewidths=lws.tolist(), alpha=lyr.alpha, zorder=z_idx + 1))
                legend_handles.append(Line2D([0], [0], color=color, lw=1.4, label=f"{short_label} (按{w_field}分级)"))
            else:
                ax.add_collection(LineCollection(lines, colors=color, linewidths=0.45, alpha=lyr.alpha, zorder=z_idx + 1))
                legend_handles.append(Line2D([0], [0], color=color, lw=1.1, label=f"{short_label} ({len(data)})"))

        elif kind == "Point":
            coords = []
            props_list = []
            for feat in data:
                geom = feat.get("geometry")
                if not geom:
                    continue
                pr = feat.get("properties") or {}
                if geom["type"] == "Point":
                    coords.append(geom["coordinates"][:2])
                    props_list.append(pr)
                elif geom["type"] == "MultiPoint":
                    for pt in geom["coordinates"]:
                        coords.append(pt[:2])
                        props_list.append(pr)
            if not coords:
                continue
            arr = np.array(coords)
            # 自动识别数值评价字段并启用五分位分级渐变点符号（Graduated Colors）
            grad_field = None
            grad_vals = None
            cand_fields = ["N_score", "n_score", "walkability", "Walk_Raw", "Basic_W", "score", "Score", "VALUE", "value"]
            if props_list:
                sample_keys = list(props_list[0].keys())
                for cf in cand_fields:
                    if cf in sample_keys:
                        try:
                            vs = np.array([float(p.get(cf)) for p in props_list], dtype=float)
                            if np.all(np.isfinite(vs)) and len(np.unique(np.round(vs, 4))) >= 5:
                                grad_field = cf
                                grad_vals = vs
                                break
                        except (TypeError, ValueError):
                            pass

            if grad_field is not None and grad_vals is not None:
                q_cuts = [float(np.quantile(grad_vals, q)) for q in (0.2, 0.4, 0.6, 0.8)]
                bins_idx = np.digitize(grad_vals, q_cuts)  # 0..4 (低->高)
                grad_colors = ["#d73027", "#fc8d59", "#fee08b", "#91cf60", "#1a9850"]
                grad_sizes = [12, 15, 18, 22, 27]
                edges = [float(grad_vals.min()), *q_cuts, float(grad_vals.max())]
                tier_names = ["低", "较低", "一般", "较高", "高"]
                for b_i in range(5):
                    bm = bins_idx == b_i
                    if not np.any(bm):
                        continue
                    ax.scatter(
                        arr[bm, 0], arr[bm, 1],
                        s=grad_sizes[b_i], marker="o",
                        facecolor=grad_colors[b_i], edgecolor="#1E293B",
                        linewidths=0.35, alpha=min(max(lyr.alpha, 0.75), 0.96),
                        zorder=z_idx + 3 + b_i * 0.1,
                    )
                    legend_handles.append(
                        Line2D(
                            [0], [0], marker="o", color="w",
                            markerfacecolor=grad_colors[b_i], markeredgecolor="#1E293B", markeredgewidth=0.4,
                            markersize=5.2 + b_i * 0.45,
                            label=f"{grad_field}: {edges[b_i]:.1f}–{edges[b_i+1]:.1f} ({tier_names[b_i]})",
                        )
                    )
            else:
                color = lyr.color or (pal["point_secondary"] if point_count == 0 else pal["point_primary"])
                mk = lyr.marker if lyr.marker else ("s" if point_count == 0 else "*")
                sz = lyr.size if lyr.size else (16 if point_count == 0 else 70)
                ax.scatter(arr[:, 0], arr[:, 1], s=sz, marker=mk, facecolor=color, edgecolor="#FFFFFF", linewidths=0.5, alpha=lyr.alpha, zorder=z_idx + 3)
                legend_handles.append(
                    Line2D([0], [0], marker=mk, color="w", markerfacecolor=color, markeredgecolor="#FFFFFF", markersize=6.5, label=f"{short_label} ({len(arr)})")
                )
            point_count += 1

        elif kind == "PointTable":
            pts, df = data
            color = lyr.color or pal["point_primary"]
            mk = "*" if len(pts) <= 20 else "o"
            sz = 95 if len(pts) <= 20 else 18
            ax.scatter(pts[:, 0], pts[:, 1], s=sz, marker=mk, facecolor=color, edgecolor="#FFFFFF", linewidths=0.6, alpha=0.85, zorder=z_idx + 5)
            if len(pts) <= 15:
                for i, (px, py) in enumerate(pts, start=1):
                    ax.annotate(
                        f"P{i}", (px, py), xytext=(4, 3), textcoords="offset points",
                        fontsize=preset["label_pt"], fontweight="bold", color="#1E293B",
                        bbox=dict(boxstyle="round,pad=0.12", facecolor="#FFFFFF", edgecolor=color, lw=0.45, alpha=0.88),
                        zorder=z_idx + 6,
                    )
            legend_handles.append(
                Line2D([0], [0], marker=mk, color="w", markerfacecolor=color, markeredgecolor="#FFFFFF", markersize=7.5, label=f"{short_label} ({len(pts)})")
            )
            point_count += 1

    ax.autoscale()
    xmin, xmax = ax.get_xlim()
    ymin, ymax = ax.get_ylim()
    span_x = max(xmax - xmin, 1e-6)
    span_y = max(ymax - ymin, 1e-6)
    aspect_data = span_x / span_y

    # 要素优先动态外扩图框（Element-First Framing）：
    # 先根据图例条目数/所在象限、比例尺与指北针位置主动外扩四边留白，
    # 确保所有整饰要素与数据本体 0 像素压盖后再画图框与经纬网。
    pad_l = 0.085 if aspect_data < 0.78 else 0.065
    pad_r = 0.085 if aspect_data < 0.78 else 0.065
    pad_b = 0.095 if aspect_data > 1.35 else 0.080
    pad_t = 0.085 if aspect_data > 1.35 else 0.075

    if spec.show_legend and legend_handles:
        leg_loc = spec.legend_loc or "inside_br"
        n_leg = len(legend_handles)
        max_lbl = max((len(str(getattr(h, "get_label", lambda: "")())) for h in legend_handles), default=10)
        ext_x = min(0.28, 0.14 + max_lbl * 0.0065)
        ext_y = min(0.24, 0.09 + n_leg * 0.022)
        if spec.legend_xy and len(spec.legend_xy) >= 2:
            lx, ly = float(spec.legend_xy[0]), float(spec.legend_xy[1])
            if lx < 0.42:
                pad_l = max(pad_l, ext_x)
            elif lx > 0.58:
                pad_r = max(pad_r, ext_x)
            if ly < 0.42:
                pad_b = max(pad_b, ext_y)
            elif ly > 0.58:
                pad_t = max(pad_t, ext_y)
        elif leg_loc == "inside_bl":
            pad_l = max(pad_l, ext_x)
            pad_b = max(pad_b, ext_y)
        elif leg_loc == "inside_br":
            pad_r = max(pad_r, ext_x)
            pad_b = max(pad_b, ext_y)
        elif leg_loc == "inside_tr":
            pad_r = max(pad_r, ext_x)
            pad_t = max(pad_t, ext_y)

    if spec.show_scalebar:
        if spec.scale_xy and len(spec.scale_xy) >= 2:
            if float(spec.scale_xy[1]) < 0.4:
                pad_b = max(pad_b, 0.14)
            else:
                pad_t = max(pad_t, 0.13)
        elif spec.scale_loc in {"bl", "br"}:
            pad_b = max(pad_b, 0.14)
        else:
            pad_t = max(pad_t, 0.13)

    if spec.show_north_arrow:
        if spec.north_xy and len(spec.north_xy) >= 2:
            nx_v, ny_v = float(spec.north_xy[0]), float(spec.north_xy[1])
            if nx_v < 0.35:
                pad_l = max(pad_l, 0.11)
            elif nx_v > 0.65:
                pad_r = max(pad_r, 0.11)
            if ny_v > 0.65:
                pad_t = max(pad_t, 0.13)
            elif ny_v < 0.35:
                pad_b = max(pad_b, 0.13)
        else:
            nloc = spec.north_loc or "tr"
            if nloc in {"tr", "br"}:
                pad_r = max(pad_r, 0.12)
            else:
                pad_l = max(pad_l, 0.12)
            if nloc in {"tr", "tl"}:
                pad_t = max(pad_t, 0.15)
            else:
                pad_b = max(pad_b, 0.15)

    # 若包含满幅矩形栅格，额外保障底部比例尺与顶部指北针的零压盖安全区
    has_dense_raster = False
    for _, _, k_r, d_r in parsed_layers:
        if k_r == "Raster":
            arr_chk = d_r[0]
            if arr_chk.size > 0 and (arr_chk.count() / float(arr_chk.size)) > 0.78:
                has_dense_raster = True
                break
    if has_dense_raster:
        if spec.show_scalebar:
            pad_b = max(pad_b, 0.20)
        if spec.show_north_arrow:
            pad_t = max(pad_t, 0.18)

    ax.set_xlim(xmin - span_x * pad_l, xmax + span_x * pad_r)
    ax.set_ylim(ymin - span_y * pad_b, ymax + span_y * pad_t)
    ax.set_aspect("equal")

    # 期刊图框 + 经纬网/投影网格实时密度与模式
    is_deg = abs(xmax - xmin) < 10.0 and abs(ymax - ymin) < 10.0
    transformer = _build_lonlat_transformer([l.path for l in visible_layers], bins=bins)
    _apply_journal_frame_and_graticule(ax, spec, preset, theme, transformer, is_deg)

    if spec.show_north_arrow:
        _draw_north_arrow(ax, spec.north_style, spec.north_loc, preset["label_pt"], theme["ink"], xy=spec.north_xy)

    if spec.show_scalebar and not is_deg:
        cur_x0, cur_x1 = ax.get_xlim()
        cur_y0, cur_y1 = ax.get_ylim()
        _draw_scalebar(
            ax, cur_x0, cur_x1, cur_y0, cur_y1,
            spec.scale_style, spec.scale_loc, preset["label_pt"], theme["legend_bg"], theme["ink"],
            xy=spec.scale_xy,
        )

    ax.apply_aspect()
    ax_pos = ax.get_position()
    title_x = ax_pos.x0
    title_y = min(0.955, ax_pos.y1 + (0.058 if spec.subtitle else 0.036))
    title_weight = "normal" if theme.get("double_frame") else "bold"
    fig.text(title_x, title_y, spec.title, fontsize=preset["title_pt"], fontweight=title_weight, color=theme["ink"])
    if spec.subtitle:
        fig.text(title_x, ax_pos.y1 + 0.022, spec.subtitle, fontsize=max(5.8, preset["label_pt"] - 0.1), color=theme["muted"])
    if spec.author_info and spec.author_info.strip():
        fig.text(
            0.96, 0.015, spec.author_info.strip(),
            ha="right", va="bottom",
            fontsize=max(6.2, preset["label_pt"] - 0.5),
            color=theme["muted"], linespacing=1.35,
        )

    if spec.show_legend and legend_handles:
        leg_fs = max(5.4, preset["label_pt"] - 0.4)
        leg_title_fs = max(6.0, preset["label_pt"] + 0.1)
        leg_loc = spec.legend_loc or "inside_br"
        if spec.legend_xy and len(spec.legend_xy) >= 2:
            lx = max(0.02, min(0.98, float(spec.legend_xy[0])))
            ly = max(0.02, min(0.98, float(spec.legend_xy[1])))
            anchor_loc = (
                ("upper " if ly > 0.62 else ("lower " if ly < 0.38 else "center "))
                + ("right" if lx > 0.62 else ("left" if lx < 0.38 else "center"))
            )
            if anchor_loc == "center center":
                anchor_loc = "center"
            leg = ax.legend(
                handles=legend_handles,
                loc=anchor_loc,
                bbox_to_anchor=(lx, ly),
                frameon=True,
                facecolor=theme["legend_bg"],
                edgecolor=theme["legend_edge"],
                framealpha=0.91,
                fontsize=leg_fs,
                title="图例 / Legend",
                title_fontsize=leg_title_fs,
                labelspacing=0.55,
                handletextpad=0.5,
                borderpad=0.55,
            )
            leg.get_frame().set_linewidth(0.55)
            leg.set_zorder(26)

        # 实测图例包围盒碰撞二次校验（get_window_extent）：若图例仍侵入数据外包，自动微扩对应侧留白 1 次
        if spec.legend_loc not in {"outside_right", "outside_bottom"}:
            try:
                fig.canvas.draw()
                rend = fig.canvas.get_renderer()
                leg_bbox = leg.get_window_extent(renderer=rend).transformed(ax.transData.inverted())
                ov_x = max(0.0, min(leg_bbox.x1, xmax) - max(leg_bbox.x0, xmin))
                ov_y = max(0.0, min(leg_bbox.y1, ymax) - max(leg_bbox.y0, ymin))
                leg_w = max(leg_bbox.x1 - leg_bbox.x0, 1e-6)
                leg_h = max(leg_bbox.y1 - leg_bbox.y0, 1e-6)
                if (ov_x * ov_y) / (leg_w * leg_h) > 0.25:
                    cx_cur0, cx_cur1 = ax.get_xlim()
                    cy_cur0, cy_cur1 = ax.get_ylim()
                    leg_cx = 0.5 * (leg_bbox.x0 + leg_bbox.x1)
                    leg_cy = 0.5 * (leg_bbox.y0 + leg_bbox.y1)
                    if leg_cx < 0.5 * (cx_cur0 + cx_cur1):
                        cx_cur0 -= span_x * 0.14
                    else:
                        cx_cur1 += span_x * 0.14
                    if leg_cy < 0.5 * (cy_cur0 + cy_cur1):
                        cy_cur0 -= span_y * 0.10
                    else:
                        cy_cur1 += span_y * 0.10
                    ax.set_xlim(cx_cur0, cx_cur1)
                    ax.set_ylim(cy_cur0, cy_cur1)
            except Exception:
                pass
        elif leg_loc == "outside_right":
            leg = ax.legend(
                handles=legend_handles,
                loc="upper left",
                bbox_to_anchor=(1.025, 1.0),
                borderaxespad=0.0,
                frameon=True,
                facecolor=theme["legend_bg"],
                edgecolor=theme["legend_edge"],
                framealpha=0.95,
                fontsize=leg_fs,
                title="图例 / Legend",
                title_fontsize=leg_title_fs,
                labelspacing=0.68,
            )
            leg.get_frame().set_linewidth(0.6)
        elif leg_loc == "outside_bottom":
            ncol = min(3, max(2, len(legend_handles) // 2))
            leg = ax.legend(
                handles=legend_handles,
                loc="upper center",
                bbox_to_anchor=(0.5, -0.11),
                ncol=ncol,
                frameon=True,
                facecolor=theme["legend_bg"],
                edgecolor=theme["legend_edge"],
                framealpha=0.95,
                fontsize=leg_fs,
                labelspacing=0.55,
                columnspacing=1.0,
            )
            leg.get_frame().set_linewidth(0.6)
        else:
            inner_map = {
                "inside_br": "lower right",
                "inside_bl": "lower left",
                "inside_tr": "upper right",
            }
            leg = ax.legend(
                handles=legend_handles,
                loc=inner_map.get(leg_loc, "lower right"),
                frameon=True,
                facecolor=theme["legend_bg"],
                edgecolor=theme["legend_edge"],
                framealpha=0.90,
                fontsize=leg_fs,
                title="图例 / Legend",
                title_fontsize=leg_title_fs,
                labelspacing=0.55,
                handletextpad=0.5,
                borderpad=0.55,
            )
            leg.get_frame().set_linewidth(0.55)
            leg.set_zorder(26)

        # 实测图例包围盒碰撞二次校验（get_window_extent）：若图例仍侵入数据外包，自动微扩对应侧留白 1 次
        if spec.legend_loc not in {"outside_right", "outside_bottom"}:
            try:
                fig.canvas.draw()
                rend = fig.canvas.get_renderer()
                leg_bbox = leg.get_window_extent(renderer=rend).transformed(ax.transData.inverted())
                ov_x = max(0.0, min(leg_bbox.x1, xmax) - max(leg_bbox.x0, xmin))
                ov_y = max(0.0, min(leg_bbox.y1, ymax) - max(leg_bbox.y0, ymin))
                leg_w = max(leg_bbox.x1 - leg_bbox.x0, 1e-6)
                leg_h = max(leg_bbox.y1 - leg_bbox.y0, 1e-6)
                if (ov_x * ov_y) / (leg_w * leg_h) > 0.25:
                    cx_cur0, cx_cur1 = ax.get_xlim()
                    cy_cur0, cy_cur1 = ax.get_ylim()
                    leg_cx = 0.5 * (leg_bbox.x0 + leg_bbox.x1)
                    leg_cy = 0.5 * (leg_bbox.y0 + leg_bbox.y1)
                    if leg_cx < 0.5 * (cx_cur0 + cx_cur1):
                        cx_cur0 -= span_x * 0.14
                    else:
                        cx_cur1 += span_x * 0.14
                    if leg_cy < 0.5 * (cy_cur0 + cy_cur1):
                        cy_cur0 -= span_y * 0.10
                    else:
                        cy_cur1 += span_y * 0.10
                    ax.set_xlim(cx_cur0, cx_cur1)
                    ax.set_ylim(cy_cur0, cy_cur1)
            except Exception:
                pass

    from .recipes import sanitize_output_stem, unique_output_path

    if spec.fast_preview:
        out_png = out_dir / "_live_preview.png"
        fig.savefig(out_png, dpi=240, facecolor="#FFFFFF", bbox_inches="tight", pad_inches=0.14)
        plt.close(fig)
        return {
            "ok": True,
            "fast_preview": True,
            "preview_png": str(out_png),
            "publication_pdf": "",
            "native_aprx_script": "",
            "rendered_layers": rendered_names,
            "skipped_layers": skipped_layers,
            "preset": preset,
        }

    base_stem = sanitize_output_stem(spec.title, fallback="研究区空间分布专题图")
    out_png = unique_output_path(out_dir, base_stem, ".png")
    out_pdf = unique_output_path(out_dir, f"{base_stem}_{spec.export_dpi}dpi", ".pdf")
    fig.savefig(out_png, dpi=400, facecolor="#FFFFFF", bbox_inches="tight", pad_inches=0.14)
    fig.savefig(out_pdf, dpi=spec.export_dpi, facecolor="#FFFFFF", bbox_inches="tight", pad_inches=0.14)
    plt.close(fig)

    aprx_script = _write_native_aprx_script(spec, out_dir)
    return {
        "ok": True,
        "preview_png": str(out_png),
        "publication_pdf": str(out_pdf),
        "native_aprx_script": str(aprx_script),
        "rendered_layers": rendered_names,
        "skipped_layers": skipped_layers,
        "preset": preset,
    }


def analyze_map_layout(layer_paths: list[str]) -> dict[str, Any]:
    """
    确定性空间版面感知器（16×16 占用网格 + 数据质心 + 视觉重心对角平衡）：
    无需多模态眼睛即可精确计算数据主体分布、图幅长宽比、四角空白率，
    并推荐零碰撞的最优 legend_xy / north_xy / scale_xy 归一化坐标。
    """
    bins = detect_toolchain(fast=True)["binaries"]
    ogr2ogr = bins.get("ogr2ogr")

    xs_all: list[float] = []
    ys_all: list[float] = []
    for raw in layer_paths:
        src_path, _ = split_layer_spec(raw)
        if not src_path.exists():
            continue
        suf = src_path.suffix.lower()
        if suf in {".tif", ".tiff", ".img"}:
            ras = _read_raster_for_map(src_path, bins)
            if ras is not None:
                arr_m, ext, _, _ = ras
                h, w = arr_m.shape
                step_r = max(1, h // 48)
                step_c = max(1, w // 48)
                sub = arr_m[::step_r, ::step_c]
                rr, cc = np.nonzero(~np.ma.getmaskarray(sub))
                if rr.size:
                    sh, sw = sub.shape
                    px = ext[0] + (cc + 0.5) / max(sw, 1) * (ext[1] - ext[0])
                    py = ext[3] - (rr + 0.5) / max(sh, 1) * (ext[3] - ext[2])
                    xs_all.extend(px.tolist())
                    ys_all.extend(py.tolist())
        elif suf in {".shp", ".geojson", ".gpkg", ".gdb"}:
            try:
                gj_path = src_path if suf == ".geojson" else (_to_cached_geojson(raw, ogr2ogr) if ogr2ogr else None)
                if gj_path and gj_path.exists():
                    gj = json.loads(gj_path.read_text(encoding="utf-8", errors="ignore"))
                    feats = gj.get("features") or []
                    step = max(1, len(feats) // 300)
                    def _walk(coords: Any) -> None:
                        if not coords:
                            return
                        if isinstance(coords[0], (int, float)) and len(coords) >= 2:
                            xs_all.append(float(coords[0]))
                            ys_all.append(float(coords[1]))
                        elif isinstance(coords[0], list):
                            s = max(1, len(coords) // 16)
                            for c in coords[::s]:
                                _walk(c)
                    for ft in feats[::step]:
                        g = ft.get("geometry") or {}
                        _walk(g.get("coordinates"))
            except Exception:
                continue

    if len(xs_all) < 2:
        return {
            "ok": True,
            "centroid_norm": [0.5, 0.5],
            "aspect_ratio": 1.0,
            "figure_ground_ratio": 0.5,
            "corner_whitespace": {"tl": 0.5, "tr": 0.5, "bl": 0.5, "br": 0.5},
            "recommended": {"legend_xy": [0.96, 0.04], "north_xy": [0.93, 0.90], "scale_xy": [0.16, 0.07]},
            "note": "未提取到足够几何点，返回默认平衡推荐坐标。",
        }

    xa = np.asarray(xs_all, dtype=np.float64)
    ya = np.asarray(ys_all, dtype=np.float64)
    xmin, xmax = float(xa.min()), float(xa.max())
    ymin, ymax = float(ya.min()), float(ya.max())
    span_x = max(xmax - xmin, 1e-6)
    span_y = max(ymax - ymin, 1e-6)
    dx, dy = span_x * 0.05, span_y * 0.06
    x0, x1 = xmin - dx, xmax + dx
    y0, y1 = ymin - dy, ymax + dy

    nx = np.clip((xa - x0) / (x1 - x0), 0.0, 0.9999)
    ny = np.clip((ya - y0) / (y1 - y0), 0.0, 0.9999)
    cx, cy = float(nx.mean()), float(ny.mean())
    aspect = round(span_x / span_y, 3)

    # 16×16 占用网格（row=0 为底，row=15 为顶）
    grid_n = 16
    occ = np.zeros((grid_n, grid_n), dtype=np.int32)
    cols = np.clip((nx * grid_n).astype(int), 0, grid_n - 1)
    rows = np.clip((ny * grid_n).astype(int), 0, grid_n - 1)
    occ[rows, cols] = 1
    fg_ratio = round(float(occ.mean()), 3)

    # 四角候选区空白率（每个角取 5×5 区域）
    ws = {
        "bl": round(1.0 - float(occ[0:5, 0:5].mean()), 3),
        "br": round(1.0 - float(occ[0:5, 11:16].mean()), 3),
        "tl": round(1.0 - float(occ[11:16, 0:5].mean()), 3),
        "tr": round(1.0 - float(occ[11:16, 11:16].mean()), 3),
    }

    # 图例优先选空白率最高且与数据质心远离的底角/顶角
    corner_centers = {"bl": (0.15, 0.15), "br": (0.85, 0.15), "tl": (0.15, 0.85), "tr": (0.85, 0.85)}
    def _leg_score(ck: str) -> float:
        kx, ky = corner_centers[ck]
        dist_bal = ((kx - cx) ** 2 + (ky - cy) ** 2) ** 0.5
        bottom_bonus = 0.08 if ck in {"bl", "br"} else 0.0
        return ws[ck] * 0.72 + dist_bal * 0.28 + bottom_bonus

    leg_corner = max(ws.keys(), key=_leg_score)
    # 指北针优先选顶角且不与图例冲突
    north_cands = [k for k in ("tr", "tl", "br", "bl") if k != leg_corner]
    north_corner = max(north_cands, key=lambda k: ws[k] + (0.15 if k in {"tr", "tl"} else 0.0))
    # 比例尺优先选底角且不与图例/指北针冲突
    scale_cands = [k for k in ("bl", "br", "tl", "tr") if k not in {leg_corner, north_corner}]
    scale_corner = max(scale_cands, key=lambda k: ws[k] + (0.15 if k in {"bl", "br"} else 0.0))

    leg_anchor = {"bl": [0.03, 0.04], "br": [0.97, 0.04], "tl": [0.03, 0.96], "tr": [0.97, 0.96]}[leg_corner]
    north_anchor = {"tr": [0.93, 0.90], "tl": [0.07, 0.90], "br": [0.93, 0.14], "bl": [0.07, 0.14]}[north_corner]
    scale_anchor = {"bl": [0.18, 0.07], "br": [0.80, 0.07], "tl": [0.18, 0.91], "tr": [0.80, 0.91]}[scale_corner]

    return {
        "ok": True,
        "centroid_norm": [round(cx, 3), round(cy, 3)],
        "aspect_ratio": aspect,
        "figure_ground_ratio": fg_ratio,
        "corner_whitespace": ws,
        "recommended": {
            "legend_corner": leg_corner,
            "north_corner": north_corner,
            "scale_corner": scale_corner,
            "legend_xy": leg_anchor,
            "north_xy": north_anchor,
            "scale_xy": scale_anchor,
        },
        "note": f"质心({cx:.2f},{cy:.2f}) · 长宽比 {aspect:.2f} · 推荐图例={leg_corner}(空白{int(ws[leg_corner]*100)}%)、指北针={north_corner}、比例尺={scale_corner}",
    }
