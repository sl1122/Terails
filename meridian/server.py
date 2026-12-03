from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
import httpx
from pydantic import BaseModel, Field

from .config import (
    STATE_DIR,
    import_providers_from_env,
    import_providers_from_text,
    load_config,
    save_config,
    upsert_provider,
)
from .core.capabilities import detect_toolchain
from .core.control_bus import control_bus
from .core.copilot import (
    _run_python_sandbox,
    chat_with_copilot,
    resolve_permission,
    stream_chat_with_copilot,
)
from .core.qgis_bridge import (
    describe_qgis_algorithm,
    load_processing_history,
    run_qgis_algorithm,
    search_qgis_algorithms,
)
from .core.qa_gate import run_qa_gate
from .core.recipes import (
    build_real_aprx_project,
    clear_pipeline_steps,
    launch_native_gis,
    load_active_plan,
    load_pipeline_steps,
    recipe_buffer_coverage,
    recipe_data_audit,
    recipe_entropy_weight,
    set_interactive_plan,
)
from .core.toolbox import (
    fetch_osm_features,
    layer_to_wgs84_geojson,
    raster_to_wgs84_overlay,
    run_buffer,
    run_clip,
    run_dem_terrain,
    run_reproject,
    test_provider_connection,
)
from .core.workspace import read_attribute_table, scan_workspace


if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
    WEB_DIR = Path(sys._MEIPASS) / "meridian" / "web"
else:
    WEB_DIR = Path(__file__).resolve().parent / "web"

app = FastAPI(title="Meridian", version="2.0.0")


class ScanRequest(BaseModel):
    folder: str = Field(..., min_length=1)


class PathRequest(BaseModel):
    path: str = Field(..., min_length=1)


class TableRequest(BaseModel):
    path: str = Field(..., min_length=1)
    limit: int = Field(default=100, ge=1, le=500)


class LayerPayload(BaseModel):
    path: str
    label: str = ""
    color: str = ""
    cmap: str = ""
    marker: str = "o"
    size: float = 24.0
    alpha: float = 0.85
    visible: bool = True
    label_field: str = ""


class QgisRunRequest(BaseModel):
    alg_id: str = Field(..., min_length=1)
    params: dict[str, Any] = Field(default_factory=dict)


class BufferCoverageRecipeRequest(BaseModel):
    facility_layer: str
    boundary_layer: str
    distance_m: float = Field(default=500.0, gt=0)
    demand_points_layer: str = ""


class EntropyRecipeRequest(BaseModel):
    table_path: str
    indicator_cols: list[str] | None = None


class BuildAprxRequest(BaseModel):
    layer_paths: list[str] = Field(default_factory=list)
    project_name: str = "Meridian_Project"
    width_mm: float = 175.0
    height_mm: float = 125.0


class LaunchNativeRequest(BaseModel):
    app_name: str = Field(..., pattern="^(arcgis_pro|qgis)$")
    target_path: str = ""


class RenderMapRequest(BaseModel):
    title: str = "研究区空间分布专题图"
    subtitle: str = ""
    preset_id: str = "nature_double"
    palette_id: str = "eco_atlas"
    layers: list[LayerPayload] = Field(default_factory=list)
    show_graticule: bool = True
    show_north_arrow: bool = True
    show_scalebar: bool = True
    show_legend: bool = True
    export_dpi: int = Field(default=600, ge=150, le=600)


class ProviderUpsertRequest(BaseModel):
    id: str = Field(..., min_length=1)
    name: str = ""
    base_url: str = ""
    model: str = ""
    api_key: str = ""
    activate: bool = True


class ProviderImportTextRequest(BaseModel):
    raw_text: str = Field(..., min_length=1)


class ProviderTestRequest(BaseModel):
    base_url: str
    api_key: str = ""
    provider_id: str = ""


class ReprojectRequest(BaseModel):
    input_path: str
    target_epsg: str = "EPSG:4547"


class BufferRequest(BaseModel):
    input_path: str
    distance_m: float = Field(default=500.0, gt=0)


class ClipRequest(BaseModel):
    input_path: str
    clip_mask_path: str


class DemTerrainRequest(BaseModel):
    dem_path: str
    mode: str = "slope"


class OsmFetchRequest(BaseModel):
    bbox: list[float]
    category: str = "parks"


class ChatRequest(BaseModel):
    messages: list[dict[str, Any]]
    workspace_context: dict[str, Any] | None = None
    auto_approve: bool = False


class PermissionDecisionRequest(BaseModel):
    request_id: str
    decision: str = Field(..., pattern="^(allow_once|allow_session|deny)$")


class PlanStepsRequest(BaseModel):
    meta: dict[str, Any] = Field(default_factory=dict)
    steps: list[dict[str, Any]] = Field(default_factory=list)


class RasterOverlayRequest(BaseModel):
    path: str
    cmap: str = "viridis"


class ControlDispatchRequest(BaseModel):
    action: str = Field(..., min_length=1)
    payload: dict[str, Any] = Field(default_factory=dict)


class AgentBridgeSendRequest(BaseModel):
    text: str = Field(..., min_length=1)
    context: dict[str, Any] = Field(default_factory=dict)


class AgentBridgeReplyRequest(BaseModel):
    content: str = Field(..., min_length=1)
    agent_name: str = "External Agent"
    reasoning: str = ""
    tools: list[str] = Field(default_factory=list)
    reply_to: str = ""


class ScriptRunRequest(BaseModel):
    code: str = Field(..., min_length=1)


@app.get("/api/health")
async def api_health() -> dict[str, Any]:
    return {"ok": True, "app": "Meridian", "version": "2.0.0"}


@app.get("/api/toolchain")
async def api_toolchain(fast: bool = True) -> dict[str, Any]:
    return await asyncio.to_thread(detect_toolchain, fast)


@app.get("/api/config")
async def api_get_config() -> dict[str, Any]:
    return load_config().to_public_dict()


@app.post("/api/providers/upsert")
async def api_upsert_provider(req: ProviderUpsertRequest) -> dict[str, Any]:
    cfg = upsert_provider(req.id, req.name, req.base_url, req.model, req.api_key, req.activate)
    return cfg.to_public_dict()


@app.post("/api/providers/import-env")
async def api_import_env() -> dict[str, Any]:
    return await asyncio.to_thread(import_providers_from_env)


@app.post("/api/providers/import-text")
async def api_import_text(req: ProviderImportTextRequest) -> dict[str, Any]:
    try:
        return await asyncio.to_thread(import_providers_from_text, req.raw_text)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/providers/test")
async def api_test_provider(req: ProviderTestRequest) -> dict[str, Any]:
    key = req.api_key.strip()
    if not key and req.provider_id:
        cfg = load_config()
        cfg.active_provider_id = req.provider_id
        key = cfg.effective_api_key()
    return await asyncio.to_thread(test_provider_connection, req.base_url, key)


@app.post("/api/workspace/scan")
async def api_scan_workspace(req: ScanRequest) -> dict[str, Any]:
    try:
        res = await asyncio.to_thread(scan_workspace, req.folder)
        cfg = load_config()
        cfg.last_workspace = res["root"]
        save_config(cfg)
        control_bus.update_ui_state({"workspace": res["root"]})
        return res
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/workspace/table")
async def api_read_table(req: TableRequest) -> dict[str, Any]:
    try:
        return await asyncio.to_thread(read_attribute_table, req.path, req.limit)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/map/geojson")
async def api_layer_geojson(req: PathRequest) -> dict[str, Any]:
    try:
        return await asyncio.to_thread(layer_to_wgs84_geojson, req.path)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/map/raster")
async def api_layer_raster(req: RasterOverlayRequest) -> dict[str, Any]:
    try:
        return await asyncio.to_thread(raster_to_wgs84_overlay, req.path, req.cmap)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/map/raster-overlay/{filename}")
async def api_raster_overlay_file(filename: str) -> FileResponse:
    safe = Path(filename).name
    target = STATE_DIR / "raster_overlays" / safe
    if not target.exists():
        raise HTTPException(status_code=404, detail="栅格预览图不存在")
    return FileResponse(target, media_type="image/png")


@app.get("/api/map/catalog")
async def api_map_catalog() -> dict[str, Any]:
    from .core.map_engine import get_map_catalog

    return get_map_catalog()


_TILE_UPSTREAMS: dict[str, str] = {
    "amap_light": "https://webrd01.is.autonavi.com/appmaptile?lang=zh_cn&size=1&scale=1&style=7&x={x}&y={y}&z={z}",
    "amap_sat": "https://webst01.is.autonavi.com/appmaptile?style=6&x={x}&y={y}&z={z}",
    "esri_dark_gray": "https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Base/MapServer/tile/{z}/{y}/{x}",
    "esri_light_gray": "https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Light_Gray_Base/MapServer/tile/{z}/{y}/{x}",
    "esri_sat": "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
    "osm": "https://tile.openstreetmap.org/{z}/{x}/{y}.png",
}

_TRANSPARENT_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
    b"\x00\x00\x00\rIDATx\x9cc`\x00\x00\x00\x02\x00\x01\xe2!\xbc3\x00\x00\x00\x00IEND\xaeB`\x82"
)
_TILE_HTTP: httpx.AsyncClient | None = None


def _get_tile_http() -> httpx.AsyncClient:
    global _TILE_HTTP
    if _TILE_HTTP is None or _TILE_HTTP.is_closed:
        _TILE_HTTP = httpx.AsyncClient(
            timeout=httpx.Timeout(8.0, connect=4.0),
            headers={"User-Agent": "Meridian-GIS/2.2"},
            follow_redirects=True,
        )
    return _TILE_HTTP


@app.get("/api/tiles/{style}/{z}/{x}/{y}.png")
async def api_tile_proxy(style: str, z: int, x: int, y: int) -> Response:
    """本地磁盘缓存瓦片代理：命中缓存毫秒级返回，彻底消除海外底图反复卡顿与缺块。"""
    tpl = _TILE_UPSTREAMS.get(style)
    if not tpl:
        raise HTTPException(status_code=404, detail="未知底图样式")
    cache_dir = STATE_DIR / "tile_cache" / style
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_file = cache_dir / f"{z}_{x}_{y}.png"
    if cache_file.exists():
        return Response(
            content=cache_file.read_bytes(),
            media_type="image/png",
            headers={"Cache-Control": "public, max-age=604800"},
        )
    try:
        resp = await _get_tile_http().get(tpl.format(z=z, x=x, y=y))
        if resp.status_code == 200 and len(resp.content) > 100:
            cache_file.write_bytes(resp.content)
            return Response(
                content=resp.content,
                media_type=resp.headers.get("content-type", "image/png"),
                headers={"Cache-Control": "public, max-age=604800"},
            )
    except Exception:
        pass
    return Response(content=_TRANSPARENT_PNG, media_type="image/png", headers={"Cache-Control": "no-cache"})


@app.post("/api/map/render")
async def api_render_map(req: RenderMapRequest) -> dict[str, Any]:
    try:
        from .core.map_engine import MapLayerSpec, MapRenderSpec, render_real_map

        spec = MapRenderSpec(
            title=req.title,
            subtitle=req.subtitle,
            preset_id=req.preset_id,
            palette_id=req.palette_id,
            layers=[MapLayerSpec(**l.model_dump()) for l in req.layers],
            show_graticule=req.show_graticule,
            show_north_arrow=req.show_north_arrow,
            show_scalebar=req.show_scalebar,
            show_legend=req.show_legend,
            export_dpi=req.export_dpi,
        )
        res = await asyncio.to_thread(render_real_map, spec)
        res["preview_url"] = f"/api/map/preview/{Path(res['preview_png']).name}"
        return res
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.get("/api/map/preview/{filename}")
async def api_map_preview(filename: str) -> FileResponse:
    safe = Path(filename).name
    target = Path(load_config().output_root) / "maps" / safe
    if not target.exists():
        raise HTTPException(status_code=404, detail="地图预览不存在")
    return FileResponse(target, media_type="image/png")


@app.post("/api/toolbox/reproject")
async def api_tool_reproject(req: ReprojectRequest) -> dict[str, Any]:
    try:
        return await asyncio.to_thread(run_reproject, req.input_path, req.target_epsg)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/toolbox/buffer")
async def api_tool_buffer(req: BufferRequest) -> dict[str, Any]:
    try:
        return await asyncio.to_thread(run_buffer, req.input_path, req.distance_m)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/toolbox/clip")
async def api_tool_clip(req: ClipRequest) -> dict[str, Any]:
    try:
        return await asyncio.to_thread(run_clip, req.input_path, req.clip_mask_path)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/toolbox/dem")
async def api_tool_dem(req: DemTerrainRequest) -> dict[str, Any]:
    try:
        return await asyncio.to_thread(run_dem_terrain, req.dem_path, req.mode)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/toolbox/osm")
async def api_tool_osm(req: OsmFetchRequest) -> dict[str, Any]:
    try:
        return await asyncio.to_thread(fetch_osm_features, req.bbox, req.category)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/qgis/algorithms")
async def api_qgis_algorithms(q: str = "", provider: str = "", limit: int = 35) -> dict[str, Any]:
    try:
        return await asyncio.to_thread(search_qgis_algorithms, q, provider, limit)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.get("/api/qgis/describe/{alg_id:path}")
async def api_qgis_describe(alg_id: str) -> dict[str, Any]:
    try:
        return await asyncio.to_thread(describe_qgis_algorithm, alg_id)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/qgis/run")
async def api_qgis_run(req: QgisRunRequest) -> dict[str, Any]:
    try:
        res = await asyncio.to_thread(run_qgis_algorithm, req.alg_id, req.params)
        await control_bus.dispatch("refresh_pipeline", {})
        return res
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/qgis/history")
async def api_qgis_history(limit: int = 30) -> dict[str, Any]:
    items = await asyncio.to_thread(load_processing_history, limit)
    return {"ok": True, "items": items}


@app.post("/api/system/open-folder")
async def api_open_folder(req: PathRequest) -> dict[str, Any]:
    import os

    target = Path(req.path)
    folder = target if target.is_dir() else target.parent
    if not folder.exists():
        raise HTTPException(status_code=404, detail="目录不存在")
    try:
        os.startfile(str(folder))  # type: ignore[attr-defined]
        return {"ok": True, "opened": str(folder)}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/api/recipes/buffer-coverage")
async def api_recipe_buffer_coverage(req: BufferCoverageRecipeRequest) -> dict[str, Any]:
    try:
        res = await asyncio.to_thread(
            recipe_buffer_coverage, req.facility_layer, req.boundary_layer, req.distance_m, req.demand_points_layer
        )
        await control_bus.dispatch("refresh_pipeline", {})
        return res
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/recipes/entropy-weight")
async def api_recipe_entropy_weight(req: EntropyRecipeRequest) -> dict[str, Any]:
    try:
        res = await asyncio.to_thread(recipe_entropy_weight, req.table_path, req.indicator_cols)
        await control_bus.dispatch("refresh_pipeline", {})
        return res
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/recipes/data-audit")
async def api_recipe_data_audit(req: ScanRequest) -> dict[str, Any]:
    try:
        res = await asyncio.to_thread(recipe_data_audit, req.folder)
        await control_bus.dispatch("refresh_pipeline", {})
        return res
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/qa/run")
async def api_run_qa_gate(spec: dict[str, Any]) -> dict[str, Any]:
    return await asyncio.to_thread(run_qa_gate, spec)


@app.post("/api/aprx/build")
async def api_build_aprx(req: BuildAprxRequest) -> dict[str, Any]:
    return await asyncio.to_thread(build_real_aprx_project, req.layer_paths, req.project_name, req.width_mm, req.height_mm)


@app.post("/api/system/launch-native")
async def api_launch_native(req: LaunchNativeRequest) -> dict[str, Any]:
    try:
        return await asyncio.to_thread(launch_native_gis, req.app_name, req.target_path)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/pipeline/steps")
async def api_pipeline_steps() -> dict[str, Any]:
    plan = await asyncio.to_thread(load_active_plan, 40)
    return {"ok": True, "meta": plan["meta"], "steps": plan["steps"]}


@app.post("/api/pipeline/clear")
async def api_pipeline_clear() -> dict[str, Any]:
    return await asyncio.to_thread(clear_pipeline_steps)


@app.post("/api/pipeline/plan")
async def api_pipeline_set_plan(req: PlanStepsRequest) -> dict[str, Any]:
    steps = await asyncio.to_thread(set_interactive_plan, req.steps, req.meta)
    await control_bus.dispatch("refresh_pipeline", {"meta": req.meta, "steps": steps})
    return {"ok": True, "meta": req.meta, "steps": steps}


@app.post("/api/copilot/chat")
async def api_copilot_chat(req: ChatRequest) -> dict[str, Any]:
    return await asyncio.to_thread(chat_with_copilot, req.messages, req.workspace_context)


@app.post("/api/copilot/stream")
def api_copilot_stream(req: ChatRequest) -> StreamingResponse:
    return StreamingResponse(
        stream_chat_with_copilot(req.messages, req.workspace_context, req.auto_approve),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.post("/api/copilot/permission")
async def api_copilot_permission(req: PermissionDecisionRequest) -> dict[str, Any]:
    return resolve_permission(req.request_id, req.decision)


@app.post("/api/script/run")
async def api_script_run(req: ScriptRunRequest) -> dict[str, Any]:
    return await asyncio.to_thread(_run_python_sandbox, req.code, 60)


@app.get("/api/control/state")
async def api_control_state() -> dict[str, Any]:
    return control_bus.ui_state


@app.post("/api/control/dispatch")
async def api_control_dispatch(req: ControlDispatchRequest) -> dict[str, Any]:
    return await control_bus.dispatch(req.action, req.payload)


@app.post("/api/agent-bridge/send")
async def api_agent_bridge_send(req: AgentBridgeSendRequest) -> dict[str, Any]:
    msg = control_bus.enqueue_user_message(req.text, req.context)
    return {"ok": True, "message": msg}


@app.get("/api/agent-bridge/inbox")
async def api_agent_bridge_inbox(only_pending: bool = True, mark_read: bool = True) -> dict[str, Any]:
    items = control_bus.poll_user_messages(only_pending=only_pending, mark_read=mark_read)
    return {"ok": True, "count": len(items), "messages": items}


@app.post("/api/agent-bridge/reply")
async def api_agent_bridge_reply(req: AgentBridgeReplyRequest) -> dict[str, Any]:
    return await control_bus.post_agent_reply(
        content=req.content,
        agent_name=req.agent_name,
        reasoning=req.reasoning,
        tools=req.tools,
        reply_to=req.reply_to,
    )


@app.websocket("/ws/control")
async def ws_control(ws: WebSocket) -> None:
    await control_bus.connect(ws)
    try:
        while True:
            msg = await ws.receive_json()
            if isinstance(msg, dict) and msg.get("type") == "state":
                control_bus.update_ui_state(msg.get("payload") or {})
    except WebSocketDisconnect:
        control_bus.disconnect(ws)
    except Exception:
        control_bus.disconnect(ws)


if WEB_DIR.exists():
    app.mount("/", StaticFiles(directory=str(WEB_DIR), html=True), name="web")
