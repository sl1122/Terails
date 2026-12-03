from __future__ import annotations

import json
import math
import os
import platform
import subprocess
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from ..config import STATE_DIR, load_config
from .capabilities import detect_toolchain
from .proc import run_silent
from .qgis_bridge import run_qgis_algorithm


PIPELINE_FILE = STATE_DIR / "pipeline_steps.json"
ACTIVE_PLAN_FILE = STATE_DIR / "active_plan.json"


def _classify_output(output_path: str) -> tuple[bool, str]:
    """核验产物在磁盘上的真实存在性与类型，彻底杜绝前端假预览按钮。"""
    if not output_path:
        return False, "none"
    raw = output_path.split("|layername=")[0]
    p = Path(raw)
    if not p.exists():
        return False, "missing"
    if p.is_dir():
        return True, "dir"
    ext = p.suffix.lower()
    if ext in {".shp", ".gpkg", ".geojson", ".kml", ".tif", ".tiff", ".img"}:
        return True, "layer"
    if ext in {".csv", ".xlsx", ".xls", ".dbf"}:
        return True, "table"
    if ext in {".png", ".jpg", ".jpeg", ".pdf"}:
        return True, "image"
    if ext in {".aprx", ".qgz", ".qgs"}:
        return True, "project"
    return True, "file"


def _enrich_step(step: dict[str, Any]) -> dict[str, Any]:
    out_p = str(step.get("output") or "")
    exists, kind = _classify_output(out_p)
    return {**step, "output_exists": exists, "output_kind": kind}


def _append_pipeline_step(step: dict[str, Any]) -> dict[str, Any]:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    steps = load_pipeline_steps(limit=80)
    record = {
        "id": f"step_{datetime.now().strftime('%H%M%S')}_{len(steps) + 1}",
        "timestamp": datetime.now().isoformat(timespec="seconds"),
        "status": step.get("status") or "completed",
        **step,
    }
    steps.insert(0, record)
    PIPELINE_FILE.write_text(json.dumps(steps[:80], ensure_ascii=False, indent=2), encoding="utf-8")
    return _enrich_step(record)


def load_pipeline_steps(limit: int = 40) -> list[dict[str, Any]]:
    if not PIPELINE_FILE.exists():
        return []
    try:
        data = json.loads(PIPELINE_FILE.read_text(encoding="utf-8"))
        return [_enrich_step(s) for s in data[:limit]] if isinstance(data, list) else []
    except (OSError, json.JSONDecodeError):
        return []


def load_active_plan(limit: int = 40) -> dict[str, Any]:
    """加载完整结构化执行规划（Plan Brief + Findings + 实时核验过的 Steps）。"""
    meta: dict[str, Any] = {}
    if ACTIVE_PLAN_FILE.exists():
        try:
            raw = json.loads(ACTIVE_PLAN_FILE.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                meta = raw.get("meta") or {}
        except (OSError, json.JSONDecodeError):
            meta = {}
    return {"meta": meta, "steps": load_pipeline_steps(limit=limit)}


def clear_pipeline_steps() -> dict[str, Any]:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    PIPELINE_FILE.write_text("[]", encoding="utf-8")
    if ACTIVE_PLAN_FILE.exists():
        ACTIVE_PLAN_FILE.unlink(missing_ok=True)
    return {"ok": True}


def set_interactive_plan(
    plan_steps: list[dict[str, Any]],
    meta: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """写入结构化执行规划（融合 superpowers 验收门禁与 planning-with-files 持久决策记录）。"""
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    normalized: list[dict[str, Any]] = []
    ts = datetime.now().isoformat(timespec="seconds")
    for idx, s in enumerate(plan_steps, start=1):
        normalized.append(
            _enrich_step(
                {
                    "id": s.get("id") or f"plan_{idx:02d}",
                    "timestamp": ts,
                    "title": s.get("title") or f"步骤 {idx}",
                    "goal": s.get("goal") or s.get("note") or "",
                    "engine": s.get("engine") or "QGIS",
                    "alg_id": s.get("alg_id") or "",
                    "status": s.get("status") or "pending",
                    "inputs": s.get("inputs") or {},
                    "params": s.get("params") or {},
                    "verification": s.get("verification") or "",
                    "qa_status": str(s.get("qa_status") or "").upper(),
                    "output": s.get("output") or "",
                    "elapsed_s": s.get("elapsed_s", 0),
                    "note": s.get("note") or "",
                }
            )
        )
    PIPELINE_FILE.write_text(json.dumps(normalized, ensure_ascii=False, indent=2), encoding="utf-8")
    plan_doc = {
        "meta": {
            "title": (meta or {}).get("title") or "",
            "scope": (meta or {}).get("scope") or "",
            "crs": (meta or {}).get("crs") or "",
            "proxy_warning": (meta or {}).get("proxy_warning") or "",
            "findings": (meta or {}).get("findings") or [],
            "updated_at": ts,
        },
        "steps": normalized,
    }
    ACTIVE_PLAN_FILE.write_text(json.dumps(plan_doc, ensure_ascii=False, indent=2), encoding="utf-8")
    return normalized


def recipe_buffer_coverage(
    facility_layer: str,
    boundary_layer: str,
    distance_m: float = 500.0,
    demand_points_layer: str = "",
) -> dict[str, Any]:
    """
    高层科研积木 1：设施服务覆盖分析（缓冲 → 融合去重叠 → 边界裁剪 → 可选统计覆盖点数量）。
    底层自动驱动本机 QGIS Processing。
    """
    t0 = time.monotonic()
    b_res = run_qgis_algorithm("native:buffer", {"INPUT": facility_layer, "DISTANCE": float(distance_m), "DISSOLVE": True})
    buf_path = b_res["primary_output"]
    _append_pipeline_step(
        {"title": f"融合缓冲 ({int(distance_m)}m)", "engine": "QGIS", "elapsed_s": round(time.monotonic() - t0, 2), "output": buf_path}
    )

    t1 = time.monotonic()
    c_res = run_qgis_algorithm("native:clip", {"INPUT": buf_path, "OVERLAY": boundary_layer})
    clip_path = c_res["primary_output"]
    _append_pipeline_step(
        {"title": "按研究区边界裁剪", "engine": "QGIS", "elapsed_s": round(time.monotonic() - t1, 2), "output": clip_path}
    )

    final_output = clip_path
    summary = f"已完成 {int(distance_m)}m 融合缓冲与边界裁剪"
    if demand_points_layer:
        t2 = time.monotonic()
        cnt_res = run_qgis_algorithm(
            "native:countpointsinpolygon",
            {"POLYGONS": clip_path, "POINTS": demand_points_layer, "FIELD": "COVER_CNT"},
        )
        final_output = cnt_res["primary_output"]
        _append_pipeline_step(
            {"title": "统计服务区覆盖点数", "engine": "QGIS", "elapsed_s": round(time.monotonic() - t2, 2), "output": final_output}
        )
        summary += "，并完成覆盖点数量统计"

    return {"ok": True, "recipe": "buffer_coverage", "output": final_output, "outputs": [buf_path, clip_path, final_output], "summary": summary}


def recipe_entropy_weight(table_path: str, indicator_cols: list[str] | None = None) -> dict[str, Any]:
    """
    高层科研积木 2：熵权法综合评价（Python 科学计算栈，补齐 QGIS 缺失的计量地理模型）。
    """
    t0 = time.monotonic()
    src = Path(table_path)
    if not src.exists():
        raise FileNotFoundError(f"表格不存在: {table_path}")
    import numpy as np
    import pandas as pd

    df = pd.read_csv(src) if src.suffix.lower() == ".csv" else pd.read_excel(src)

    cols = indicator_cols or [c for c in df.columns if pd.api.types.is_numeric_dtype(df[c])]
    cols = [c for c in cols if c in df.columns]
    if len(cols) < 2:
        raise ValueError("熵权法至少需要 2 个数值型指标列。")

    X = df[cols].fillna(0.0).values.astype(float)
    span = np.where((X.max(axis=0) - X.min(axis=0)) == 0, 1.0, X.max(axis=0) - X.min(axis=0))
    Y = (X - X.min(axis=0)) / span
    col_sum = np.where(Y.sum(axis=0) == 0, 1.0, Y.sum(axis=0))
    P = Y / col_sum
    k = 1.0 / math.log(max(2, len(df)))
    with np.errstate(divide="ignore", invalid="ignore"):
        plnp = np.where(P > 0, P * np.log(P), 0.0)
    H = -k * plnp.sum(axis=0)
    denom = float((1.0 - H).sum())
    W = (1.0 - H) / denom if denom > 0 else np.full(len(cols), 1.0 / len(cols))
    scores = (Y * W).sum(axis=1)

    out_df = df.copy()
    out_df["熵权综合得分"] = np.round(scores, 4)
    out_dir = Path(load_config().output_root) / "recipes"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_csv = out_dir / f"{src.stem}_entropy_score.csv"
    out_df.to_csv(out_csv, index=False, encoding="utf-8-sig")

    weights = {str(c): round(float(w), 4) for c, w in zip(cols, W)}
    _append_pipeline_step(
        {"title": "熵权法综合评价", "engine": "Python", "elapsed_s": round(time.monotonic() - t0, 2), "output": str(out_csv)}
    )
    return {"ok": True, "recipe": "entropy_weight", "output": str(out_csv), "weights": weights, "row_count": len(out_df)}


def recipe_data_audit(folder: str) -> dict[str, Any]:
    """
    高层科研积木 3：全目录栅格数据体检（自动检出 U16 65535 / S8 -128 假 NoData、海岸负高程与分辨率差异）。
    """
    from .qa_gate import audit_raster_file

    t0 = time.monotonic()
    root = Path(folder)
    if not root.exists():
        raise FileNotFoundError(f"目录不存在: {folder}")
    rasters = sorted([p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in {".tif", ".tiff", ".img"}])[:40]
    reports = [audit_raster_file(r) for r in rasters]
    warn_items = [r for r in reports if r.get("warnings")]
    pixel_sizes = sorted({tuple(r.get("pixel_size") or []) for r in reports if r.get("ok")})
    out_dir = Path(load_config().output_root) / "recipes"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_json = out_dir / "data_audit_report.json"
    payload = {
        "ok": True,
        "folder": str(root),
        "raster_count": len(reports),
        "warning_count": len(warn_items),
        "pixel_size_consistent": len(pixel_sizes) <= 1,
        "pixel_sizes": [list(ps) for ps in pixel_sizes],
        "items": reports,
    }
    out_json.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    _append_pipeline_step(
        {
            "title": "空间数据体检（假 NoData / 负高程 / 对齐）",
            "engine": "Meridian/GDAL",
            "elapsed_s": round(time.monotonic() - t0, 2),
            "qa_status": "PASS",
            "output": str(out_json),
        }
    )
    return {**payload, "output": str(out_json)}


def build_real_aprx_project(
    layer_paths: list[str],
    project_name: str = "Meridian_Project",
    width_mm: float = 175.0,
    height_mm: float = 125.0,
) -> dict[str, Any]:
    """
    真正调用本机 ArcGIS Pro arcpy 静默生成可双击打开的原生 `.aprx` 工程文件。
    若本机未安装 ArcGIS Pro，则优雅降级并给出提示。
    """
    t0 = time.monotonic()
    arcpy_py = detect_toolchain(fast=True)["binaries"].get("arcgis_python")
    out_dir = Path(load_config().output_root) / "aprx"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_aprx = out_dir / f"{project_name}_{datetime.now().strftime('%H%M%S')}.aprx"

    if not arcpy_py:
        return {
            "ok": False,
            "degraded": True,
            "message": "本机未检测到 ArcGIS Pro Python 环境，无法直接生成二进制 .aprx；请在出版布局中导出 .py 脚本后在 ArcGIS Pro 中运行。",
        }

    # 查找本机 ArcGIS Pro 自带空白模板 .aprx
    pro_root = Path(arcpy_py).parents[4]
    template_cands = list((pro_root / "Resources" / "ArcToolBox").rglob("*.aprx")) if (pro_root / "Resources").exists() else []
    base_aprx = str(template_cands[0]) if template_cands else ""

    valid_layers = [p for p in layer_paths if p and Path(p.split("|layername=")[0]).exists()]
    builder_script = out_dir / "_build_aprx_worker.py"
    builder_code = f'''# -*- coding: utf-8 -*-
import arcpy
from pathlib import Path

base = r"{base_aprx}"
out_aprx = r"{out_aprx}"
layers = {json.dumps(valid_layers, ensure_ascii=False)}

aprx = arcpy.mp.ArcGISProject(base) if (base and Path(base).exists()) else arcpy.mp.ArcGISProject("CURRENT")
arcpy.SetLogHistory(False)
arcpy.env.parallelProcessingFactor = "0"
arcpy.env.overwriteOutput = True
maps = aprx.listMaps()
m = maps[0] if maps else aprx.createMap("MeridianMap")

for lp in layers:
    real_p = lp.replace("|layername=", "\\\\") if "|layername=" in lp else lp
    targets = [real_p]
    if real_p.lower().endswith(".gpkg"):
        import sqlite3
        try:
            with sqlite3.connect(real_p) as conn:
                rows = conn.execute("SELECT table_name FROM gpkg_contents WHERE data_type='features'").fetchall()
                if rows:
                    targets = [f"{{real_p}}\\\\main.{{r[0]}}" for r in rows]
        except Exception:
            pass
    for tp in targets:
        try:
            m.addDataFromPath(tp)
        except Exception as e:
            print("WARN_ADD_LAYER:", tp, e)

try:
    lyt = aprx.createLayout({width_mm}, {height_mm}, "MILLIMETER", "Meridian_Layout")
    lyt.createMapFrame(arcpy.Extent(10, 12, {width_mm - 10}, {height_mm - 16}), m, "MainFrame")
except Exception as e:
    print("WARN_LAYOUT:", e)

aprx.saveACopy(out_aprx)
print("APRX_BUILT_OK:", out_aprx)
'''
    builder_script.write_text(builder_code, encoding="utf-8")
    res = run_silent([str(arcpy_py), str(builder_script)], timeout=120)
    ok = res.returncode == 0 and out_aprx.exists()

    if ok:
        _append_pipeline_step(
            {"title": "生成原生 ArcGIS Pro 工程 (.aprx)", "engine": "ArcPy", "elapsed_s": round(time.monotonic() - t0, 2), "output": str(out_aprx)}
        )
        return {"ok": True, "aprx_path": str(out_aprx), "log": (res.stdout or "")[-600:]}

    return {
        "ok": False,
        "message": f"ArcPy 生成 .aprx 未成功（可能需先激活本地 ArcGIS Pro 许可或未找到空白模板）: {(res.stderr or res.stdout)[-400:]}",
        "script_fallback": str(builder_script),
    }


def launch_native_gis(app_name: str, target_path: str = "") -> dict[str, Any]:
    """一键在原生 ArcGIS Pro 或 QGIS 中打开当前工程或图层，实现纯手工无缝交接。"""
    bins = detect_toolchain(fast=True)["binaries"]
    if app_name == "arcgis_pro":
        arcpy_py = bins.get("arcgis_python")
        if not arcpy_py:
            raise RuntimeError("未检测到本机 ArcGIS Pro。")
        pro_exe = Path(arcpy_py).parents[4] / "bin" / "ArcGISPro.exe"
        if not pro_exe.exists():
            raise RuntimeError(f"未找到 ArcGISPro.exe: {pro_exe}")
        cmd = [str(pro_exe), target_path] if (target_path and Path(target_path).exists()) else [str(pro_exe)]
        subprocess.Popen(cmd)
        return {"ok": True, "launched": str(pro_exe), "target": target_path}

    if app_name == "qgis":
        qproc = bins.get("qgis_process")
        if not qproc:
            raise RuntimeError("未检测到本机 QGIS。")
        qbin = Path(qproc).parent
        qgui = next((qbin / n for n in ("qgis-ltr-bin.exe", "qgis-bin.exe", "qgis-ltr.bat", "qgis.bat") if (qbin / n).exists()), None)
        if not qgui:
            raise RuntimeError("未找到 QGIS 桌面主程序。")
        cmd = [str(qgui), target_path] if (target_path and Path(target_path).exists()) else [str(qgui)]
        subprocess.Popen(cmd)
        return {"ok": True, "launched": str(qgui), "target": target_path}

    raise ValueError("app_name 必须为 arcgis_pro 或 qgis")
