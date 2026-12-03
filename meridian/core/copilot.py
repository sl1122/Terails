from __future__ import annotations

import json
import re
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Iterator

import httpx

from ..config import load_config, save_config
from .proc import run_silent
from .qgis_bridge import describe_qgis_algorithm, run_qgis_algorithm, search_qgis_algorithms
from .workspace import read_attribute_table, scan_workspace


# 需要用户明确点击许可审批的工具（Human-in-the-Loop）
GATED_TOOLS: dict[str, str] = {
    "run_python_sandbox": "在本地隔离沙箱中执行 Python 数据分析脚本",
    "fetch_web_resource": "访问外部网页 URL 获取公开资料",
    "update_map_style": "直接修改中央科研地图画布的样式与排版",
    "qgis_run_algorithm": "调用本机 QGIS Processing 运行空间分析算法并生成新图层",
}

_PENDING_PERMS: dict[str, dict[str, Any]] = {}
_PERM_LOCK = threading.Lock()


def resolve_permission(request_id: str, decision: str) -> dict[str, Any]:
    """接收前端用户点击的许可决策：allow_once | allow_session | deny。"""
    with _PERM_LOCK:
        slot = _PENDING_PERMS.get(request_id)
        if not slot:
            return {"ok": False, "error": "许可请求不存在或已超时"}
        slot["decision"] = decision
        slot["event"].set()
        return {"ok": True, "request_id": request_id, "decision": decision}


def _wait_for_permission(request_id: str, timeout: float = 120.0) -> str:
    ev = threading.Event()
    with _PERM_LOCK:
        _PENDING_PERMS[request_id] = {"event": ev, "decision": "deny"}
    ev.wait(timeout=timeout)
    with _PERM_LOCK:
        slot = _PENDING_PERMS.pop(request_id, {"decision": "deny"})
    return str(slot.get("decision") or "deny")


TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "inspect_workspace",
            "description": "扫描指定 GIS 项目目录，返回矢量、栅格、表格、CRS 与告警。",
            "parameters": {
                "type": "object",
                "properties": {"folder": {"type": "string"}},
                "required": ["folder"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_layer_table",
            "description": "读取矢量图层或表格的前 15 行属性表，核查字段名与数值。",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "fetch_web_resource",
            "description": "访问公开网页 URL 获取 GIS 资料、EPSG 说明或官方文档摘要。",
            "parameters": {
                "type": "object",
                "properties": {"url": {"type": "string"}},
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "update_map_style",
            "description": "直接修改中央地图画布的标题、期刊尺寸、色板或制图要素开关。",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "subtitle": {"type": "string"},
                    "preset_id": {"type": "string", "enum": ["nature_double", "nature_single", "acta_geographica", "planning_a4"]},
                    "palette_id": {"type": "string", "enum": ["eco_atlas", "prussian_academic", "terracotta_relief", "monochrome_sci"]},
                    "show_graticule": {"type": "boolean"},
                    "show_north_arrow": {"type": "boolean"},
                    "show_scalebar": {"type": "boolean"},
                    "show_legend": {"type": "boolean"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "qgis_search_algorithms",
            "description": "搜索本机 QGIS Processing 全部 733 个工业级空间算法（支持中英文如 缓冲/融合/裁剪/核密度/坡度/分区统计/空间连接/重分类/水文）。",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string", "description": "搜索关键词"}},
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "qgis_describe_algorithm",
            "description": "查询指定 QGIS 算法（如 native:buffer、native:dissolve）的精确参数名称与类型，运行算法前必须先调用此工具核对参数。",
            "parameters": {
                "type": "object",
                "properties": {"alg_id": {"type": "string"}},
                "required": ["alg_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "qgis_run_algorithm",
            "description": "调用本机 QGIS Processing 运行任意算法（支持 .shp/.gpkg/.tif 与 .gdb|layername=xxx），产出的新图层将自动挂载到界面图层树与地图画布。",
            "parameters": {
                "type": "object",
                "properties": {
                    "alg_id": {"type": "string"},
                    "params": {"type": "object", "description": "与 qgis_describe_algorithm 一致的参数键值对"},
                },
                "required": ["alg_id", "params"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_python_sandbox",
            "description": "在 60 秒超时隔离沙箱中运行 Python 分析脚本，返回输出与错误。",
            "parameters": {
                "type": "object",
                "properties": {"code": {"type": "string"}},
                "required": ["code"],
            },
        },
    },
]


def _resolve_science_python() -> str:
    """
    智能选择科学计算 Python 解释器：
    1. 优先使用本机 ArcGIS Pro Python（内置 scipy/numpy/pandas/osgeo/arcpy）；
    2. 其次使用系统常规 python.exe（严禁在 PyInstaller 打包态下调用 sys.executable 引发递归弹窗死机）。
    """
    import shutil
    from .capabilities import detect_toolchain

    bins = detect_toolchain(fast=True).get("binaries") or {}
    arc_py = bins.get("arcgis_python")
    if arc_py and Path(arc_py).exists():
        return str(arc_py)
    if not getattr(sys, "frozen", False):
        return sys.executable
    sys_py = shutil.which("python") or shutil.which("python3")
    if sys_py:
        return sys_py
    raise RuntimeError("打包态未找到可用的外部 Python 解释器（请确认系统 PATH 中存在 python.exe 或已安装 ArcGIS Pro）。")


def _run_python_sandbox(code: str, timeout: int = 60) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="meridian_py_") as td:
        script = Path(td) / "task.py"
        script.write_text(code, encoding="utf-8")
        try:
            py_exe = _resolve_science_python()
            res = run_silent([py_exe, str(script)], timeout=timeout, cwd=td)
            return {
                "ok": res.returncode == 0,
                "python": py_exe,
                "returncode": res.returncode,
                "stdout": (res.stdout or "")[-3000:],
                "stderr": (res.stderr or "")[-2000:],
            }
        except Exception as exc:
            return {"ok": False, "returncode": -1, "stdout": "", "stderr": str(exc)}


def _fetch_web_resource(url: str) -> dict[str, Any]:
    if not url.startswith(("http://", "https://")):
        return {"ok": False, "error": "仅允许 http/https URL"}
    try:
        with httpx.Client(timeout=15.0, follow_redirects=True) as client:
            r = client.get(url, headers={"User-Agent": "Meridian-GIS/1.1"})
            text = re.sub(r"<script[\s\S]*?</script>|<style[\s\S]*?</style>|<[^>]+>", " ", r.text)
            text = re.sub(r"\s+", " ", text).strip()
            return {"ok": r.status_code == 200, "status": r.status_code, "url": str(r.url), "excerpt": text[:2400]}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def _execute_tool(name: str, args: dict[str, Any], side_effects: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    actions: list[dict[str, Any]] = []
    try:
        if name == "inspect_workspace":
            data = scan_workspace(args["folder"])
            cfg = load_config()
            cfg.last_workspace = data["root"]
            save_config(cfg)
            side_effects["workspace_folder"] = data["root"]
            actions.append({"action": "open_folder", "payload": {"folder": data["root"]}})
            return {"count": data["count"], "crs_list": data["crs_list"], "items": data["items"][:25]}, actions
        if name == "read_layer_table":
            res = read_attribute_table(args["path"], limit=15)
            actions.append({"action": "open_table", "payload": {"path": args["path"]}})
            return res, actions
        if name == "fetch_web_resource":
            return _fetch_web_resource(args["url"]), actions
        if name == "update_map_style":
            side_effects["map_patch"] = args
            actions.append({"action": "update_map_style", "payload": args})
            return {"ok": True, "applied": args}, actions
        if name == "qgis_search_algorithms":
            res = search_qgis_algorithms(args.get("query", ""), limit=12)
            return {"ok": True, "total": res["total"], "items": [{"id": a["id"], "name": a["name"], "group": a["group"]} for a in res["items"]]}, actions
        if name == "qgis_describe_algorithm":
            return {"ok": True, **describe_qgis_algorithm(args["alg_id"])}, actions
        if name == "qgis_run_algorithm":
            out = run_qgis_algorithm(args["alg_id"], args.get("params") or {})
            outputs = out.get("outputs") or []
            side_effects.setdefault("produced_layers", []).extend(outputs)
            for out_path in outputs:
                actions.append({"action": "add_and_focus_layer", "payload": {"path": out_path, "label": out.get("alg_name", "")}})
            actions.append({"action": "refresh_pipeline", "payload": {}})
            return out, actions
        if name == "run_python_sandbox":
            out = _run_python_sandbox(args["code"])
            side_effects["last_script"] = args["code"]
            side_effects["last_terminal"] = out
            actions.append({"action": "update_script_terminal", "payload": {"code": args["code"], "terminal": out}})
            return out, actions
        return {"ok": False, "error": f"未知工具: {name}"}, actions
    except Exception as exc:
        return {"ok": False, "error": str(exc)}, actions


def _sse(event: str, payload: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


def stream_chat_with_copilot(
    messages: list[dict[str, Any]],
    workspace_context: dict[str, Any] | None = None,
    auto_approve: bool = False,
) -> Iterator[str]:
    """
    真实 SSE 流式对话引擎：
    - 逐字流式输出内容与推理思考过程 (reasoning_content)
    - 实时统计首字延迟 (TTFT) 与推理速度 (tok/s)
    - 高危/外部工具触发 Human-in-the-Loop 许可审批卡片
    """
    cfg = load_config()
    api_key = cfg.effective_api_key()
    if not api_key:
        yield _sse(
            "delta",
            {"content": "尚未配置大模型 API Key。请点击下方模型切换胶囊 → **「+ 管理 / 导入 API」** 配置或从环境变量一键导入。"},
        )
        yield _sse("done", {"ok": False, "metrics": {}, "side_effects": {}})
        return

    ctx_text = ""
    if workspace_context:
        checked_layers = workspace_context.get("checked_layers") or []
        ctx_text = (
            f"\n当前打开的工作区目录: {workspace_context.get('root', '未打开')}\n"
            f"当前协作模式: {workspace_context.get('active_mode', 'assist')} | 当前视图: {workspace_context.get('active_tab', 'interactive')}\n"
            f"坐标系: {', '.join(workspace_context.get('crs_list') or []) or '未知'}\n"
            f"用户当前勾选图层({len(checked_layers)}个): {json.dumps(checked_layers[:15], ensure_ascii=False)}\n"
            f"图层清单(前20项): {json.dumps((workspace_context.get('items') or [])[:20], ensure_ascii=False)}"
        )

    system_prompt = (
        "你是 Meridian 桌面 GIS 工作台的内置空间分析与科研制图助手。"
        "你擅长 ArcGIS Pro (arcpy)、QGIS、GDAL、空间统计、科研专题制图与 Python 数据处理。"
        "请使用清晰的 Markdown（标题、列表、代码块）简洁专业地用中文回答。"
        "严禁编造不存在的字段名或文件路径；需要查看数据、联网检索、运行脚本或修改出图样式时，直接调用对应工具。"
        + ctx_text
    )

    conv: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}, *messages[-16:]]
    url = cfg.llm_base_url.rstrip("/") + "/chat/completions"
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}

    session_auto = auto_approve
    side_effects: dict[str, Any] = {}
    t_start = time.monotonic()
    first_token_at: float | None = None
    char_count = 0

    with httpx.Client(timeout=120.0) as client:
        max_rounds = 8
        for round_idx in range(max_rounds):
            is_final_round = round_idx == max_rounds - 1
            body: dict[str, Any] = {
                "model": cfg.llm_model,
                "messages": conv,
                "tools": TOOL_DEFINITIONS,
                "tool_choice": "none" if is_final_round else "auto",
                "temperature": 0.2,
                "stream": True,
            }
            full_content = ""
            full_reasoning = ""
            tool_calls_acc: dict[int, dict[str, Any]] = {}

            try:
                with client.stream("POST", url, headers=headers, json=body) as resp:
                    if resp.status_code >= 400:
                        err_body = resp.read().decode("utf-8", errors="replace")[:400]
                        yield _sse("delta", {"content": f"\n\n> 模型接口错误 ({resp.status_code}): `{err_body}`"})
                        yield _sse("done", {"ok": False, "metrics": {}, "side_effects": side_effects})
                        return

                    for raw_line in resp.iter_lines():
                        if not raw_line or not raw_line.startswith("data:"):
                            continue
                        chunk_str = raw_line[5:].strip()
                        if chunk_str == "[DONE]":
                            break
                        try:
                            chunk = json.loads(chunk_str)
                        except json.JSONDecodeError:
                            continue
                        choices = chunk.get("choices") or []
                        if not choices:
                            continue
                        delta = choices[0].get("delta") or {}

                        r_piece = delta.get("reasoning_content") or ""
                        if r_piece:
                            if first_token_at is None:
                                first_token_at = time.monotonic()
                            full_reasoning += r_piece
                            char_count += len(r_piece)
                            yield _sse("reasoning", {"content": r_piece})

                        c_piece = delta.get("content") or ""
                        if c_piece:
                            if first_token_at is None:
                                first_token_at = time.monotonic()
                            full_content += c_piece
                            char_count += len(c_piece)
                            yield _sse("delta", {"content": c_piece})

                        for tc in delta.get("tool_calls") or []:
                            idx = int(tc.get("index", 0))
                            slot = tool_calls_acc.setdefault(
                                idx, {"id": tc.get("id") or f"tc_{idx}", "type": "function", "function": {"name": "", "arguments": ""}}
                            )
                            if tc.get("id"):
                                slot["id"] = tc["id"]
                            fn = tc.get("function") or {}
                            if fn.get("name"):
                                slot["function"]["name"] += fn["name"]
                            if fn.get("arguments"):
                                slot["function"]["arguments"] += fn["arguments"]
            except Exception as exc:
                yield _sse("delta", {"content": f"\n\n> 流式连接中断: `{exc}`"})
                yield _sse("done", {"ok": False, "metrics": {}, "side_effects": side_effects})
                return

            if not tool_calls_acc:
                elapsed = max(0.05, time.monotonic() - t_start)
                ttft_ms = int(((first_token_at or time.monotonic()) - t_start) * 1000)
                approx_tokens = max(1, int(char_count / 1.6))
                metrics = {
                    "model": cfg.llm_model,
                    "ttft_ms": ttft_ms,
                    "elapsed_s": round(elapsed, 2),
                    "approx_tokens": approx_tokens,
                    "tokens_per_sec": round(approx_tokens / elapsed, 1),
                }
                yield _sse("done", {"ok": True, "metrics": metrics, "side_effects": side_effects})
                return

            ordered_tcs = [tool_calls_acc[k] for k in sorted(tool_calls_acc.keys())]
            conv.append({"role": "assistant", "content": full_content, "tool_calls": ordered_tcs})

            for tc in ordered_tcs:
                fn_name = tc["function"]["name"]
                try:
                    fn_args = json.loads(tc["function"]["arguments"] or "{}")
                except json.JSONDecodeError:
                    fn_args = {}

                # 权限审批拦截
                if fn_name in GATED_TOOLS and not session_auto:
                    req_id = f"perm_{uuid.uuid4().hex[:8]}"
                    yield _sse(
                        "permission_request",
                        {
                            "request_id": req_id,
                            "tool": fn_name,
                            "description": GATED_TOOLS[fn_name],
                            "args": fn_args,
                        },
                    )
                    decision = _wait_for_permission(req_id, timeout=120.0)
                    if decision == "allow_session":
                        session_auto = True
                    if decision == "deny":
                        yield _sse("tool_result", {"tool": fn_name, "ok": False, "denied": True})
                        conv.append(
                            {
                                "role": "tool",
                                "tool_call_id": tc["id"],
                                "content": json.dumps({"ok": False, "error": "用户拒绝执行此操作"}, ensure_ascii=False),
                            }
                        )
                        continue

                result, ui_actions = _execute_tool(fn_name, fn_args, side_effects)
                for act in ui_actions:
                    yield _sse("ui_action", act)
                yield _sse("tool_result", {"tool": fn_name, "ok": bool(result.get("ok", True)), "denied": False})
                conv.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc["id"],
                        "content": json.dumps(result, ensure_ascii=False)[:4000],
                    }
                )

    elapsed = max(0.05, time.monotonic() - t_start)
    yield _sse("done", {"ok": True, "metrics": {"model": cfg.llm_model, "elapsed_s": round(elapsed, 2)}, "side_effects": side_effects})


def chat_with_copilot(
    messages: list[dict[str, Any]],
    workspace_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """兼容非流式调用接口。"""
    reply = ""
    side_effects: dict[str, Any] = {}
    metrics: dict[str, Any] = {}
    for raw in stream_chat_with_copilot(messages, workspace_context, auto_approve=True):
        if raw.startswith("event: delta"):
            data = json.loads(raw.split("data: ", 1)[1])
            reply += data.get("content", "")
        elif raw.startswith("event: done"):
            data = json.loads(raw.split("data: ", 1)[1])
            side_effects = data.get("side_effects") or {}
            metrics = data.get("metrics") or {}
    return {"ok": True, "reply": reply, "metrics": metrics, "side_effects": side_effects}
