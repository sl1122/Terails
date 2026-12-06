from __future__ import annotations

import hashlib
import json
import math
import os
import platform
import re
import subprocess
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from .. import config as _cfg_mod
from ..config import load_config
from .capabilities import detect_toolchain
from .proc import run_silent
from .qgis_bridge import run_qgis_algorithm


def _state_dir() -> Path:
    d = _cfg_mod.STATE_DIR
    d.mkdir(parents=True, exist_ok=True)
    return d


# 旧 running 步骤超过该秒数视为调度中断，加载时自动降级，避免底部一直挂着幽灵进行中步骤
STALE_RUNNING_S = 600

# 最近一次被 UI/接口加载或写入的规划工作区；内部 recipe 追加步骤时镜像一份到该工作区，
# 避免“按 workspace 隔离后，工具新产出的步骤在底部看不到”的回归。
_LAST_PLAN_WORKSPACE = ""


def _remember_plan_workspace(workspace: str) -> None:
    global _LAST_PLAN_WORKSPACE
    raw = str(workspace or "").strip()
    if raw:
        _LAST_PLAN_WORKSPACE = raw


def _workspace_key(workspace: str) -> str:
    raw = str(workspace or "").strip()
    if not raw:
        return ""
    norm = os.path.normcase(os.path.abspath(os.path.expanduser(raw)))
    return hashlib.sha1(norm.encode("utf-8")).hexdigest()[:12]


def _plan_dir(workspace: str = "") -> Path:
    """规划按 workspace 隔离；空 workspace 保持旧全局目录，兼容既有调用与测试。"""
    key = _workspace_key(workspace)
    if not key:
        return _state_dir()
    d = _state_dir() / "workspaces" / key
    d.mkdir(parents=True, exist_ok=True)
    return d


def _pipeline_file(workspace: str = "") -> Path:
    return _plan_dir(workspace) / "pipeline_steps.json"


def _active_plan_file(workspace: str = "") -> Path:
    return _plan_dir(workspace) / "active_plan.json"


def _plans_dir() -> Path:
    d = _state_dir() / "plans"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _plans_index_file() -> Path:
    return _plans_dir() / "plans_index.json"


def _plan_keyword(meta: dict[str, Any], steps: list[dict[str, Any]]) -> str:
    raw = str(meta.get("title") or "").strip()
    if not raw and steps:
        raw = str(steps[0].get("title") or "").strip()
    cleaned = re.sub(r'[\\/:*?"<>|\s,，。；;、：:（）()]+', "_", raw).strip("_")
    return (cleaned[:18] or "GIS执行规划")


def _render_plan_markdown(plan_id: str, keyword: str, meta: dict[str, Any], steps: list[dict[str, Any]], created_at: str) -> str:
    lines = [
        "---",
        f"id: {plan_id}",
        f"keyword: {keyword}",
        f"title: {json.dumps(meta.get('title', ''), ensure_ascii=False)}",
        f"crs: {json.dumps(meta.get('crs', ''), ensure_ascii=False)}",
        f"workspace: {json.dumps(meta.get('workspace', ''), ensure_ascii=False)}",
        f"created_at: {created_at}",
        "---",
        "",
        f"# {meta.get('title') or keyword}",
        "",
    ]
    if meta.get("crs") or meta.get("scope"):
        lines.append(f"- **坐标系**: `{meta.get('crs', '')}`")
        if meta.get("scope"):
            lines.append(f"- **范围与口径**: {meta.get('scope')}")
        lines.append("")
    if meta.get("findings"):
        lines.append("## 数据体检与关键发现")
        for f in meta["findings"]:
            lines.append(f"- {f}")
        lines.append("")
    lines.append("## 执行步骤与验收门禁")
    for idx, s in enumerate(steps, 1):
        lines.append(f"### {idx}. {s.get('title', '')}（{s.get('status', 'pending')} · {s.get('qa_status', '') or '待检'}）")
        if s.get("goal"):
            lines.append(f"- 目标: {s.get('goal')}")
        if s.get("verification"):
            lines.append(f"- 门禁: {s.get('verification')}")
        if s.get("output"):
            lines.append(f"- 产物: `{s.get('output')}`")
        lines.append("")
    return "\n".join(lines)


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
    steps = load_pipeline_steps(limit=80)
    record = {
        "id": f"step_{datetime.now().strftime('%H%M%S')}_{len(steps) + 1}",
        "timestamp": datetime.now().isoformat(timespec="seconds"),
        "status": step.get("status") or "completed",
        **step,
    }
    steps.insert(0, record)
    _pipeline_file().write_text(json.dumps(steps[:80], ensure_ascii=False, indent=2), encoding="utf-8")
    ws = _LAST_PLAN_WORKSPACE
    if ws:
        wf = _pipeline_file(ws)
        wsteps: list[dict[str, Any]] = []
        if wf.exists():
            try:
                loaded = json.loads(wf.read_text(encoding="utf-8"))
                if isinstance(loaded, list):
                    wsteps = loaded
            except (OSError, json.JSONDecodeError):
                wsteps = []
        wsteps.insert(0, record)
        wf.write_text(json.dumps(wsteps[:80], ensure_ascii=False, indent=2), encoding="utf-8")
        af = _active_plan_file(ws)
        if af.exists():
            try:
                doc = json.loads(af.read_text(encoding="utf-8"))
                if isinstance(doc, dict):
                    doc["steps"] = wsteps[:80]
                    af.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
            except (OSError, json.JSONDecodeError):
                pass
    return _enrich_step(record)


def _parse_plan_ts(raw: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(raw or "").replace("Z", "+00:00"))
    except Exception:
        return None


def _degrade_stale_steps(steps: list[dict[str, Any]]) -> bool:
    """旧 running 步骤超时自动降级为 pending，并留下可审计标记。"""
    now = datetime.now().astimezone()
    changed = False
    for step in steps:
        if str(step.get("status") or "") != "running":
            continue
        started = _parse_plan_ts(step.get("started_at") or step.get("timestamp"))
        if started is None:
            continue
        if started.tzinfo is None:
            started = started.astimezone()
        age = int((now - started).total_seconds())
        if age <= STALE_RUNNING_S:
            continue
        step["status"] = "pending"
        step["degraded_at"] = now.isoformat(timespec="seconds")
        step["stale_running_s"] = age
        note = str(step.get("note") or "")
        if "超时自动降级" not in note:
            step["note"] = (f"{note}；超时自动降级".strip("；")) if note else "超时自动降级"
        changed = True
    return changed


def load_pipeline_steps(limit: int = 40, workspace: str = "") -> list[dict[str, Any]]:
    _remember_plan_workspace(workspace)
    pf = _pipeline_file(workspace)
    if not pf.exists():
        return []
    try:
        data = json.loads(pf.read_text(encoding="utf-8"))
        if not isinstance(data, list):
            return []
        cleaned = [s for s in data if "pytest-of-" not in str(s.get("output") or "")]
        if _degrade_stale_steps(cleaned):
            pf.write_text(json.dumps(cleaned, ensure_ascii=False, indent=2), encoding="utf-8")
            af = _active_plan_file(workspace)
            if af.exists():
                try:
                    doc = json.loads(af.read_text(encoding="utf-8"))
                    if isinstance(doc, dict):
                        doc["steps"] = cleaned
                        af.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
                except (OSError, json.JSONDecodeError):
                    pass
        return [_enrich_step(s) for s in cleaned[:limit]]
    except (OSError, json.JSONDecodeError):
        return []


def list_saved_plans() -> list[dict[str, Any]]:
    idx_f = _plans_index_file()
    if not idx_f.exists():
        return []
    try:
        items = json.loads(idx_f.read_text(encoding="utf-8"))
        return list(reversed(items)) if isinstance(items, list) else []
    except Exception:
        return []


def _save_plans_index(items: list[dict[str, Any]]) -> None:
    _plans_index_file().write_text(json.dumps(items[-30:], ensure_ascii=False, indent=2), encoding="utf-8")


def activate_saved_plan(plan_id: str, workspace: str = "") -> dict[str, Any]:
    idx_f = _plans_index_file()
    if not idx_f.exists():
        return {"ok": False, "error": "无归档规划"}
    items = json.loads(idx_f.read_text(encoding="utf-8"))
    found = next((x for x in items if x.get("id") == plan_id), None)
    if not found:
        return {"ok": False, "error": "未找到该归档规划"}
    meta = found.get("meta") or {}
    steps = found.get("steps") or []
    _pipeline_file(workspace).write_text(json.dumps(steps, ensure_ascii=False, indent=2), encoding="utf-8")
    _active_plan_file(workspace).write_text(json.dumps({"meta": meta, "steps": steps}, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"ok": True, "meta": meta, "steps": [_enrich_step(s) for s in steps]}


def delete_saved_plan(plan_id: str) -> dict[str, Any]:
    idx_f = _plans_index_file()
    if not idx_f.exists():
        return {"ok": False, "error": "无归档规划"}
    items = json.loads(idx_f.read_text(encoding="utf-8"))
    removed = None
    kept = []
    for it in items:
        if it.get("id") == plan_id and removed is None:
            removed = it
        else:
            kept.append(it)
    if removed is None:
        return {"ok": False, "error": "未找到该归档规划"}
    fp = removed.get("file_path")
    if fp:
        try:
            Path(fp).unlink(missing_ok=True)
        except Exception:
            pass
    _save_plans_index(kept)
    return {"ok": True, "deleted_id": plan_id, "plans": list(reversed(kept))}


def load_active_plan(limit: int = 40, workspace: str = "") -> dict[str, Any]:
    """加载完整结构化执行规划（Plan Brief + Findings + 实时核验过的 Steps + 归档列表）。"""
    meta: dict[str, Any] = {}
    af = _active_plan_file(workspace)
    if af.exists():
        try:
            raw = json.loads(af.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                meta = raw.get("meta") or {}
        except (OSError, json.JSONDecodeError):
            meta = {}
    return {
        "meta": meta,
        "steps": load_pipeline_steps(limit=limit, workspace=workspace),
        "plans": list_saved_plans(),
        "plans_dir": str(_plans_dir()),
    }


def clear_pipeline_steps(workspace: str = "") -> dict[str, Any]:
    _pipeline_file(workspace).write_text("[]", encoding="utf-8")
    af = _active_plan_file(workspace)
    if af.exists():
        af.unlink(missing_ok=True)
    return {"ok": True}


def set_interactive_plan(
    plan_steps: list[dict[str, Any]],
    meta: dict[str, Any] | None = None,
    workspace: str = "",
) -> list[dict[str, Any]]:
    """写入结构化执行规划并按关键词自动归档为独立 .md 文件（~/.terails/plans/）。"""
    workspace = str(workspace or (meta or {}).get("workspace") or "").strip()
    _remember_plan_workspace(workspace)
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
                    "tools": s.get("tools") if isinstance(s.get("tools"), list) else [],
                    "code": str(s.get("code") or ""),
                    "code_lang": str(s.get("code_lang") or "python"),
                    "logs": s.get("logs") if isinstance(s.get("logs"), list) else [],
                    "started_at": str(s.get("started_at") or ""),
                    "finished_at": str(s.get("finished_at") or ""),
                }
            )
        )
    _pipeline_file(workspace).write_text(json.dumps(normalized, ensure_ascii=False, indent=2), encoding="utf-8")
    meta_dict = {
        "title": (meta or {}).get("title") or "",
        "scope": (meta or {}).get("scope") or "",
        "crs": (meta or {}).get("crs") or "",
        "workspace": (meta or {}).get("workspace") or workspace,
        "proxy_warning": (meta or {}).get("proxy_warning") or "",
        "findings": (meta or {}).get("findings") or [],
        "updated_at": ts,
    }
    plan_doc = {"meta": meta_dict, "steps": normalized}
    _active_plan_file(workspace).write_text(json.dumps(plan_doc, ensure_ascii=False, indent=2), encoding="utf-8")

    # 自动按关键词归档为独立 .md 文件
    try:
        kw = _plan_keyword(meta_dict, normalized)
        idx_f = _plans_index_file()
        items = json.loads(idx_f.read_text(encoding="utf-8")) if idx_f.exists() else []
        existing = next((x for x in items if x.get("keyword") == kw), None)
        if existing:
            pid = existing["id"]
            md_path = Path(existing.get("file_path") or (_plans_dir() / f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{kw}.md"))
            existing["meta"] = meta_dict
            existing["steps"] = normalized
            existing["updated_at"] = ts
            existing["file_path"] = str(md_path)
        else:
            pid = f"pln_{datetime.now().strftime('%H%M%S')}_{len(items) + 1}"
            md_path = _plans_dir() / f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{kw}.md"
            items.append(
                {
                    "id": pid,
                    "keyword": kw,
                    "title": meta_dict.get("title") or kw,
                    "updated_at": ts,
                    "file_path": str(md_path),
                    "meta": meta_dict,
                    "steps": normalized,
                }
            )
        md_path.write_text(_render_plan_markdown(pid, kw, meta_dict, normalized, ts), encoding="utf-8")
        _save_plans_index(items)
    except Exception:
        pass

    return normalized


def update_pipeline_step(
    step_id: str,
    *,
    status: str | None = None,
    engine: str | None = None,
    goal: str | None = None,
    output: str | None = None,
    qa_status: str | None = None,
    elapsed_s: float | None = None,
    code: str | None = None,
    code_lang: str | None = None,
    log_line: str | None = None,
    tool_event: dict[str, Any] | None = None,
    workspace: str = "",
) -> dict[str, Any]:
    """增量更新大局规划中的单个步骤（状态、工具调用链、实时运行代码、输出日志与产物）。"""
    plan = load_active_plan(limit=60, workspace=workspace)
    steps: list[dict[str, Any]] = plan.get("steps") or []
    meta: dict[str, Any] = plan.get("meta") or {}
    if not steps:
        return {"ok": False, "error": "当前无活跃规划"}

    target = None
    for s in steps:
        if str(s.get("id") or "") == str(step_id):
            target = s
            break
    if target is None:
        # 兼容按 1-based 序号定位
        try:
            idx = int(step_id) - 1
            if 0 <= idx < len(steps):
                target = steps[idx]
        except Exception:
            pass
    if target is None:
        return {"ok": False, "error": f"未找到步骤: {step_id}"}

    ts = datetime.now().isoformat(timespec="seconds")
    if status:
        target["status"] = status
        if status == "running" and not target.get("started_at"):
            target["started_at"] = ts
        elif status in {"completed", "done", "failed"}:
            target["finished_at"] = ts
    if engine is not None:
        target["engine"] = engine
    if goal is not None:
        target["goal"] = goal
    if output is not None:
        target["output"] = output
    if qa_status is not None:
        target["qa_status"] = str(qa_status).upper()
    if elapsed_s is not None:
        target["elapsed_s"] = round(float(elapsed_s), 2)
    if code is not None:
        target["code"] = str(code)[:6000]
    if code_lang is not None:
        target["code_lang"] = str(code_lang)
    if log_line:
        logs = list(target.get("logs") or [])
        for ln in str(log_line).splitlines():
            s_ln = ln.rstrip()
            if s_ln:
                logs.append(s_ln[:300])
        target["logs"] = logs[-40:]
    if tool_event and isinstance(tool_event, dict):
        tools = list(target.get("tools") or [])
        tid = str(tool_event.get("id") or "")
        tname = str(tool_event.get("name") or tool_event.get("tool_name") or "tool")
        trec = {
            "id": tid or f"tl_{len(tools) + 1}",
            "name": tname,
            "engine": str(tool_event.get("engine") or target.get("engine") or "Python"),
            "status": str(tool_event.get("status") or "running"),
            "args": str(tool_event.get("args") or "")[:240],
            "elapsed_s": tool_event.get("elapsed_s"),
            "timestamp": ts,
        }
        updated = False
        for i, existing in enumerate(tools):
            if (tid and existing.get("id") == tid) or (
                not tid and existing.get("name") == tname and existing.get("status") == "running"
            ):
                tools[i] = {**existing, **trec}
                updated = True
                break
        if not updated:
            tools.append(trec)
        target["tools"] = tools[-20:]

    target["timestamp"] = ts
    enriched_steps = [_enrich_step(s) for s in steps]
    enriched_target = next((s for s in enriched_steps if s.get("id") == target.get("id")), _enrich_step(target))
    meta["updated_at"] = ts

    pf = _pipeline_file(workspace)
    tmp_pf = pf.with_suffix(".json.tmp")
    tmp_pf.write_text(json.dumps(enriched_steps, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp_pf, pf)

    af = _active_plan_file(workspace)
    tmp_af = af.with_suffix(".json.tmp")
    tmp_af.write_text(json.dumps({"meta": meta, "steps": enriched_steps}, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp_af, af)

    return {"ok": True, "step": enriched_target, "meta": meta, "steps": enriched_steps}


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
            "engine": "Terails/GDAL",
            "elapsed_s": round(time.monotonic() - t0, 2),
            "qa_status": "PASS",
            "output": str(out_json),
        }
    )
    return {**payload, "output": str(out_json)}


def sanitize_output_stem(raw_name: str, fallback: str = "空间分析专题图", max_len: int = 36) -> str:
    """将任意标题/工程名清洗为自然、无机械前缀的中文/英文合法文件名词干。"""
    text = str(raw_name or "").strip()
    text = re.sub(r"^(?:Terails[_\-\s]*)+", "", text, flags=re.IGNORECASE).strip()
    text = re.sub(r"[\\/:*?\"<>|\r\n\t]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip(" ._—–-()")
    if not text or text.lower() in {"project", "publication", "scientific"}:
        text = fallback
    return text[:max_len].strip(" ._—–-") or fallback


def unique_output_path(out_dir: Path, stem: str, suffix: str) -> Path:
    """优先使用干净语义文件名 `{stem}{suffix}`；仅同名冲突时轻量递增 `(2)`、`(3)`。"""
    out_dir.mkdir(parents=True, exist_ok=True)
    ext = suffix if suffix.startswith(".") else f".{suffix}"
    clean = sanitize_output_stem(stem)
    cand = out_dir / f"{clean}{ext}"
    if not cand.exists():
        return cand
    for idx in range(2, 500):
        cand = out_dir / f"{clean} ({idx}){ext}"
        if not cand.exists():
            return cand
    return out_dir / f"{clean}_{datetime.now().strftime('%H%M%S')}{ext}"


def build_real_aprx_project(
    layer_paths: list[str],
    project_name: str = "空间分析工程",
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
    stem = sanitize_output_stem(project_name, fallback="空间分析工程")
    out_aprx = unique_output_path(out_dir, stem, ".aprx")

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
m = maps[0] if maps else aprx.createMap("TerailsMap")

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
    lyt = aprx.createLayout({width_mm}, {height_mm}, "MILLIMETER", "Terails_Layout")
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
