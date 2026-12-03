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

    def to_dict(self) -> dict[str, Any]:
        return {
            **asdict(self),
            "layers": [l.to_dict() for l in self.layers],
        }


def get_map_catalog() -> dict[str, Any]:
    return {
        "presets": list(JOURNAL_PRESETS.values()),
        "palettes": list(PALETTES.values()),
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


def render_real_map(spec: MapRenderSpec, output_dir: Path | None = None) -> dict[str, Any]:
    """
    真实多图层科研出图渲染引擎：
    支持同时叠加真实本地 .shp / .geojson / .gpkg 以及含 X/Y 坐标列的 .csv / .xlsx 点位表。
    """
    cfg = load_config()
    out_dir = output_dir or (Path(cfg.output_root) / "maps")
    out_dir.mkdir(parents=True, exist_ok=True)

    preset = JOURNAL_PRESETS.get(spec.preset_id, JOURNAL_PRESETS["nature_double"])
    pal = PALETTES.get(spec.palette_id, PALETTES["eco_atlas"])
    bins = detect_toolchain(fast=True)["binaries"]
    ogr2ogr = bins.get("ogr2ogr")

    visible_layers = [l for l in spec.layers if l.visible and split_layer_spec(l.path)[0].exists()]
    if not visible_layers:
        raise ValueError("请先在左侧资源树中勾选至少一个真实矢量或点位图层。")

    plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
    plt.rcParams["axes.unicode_minus"] = False

    w_in = preset["width_mm"] / 25.4
    h_in = preset["height_mm"] / 25.4
    fig = plt.figure(figsize=(w_in, h_in), dpi=220, facecolor="#FFFFFF")
    ax_w = 0.63 if spec.show_legend else 0.84
    ax = fig.add_axes([0.10, 0.12, ax_w, 0.75])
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
            from matplotlib.colors import BoundaryNorm
            from .symbology import DISCRETE_PALETTES, get_discrete_legend_entries, get_matplotlib_cmap, is_discrete_five_level

            fig_w = max(w_in, 8.6 if spec.layout_mode == "1x2" else 9.0)
            fig_h = max(h_in, 5.1 if spec.layout_mode == "1x2" else 7.6)
            mfig, axes = plt.subplots(n_rows, n_cols, figsize=(fig_w, fig_h), dpi=180, facecolor="#FFFFFF")
            axes_flat = list(np.ravel(axes))
            panel_tags = ["(a)", "(b)", "(c)", "(d)"]

            for p_idx, ax_p in enumerate(axes_flat):
                if p_idx >= len(panel_items):
                    ax_p.axis("off")
                    continue
                main_item, shared_list = panel_items[p_idx]
                _, m_lyr, m_kind, m_data = main_item
                p_obj, gdb_lyr = split_layer_spec(m_lyr.path)
                p_name = m_lyr.label.strip() or (gdb_lyr or p_obj.stem)
                rendered_names.append(p_name)

                ax_p.set_facecolor("#FAF9F5")
                p_handles = []
                if m_kind == "Raster":
                    arr_m, ext_m, vmin, vmax = m_data
                    low_n = (p_name + " " + p_obj.name).lower()
                    valid_v = arr_m.compressed()
                    is_disc = is_discrete_five_level(valid_v)
                    def_cm = ("water_cap_lv" if ("水" in low_n or "water" in low_n) else "dual_eval_lv") if is_disc else (
                        "terrain" if ("dem" in low_n or "高程" in low_n) else "viridis"
                    )
                    cm_name = m_lyr.cmap.strip() or def_cm
                    if is_disc and cm_name not in DISCRETE_PALETTES:
                        cm_name = def_cm
                    cm_obj = get_matplotlib_cmap(cm_name).copy()
                    cm_obj.set_bad(alpha=0.0)
                    if is_disc:
                        norm = BoundaryNorm([0.5, 1.5, 2.5, 3.5, 4.5, 5.5], cm_obj.N)
                        ax_p.imshow(arr_m, extent=ext_m, cmap=cm_obj, norm=norm, alpha=min(max(m_lyr.alpha, 0.1), 1.0), origin="upper", interpolation="nearest", zorder=1)
                        present = {int(round(x)) for x in np.unique(valid_v)}
                        for col_hex, lvl_lbl in get_discrete_legend_entries(cm_name, present):
                            p_handles.append(mpatches.Patch(facecolor=col_hex, edgecolor="#334155", linewidth=0.4, label=lvl_lbl))
                    else:
                        im = ax_p.imshow(arr_m, extent=ext_m, cmap=cm_obj, vmin=vmin, vmax=vmax, alpha=min(max(m_lyr.alpha, 0.1), 1.0), origin="upper", interpolation="nearest", zorder=1)
                        mfig.colorbar(im, ax=ax_p, fraction=0.036, pad=0.03)
                elif m_kind == "Polygon":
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
                            ax_p.add_collection(PatchCollection(ps, facecolor="none", edgecolor="#1E293B", linewidth=0.65, alpha=0.85, zorder=5))
                    elif s_kind == "Point":
                        pts = np.array([f["geometry"]["coordinates"][:2] for f in s_data if f.get("geometry") and f["geometry"].get("coordinates")])
                        if len(pts):
                            ax_p.scatter(pts[:, 0], pts[:, 1], s=10, c="#0F172A", edgecolors="#FFFFFF", linewidths=0.4, zorder=6)

                ax_p.set_aspect("equal", adjustable="box")
                ax_p.set_title(f"{panel_tags[p_idx]} {p_name}", loc="left", fontsize=preset["label_pt"] + 1.4, fontweight="bold", color="#111827", pad=6)
                if spec.show_graticule:
                    ax_p.grid(True, linestyle="--", linewidth=0.35, color="#CBD5E1", alpha=0.75)
                ax_p.tick_params(labelsize=max(5.8, preset["label_pt"] - 1.2), length=2.2, colors="#475569")
                for sp in ax_p.spines.values():
                    sp.set_edgecolor("#334155")
                    sp.set_linewidth(0.7)
                if spec.show_north_arrow and p_idx == 0:
                    ax_p.annotate("N", xy=(0.93, 0.94), xytext=(0.93, 0.80), xycoords="axes fraction", ha="center", va="center", fontsize=preset["label_pt"] + 1.0, fontweight="bold", color="#1E293B", arrowprops=dict(arrowstyle="-|>", color="#1E293B", lw=1.0))
                if spec.show_legend and p_handles:
                    ax_p.legend(handles=p_handles, loc="lower right", frameon=True, facecolor="#FFFFFF", edgecolor="#CBD5E1", framealpha=0.92, fontsize=max(5.8, preset["label_pt"] - 1.1), handlelength=1.1, labelspacing=0.35)

            mfig.suptitle(spec.title, fontsize=preset["title_pt"] + 0.5, fontweight="bold", color="#111827", y=0.97)
            if spec.subtitle:
                mfig.text(0.5, 0.925, spec.subtitle, ha="center", fontsize=preset["label_pt"], color="#4B5563")
            if spec.author_info and spec.author_info.strip():
                mfig.text(
                    0.97, 0.015, spec.author_info.strip(),
                    ha="right", va="bottom",
                    fontsize=max(6.2, preset["label_pt"] - 0.6),
                    color="#475569", linespacing=1.3,
                )
            mfig.subplots_adjust(left=0.06, right=0.97, bottom=0.09 if spec.author_info.strip() else 0.07, top=0.86, wspace=0.22, hspace=0.28)

            import time as _time
            ts = _time.strftime("%H%M%S")
            out_png = out_dir / f"terails_map_{spec.layout_mode}_{ts}.png"
            out_pdf = out_dir / f"terails_publication_{spec.layout_mode}_{spec.export_dpi}dpi_{ts}.pdf"
            mfig.savefig(out_png, dpi=220, facecolor="#FFFFFF")
            mfig.savefig(out_pdf, dpi=spec.export_dpi, facecolor="#FFFFFF")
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
            from matplotlib.colors import BoundaryNorm
            from .symbology import DISCRETE_PALETTES, get_discrete_legend_entries, get_matplotlib_cmap, is_discrete_five_level

            arr_masked, extent, vmin, vmax = data
            low_n = (raw_name + " " + p_obj.name).lower()
            valid_vals = arr_masked.compressed()
            discrete_five = is_discrete_five_level(valid_vals)
            if discrete_five:
                default_cmap = "water_cap_lv" if ("水" in low_n or "water" in low_n) else "dual_eval_lv"
            else:
                default_cmap = "terrain" if ("dem" in low_n or "高程" in low_n) else ("YlOrRd" if ("slope" in low_n or "坡度" in low_n) else "viridis")
            cmap_name = lyr.cmap.strip() or default_cmap
            if discrete_five and cmap_name not in DISCRETE_PALETTES:
                cmap_name = default_cmap
            cmap_obj = get_matplotlib_cmap(cmap_name).copy()
            cmap_obj.set_bad(alpha=0.0)

            if discrete_five:
                norm = BoundaryNorm([0.5, 1.5, 2.5, 3.5, 4.5, 5.5], cmap_obj.N)
                ax.imshow(
                    arr_masked,
                    extent=extent,
                    cmap=cmap_obj,
                    norm=norm,
                    alpha=min(max(lyr.alpha, 0.1), 1.0),
                    origin="upper",
                    interpolation="nearest",
                    zorder=z_idx,
                )
                if spec.show_legend:
                    present = {int(round(x)) for x in np.unique(valid_vals)}
                    for col_hex, lvl_lbl in get_discrete_legend_entries(cmap_name, present):
                        legend_handles.append(
                            mpatches.Patch(facecolor=col_hex, edgecolor="#334155", linewidth=0.45, label=f"{short_label} · {lvl_lbl}")
                        )
            else:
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
                legend_handles.append(Patch(facecolor=face if fill_alpha > 0.02 else "none", edgecolor=edge, linewidth=0.9, alpha=max(fill_alpha, 0.85), label=f"{short_label} ({len(data)})"))
            else:
                alpha_val = min(lyr.alpha, 0.55) if poly_count >= 2 else lyr.alpha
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
            for feat in data:
                geom = feat.get("geometry")
                if not geom:
                    continue
                if geom["type"] == "LineString":
                    lines.append(np.array(geom["coordinates"])[:, :2])
                elif geom["type"] == "MultiLineString":
                    for seg in geom["coordinates"]:
                        lines.append(np.array(seg)[:, :2])
            if not lines:
                continue
            color = lyr.color or pal["line"]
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
    dx = (xmax - xmin) * 0.04 or 100.0
    dy = (ymax - ymin) * 0.04 or 100.0
    ax.set_xlim(xmin - dx, xmax + dx)
    ax.set_ylim(ymin - dy, ymax + dy)
    ax.set_aspect("equal")

    # 外向坐标刻度（禁用科学计数法偏移，彻底防标题撞车）
    is_deg = abs(xmax - xmin) < 10.0 and abs(ymax - ymin) < 10.0
    if spec.show_graticule:
        fmt = (lambda v, _: f"{v:.2f}°") if is_deg else (lambda v, _: f"{int(round(v))}")
        ax.xaxis.set_major_formatter(FuncFormatter(fmt))
        ax.yaxis.set_major_formatter(FuncFormatter(fmt))
        ax.grid(True, linestyle="--", linewidth=0.35, color="#94A3B8", alpha=0.45)
        ax.tick_params(direction="out", labelsize=preset["label_pt"], length=3, width=0.6, colors="#334155")
    else:
        ax.set_xticks([])
        ax.set_yticks([])

    for sp in ax.spines.values():
        sp.set_linewidth(0.9)
        sp.set_color("#1E293B")

    if spec.show_north_arrow:
        ax.annotate(
            "N", xy=(0.94, 0.94), xytext=(0.94, 0.83), xycoords="axes fraction",
            ha="center", va="center", fontsize=preset["label_pt"] + 1.5, fontweight="bold", color="#1E293B",
            arrowprops=dict(arrowstyle="-|>", color="#1E293B", lw=1.0),
        )

    if spec.show_scalebar and not is_deg:
        from matplotlib.patches import FancyBboxPatch

        total_len, mid_lbl, unit_label = _nice_scale_length(xmax - xmin)
        bx = xmin
        by = ymin - dy * 0.15
        half = total_len / 2.0
        pad_x = total_len * 0.12
        pad_y = dy * 0.24
        sb_bg = FancyBboxPatch(
            (bx - pad_x * 0.5, by - pad_y * 0.8),
            total_len + pad_x * 1.4,
            pad_y * 2.9,
            boxstyle="round,pad=0.02,rounding_size=0.01",
            facecolor="#FAF9F5",
            edgecolor="#CBD5E1",
            linewidth=0.55,
            alpha=0.88,
            zorder=19,
        )
        ax.add_patch(sb_bg)
        ax.plot([bx, bx + half], [by, by], color="#1E293B", lw=2.2, zorder=20)
        ax.plot([bx + half, bx + total_len], [by, by], color="#94A3B8", lw=2.2, zorder=20)
        for off, txt in [(0, "0"), (half, mid_lbl), (total_len, unit_label)]:
            ax.plot([bx + off, bx + off], [by - dy * 0.12, by + dy * 0.12], color="#1E293B", lw=0.7, zorder=20)
            ax.text(bx + off, by + dy * 0.28, txt, ha="center", fontsize=preset["label_pt"], color="#1E293B", zorder=20)

    fig.text(0.10, 0.93, spec.title, fontsize=preset["title_pt"], fontweight="bold", color="#111827")
    if spec.subtitle:
        fig.text(0.10, 0.892, spec.subtitle, fontsize=preset["label_pt"], color="#4B5563")
    if spec.author_info and spec.author_info.strip():
        fig.text(
            0.97, 0.02, spec.author_info.strip(),
            ha="right", va="bottom",
            fontsize=max(6.4, preset["label_pt"] - 0.5),
            color="#475569", linespacing=1.35,
        )

    if spec.show_legend and legend_handles:
        lax = fig.add_axes([0.745, 0.18, 0.24, 0.69])
        lax.axis("off")
        lax.legend(
            handles=legend_handles,
            loc="upper left",
            frameon=True,
            facecolor="#FAF9F5",
            edgecolor="#E2DFD7",
            fontsize=preset["label_pt"] - 0.3,
            title="图例 / Legend",
            title_fontsize=preset["label_pt"] + 0.4,
            labelspacing=0.78,
        )

    import time as _time
    ts = _time.strftime("%H%M%S")
    out_png = out_dir / f"terails_map_{ts}.png"
    out_pdf = out_dir / f"terails_publication_{spec.export_dpi}dpi_{ts}.pdf"
    fig.savefig(out_png, dpi=220, facecolor="#FFFFFF")
    fig.savefig(out_pdf, dpi=spec.export_dpi, facecolor="#FFFFFF")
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
