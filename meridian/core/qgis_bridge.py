from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from ..config import STATE_DIR, load_config
from .capabilities import detect_toolchain
from .proc import run_silent


CATALOG_CACHE = STATE_DIR / "qgis_algorithms_cache.json"
HISTORY_FILE = STATE_DIR / "processing_history.json"

# 常见中文 GIS 术语到 QGIS 算法英文关键词映射，方便中文搜索 733 个算法
CN_ALIASES: dict[str, list[str]] = {
    "缓冲": ["buffer"],
    "融合": ["dissolve"],
    "裁剪": ["clip"],
    "相交": ["intersection", "intersect"],
    "擦除": ["difference"],
    "合并": ["merge"],
    "投影": ["reproject", "warp"],
    "核密度": ["heatmap", "kernel"],
    "坡度": ["slope"],
    "坡向": ["aspect"],
    "山体阴影": ["hillshade"],
    "填洼": ["fill", "sink"],
    "水文": ["watershed", "flow", "stream"],
    "流域": ["watershed", "basin"],
    "重分类": ["reclassify"],
    "分区统计": ["zonal"],
    "空间连接": ["joinattributesbylocation", "join"],
    "属性连接": ["joinattributestable"],
    "汇总": ["statistics", "summary", "countpointsinpolygon"],
    "面积": ["area", "fieldcalculator"],
    "质心": ["centroids"],
    "泰森": ["voronoi"],
    "最近": ["nearest", "distance"],
    "最短路径": ["shortestpath"],
    "服务区": ["servicearea"],
    "插值": ["idw", "tin", "kriging", "interpolate"],
    "可视域": ["viewshed"],
    "等高线": ["contour"],
    "栅格化": ["rasterize"],
    "矢量化": ["polygonize"],
}


def _qgis_exe() -> str:
    exe = detect_toolchain(fast=True)["binaries"].get("qgis_process")
    if not exe:
        raise RuntimeError("未检测到本机 qgis_process，请确认已安装 QGIS。")
    return str(exe)


def load_qgis_catalog(force_refresh: bool = False) -> dict[str, Any]:
    """索引本机 QGIS Processing 全部算法并缓存到本地，避免重复启动开销。"""
    if not force_refresh and CATALOG_CACHE.exists():
        try:
            cached = json.loads(CATALOG_CACHE.read_text(encoding="utf-8"))
            if cached.get("algorithms"):
                return cached
        except (OSError, json.JSONDecodeError):
            pass

    res = run_silent([_qgis_exe(), "list", "--json"], timeout=60)
    if res.returncode != 0 or not res.stdout.strip():
        raise RuntimeError(f"读取 QGIS 算法目录失败: {res.stderr[:300]}")

    raw = json.loads(res.stdout)
    alg_list: list[dict[str, Any]] = []
    for prov_id, prov_data in (raw.get("providers") or {}).items():
        prov_name = prov_data.get("name") or prov_id
        for alg_id, info in (prov_data.get("algorithms") or {}).items():
            if info.get("deprecated"):
                continue
            alg_list.append(
                {
                    "id": alg_id,
                    "name": info.get("name") or alg_id,
                    "group": info.get("group") or "",
                    "provider": prov_id,
                    "provider_name": prov_name,
                    "short_description": info.get("short_description") or "",
                    "tags": info.get("tags") or [],
                }
            )
    alg_list.sort(key=lambda x: (x["provider"] != "native", x["group"], x["name"]))
    payload = {
        "qgis_version": raw.get("qgis_version", ""),
        "total": len(alg_list),
        "algorithms": alg_list,
    }
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    CATALOG_CACHE.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return payload


def search_qgis_algorithms(query: str = "", provider: str = "", limit: int = 35) -> dict[str, Any]:
    cat = load_qgis_catalog()
    algs = cat["algorithms"]
    if provider:
        algs = [a for a in algs if a["provider"] == provider]

    q = (query or "").strip().lower()
    if not q:
        # 默认展示最常用的高频核心算法
        featured_ids = [
            "native:buffer",
            "native:dissolve",
            "native:clip",
            "native:intersection",
            "native:difference",
            "native:reprojectlayer",
            "native:joinattributesbylocation",
            "native:countpointsinpolygon",
            "native:zonalstatisticsfb",
            "native:centroids",
            "qgis:heatmapkerneldensityestimation",
            "gdal:slope",
            "gdal:aspect",
            "gdal:hillshade",
            "native:reclassifybytable",
            "native:shortestpathpointtopoint",
            "native:serviceareafromlayer",
        ]
        by_id = {a["id"]: a for a in algs}
        top = [by_id[i] for i in featured_ids if i in by_id]
        rest = [a for a in algs if a["id"] not in set(featured_ids)][: max(0, limit - len(top))]
        return {"total": cat["total"], "qgis_version": cat["qgis_version"], "items": top + rest}

    # 展开中文别名
    terms = [q]
    for cn, engs in CN_ALIASES.items():
        if cn in q:
            terms.extend(engs)

    scored: list[tuple[int, dict[str, Any]]] = []
    for a in algs:
        hay = f"{a['id']} {a['name']} {a['group']} {' '.join(a.get('tags') or [])} {a.get('short_description', '')}".lower()
        score = 0
        for t in terms:
            if t in a["id"].lower() or t in a["name"].lower():
                score += 5
            elif t in hay:
                score += 2
        if score > 0:
            if a["provider"] == "native":
                score += 2
            scored.append((score, a))
    scored.sort(key=lambda x: (-x[0], x[1]["id"]))
    return {"total": cat["total"], "qgis_version": cat["qgis_version"], "items": [a for _, a in scored[:limit]]}


def describe_qgis_algorithm(alg_id: str) -> dict[str, Any]:
    """获取单个 QGIS 算法的精确参数 Schema，供前端动态渲染表单和 AI 精准传参。"""
    res = run_silent([_qgis_exe(), "help", alg_id, "--json"], timeout=30)
    if res.returncode != 0 or not res.stdout.strip():
        raise RuntimeError(f"无法读取算法 {alg_id} 的参数说明: {res.stderr[:260]}")

    raw = json.loads(res.stdout)
    details = raw.get("algorithm_details") or {}
    params_out: list[dict[str, Any]] = []
    for pname, pinfo in (raw.get("parameters") or {}).items():
        ptype_obj = pinfo.get("type") or {}
        ptype_id = str(ptype_obj.get("id") or "string")
        is_dest = bool(pinfo.get("is_destination")) or ptype_id in {"sink", "rasterDestination", "fileDestination", "vectorDestination"}
        params_out.append(
            {
                "name": pname,
                "description": pinfo.get("description") or pname,
                "type": ptype_id,
                "default": pinfo.get("default_value"),
                "optional": bool(pinfo.get("is_optional")),
                "is_destination": is_dest,
                "acceptable_values": (ptype_obj.get("acceptable_values") or [])[:4],
            }
        )
    # 输入图层排最前，输出排最后
    params_out.sort(key=lambda p: (2 if p["is_destination"] else (0 if p["type"] in {"source", "vector", "raster", "multilayer"} else 1)))
    return {
        "id": details.get("id") or alg_id,
        "name": details.get("name") or alg_id,
        "group": details.get("group") or "",
        "description": details.get("short_description") or "",
        "parameters": params_out,
    }


def _record_history(entry: dict[str, Any]) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    hist = load_processing_history(limit=100)
    hist.insert(0, entry)
    HISTORY_FILE.write_text(json.dumps(hist[:100], ensure_ascii=False, indent=2), encoding="utf-8")


def load_processing_history(limit: int = 30) -> list[dict[str, Any]]:
    if not HISTORY_FILE.exists():
        return []
    try:
        data = json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
        return data[:limit] if isinstance(data, list) else []
    except (OSError, json.JSONDecodeError):
        return []


def run_qgis_algorithm(alg_id: str, params: dict[str, Any], timeout: int = 300) -> dict[str, Any]:
    """
    静默调用本机 QGIS Processing 执行任意算法，自动补全输出文件路径，
    并将成功产出的图层写入处理历史，供前端自动加载到图层树与地图画布。
    """
    schema = describe_qgis_algorithm(alg_id)
    out_dir = Path(load_config().output_root) / "qgis_runs"
    out_dir.mkdir(parents=True, exist_ok=True)

    safe_alg = re.sub(r"[^A-Za-z0-9_]+", "_", alg_id)
    ts = datetime.now().strftime("%H%M%S")

    cmd = [_qgis_exe(), "run", alg_id, "--"]
    produced_files: list[str] = []
    used_params: dict[str, Any] = {}

    for p in schema["parameters"]:
        pname = p["name"]
        val = params.get(pname)

        if p["is_destination"]:
            if not val or str(val).strip() in {"", "TEMPORARY_OUTPUT"}:
                ext = ".tif" if "raster" in p["type"].lower() else ".gpkg"
                val = str(out_dir / f"{safe_alg}_{pname.lower()}_{ts}{ext}")
            produced_files.append(str(val))
            used_params[pname] = str(val)
            cmd.append(f"{pname}={val}")
            continue

        if val is None or str(val).strip() == "":
            continue
        if isinstance(val, bool):
            val_str = "true" if val else "false"
        else:
            val_str = str(val)
        used_params[pname] = val_str
        cmd.append(f"{pname}={val_str}")

    res = run_silent(cmd, timeout=timeout)
    existing_outputs = [f for f in produced_files if Path(f).exists()]
    ok = res.returncode == 0 and (bool(existing_outputs) or not produced_files)

    entry = {
        "timestamp": datetime.now().isoformat(timespec="seconds"),
        "alg_id": alg_id,
        "alg_name": schema["name"],
        "ok": ok,
        "params": used_params,
        "outputs": existing_outputs,
        "error": "" if ok else ((res.stderr or res.stdout or "执行失败")[-600:]),
    }
    _record_history(entry)

    if not ok:
        raise RuntimeError(f"QGIS 算法 {alg_id} 执行失败: {entry['error']}")

    return {
        "ok": True,
        "alg_id": alg_id,
        "alg_name": schema["name"],
        "outputs": existing_outputs,
        "primary_output": existing_outputs[0] if existing_outputs else "",
        "log": (res.stdout or "")[-1200:],
    }
