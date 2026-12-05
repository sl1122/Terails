"""
Terails 标准 MCP Server (JSON-RPC 2.0 over stdio)。
任意具备 MCP 能力的外部 Agent（Antigravity / Claude Code / Cursor / Codex）均可直接配置挂载：
  command: python
  args: ["-m", "terails.mcp_server"]
无需触发虚拟桌面，即可直接扫描数据、调用 712 个 QGIS 算法、跑科研积木、渲染 600 DPI 科研图与生成 .aprx 工程。
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

import httpx

from .config import STATE_DIR, load_config, save_config
from .core.capabilities import detect_toolchain
from .core.map_engine import MapLayerSpec, MapRenderSpec, render_real_map
from .core.qa_gate import run_qa_gate
from .core.qgis_bridge import describe_qgis_algorithm, run_qgis_algorithm, search_qgis_algorithms
from .core.recipes import build_real_aprx_project, recipe_buffer_coverage, recipe_data_audit, recipe_entropy_weight, set_interactive_plan
from .core.workspace import read_attribute_table, scan_workspace


def _resolve_desktop_url() -> str:
    env_url = os.environ.get("TERAILS_DESKTOP_URL", "").strip()
    if env_url:
        return env_url.rstrip("/")
    rt_file = STATE_DIR / "runtime.json"
    if rt_file.exists():
        try:
            data = json.loads(rt_file.read_text(encoding="utf-8"))
            if data.get("url"):
                return str(data["url"]).rstrip("/")
        except Exception:
            pass
    return "http://127.0.0.1:8766"


def _notify_desktop(action: str, payload: dict[str, Any]) -> None:
    """向正在运行的 Terails 桌面窗口推送实时动作事件，实现无虚拟桌面的视窗直播联动。"""
    base = _resolve_desktop_url()
    try:
        with httpx.Client(timeout=1.5, trust_env=False) as client:
            client.post(f"{base}/api/control/dispatch", json={"action": action, "payload": payload})
    except Exception:
        pass


def _fetch_desktop_ui_state() -> dict[str, Any]:
    base = _resolve_desktop_url()
    try:
        with httpx.Client(timeout=1.5, trust_env=False) as client:
            resp = client.get(f"{base}/api/control/state")
            if resp.status_code == 200:
                return {"ok": True, "desktop_url": base, "state": resp.json()}
            return {"ok": False, "desktop_url": base, "error": f"HTTP {resp.status_code}"}
    except Exception as exc:
        return {"ok": False, "desktop_url": base, "error": f"未检测到运行中的桌面窗口: {exc}"}


MCP_TOOLS: list[dict[str, Any]] = [
    {
        "name": "terails_get_ui_state",
        "description": "获取 Terails 桌面端当前的实时界面状态（工作目录、已勾选图层与样式、协作模式、当前视图、前端异常）。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "terails_poll_user_messages",
        "description": "拉取用户在 Terails 桌面端 AI 助手输入框中发送给外部 Agent 的待处理指令（含当前工作区与图层上下文）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "only_pending": {"type": "boolean", "default": True},
                "mark_read": {"type": "boolean", "default": True},
            },
        },
    },
    {
        "name": "terails_post_assistant_message",
        "description": "向 Terails 桌面端右侧 AI 助手对话框实时推送外部 Agent 的 Markdown 回复、思考过程与已调用工具徽标。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "content": {"type": "string"},
                "agent_name": {"type": "string", "default": "Antigravity Agent"},
                "reasoning": {"type": "string", "default": ""},
                "tools": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["content"],
        },
    },
    {
        "name": "terails_scan_workspace",
        "description": "扫描本地 GIS 项目目录（自动展开 .gdb 内部图层，过滤杂项，返回 CRS 与字段清单）。",
        "inputSchema": {"type": "object", "properties": {"folder": {"type": "string"}}, "required": ["folder"]},
    },
    {
        "name": "terails_read_table",
        "description": "读取矢量图层、.gdb 子图层或 CSV/Excel 的属性表前 N 行。",
        "inputSchema": {
            "type": "object",
            "properties": {"path": {"type": "string"}, "limit": {"type": "integer", "default": 20}},
            "required": ["path"],
        },
    },
    {
        "name": "terails_qgis_search",
        "description": "中英文搜索本机 QGIS 全部 712+ 空间算法。",
        "inputSchema": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]},
    },
    {
        "name": "terails_qgis_describe",
        "description": "查看指定 QGIS 算法的精确参数 Schema。",
        "inputSchema": {"type": "object", "properties": {"alg_id": {"type": "string"}}, "required": ["alg_id"]},
    },
    {
        "name": "terails_qgis_run",
        "description": "静默执行任意 QGIS 算法并返回真实产出图层路径。",
        "inputSchema": {
            "type": "object",
            "properties": {"alg_id": {"type": "string"}, "params": {"type": "object"}},
            "required": ["alg_id", "params"],
        },
    },
    {
        "name": "terails_recipe_buffer_coverage",
        "description": "一键运行高层科研积木：融合缓冲 → 边界裁剪 → 可选覆盖点统计。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "facility_layer": {"type": "string"},
                "boundary_layer": {"type": "string"},
                "distance_m": {"type": "number", "default": 500},
                "demand_points_layer": {"type": "string", "default": ""},
            },
            "required": ["facility_layer", "boundary_layer"],
        },
    },
    {
        "name": "terails_recipe_entropy_weight",
        "description": "一键运行 Python 熵权法综合评价，输出带综合得分的 CSV。",
        "inputSchema": {"type": "object", "properties": {"table_path": {"type": "string"}}, "required": ["table_path"]},
    },
    {
        "name": "terails_render_publication_map",
        "description": "直接用真实图层渲染 600 DPI 出版级科研专题图 (PNG + PDF + ArcPy 脚本)。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "subtitle": {"type": "string", "default": ""},
                "preset_id": {"type": "string", "default": "nature_double"},
                "palette_id": {"type": "string", "default": "eco_atlas"},
                "layers": {"type": "array", "items": {"type": "object"}},
            },
            "required": ["title", "layers"],
        },
    },
    {
        "name": "terails_set_plan",
        "description": "向 Terails 桌面端推送结构化执行规划（遵循 terails-gis-planning Skill：含 meta 任务概览/口径/CRS/Findings 与每步目标/参数/验收门禁）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "meta": {"type": "object"},
                "steps": {"type": "array", "items": {"type": "object"}},
            },
            "required": ["steps"],
        },
    },
    {
        "name": "terails_recipe_data_audit",
        "description": "对指定目录全部栅格执行确定性体检（检出 U16 65535 / S8 -128 假 NoData、海岸负高程与分辨率差异）。",
        "inputSchema": {"type": "object", "properties": {"folder": {"type": "string"}}, "required": ["folder"]},
    },
    {
        "name": "terails_run_qa_gate",
        "description": "执行硬性 QA 质量门禁校验（校验栅格值域/NoData/阻力下界/道路水域相关性/廊道连通性），输出单源真相 qa_report.json。",
        "inputSchema": {"type": "object", "properties": {"spec": {"type": "object"}}, "required": ["spec"]},
    },
    {
        "name": "terails_build_aprx",
        "description": "调用本机 ArcGIS Pro arcpy 一键生成原生可编辑 .aprx 工程文件。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "layer_paths": {"type": "array", "items": {"type": "string"}},
                "project_name": {"type": "string", "default": "Terails_Project"},
            },
            "required": ["layer_paths"],
        },
    },
    {
        "name": "terails_await_user_decision",
        "description": "发起人机决策闸门：在 Terails 出版布局页弹出交付决策确认栏（排布模式、是否生成 .aprx 工程、备注需求），阻塞等待用户点击确认后返回编译好的结构化决策提示词以驱动后续执行。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "stage": {"type": "string", "default": "publication_delivery"},
                "summary": {"type": "string", "default": "请确认出图排布、是否生成 .aprx 工程及补充备注"},
                "defaults": {"type": "object"},
                "timeout_s": {"type": "number", "default": 300},
            },
        },
    },
    {
        "name": "terails_get_latest_decision",
        "description": "读取用户在 Terails 界面最新确认提交的出图/交付决策单与编译后的结构化提示词。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "terails_get_capabilities",
        "description": "能力自省：读取 Terails 当前已注册的全部科研期刊风格、经纬网/图例/指北针/比例尺枚举、本机 GIS 引擎与 UI 动作清单，用于制定特色出图方案与缺口自进化。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "terails_analyze_layout",
        "description": "空间版面感知器：计算图层数据质心、长宽比与16×16空白占用网格，返回零遮挡且视觉平衡的 legend_xy / north_xy / scale_xy 坐标。",
        "inputSchema": {
            "type": "object",
            "properties": {"layer_paths": {"type": "array", "items": {"type": "string"}}},
            "required": ["layer_paths"],
        },
    },
    {
        "name": "terails_apply_carto_style",
        "description": "实时驱动 Terails 桌面端「版面与要素」面板：同步拨动期刊风格、经纬网模式/密度、图例/指北针/比例尺样式与摆位，点亮控件聚光灯并自动触发出版预览或 600 DPI 渲染。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "subtitle": {"type": "string"},
                "journal_style": {"type": "string"},
                "preset_id": {"type": "string"},
                "palette_id": {"type": "string"},
                "graticule_mode": {"type": "string"},
                "graticule_density": {"type": "integer"},
                "legend_loc": {"type": "string"},
                "north_style": {"type": "string"},
                "north_loc": {"type": "string"},
                "scale_style": {"type": "string"},
                "scale_loc": {"type": "string"},
                "render": {"type": "boolean", "default": True},
                "fast_preview": {"type": "boolean", "default": False},
                "note": {"type": "string", "default": ""},
            },
        },
    },
]


def _call_tool(name: str, args: dict[str, Any]) -> Any:
    if name == "terails_get_ui_state":
        return _fetch_desktop_ui_state()
    if name == "terails_get_capabilities":
        base = _resolve_desktop_url()
        try:
            with httpx.Client(timeout=6.0, trust_env=False) as client:
                r = client.get(f"{base}/api/capabilities")
                if r.status_code == 200:
                    return r.json()
        except Exception:
            pass
        from .core.map_engine import get_map_catalog

        return {"ok": True, "cartography": get_map_catalog(), "engines": detect_toolchain(fast=True).get("engines", {})}
    if name == "terails_analyze_layout":
        from .core.map_engine import analyze_map_layout

        return analyze_map_layout(list(args.get("layer_paths") or []))
    if name == "terails_apply_carto_style":
        _notify_desktop("update_carto_style", dict(args))
        return {"ok": True, "dispatched": "update_carto_style", "params": dict(args)}
    if name == "terails_await_user_decision":
        base = _resolve_desktop_url()
        timeout_s = float(args.get("timeout_s", 300))
        try:
            with httpx.Client(timeout=timeout_s + 10.0, trust_env=False) as client:
                r = client.post(
                    f"{base}/api/decision/request",
                    json={
                        "stage": args.get("stage", "publication_delivery"),
                        "summary": args.get("summary", "请确认出图排布、是否生成 .aprx 工程及补充备注"),
                        "defaults": args.get("defaults") or {},
                        "wait": True,
                        "timeout_s": timeout_s,
                    },
                )
                return r.json() if r.status_code == 200 else {"ok": False, "error": f"HTTP {r.status_code}"}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
    if name == "terails_get_latest_decision":
        base = _resolve_desktop_url()
        try:
            with httpx.Client(timeout=2.0, trust_env=False) as client:
                r = client.get(f"{base}/api/decision/latest")
                return r.json() if r.status_code == 200 else {"ok": False, "error": f"HTTP {r.status_code}"}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
    if name == "terails_poll_user_messages":
        base = _resolve_desktop_url()
        try:
            with httpx.Client(timeout=1.5, trust_env=False) as client:
                r = client.get(
                    f"{base}/api/agent-bridge/inbox",
                    params={
                        "only_pending": bool(args.get("only_pending", True)),
                        "mark_read": bool(args.get("mark_read", True)),
                    },
                )
                return r.json() if r.status_code == 200 else {"ok": False, "error": f"HTTP {r.status_code}"}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
    if name == "terails_post_assistant_message":
        base = _resolve_desktop_url()
        try:
            with httpx.Client(timeout=1.5, trust_env=False) as client:
                r = client.post(
                    f"{base}/api/agent-bridge/reply",
                    json={
                        "content": args.get("content", ""),
                        "agent_name": args.get("agent_name", "Antigravity Agent"),
                        "reasoning": args.get("reasoning", ""),
                        "tools": args.get("tools") or [],
                    },
                )
                return r.json() if r.status_code == 200 else {"ok": False, "error": f"HTTP {r.status_code}"}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
    if name == "terails_scan_workspace":
        _notify_desktop("live_status", {"text": f"AI 正在扫描项目目录: {args['folder']}"})
        res = scan_workspace(args["folder"])
        cfg = load_config()
        cfg.last_workspace = res["root"]
        save_config(cfg)
        _notify_desktop("open_folder", {"folder": res["root"]})
        return res
    if name == "terails_read_table":
        res = read_attribute_table(args["path"], int(args.get("limit", 20)))
        _notify_desktop("open_table", {"path": args["path"]})
        return res
    if name == "terails_qgis_search":
        return search_qgis_algorithms(args.get("query", ""), limit=15)
    if name == "terails_qgis_describe":
        return describe_qgis_algorithm(args["alg_id"])
    if name == "terails_qgis_run":
        _notify_desktop("live_status", {"text": f"AI 正在运行 QGIS 算法: {args['alg_id']}"})
        res = run_qgis_algorithm(args["alg_id"], args.get("params") or {})
        if res.get("primary_output"):
            _notify_desktop("add_and_focus_layer", {"path": res["primary_output"], "label": res["alg_name"]})
        _notify_desktop("refresh_pipeline", {})
        return res
    if name == "terails_recipe_buffer_coverage":
        _notify_desktop("live_status", {"text": "AI 正在执行融合缓冲与覆盖统计积木..."})
        res = recipe_buffer_coverage(
            args["facility_layer"],
            args["boundary_layer"],
            float(args.get("distance_m", 500)),
            args.get("demand_points_layer", ""),
        )
        if res.get("output"):
            _notify_desktop("add_and_focus_layer", {"path": res["output"], "label": "服务覆盖结果"})
        _notify_desktop("refresh_pipeline", {})
        return res
    if name == "terails_recipe_entropy_weight":
        _notify_desktop("live_status", {"text": "AI 正在运行 Python 熵权法评价..."})
        res = recipe_entropy_weight(args["table_path"])
        out_tbl = res.get("output") or res.get("output_csv")
        if out_tbl:
            _notify_desktop("open_table", {"path": out_tbl})
        _notify_desktop("refresh_pipeline", {})
        return res
    if name == "terails_set_plan":
        meta = args.get("meta") or {}
        steps = set_interactive_plan(args.get("steps") or [], meta=meta)
        _notify_desktop("refresh_pipeline", {"meta": meta, "steps": steps})
        return {"ok": True, "count": len(steps), "meta": meta, "steps": steps}
    if name == "terails_render_publication_map":
        _notify_desktop("live_status", {"text": "AI 正在渲染 600 DPI 科研成果图..."})
        layers = [MapLayerSpec(**l) for l in args.get("layers", [])]
        spec = MapRenderSpec(
            title=args.get("title", "科研专题图"),
            subtitle=args.get("subtitle", ""),
            preset_id=args.get("preset_id", "nature_double"),
            palette_id=args.get("palette_id", "eco_atlas"),
            layers=layers,
            export_dpi=600,
        )
        res = render_real_map(spec)
        _notify_desktop(
            "show_publication",
            {
                "preview_url": f"/api/map/preview/{Path(res['preview_png']).name}",
                "pdf": res["publication_pdf"],
                "title": spec.title,
            },
        )
        return res
    if name == "terails_recipe_data_audit":
        _notify_desktop("live_status", {"text": f"AI 正在体检目录栅格数据: {args['folder']}"})
        res = recipe_data_audit(args["folder"])
        _notify_desktop("refresh_pipeline", {})
        return res
    if name == "terails_run_qa_gate":
        res = run_qa_gate(args.get("spec") or {})
        _notify_desktop("live_status", {"text": f"QA 门禁校验完成：{res['passed_count']}/{res['total_count']} 通过"})
        return res
    if name == "terails_build_aprx":
        _notify_desktop("live_status", {"text": "AI 正在生成原生 ArcGIS Pro (.aprx) 工程..."})
        return build_real_aprx_project(args.get("layer_paths", []), args.get("project_name", "Terails_Project"))
    raise ValueError(f"未知 MCP 工具: {name}")


def handle_rpc(req: dict[str, Any]) -> dict[str, Any] | None:
    req_id = req.get("id")
    method = req.get("method", "")
    params = req.get("params") or {}

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "terails-gis", "version": "2.1.0"},
            },
        }
    if method == "notifications/initialized":
        return None
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": MCP_TOOLS}}
    if method == "tools/call":
        try:
            out = _call_tool(params.get("name", ""), params.get("arguments") or {})
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"content": [{"type": "text", "text": json.dumps(out, ensure_ascii=False)}]},
            }
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"isError": True, "content": [{"type": "text", "text": str(exc)}]},
            }
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}


def main() -> int:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
            resp = handle_rpc(req)
            if resp is not None:
                sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
                sys.stdout.flush()
        except Exception as exc:
            sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": str(exc)}}) + "\n")
            sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
