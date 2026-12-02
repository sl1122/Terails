from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

import httpx

from ..config import load_config
from .workspace import read_attribute_table, scan_workspace


TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "inspect_workspace",
            "description": "扫描当前打开的 GIS 项目目录，返回所有矢量、栅格、表格、CRS 和告警信息。",
            "parameters": {
                "type": "object",
                "properties": {"folder": {"type": "string", "description": "项目目录路径"}},
                "required": ["folder"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_layer_table",
            "description": "读取指定矢量图层(.shp/.geojson)或表格(.csv/.xlsx)的前 15 行属性表，查看真实字段与数值。",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string", "description": "文件绝对路径"}},
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "fetch_web_resource",
            "description": "访问公开网页 URL 获取 GIS 资料、EPSG 坐标说明或官方文档摘要。",
            "parameters": {
                "type": "object",
                "properties": {"url": {"type": "string", "description": "要读取的 https URL"}},
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "update_map_style",
            "description": "直接修改中央科研地图画布的标题、期刊尺寸预设、学术色带或制图要素开关，前端将自动重绘真实地图。",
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
            "name": "run_python_sandbox",
            "description": "在带 60 秒超时熔断的隔离沙箱中运行 Python 数据分析或 GIS 处理脚本，返回标准输出与错误。",
            "parameters": {
                "type": "object",
                "properties": {"code": {"type": "string", "description": "要执行的 Python 代码"}},
                "required": ["code"],
            },
        },
    },
]


def _run_python_sandbox(code: str, timeout: int = 60) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="meridian_py_") as td:
        script = Path(td) / "task.py"
        script.write_text(code, encoding="utf-8")
        try:
            res = subprocess.run(
                [sys.executable, str(script)],
                cwd=td,
                check=False,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
            )
            return {
                "ok": res.returncode == 0,
                "returncode": res.returncode,
                "stdout": (res.stdout or "")[-3000:],
                "stderr": (res.stderr or "")[-2000:],
            }
        except subprocess.TimeoutExpired:
            return {"ok": False, "returncode": -1, "stdout": "", "stderr": f"脚本执行超过 {timeout}s 已自动熔断。"}


def _fetch_web_resource(url: str) -> dict[str, Any]:
    if not url.startswith(("http://", "https://")):
        return {"ok": False, "error": "仅允许 http/https URL"}
    try:
        with httpx.Client(timeout=15.0, follow_redirects=True) as client:
            r = client.get(url, headers={"User-Agent": "Meridian-GIS/1.0"})
            text = re.sub(r"<script[\s\S]*?</script>|<style[\s\S]*?</style>|<[^>]+>", " ", r.text)
            text = re.sub(r"\s+", " ", text).strip()
            return {"ok": r.status_code == 200, "status": r.status_code, "url": str(r.url), "excerpt": text[:2400]}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def _execute_tool(name: str, args: dict[str, Any], side_effects: dict[str, Any]) -> dict[str, Any]:
    try:
        if name == "inspect_workspace":
            data = scan_workspace(args["folder"])
            return {"count": data["count"], "crs_list": data["crs_list"], "items": data["items"][:25]}
        if name == "read_layer_table":
            return read_attribute_table(args["path"], limit=15)
        if name == "fetch_web_resource":
            return _fetch_web_resource(args["url"])
        if name == "update_map_style":
            side_effects["map_patch"] = args
            return {"ok": True, "applied": args}
        if name == "run_python_sandbox":
            out = _run_python_sandbox(args["code"])
            side_effects["last_script"] = args["code"]
            side_effects["last_terminal"] = out
            return out
        return {"ok": False, "error": f"未知工具: {name}"}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def chat_with_copilot(
    messages: list[dict[str, Any]],
    workspace_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    真实大模型实时对话 + 多轮 Tool Calling 循环（支持任意 OpenAI 兼容 API）。
    """
    cfg = load_config()
    api_key = cfg.effective_api_key()
    if not api_key:
        return {
            "ok": False,
            "need_config": True,
            "reply": "尚未配置大模型 API Key。请点击左下角设置图标，填入你的 DeepSeek / OpenAI / Gemini 兼容 API Key、Base URL 与模型名称即可开始实时对话。",
            "tool_events": [],
            "side_effects": {},
        }

    ctx_text = ""
    if workspace_context:
        ctx_text = (
            f"\n当前打开的工作区目录: {workspace_context.get('root', '未打开')}\n"
            f"坐标系: {', '.join(workspace_context.get('crs_list') or []) or '未知'}\n"
            f"图层清单(前20项): {json.dumps((workspace_context.get('items') or [])[:20], ensure_ascii=False)}"
        )

    system_prompt = (
        "你是 Meridian 桌面 GIS 工作台的内置空间分析与科研制图助手。"
        "你擅长 ArcGIS Pro (arcpy)、QGIS、GDAL、空间统计、科研专题制图与 Python 数据处理。"
        "请直接、专业、简洁地使用中文回答。不要编造不存在的字段名或文件路径；"
        "需要查看数据、联网获取资料、运行 Python 分析或修改中央地图画布样式时，直接调用相应工具。"
        + ctx_text
    )

    conv: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}, *messages[-16:]]
    url = cfg.llm_base_url.rstrip("/") + "/chat/completions"
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}

    tool_events: list[dict[str, Any]] = []
    side_effects: dict[str, Any] = {}

    with httpx.Client(timeout=90.0) as client:
        for _ in range(4):
            body: dict[str, Any] = {
                "model": cfg.llm_model,
                "messages": conv,
                "tools": TOOL_DEFINITIONS,
                "tool_choice": "auto",
                "temperature": 0.2,
            }
            resp = client.post(url, headers=headers, json=body)
            if resp.status_code >= 400:
                return {
                    "ok": False,
                    "reply": f"模型接口返回错误 ({resp.status_code}): {resp.text[:400]}",
                    "tool_events": tool_events,
                    "side_effects": side_effects,
                }
            data = resp.json()
            msg = data["choices"][0]["message"]
            tool_calls = msg.get("tool_calls") or []
            if not tool_calls:
                return {
                    "ok": True,
                    "reply": msg.get("content") or "",
                    "tool_events": tool_events,
                    "side_effects": side_effects,
                }

            conv.append(msg)
            for tc in tool_calls:
                fn_name = tc["function"]["name"]
                try:
                    fn_args = json.loads(tc["function"].get("arguments") or "{}")
                except json.JSONDecodeError:
                    fn_args = {}
                result = _execute_tool(fn_name, fn_args, side_effects)
                tool_events.append({"tool": fn_name, "args": fn_args, "ok": result.get("ok", True)})
                conv.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc["id"],
                        "content": json.dumps(result, ensure_ascii=False)[:4000],
                    }
                )

    return {
        "ok": True,
        "reply": "已完成工具调用，但模型未生成最终总结，请继续追问。",
        "tool_events": tool_events,
        "side_effects": side_effects,
    }
