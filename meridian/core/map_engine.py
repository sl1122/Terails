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
    marker: str = "o"
    size: float = 24.0
    alpha: float = 0.88
    visible: bool = True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class MapRenderSpec:
    title: str = "研究区空间分布专题图"
    subtitle: str = ""
    preset_id: str = "nature_double"
    palette_id: str = "eco_atlas"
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


def _to_cached_geojson(src_path: Path, ogr2ogr: str) -> Path:
    cache_dir = STATE_DIR / "geojson_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    sig = hashlib.md5(f"{src_path.resolve()}|{src_path.stat().st_mtime_ns}".encode("utf-8")).hexdigest()[:12]
    dst = cache_dir / f"{src_path.stem}_{sig}.geojson"
    if not dst.exists():
        res = subprocess.run(
            [ogr2ogr, "-f", "GeoJSON", str(dst), str(src_path)],
            check=False,
            capture_output=True,
            text=True,
            timeout=45,
        )
        if res.returncode != 0 or not dst.exists():
            raise RuntimeError(f"ogr2ogr 转换 {src_path.name} 失败: {res.stderr}")
    return dst


def _nice_scale_length(span_m: float) -> tuple[float, str]:
    """按地图真实跨度自动计算整洁的整数比例尺长度（如 1/2/5/10/20/50 km 或 500 m）。"""
    target = max(span_m * 0.22, 100.0)
    exp = 10 ** math.floor(math.log10(target))
    norm = target / exp
    if norm < 1.5:
        val = 1 * exp
    elif norm < 3.5:
        val = 2 * exp
    elif norm < 7.5:
        val = 5 * exp
    else:
        val = 10 * exp
    if val >= 1000:
        half = val / 2
        if half >= 1000 and half % 1000 == 0:
            return val, f"{int(val // 1000)} km"
        return val, f"{val / 1000:.1f} km"
    return val, f"{int(val)} m"


def _write_native_aprx_script(spec: MapRenderSpec, out_dir: Path) -> Path:
    preset = JOURNAL_PRESETS.get(spec.preset_id, JOURNAL_PRESETS["nature_double"])
    layer_paths = [l.path for l in spec.layers if l.visible]
    script_path = out_dir / "meridian_native_layout_aprx.py"
    code = f'''# -*- coding: utf-8 -*-
"""
Meridian — ArcGIS Pro 原生科研布局构建脚本 (CIM V3)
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
        name="Meridian_Publication_Layout",
    )
    mf = lyt.createMapFrame(
        arcpy.Extent(10, 12, {preset["width_mm"] - 10}, {preset["height_mm"] - 16}),
        m,
        "MainMapFrame",
    )
    cim = lyt.getDefinition("V3")
    lyt.setDefinition(cim)
    out_aprx = OUT_DIR / "meridian_layout.aprx"
    out_pdf = OUT_DIR / "meridian_publication_{spec.export_dpi}dpi.pdf"
    aprx.saveACopy(str(out_aprx))
    lyt.exportToPDF(str(out_pdf), resolution={spec.export_dpi}, image_quality="BEST", embed_fonts=True)
    print(f"[Meridian] 原生工程已保存: {{out_aprx}}")
    print(f"[Meridian] 矢量 PDF 已导出: {{out_pdf}}")

if __name__ == "__main__":
    build()
'''
    script_path.write_text(code, encoding="utf-8")
    return script_path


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

    visible_layers = [l for l in spec.layers if l.visible and Path(l.path).exists()]
    if not visible_layers:
        raise ValueError("请先在左侧资源树中勾选至少一个真实矢量或点位图层。")

    plt.rcParams["font.sans-serif"] = ["SimHei", "Microsoft YaHei", "DejaVu Sans"]
    plt.rcParams["axes.unicode_minus"] = False

    w_in = preset["width_mm"] / 25.4
    h_in = preset["height_mm"] / 25.4
    fig = plt.figure(figsize=(w_in, h_in), dpi=220, facecolor="#FFFFFF")
    ax_w = 0.68 if spec.show_legend else 0.84
    ax = fig.add_axes([0.10, 0.12, ax_w, 0.75])
    ax.set_facecolor("#FAF9F5")

    legend_handles: list[Any] = []
    poly_count = 0
    point_count = 0
    rendered_names: list[str] = []

    # 分类加载图层，保证面在底层、线在中层、点在顶层
    parsed_layers: list[tuple[int, MapLayerSpec, str, Any]] = []
    for lyr in visible_layers:
        p = Path(lyr.path)
        ext = p.suffix.lower()
        if ext in {".csv", ".xlsx", ".xls"}:
            df = pd.read_csv(p) if ext == ".csv" else pd.read_excel(p)
            x_cands = [c for c in df.columns if c.strip().upper() in {"X", "POINT_X", "LON", "LONGITUDE", "经度"}]
            y_cands = [c for c in df.columns if c.strip().upper() in {"Y", "POINT_Y", "LAT", "LATITUDE", "纬度"}]
            if not x_cands or not y_cands:
                continue
            pts = df[[x_cands[0], y_cands[0]]].dropna().values.astype(float)
            parsed_layers.append((3, lyr, "PointTable", (pts, df)))
        elif ext in {".shp", ".gpkg", ".geojson", ".kml"}:
            gj_path = p if ext == ".geojson" else _to_cached_geojson(p, ogr2ogr or "ogr2ogr")
            gj = json.loads(gj_path.read_text(encoding="utf-8", errors="replace"))
            feats = gj.get("features") or []
            if not feats:
                continue
            gtype = (feats[0].get("geometry") or {}).get("type", "")
            if "Polygon" in gtype:
                # 要素数少的行政底图排最底（0），要素数多的专题面排其上（1）
                z_rank = 0 if len(feats) <= 10 else 1
                parsed_layers.append((z_rank, lyr, "Polygon", feats))
            elif "Line" in gtype:
                parsed_layers.append((2, lyr, "Line", feats))
            elif "Point" in gtype:
                parsed_layers.append((3, lyr, "Point", feats))

    if not parsed_layers:
        plt.close(fig)
        raise ValueError("所选文件中没有可渲染的矢量几何或含 X/Y 坐标的点位表。")

    parsed_layers.sort(key=lambda x: x[0])

    for z_idx, (rank, lyr, kind, data) in enumerate(parsed_layers, start=1):
        label = lyr.label.strip() or Path(lyr.path).stem
        rendered_names.append(label)

        if kind == "Polygon":
            patches = []
            for feat in data:
                geom = feat.get("geometry")
                if not geom:
                    continue
                polys = [geom["coordinates"]] if geom["type"] == "Polygon" else geom["coordinates"]
                for poly in polys:
                    if poly and len(poly[0]) >= 3:
                        patches.append(MplPolygon(np.array(poly[0])[:, :2], closed=True))
            if not patches:
                continue
            is_base = (poly_count == 0 and rank == 0)
            face = lyr.color or (pal["polygon_base"] if is_base else pal["polygon_accent"])
            edge = "#4A5568" if is_base else pal["polygon_edge"]
            lw = 0.85 if is_base else 0.5
            ax.add_collection(PatchCollection(patches, facecolor=face, edgecolor=edge, linewidths=lw, alpha=lyr.alpha, zorder=z_idx))
            legend_handles.append(Patch(facecolor=face, edgecolor=edge, linewidth=0.7, label=f"{label} ({len(data)})"))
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
            legend_handles.append(Line2D([0], [0], color=color, lw=1.1, label=f"{label} ({len(data)})"))

        elif kind == "Point":
            coords = []
            for feat in data:
                geom = feat.get("geometry")
                if not geom:
                    continue
                if geom["type"] == "Point":
                    coords.append(geom["coordinates"][:2])
                elif geom["type"] == "MultiPoint":
                    for pt in geom["coordinates"]:
                        coords.append(pt[:2])
            if not coords:
                continue
            arr = np.array(coords)
            color = lyr.color or (pal["point_secondary"] if point_count == 0 else pal["point_primary"])
            mk = lyr.marker if lyr.marker else ("s" if point_count == 0 else "*")
            sz = lyr.size if lyr.size else (16 if point_count == 0 else 70)
            ax.scatter(arr[:, 0], arr[:, 1], s=sz, marker=mk, facecolor=color, edgecolor="#FFFFFF", linewidths=0.5, alpha=lyr.alpha, zorder=z_idx + 3)
            legend_handles.append(
                Line2D([0], [0], marker=mk, color="w", markerfacecolor=color, markeredgecolor="#FFFFFF", markersize=6.5, label=f"{label} ({len(arr)})")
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
                Line2D([0], [0], marker=mk, color="w", markerfacecolor=color, markeredgecolor="#FFFFFF", markersize=7.5, label=f"{label} ({len(pts)})")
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
        total_len, unit_label = _nice_scale_length(xmax - xmin)
        bx = xmin
        by = ymin - dy * 0.15
        half = total_len / 2.0
        ax.plot([bx, bx + half], [by, by], color="#1E293B", lw=2.2, zorder=20)
        ax.plot([bx + half, bx + total_len], [by, by], color="#94A3B8", lw=2.2, zorder=20)
        mid_lbl = f"{int(half // 1000)}" if total_len >= 2000 else f"{int(half)}"
        for off, txt in [(0, "0"), (half, mid_lbl), (total_len, unit_label)]:
            ax.plot([bx + off, bx + off], [by - dy * 0.12, by + dy * 0.12], color="#1E293B", lw=0.7, zorder=20)
            ax.text(bx + off, by + dy * 0.28, txt, ha="center", fontsize=preset["label_pt"], color="#1E293B", zorder=20)

    fig.text(0.10, 0.93, spec.title, fontsize=preset["title_pt"], fontweight="bold", color="#111827")
    if spec.subtitle:
        fig.text(0.10, 0.892, spec.subtitle, fontsize=preset["label_pt"], color="#4B5563")

    if spec.show_legend and legend_handles:
        lax = fig.add_axes([0.795, 0.18, 0.19, 0.69])
        lax.axis("off")
        lax.legend(
            handles=legend_handles,
            loc="upper left",
            frameon=True,
            facecolor="#FAF9F5",
            edgecolor="#E2DFD7",
            fontsize=preset["label_pt"],
            title="图例 / Legend",
            title_fontsize=preset["label_pt"] + 0.6,
            labelspacing=0.8,
        )

    out_png = out_dir / "meridian_live_map.png"
    out_pdf = out_dir / f"meridian_publication_{spec.export_dpi}dpi.pdf"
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
        "preset": preset,
    }
