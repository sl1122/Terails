from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
import httpx
from pydantic import BaseModel, Field

from . import __version__ as APP_VERSION
from .config import (
    STATE_DIR,
    import_providers_from_env,
    import_providers_from_text,
    load_config,
    save_config,
    upsert_provider,
)
from .core.capabilities import detect_toolchain
from .core.collab import collab_store
from .core.dispatcher import AutoDispatcher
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
    activate_saved_plan,
    build_real_aprx_project,
    clear_pipeline_steps,
    delete_saved_plan,
    launch_native_gis,
    list_saved_plans,
    load_active_plan,
    load_pipeline_steps,
    recipe_buffer_coverage,
    recipe_data_audit,
    recipe_entropy_weight,
    set_interactive_plan,
    update_pipeline_step,
)
from .core.toolbox import (
    fetch_osm_features,
    layer_to_wgs84_geojson,
    raster_to_wgs84_overlay,
    render_raster_xyz_tile,
    run_buffer,
    run_clip,
    run_dem_terrain,
    run_reproject,
    test_provider_connection,
)
from .core.workspace import read_attribute_table, scan_workspace


if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
    WEB_DIR = Path(sys._MEIPASS) / "terails" / "web"
else:
    WEB_DIR = Path(__file__).resolve().parent / "web"

app = FastAPI(title="Terails", version=APP_VERSION)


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
    value_field: str = ""
    discrete_labels: list[str] = Field(default_factory=list)
    discrete_colors: list[str] = Field(default_factory=list)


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
    project_name: str = "空间分析工程"
    width_mm: float = 175.0
    height_mm: float = 125.0


class LaunchNativeRequest(BaseModel):
    app_name: str = Field(..., pattern="^(arcgis_pro|qgis)$")
    target_path: str = ""


class RenderMapRequest(BaseModel):
    title: str = "研究区空间分布专题图"
    subtitle: str = ""
    author_info: str = ""
    preset_id: str = "nature_double"
    palette_id: str = "eco_atlas"
    layout_mode: str = Field(default="1x1", pattern="^(1x1|1x2|2x2)$")
    panel_paths: list[str] = Field(default_factory=list)
    layers: list[LayerPayload] = Field(default_factory=list)
    show_graticule: bool = True
    show_north_arrow: bool = True
    show_scalebar: bool = True
    show_legend: bool = True
    export_dpi: int = Field(default=600, ge=120, le=600)
    journal_style: str = "nature_minimal"
    graticule_mode: str = "lonlat_ticks"
    graticule_density: int = Field(default=4, ge=2, le=8)
    legend_loc: str = "inside_br"
    north_style: str = "classic_swallow"
    north_loc: str = "tr"
    scale_style: str = "alternating"
    scale_loc: str = "bl"
    legend_xy: list[float] | None = None
    north_xy: list[float] | None = None
    scale_xy: list[float] | None = None
    fast_preview: bool = False


class LayoutAnalysisRequest(BaseModel):
    layer_paths: list[str] = Field(default_factory=list)


class DecisionRequestPayload(BaseModel):
    stage: str = "publication_delivery"
    summary: str = "请确认出图排布、是否生成 .aprx 工程及补充备注"
    defaults: dict[str, Any] = Field(default_factory=dict)
    wait: bool = True
    timeout_s: float = Field(default=300.0, ge=1.0, le=900.0)


class DecisionSubmitPayload(BaseModel):
    decision_id: str = ""
    stage: str = "publication_delivery"
    workspace: str = ""
    layout_mode: str = "1x1"
    preset_id: str = "nature_double"
    export_dpi: int = 600
    title: str = ""
    subtitle: str = ""
    author_info: str = ""
    panel_paths: list[str] = Field(default_factory=list)
    generate_aprx: bool = False
    notes: str = ""
    layers: list[dict[str, Any]] = Field(default_factory=list)


class SessionSavePayload(BaseModel):
    workspace: str = ""
    active_order: list[str] = Field(default_factory=list)
    hidden_paths: list[str] = Field(default_factory=list)
    layer_styles: dict[str, Any] = Field(default_factory=dict)
    produced_items: list[dict[str, Any]] = Field(default_factory=list)
    pub_gallery: list[dict[str, Any]] = Field(default_factory=list)
    author_info: str = ""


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
    workspace: str = ""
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
    # 构建戳：标明这只 exe 由哪个 commit 打出来（tools/stamp_build.py 写入，缺失则为 dev）
    from .build_info import health_fields

    return {"ok": True, "app": "Terails", "version": APP_VERSION, **health_fields()}


@app.get("/api/toolchain")
async def api_toolchain(fast: bool = True) -> dict[str, Any]:
    return await asyncio.to_thread(detect_toolchain, fast)


class AuthorPrefRequest(BaseModel):
    default_author_info: str = ""
    auto_attach_author: bool = False


@app.get("/api/config")
async def api_get_config() -> dict[str, Any]:
    return load_config().to_public_dict()


@app.post("/api/config/author")
async def api_save_author_pref(req: AuthorPrefRequest) -> dict[str, Any]:
    """保存本地常驻落款开关与作者/单位落款（仅存 ~/.terails/config.json，不入代码库）。"""
    cfg = load_config()
    cfg.default_author_info = req.default_author_info.strip()
    cfg.auto_attach_author = bool(req.auto_attach_author)
    save_config(cfg)
    return {"ok": True, "default_author_info": cfg.default_author_info, "auto_attach_author": cfg.auto_attach_author}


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


@app.get("/api/map/raster-tile/{sig}/{z}/{x}/{y}.png")
async def api_raster_xyz_tile(sig: str, z: int, x: int, y: int) -> Response:
    """本地动态 XYZ 栅格瓦片金字塔：任意放大至 30m 原始像元永不模糊，带磁盘缓存。"""
    data = await asyncio.to_thread(render_raster_xyz_tile, sig, z, x, y)
    return Response(
        content=data,
        media_type="image/png",
        headers={"Cache-Control": "public, max-age=86400"},
    )


class CustomStyleRequest(BaseModel):
    id: str = Field(..., min_length=2, max_length=48)
    name: str = Field(..., min_length=1, max_length=64)
    bg: str = "#FFFFFF"
    ink: str = "#111827"
    muted: str = "#4B5563"
    grid: str = "#94A3B8"
    spine_lw: float = 0.85
    double_frame: bool = False
    fonts: list[str] = Field(default_factory=lambda: ["Microsoft YaHei", "Arial", "DejaVu Sans"])
    legend_bg: str = "#FFFFFF"
    legend_edge: str = "#D1D5DB"


@app.post("/api/map/styles/register")
async def api_register_custom_style(req: CustomStyleRequest) -> dict[str, Any]:
    """声明式注册新期刊/学科出图风格至 ~/.terails/styles/*.json，零代码侵入热生效。"""
    from .core.map_engine import register_custom_journal_style

    try:
        return await asyncio.to_thread(register_custom_journal_style, req.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _prune_cache_dir(cache_dir: Path, max_files: int) -> int:
    if not cache_dir.exists():
        return 0
    files = [f for f in cache_dir.rglob("*") if f.is_file()]
    if len(files) <= max_files:
        return 0
    files.sort(key=lambda p: p.stat().st_mtime)
    removed = 0
    for f in files[: len(files) - max_files]:
        try:
            f.unlink(missing_ok=True)
            removed += 1
        except OSError:
            pass
    return removed


@app.on_event("startup")
async def _startup_cache_maintenance() -> None:
    """后台极轻量 LRU 缓存巡检，防止瓦片与临时 GeoJSON 缓存长期无限膨胀。"""
    def _run() -> None:
        _prune_cache_dir(STATE_DIR / "tile_cache", 1500)
        _prune_cache_dir(STATE_DIR / "geojson_cache", 60)
        _prune_cache_dir(STATE_DIR / "raster_tiles", 400)

    asyncio.create_task(asyncio.to_thread(_run))


@app.get("/api/map/catalog")
async def api_map_catalog() -> dict[str, Any]:
    from .core.map_engine import get_map_catalog

    return get_map_catalog()


@app.post("/api/map/layout-analysis")
async def api_map_layout_analysis(req: LayoutAnalysisRequest) -> dict[str, Any]:
    """空间版面感知器：计算数据质心、16×16占用网格空白率与零碰撞最优要素坐标。"""
    from .core.map_engine import analyze_map_layout

    return await asyncio.to_thread(analyze_map_layout, req.layer_paths)


@app.get("/api/capabilities")
async def api_capabilities() -> dict[str, Any]:
    """统一能力自省接口：向外部 Agent 完整披露 Terails 当前全部制图风格、要素枚举、工具引擎与 UI 控制动作。"""
    from .core.map_engine import get_map_catalog

    tc = await asyncio.to_thread(detect_toolchain, True)
    return {
        "ok": True,
        "app": "Terails",
        "version": APP_VERSION,
        "cartography": get_map_catalog(),
        "engines": tc.get("engines", {}),
        "ui_actions": [
            "live_status",
            "agent_spotlight",
            "open_folder",
            "switch_tab",
            "switch_rail",
            "add_and_focus_layer",
            "set_active_layers",
            "set_layer_style",
            "set_basemap",
            "open_table",
            "update_carto_style",
            "show_publication",
            "refresh_pipeline",
            "request_decision",
            "agent_chat_reply",
        ],
        "standard_workspace_dirs": ["01_原始数据", "02_规划与决策", "03_过程与脚本", "04_成果数据", "05_出版与工程"],
    }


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
            headers={"User-Agent": "Terails-GIS/2.2"},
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

        cfg_cur = load_config()
        eff_author = req.author_info.strip() or (cfg_cur.default_author_info.strip() if cfg_cur.auto_attach_author else "")
        spec = MapRenderSpec(
            title=req.title,
            subtitle=req.subtitle,
            author_info=eff_author,
            preset_id=req.preset_id,
            palette_id=req.palette_id,
            layout_mode=req.layout_mode,
            panel_paths=req.panel_paths,
            layers=[MapLayerSpec(**l.model_dump()) for l in req.layers],
            show_graticule=req.show_graticule,
            show_north_arrow=req.show_north_arrow,
            show_scalebar=req.show_scalebar,
            show_legend=req.show_legend,
            export_dpi=req.export_dpi,
            journal_style=req.journal_style,
            graticule_mode=req.graticule_mode,
            graticule_density=req.graticule_density,
            legend_loc=req.legend_loc,
            north_style=req.north_style,
            north_loc=req.north_loc,
            scale_style=req.scale_style,
            scale_loc=req.scale_loc,
            legend_xy=req.legend_xy,
            north_xy=req.north_xy,
            scale_xy=req.scale_xy,
            fast_preview=req.fast_preview,
        )
        from urllib.parse import quote
        import time as _time

        t0 = _time.monotonic()
        op_rec = await control_bus.emit_op(
            kind="tool",
            engine="MapEngine",
            tool_name="render_real_map",
            title=f"出版制图 · {req.title} ({req.layout_mode})",
            args_summary=f"style={req.journal_style} | layers={len(req.layers)} | dpi={req.export_dpi}",
            status="running",
        )
        try:
            res = await asyncio.to_thread(render_real_map, spec)
            res["preview_url"] = f"/api/map/preview/{quote(Path(res['preview_png']).name)}"
            await control_bus.emit_op(
                op_id=op_rec["id"],
                kind="artifact",
                engine="MapEngine",
                tool_name="render_real_map",
                title=f"成图完成 · {req.title}",
                status="done",
                output=str(res.get("preview_png") or ""),
                elapsed_ms=int((_time.monotonic() - t0) * 1000),
            )
            return res
        except Exception as inner_exc:
            await control_bus.emit_op(
                op_id=op_rec["id"],
                kind="tool",
                engine="MapEngine",
                tool_name="render_real_map",
                title=f"制图失败 · {req.title}",
                status="failed",
                log=str(inner_exc),
                elapsed_ms=int((_time.monotonic() - t0) * 1000),
            )
            raise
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


_PREVIEW_IMAGE_MIME = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".svg": "image/svg+xml",
}


@app.get("/api/map/preview-file")
async def api_map_preview_file(path: str = Query(..., description="本地只读图片绝对路径")) -> FileResponse:
    """安全只读预览任意工作区下的科研专题图图片文件（仅白名单图片格式，兼容旧前端 ?t= 拼接）。"""
    raw_path = str(path or "").split("?", 1)[0].strip()
    if not raw_path:
        raise HTTPException(status_code=400, detail="缺少图片路径参数")
    target = Path(raw_path).expanduser()
    suffix = target.suffix.lower()
    if suffix not in _PREVIEW_IMAGE_MIME:
        raise HTTPException(status_code=403, detail=f"仅允许预览图片文件，拒绝后缀: {suffix or '无'}")
    if not target.is_file():
        raise HTTPException(status_code=404, detail="指定预览图片不存在")
    return FileResponse(target, media_type=_PREVIEW_IMAGE_MIME[suffix])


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


_BLOCKED_OPEN_SUFFIXES = {".exe", ".bat", ".cmd", ".ps1", ".vbs", ".msi", ".scr", ".com", ".hta", ".js", ".jse", ".wsf"}


@app.post("/api/system/open-file")
async def api_open_file(req: PathRequest) -> dict[str, Any]:
    """用系统默认程序打开 PNG 预览图、600 DPI PDF 或 .md 文件（禁止打开可执行脚本/程序）。"""
    import os

    target = Path(req.path)
    if not target.exists() or not target.is_file():
        raise HTTPException(status_code=404, detail="文件不存在")
    if target.suffix.lower() in _BLOCKED_OPEN_SUFFIXES:
        raise HTTPException(status_code=403, detail=f"安全策略禁止直接打开可执行文件类型: {target.suffix}")
    try:
        os.startfile(str(target))  # type: ignore[attr-defined]
        return {"ok": True, "opened": str(target)}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/api/workspace/init-standard")
async def api_init_standard_workspace(req: ScanRequest) -> dict[str, Any]:
    """一键在项目目录下创建 5 段式标准科研实验目录结构，提升下次打开的原生适配性。"""
    root = Path(req.folder)
    root.mkdir(parents=True, exist_ok=True)
    std_dirs = ["01_原始数据", "02_规划与决策", "03_过程与脚本", "04_成果数据", "05_出版与工程"]
    created = []
    for d in std_dirs:
        p = root / d
        if not p.exists():
            p.mkdir(parents=True, exist_ok=True)
            created.append(d)
    return {"ok": True, "root": str(root), "standard_dirs": std_dirs, "created": created}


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
async def api_pipeline_steps(workspace: str = "") -> dict[str, Any]:
    plan = await asyncio.to_thread(load_active_plan, 40, _collab_workspace(workspace))
    return {
        "ok": True,
        "meta": plan["meta"],
        "steps": plan["steps"],
        "plans": plan.get("plans", []),
        "plans_dir": plan.get("plans_dir", ""),
    }


@app.post("/api/pipeline/plans/{plan_id}/activate")
async def api_pipeline_activate_plan(plan_id: str, workspace: str = "") -> dict[str, Any]:
    res = await asyncio.to_thread(activate_saved_plan, plan_id, _collab_workspace(workspace))
    if not res.get("ok"):
        raise HTTPException(status_code=404, detail=res.get("error", "未找到规划"))
    await control_bus.dispatch("refresh_pipeline", {})
    return res


@app.delete("/api/pipeline/plans/{plan_id}")
async def api_pipeline_delete_plan(plan_id: str) -> dict[str, Any]:
    res = await asyncio.to_thread(delete_saved_plan, plan_id)
    if not res.get("ok"):
        raise HTTPException(status_code=404, detail=res.get("error", "未找到规划"))
    return res


@app.post("/api/pipeline/clear")
async def api_pipeline_clear(workspace: str = "") -> dict[str, Any]:
    return await asyncio.to_thread(clear_pipeline_steps, _collab_workspace(workspace))


class PipelineStepUpdateRequest(BaseModel):
    workspace: str = ""
    step_id: str = Field(..., min_length=1)
    status: str | None = None
    engine: str | None = None
    goal: str | None = None
    output: str | None = None
    qa_status: str | None = None
    elapsed_s: float | None = None
    code: str | None = None
    code_lang: str | None = None
    log_line: str | None = None
    tool_event: dict[str, Any] | None = None


class OpsEventRequest(BaseModel):
    op_id: str = ""
    kind: str = "tool"
    step_id: str = ""
    engine: str = "Agent"
    tool_name: str = ""
    title: str = ""
    status: str = "running"
    args_summary: str = ""
    code: str = ""
    code_lang: str = "python"
    log: str = ""
    output: str = ""
    elapsed_ms: int | None = None


class CollabHeartbeatRequest(BaseModel):
    """心跳载荷：除 workspace / agent_id 外全部可选。

    缺省即“本次不改”，服务端沿用上一条记录——否则只想报个活的心跳会把
    status 重置成 idle、把自定义 TTL 重置成 600、把 tokens 清零。
    """

    workspace: str = ""
    agent_id: str = ""
    name: str | None = None
    role: str | None = None
    model: str | None = None
    client: str | None = None
    integrated: bool | None = None
    quota_status: str | None = None
    presence_ttl_s: int | None = Field(default=None, ge=30, le=86400)
    heartbeat_interval_s: int | None = Field(default=None, ge=0, le=86400)
    status: str | None = None
    task: str | None = None
    tokens: int | None = Field(default=None, ge=0)
    wake_url: str | None = None
    session_id: str | None = None


class CollabLeaseAcquireRequest(BaseModel):
    workspace: str = ""
    resource: str = Field(..., min_length=1)
    owner: str = Field(..., min_length=1)
    ttl_s: int = Field(default=900, ge=30, le=86400)
    reason: str = ""
    session_id: str = ""


class CollabLeaseActionRequest(BaseModel):
    workspace: str = ""
    resource: str = Field(..., min_length=1)
    owner: str = Field(..., min_length=1)
    session_id: str = ""


class CollabLeaseCheckRequest(BaseModel):
    workspace: str = ""
    resource: str = Field(..., min_length=1)


class CollabArtifactRequest(BaseModel):
    workspace: str = ""
    path: str = Field(..., min_length=1)
    kind: str = ""
    crs: str = ""
    feature_count: int | None = None
    sha256: str = ""
    produced_by: str = ""
    qa_status: str = "PENDING"
    depends_on: list[str] = Field(default_factory=list)
    version: int = 0


class CollabMessageRequest(BaseModel):
    workspace: str = ""
    content: str = Field(..., min_length=1)
    role: str = ""
    agent_name: str = ""
    sender: str = ""
    agent_id: str = ""
    from_agent: str = ""
    kind: str = "note"
    target: str = "all"
    user_summary: str = ""
    audit_evidence: str = ""


class CollabFindingCreateRequest(BaseModel):
    workspace: str = ""
    title: str = Field(..., min_length=1)
    file: str = ""
    severity: str = "info"
    detail: str = ""
    raised_by: str = "外部 Agent"
    source: str = ""


class CollabFindingDispatchRequest(BaseModel):
    workspace: str = ""
    finding_ids: list[str] | str = Field(default_factory=list)
    created_by: str = "协调总线"
    verify: str = ""
    capability: str = ""


class CollabFindingResolveRequest(BaseModel):
    workspace: str = ""
    resolution: str = ""
    resolved_by: str = ""


class CollabWakeRequest(BaseModel):
    workspace: str = ""
    target_agent_id: str = Field(..., min_length=1)
    reason: str = ""
    task_id: str = ""


class CollabAuthorizeRequest(BaseModel):
    workspace: str = ""
    task_ids: list[str] | str = Field(default_factory=list)
    mode: str = "auto"


class CollabAuthorizeCancelRequest(BaseModel):
    workspace: str = ""
    reason: str = "用户取消调度"


class CollabEscalationRequest(BaseModel):
    workspace: str = ""
    raised_by: str = "协调 Agent"
    topic: str = Field(..., min_length=1)
    options: list[dict[str, Any]] = Field(default_factory=list)
    recommend: str = ""
    deadline: str = ""
    on_timeout: str = "保持 pending，只读任务可继续"
    wait: bool = False


class CollabTaskCreateRequest(BaseModel):
    workspace: str = ""
    task_id: str = ""
    goal: str = Field(..., min_length=1)
    scope: list[str] | str = Field(default_factory=list)
    depends_on: list[str] | str = Field(default_factory=list)
    verify: str = ""
    capability: str = ""
    budget: str = ""
    preferred_agent: str = ""
    allow_provider_fallback: bool = True
    created_by: str = "我"
    role: str = "user"


class CollabTaskActionRequest(BaseModel):
    workspace: str = ""
    task_id: str = Field(..., min_length=1)
    owner: str = Field(..., min_length=1)
    ttl_s: int = Field(default=900, ge=30, le=86400)
    note: str = ""
    result: str = ""
    artifact_path: str = ""
    reason: str = ""


@app.post("/api/pipeline/plan")
async def api_pipeline_set_plan(req: PlanStepsRequest) -> dict[str, Any]:
    workspace = _collab_workspace(req.workspace or str((req.meta or {}).get("workspace") or ""))
    steps = await asyncio.to_thread(set_interactive_plan, req.steps, req.meta, workspace)
    await control_bus.dispatch("refresh_pipeline", {"meta": req.meta, "steps": steps})
    return {"ok": True, "meta": req.meta, "steps": steps}


@app.post("/api/pipeline/step/update")
async def api_pipeline_update_step(req: PipelineStepUpdateRequest) -> dict[str, Any]:
    """增量更新大局规划中的单个步骤，并实时广播步骤/工具/代码实况。"""
    res = await asyncio.to_thread(
        update_pipeline_step,
        req.step_id,
        status=req.status,
        engine=req.engine,
        goal=req.goal,
        output=req.output,
        qa_status=req.qa_status,
        elapsed_s=req.elapsed_s,
        code=req.code,
        code_lang=req.code_lang,
        log_line=req.log_line,
        tool_event=req.tool_event,
        workspace=_collab_workspace(req.workspace),
    )
    if not res.get("ok"):
        raise HTTPException(status_code=404, detail=res.get("error", "更新步骤失败"))
    step = res["step"]
    await control_bus.dispatch("pipeline_step_delta", {"meta": res["meta"], "step": step, "steps": res["steps"]})
    if req.tool_event or req.code or req.log_line or req.status in {"running", "completed", "done", "failed"}:
        te = req.tool_event or {}
        await control_bus.emit_op(
            kind="code" if req.code else ("tool" if te else "step"),
            step_id=str(step.get("id") or req.step_id),
            engine=str(te.get("engine") or step.get("engine") or "Agent"),
            tool_name=str(te.get("name") or te.get("tool_name") or ""),
            title=str(te.get("name") or step.get("title") or req.step_id),
            status="done" if (te.get("status") or req.status) in {"completed", "done"} else str(te.get("status") or req.status or "running"),
            args_summary=str(te.get("args") or ""),
            code=req.code or "",
            code_lang=req.code_lang or "python",
            log=req.log_line or "",
            output=req.output or "",
            elapsed_ms=int(req.elapsed_s * 1000) if req.elapsed_s is not None else None,
        )
    return res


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
    import time as _time

    t0 = _time.monotonic()
    op = await control_bus.emit_op(
        kind="code",
        engine="Python Sandbox",
        tool_name="run_python_sandbox",
        title="运行 Python 脚本",
        status="running",
        code=req.code,
        code_lang="python",
    )
    res = await asyncio.to_thread(_run_python_sandbox, req.code, 60)
    await control_bus.emit_op(
        op_id=op["id"],
        kind="code",
        engine="Python Sandbox",
        tool_name="run_python_sandbox",
        title="Python 脚本执行完成" if res.get("ok") else "Python 脚本执行失败",
        status="done" if res.get("ok") else "failed",
        log=str(res.get("stdout") or res.get("stderr") or ""),
        elapsed_ms=int((_time.monotonic() - t0) * 1000),
    )
    return res


@app.get("/api/control/ops")
async def api_control_get_ops(limit: int = 40) -> dict[str, Any]:
    return {"ok": True, "ops": control_bus.get_ops_trace(limit=limit)}


@app.post("/api/control/ops")
async def api_control_emit_op(req: OpsEventRequest) -> dict[str, Any]:
    rec = await control_bus.emit_op(
        op_id=req.op_id,
        kind=req.kind,
        step_id=req.step_id,
        engine=req.engine,
        tool_name=req.tool_name,
        title=req.title,
        status=req.status,
        args_summary=req.args_summary,
        code=req.code,
        code_lang=req.code_lang,
        log=req.log,
        output=req.output,
        elapsed_ms=req.elapsed_ms,
    )
    return {"ok": True, "op": rec}


@app.post("/api/control/ops/clear")
async def api_control_clear_ops() -> dict[str, Any]:
    control_bus.clear_ops_trace()
    await control_bus.dispatch("ops_cleared", {})
    return {"ok": True}


@app.get("/api/control/state")
async def api_control_state() -> dict[str, Any]:
    return control_bus.ui_state


@app.post("/api/control/dispatch")
async def api_control_dispatch(req: ControlDispatchRequest) -> dict[str, Any]:
    from urllib.parse import quote
    payload = dict(req.payload or {})
    if req.action == "show_publication":
        png_path = str(payload.get("png_path") or payload.get("preview_png") or payload.get("png") or "").strip()
        preview_url = str(payload.get("preview_url") or "").strip()
        if png_path and Path(png_path).is_file():
            if (not preview_url) or preview_url.startswith("/api/files/raw"):
                payload["preview_url"] = f"/api/map/preview-file?path={quote(png_path, safe='')}"
    return await control_bus.dispatch(req.action, payload)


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


def _collab_workspace(value: str = "") -> str:
    """协作状态的工作区：显式参数 → 桌面端当前工作区 → 上次打开的工作区 → 默认目录。

    只认 `control_bus.ui_state` 的时候，桌面端刚起来（还没点开目录）或纯 HTTP / MCP
    会话拿到的都是空串，状态于是落到 `~/.terails/collab`，Agent 写进项目 `.collab` 的
    心跳一条也看不见——“明明发了心跳却显示离线”多半是这里。返回空串表示用
    `CollabStore._base_dir("")` 的默认目录。
    """
    raw = str(value or "").strip()
    if raw:
        return raw
    live = str(control_bus.ui_state.get("workspace") or "").strip()
    if live:
        return live
    try:
        return str(load_config().last_workspace or "").strip()
    except Exception:
        return ""


@app.get("/api/collab/state")
async def api_collab_state(workspace: str = "", limit: int = 60) -> dict[str, Any]:
    ws = _collab_workspace(workspace)
    return await asyncio.to_thread(collab_store.snapshot, ws, max(10, min(int(limit), 200)))


@app.post("/api/collab/heartbeat")
async def api_collab_heartbeat(req: CollabHeartbeatRequest) -> dict[str, Any]:
    ws = _collab_workspace(req.workspace)
    agent = await asyncio.to_thread(
        collab_store.heartbeat, ws, req.model_dump(exclude_none=True, exclude={"workspace"})
    )
    return {"ok": True, "agent": agent}


@app.post("/api/collab/lease/acquire")
async def api_collab_lease_acquire(req: CollabLeaseAcquireRequest) -> dict[str, Any]:
    ws = _collab_workspace(req.workspace)
    return await asyncio.to_thread(
        collab_store.acquire_lease, ws, req.resource, req.owner, req.ttl_s, req.reason, req.session_id
    )


@app.post("/api/collab/lease/renew")
async def api_collab_lease_renew(req: CollabLeaseActionRequest) -> dict[str, Any]:
    ws = _collab_workspace(req.workspace)
    return await asyncio.to_thread(collab_store.renew_lease, ws, req.resource, req.owner, req.session_id)


@app.post("/api/collab/lease/release")
async def api_collab_lease_release(req: CollabLeaseActionRequest) -> dict[str, Any]:
    ws = _collab_workspace(req.workspace)
    return await asyncio.to_thread(collab_store.release_lease, ws, req.resource, req.owner, req.session_id)


@app.post("/api/collab/lease/check")
async def api_collab_lease_check(req: CollabLeaseCheckRequest) -> dict[str, Any]:
    ws = _collab_workspace(req.workspace)
    return await asyncio.to_thread(collab_store.check_lease, ws, req.resource)


@app.get("/api/collab/write-intents/check")
async def api_collab_write_intents_check(
    workspace: str = "",
    files: list[str] | None = Query(default=None),
) -> dict[str, Any]:
    """只读预检：这批路径是否撞上 running 任务的 scope（或遗留的显式租约）。

    方案 A 之后写意图由任务派生，UI 在「发布任务」前用它探路；支持
    `?files=a&files=b` 与 `?files=a,b` 两种写法。不写任何状态。
    """
    ws = _collab_workspace(workspace)
    return await asyncio.to_thread(collab_store.check_write_intents, ws, files or [])


@app.post("/api/collab/artifact")
async def api_collab_artifact(req: CollabArtifactRequest) -> dict[str, Any]:
    ws = _collab_workspace(req.workspace)
    payload = req.model_dump(exclude={"workspace"})
    return await asyncio.to_thread(collab_store.register_artifact, ws, payload)


_agent_ws_clients: dict[str, set[WebSocket]] = {}


async def _broadcast_collab_message(rec: dict[str, Any]) -> int:
    """将群聊消息实时下推给匹配的在线长连接 Agent（target=all 推全员，否则精确推送）。"""
    target = str(rec.get("target") or "all").strip().lower()
    sender_id = str(rec.get("sender_id") or "").strip().lower()
    sender_name = str(rec.get("agent_name") or "").strip().lower()
    delivered = 0
    payload = {"type": "collab_message", "message": rec}
    for aid, sockets in list(_agent_ws_clients.items()):
        if aid in {sender_id, sender_name}:
            continue
        if target != "all" and aid != target:
            continue
        stale: list[WebSocket] = []
        for ws_conn in list(sockets):
            try:
                await ws_conn.send_json(payload)
                delivered += 1
            except Exception:
                stale.append(ws_conn)
        for ws_conn in stale:
            sockets.discard(ws_conn)
    return delivered


@app.get("/api/collab/messages")
async def api_collab_messages(
    workspace: str = "",
    since_id: str = "",
    target: str = "",
    limit: int = 30,
) -> dict[str, Any]:
    ws = _collab_workspace(workspace)
    msgs = await asyncio.to_thread(collab_store.list_messages, ws, since_id, target, limit)
    return {"ok": True, "workspace_resolved": ws, "count": len(msgs), "messages": msgs}


@app.post("/api/collab/message")
async def api_collab_message(req: CollabMessageRequest) -> dict[str, Any]:
    ws = _collab_workspace(req.workspace)
    alias_sender = (req.sender or req.from_agent or "").strip()
    alias_id = (req.agent_id or "").strip()
    eff_name = (req.agent_name or alias_sender or alias_id).strip()
    eff_role = (req.role or "").strip().lower()
    if alias_sender or alias_id or (eff_name and eff_name not in {"我", "用户", "user"}):
        eff_role = "agent"
        if not eff_name:
            eff_name = alias_sender or alias_id or "Agent"
    else:
        eff_role = eff_role or "user"
        eff_name = eff_name or ("我" if eff_role == "user" else "Agent")

    rec = await asyncio.to_thread(
        collab_store.add_message,
        ws,
        req.content,
        eff_role,
        eff_name,
        req.kind,
        req.target,
        alias_id,
        req.user_summary,
        req.audit_evidence,
    )
    ws_delivered = await _broadcast_collab_message(rec)
    enqueued_inbox = False
    if rec.get("role") == "user":
        target_hint = rec.get("target") or "all"
        bridge_text = (
            f"[群聊消息 @{target_hint}] {rec['content']}\n"
            f"回复请调用: POST /api/collab/message "
            f'{{"role":"agent","agent_name":"<你的名字>","target":"all","content":"<回复>"}}'
        )
        control_bus.enqueue_user_message(bridge_text, {"collab_message": rec, "workspace": ws})
        enqueued_inbox = True
    await control_bus.dispatch("collab_message", rec)
    return {"ok": True, "message": rec, "ws_delivered": ws_delivered, "enqueued_inbox": enqueued_inbox}


@app.post("/api/collab/finding")
async def api_collab_finding_create(req: CollabFindingCreateRequest) -> dict[str, Any]:
    ws = _collab_workspace(req.workspace)
    return await asyncio.to_thread(
        collab_store.create_finding, ws, req.model_dump(exclude={"workspace"})
    )


@app.get("/api/collab/findings")
async def api_collab_findings(workspace: str = "", status: str = "", file: str = "") -> dict[str, Any]:
    ws = _collab_workspace(workspace)
    items = await asyncio.to_thread(collab_store.list_findings, ws, status, file)
    return {"ok": True, "count": len(items), "findings": items}


@app.post("/api/collab/findings/dispatch")
async def api_collab_findings_dispatch(req: CollabFindingDispatchRequest) -> dict[str, Any]:
    ws = _collab_workspace(req.workspace)
    return await asyncio.to_thread(
        collab_store.dispatch_findings, ws, req.model_dump(exclude={"workspace"})
    )


@app.post("/api/collab/finding/{finding_id}/resolve")
async def api_collab_finding_resolve(
    finding_id: str, req: CollabFindingResolveRequest
) -> dict[str, Any]:
    ws = _collab_workspace(req.workspace)
    return await asyncio.to_thread(
        collab_store.resolve_finding, ws, finding_id, req.model_dump(exclude={"workspace"})
    )


async def _emit_agent_message(
    workspace: str,
    content: str,
    *,
    agent_name: str = "调度器",
    kind: str = "note",
    target: str = "all",
    user_summary: str = "",
    audit_evidence: str = "",
) -> dict[str, Any]:
    """统一出口：群聊消息同时带给人看的三行简报与给总线审的硬证据。"""
    rec = await asyncio.to_thread(
        collab_store.add_message,
        workspace,
        content,
        "agent",
        agent_name,
        kind,
        target,
        agent_name,
        user_summary,
        audit_evidence,
    )
    await _broadcast_collab_message(rec)
    await control_bus.dispatch("collab_message", rec)
    return rec


async def _wake_agent(workspace: str, target: str, reason: str = "", task_id: str = "") -> dict[str, Any]:
    """三级唤醒：WS 下推优先 → wake_url webhook → 收件箱与群聊 @target 兜底。"""
    agent = await asyncio.to_thread(collab_store.get_agent, workspace, target)
    agent_name = str((agent or {}).get("name") or target)
    resolved_id = str((agent or {}).get("agent_id") or target)
    payload = {
        "type": "wake",
        "workspace": workspace,
        "target_agent_id": resolved_id,
        "reason": reason,
        "task_id": task_id,
    }

    ws_delivered = 0
    bucket = _agent_ws_clients.get(resolved_id.lower(), set())
    stale: list[WebSocket] = []
    for ws_conn in list(bucket):
        try:
            await ws_conn.send_json(payload)
            ws_delivered += 1
        except Exception:
            stale.append(ws_conn)
    for ws_conn in stale:
        bucket.discard(ws_conn)
    if not bucket:
        _agent_ws_clients.pop(resolved_id.lower(), None)

    webhook_ok = False
    wake_url = str((agent or {}).get("wake_url") or "").strip()
    if wake_url:
        try:
            async with httpx.AsyncClient(timeout=5.0, trust_env=False) as http:
                resp = await http.post(wake_url, json=payload)
                webhook_ok = 200 <= resp.status_code < 400
        except Exception:
            webhook_ok = False

    wake_prompt = (
        f"【唤醒】{agent_name}：{reason or '请立即回到协作总线'}"
        + (f"（任务 {task_id}）" if task_id else "")
        + "\n请立刻执行：\n"
        f"1. GET /api/collab/state?workspace={workspace} 查看任务与在线状态\n"
        "2. GET /api/agent-bridge/inbox?only_pending=true&mark_read=true 拉取收件箱\n"
        f"3. 认领或续做 {task_id or '分配的 T-0x'}，"
        f'并用 POST /api/collab/message（role=agent, agent_name={agent_name}）回报'
    )
    control_bus.enqueue_user_message(
        f"[总线唤醒] {wake_prompt}", {"wake": payload, "workspace": workspace}
    )

    rec = await asyncio.to_thread(
        collab_store.add_message,
        workspace,
        f"[wake] @{agent_name} {reason or '请回到总线'}" + (f" · {task_id}" if task_id else ""),
        "agent",
        "协调总线",
        "wake",
        target,
    )
    await _broadcast_collab_message(rec)
    await control_bus.dispatch("collab_message", rec)
    wake_mode = "ws" if ws_delivered > 0 else ("cli_webhook" if webhook_ok else "manual_copy")
    return {
        "ok": True,
        "target_agent_id": resolved_id,
        "agent_name": agent_name,
        "wake_mode": wake_mode,
        "ws_delivered": ws_delivered,
        "webhook_ok": webhook_ok,
        "enqueued_inbox": True,
        "wake_prompt": wake_prompt,
        "message": rec,
    }


def _agents_for_dispatch(workspace: str) -> list[dict[str, Any]]:
    return collab_store.snapshot(workspace).get("agents", [])


def _providers_for_dispatch() -> list[dict[str, Any]]:
    try:
        return load_config().to_public_dict().get("providers", [])
    except Exception:
        return []


async def _run_builtin_worker(workspace: str, task: dict[str, Any]) -> dict[str, Any]:
    """外部 Worker 不可达且允许回落时，真正调用内置模型执行任务并回写结果。"""
    task_id = str(task.get("task_id") or "")
    worker_id = "builtin-worker"
    worker_name = "内置模型 Worker"
    await asyncio.to_thread(
        collab_store.heartbeat,
        workspace,
        {
            "agent_id": worker_id,
            "name": worker_name,
            "role": "内置模型 Worker",
            "status": "running",
            "task": task_id,
            "presence_ttl_s": 600,
        },
    )
    claim = await asyncio.to_thread(
        collab_store.claim_task, workspace, task_id, worker_name, 900, "内置模型 Worker 自动执行"
    )
    if not claim.get("ok"):
        return {"ok": False, "error": claim.get("error") or "认领失败"}
    scope = "、".join(task.get("scope") or []) or "未限定"
    messages = [
        {
            "role": "system",
            "content": (
                "你是 Terails 内置模型 Worker。请直接执行用户给出的任务，"
                "输出可核验的结论与证据；不要向用户反问，不要请求确认。"
            ),
        },
        {
            "role": "user",
            "content": (
                f"任务 {task_id}：{task.get('goal') or ''}\n"
                f"scope：{scope}\n"
                f"验收：{task.get('verify') or '未指定'}"
            ),
        },
    ]
    try:
        result = await asyncio.to_thread(
            chat_with_copilot, messages, {"workspace": workspace}
        )
        reply = str(result.get("reply") or "").strip()
        if not reply:
            raise RuntimeError("内置模型返回为空")
        await asyncio.to_thread(
            collab_store.complete_task, workspace, task_id, worker_name, reply[:4000], ""
        )
        return {"ok": True, "reply": reply[:400], "channel": f"provider:{worker_id}"}
    except Exception as exc:
        await asyncio.to_thread(
            collab_store.release_task, workspace, task_id, worker_name, f"内置模型 Worker 失败：{exc}"
        )
        return {"ok": False, "error": str(exc)}


async def _dispatch_assignment(
    workspace: str, task: dict[str, Any], assignee: dict[str, Any]
) -> dict[str, Any]:
    """Worker 走认领 + 唤醒；模型 API 回落则直接调用内置模型 Worker 执行。"""
    channel = str(assignee.get("channel") or "")
    task_id = str(task.get("task_id") or "")
    reason = f"自动调度派发 {task_id}：{task.get('goal') or ''}"
    if channel.startswith("provider:"):
        result = await _run_builtin_worker(workspace, task)
        if not result.get("ok"):
            return {"ok": False, "error": result.get("error") or "内置模型 Worker 执行失败", "task_id": task_id}
        return {"ok": True, "channel": channel, "task_id": task_id, "executed": True}
    owner = str(assignee.get("name") or assignee.get("agent_id") or "")
    claim = await asyncio.to_thread(
        collab_store.claim_task, workspace, task_id, owner, 900, "自动授权调度"
    )
    if not claim.get("ok"):
        return {"ok": False, "error": claim.get("error") or "认领失败", "task_id": task_id}
    wake = await _wake_agent(
        workspace, str(assignee.get("agent_id") or owner), reason, task_id
    )
    return {
        "ok": True,
        "channel": channel,
        "task_id": task_id,
        "owner": owner,
        "ws_delivered": wake.get("ws_delivered"),
    }


async def _report_dispatch(
    workspace: str,
    task: dict[str, Any],
    run: dict[str, Any],
    kind: str,
) -> None:
    """双层回报：user_summary 三行白话，audit_evidence 放 commit/pytest/文件清单。"""
    if kind == "task_done":
        tid = str(task.get("task_id") or "")
        scope = "、".join(task.get("scope") or []) or "未限定"
        done = set(run.get("completed") or [])
        remaining = [x for x in run.get("order") or [] if x not in done and x != tid]
        user_summary = (
            f"做了什么：{tid} {task.get('goal') or ''} 已完成\n"
            f"界面变化：{scope} 已更新\n"
            f"下一步：{'自动推进 ' + '、'.join(remaining) if remaining else '无需操作'}"
        )
        audit_evidence = (
            f"task={tid} status=done owner={task.get('claimed_by') or '—'} "
            f"scope={scope} result={task.get('result') or '—'} "
            f"completed_at={task.get('completed_at') or '—'}"
        )
        await _emit_agent_message(
            workspace,
            f"[done] {tid} {task.get('goal') or ''}",
            agent_name="调度器",
            kind="done",
            user_summary=user_summary,
            audit_evidence=audit_evidence,
        )
        return
    completed = run.get("completed") or []
    user_summary = (
        f"做了什么：自动调度完成 {len(completed)} 个任务\n"
        f"界面变化：{'、'.join(completed) if completed else '无'} 已按波次推进\n"
        "下一步：无需操作"
    )
    audit_evidence = (
        f"run={run.get('run_id')} state={run.get('state')} "
        f"completed={'、'.join(completed) or '无'} "
        f"conflicts={len(run.get('conflicts') or [])} skipped={len(run.get('skipped') or [])}"
    )
    await _emit_agent_message(
        workspace,
        f"[调度完成] {run.get('run_id')} · {run.get('reason') or ''}",
        agent_name="调度器",
        kind="dispatch_summary",
        user_summary=user_summary,
        audit_evidence=audit_evidence,
    )


auto_dispatcher = AutoDispatcher(
    collab_store,
    agents_fn=_agents_for_dispatch,
    providers_fn=_providers_for_dispatch,
    dispatch_fn=_dispatch_assignment,
    report_fn=_report_dispatch,
)


@app.post("/api/collab/wake")
async def api_collab_wake(req: CollabWakeRequest) -> dict[str, Any]:
    ws = _collab_workspace(req.workspace)
    return await _wake_agent(ws, req.target_agent_id, req.reason, req.task_id)


@app.post("/api/collab/authorize")
async def api_collab_authorize(req: CollabAuthorizeRequest) -> dict[str, Any]:
    ws = _collab_workspace(req.workspace)
    return await auto_dispatcher.start(ws, task_ids=req.task_ids, mode=req.mode)


@app.get("/api/collab/authorize/status")
async def api_collab_authorize_status(workspace: str = "") -> dict[str, Any]:
    ws = _collab_workspace(workspace)
    return await auto_dispatcher.status(ws)


@app.post("/api/collab/authorize/cancel")
async def api_collab_authorize_cancel(req: CollabAuthorizeCancelRequest) -> dict[str, Any]:
    ws = _collab_workspace(req.workspace)
    return await auto_dispatcher.cancel(ws, req.reason)


@app.post("/api/collab/task")
async def api_collab_task_create(req: CollabTaskCreateRequest) -> dict[str, Any]:
    ws = _collab_workspace(req.workspace)
    res = await asyncio.to_thread(collab_store.create_task, ws, req.model_dump(exclude={"workspace"}))
    if res.get("ok"):
        task = res["task"]
        scope = "、".join(task.get("scope") or []) or "未限定"
        text = (
            f"[任务发布] {task['task_id']} {task['goal']}\n"
            f"scope：{scope}\n"
            f"验收：{task.get('verify') or '未指定'}\n"
            f"认领：POST /api/collab/task/claim "
            f'{{"workspace":"{ws}","task_id":"{task["task_id"]}","owner":"<你的名字>","ttl_s":900}}'
        )
        control_bus.enqueue_user_message(text, {"collab_task": task, "workspace": ws})
    return res


@app.post("/api/collab/task/claim")
async def api_collab_task_claim(req: CollabTaskActionRequest) -> dict[str, Any]:
    ws = _collab_workspace(req.workspace)
    return await asyncio.to_thread(
        collab_store.claim_task, ws, req.task_id, req.owner, req.ttl_s, req.note
    )


@app.post("/api/collab/task/renew")
async def api_collab_task_renew(req: CollabTaskActionRequest) -> dict[str, Any]:
    ws = _collab_workspace(req.workspace)
    return await asyncio.to_thread(collab_store.renew_task, ws, req.task_id, req.owner, req.ttl_s)


@app.post("/api/collab/task/complete")
async def api_collab_task_complete(req: CollabTaskActionRequest) -> dict[str, Any]:
    ws = _collab_workspace(req.workspace)
    return await asyncio.to_thread(
        collab_store.complete_task, ws, req.task_id, req.owner, req.result, req.artifact_path
    )


@app.post("/api/collab/task/release")
async def api_collab_task_release(req: CollabTaskActionRequest) -> dict[str, Any]:
    ws = _collab_workspace(req.workspace)
    res = await asyncio.to_thread(collab_store.release_task, ws, req.task_id, req.owner, req.reason)
    if res.get("ok"):
        res["dispatcher"] = await auto_dispatcher.notify_release(ws, req.task_id, req.reason)
    return res


@app.post("/api/collab/escalation")
async def api_collab_escalation(req: CollabEscalationRequest) -> dict[str, Any]:
    ws = _collab_workspace(req.workspace)
    payload = req.model_dump(exclude={"workspace", "wait"})
    rec = await asyncio.to_thread(collab_store.create_escalation, ws, payload)
    gate = await control_bus.request_decision(
        stage="collab_escalation",
        summary=req.topic,
        defaults={
            "escalation_id": rec["escalation_id"],
            "options": req.options,
            "recommend": req.recommend,
            "on_timeout": req.on_timeout,
        },
        wait=bool(req.wait),
        timeout_s=300.0,
    )
    return {"ok": True, "escalation": rec, "decision": gate}


@app.websocket("/ws/agent/{agent_id}")
async def ws_agent_presence(websocket: WebSocket, agent_id: str) -> None:
    """Agent 长连接在线通道：连接即在线，断开即离线。"""
    await websocket.accept()
    q = websocket.query_params
    workspace = _collab_workspace(q.get("workspace", ""))
    meta: dict[str, Any] = {"agent_id": agent_id}
    # 只透传客户端显式给过的字段：缺省的由 heartbeat 沿用上一条记录，避免长连接
    # 用默认值把 HTTP 侧注册的名字 / TTL 顶掉
    for field in ("name", "role", "model", "client", "status"):
        if q.get(field):
            meta[field] = q[field]
    if q.get("presence_ttl_s"):
        try:
            meta["presence_ttl_s"] = max(30, int(q["presence_ttl_s"]))
        except ValueError:
            pass
    rec = await asyncio.to_thread(collab_store.heartbeat, workspace, meta, via_ws=True)
    resolved = rec["agent_id"]
    await asyncio.to_thread(collab_store.set_ws_presence, workspace, resolved, True, meta)
    ws_bucket = _agent_ws_clients.setdefault(str(resolved).lower(), set())
    ws_bucket.add(websocket)
    try:
        while True:
            text = await websocket.receive_text()
            if text == "ping":
                await asyncio.to_thread(
                    collab_store.heartbeat, workspace, {**meta, "agent_id": resolved}, via_ws=True
                )
                await websocket.send_text("pong")
    except WebSocketDisconnect:
        pass
    finally:
        ws_bucket.discard(websocket)
        if not ws_bucket:
            _agent_ws_clients.pop(str(resolved).lower(), None)
        await asyncio.to_thread(collab_store.set_ws_presence, workspace, resolved, False)


@app.post("/api/decision/request")
async def api_decision_request(req: DecisionRequestPayload) -> dict[str, Any]:
    return await control_bus.request_decision(
        stage=req.stage,
        summary=req.summary,
        defaults=req.defaults,
        wait=req.wait,
        timeout_s=req.timeout_s,
    )


@app.post("/api/decision/submit")
async def api_decision_submit(req: DecisionSubmitPayload) -> dict[str, Any]:
    return control_bus.submit_decision(req.model_dump())


@app.get("/api/decision/latest")
async def api_decision_latest(mark_consumed: bool = False) -> dict[str, Any]:
    return await control_bus.get_latest_decision(mark_consumed=mark_consumed)


@app.delete("/api/decision/{decision_id}")
async def api_decision_delete(decision_id: str) -> dict[str, Any]:
    res = control_bus.delete_decision(decision_id)
    if not res.get("ok"):
        raise HTTPException(status_code=404, detail=res.get("error", "未找到记录"))
    return res


def _atomic_write_text(path: Path, text: str) -> None:
    import os

    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _normalize_workspace_key(workspace: str) -> str:
    raw = str(workspace or "").strip()
    if not raw:
        return "__default__"
    normalized = raw.replace("\\", "/")
    if len(normalized) > 1:
        normalized = normalized.rstrip("/") or "/"
    try:
        return Path(normalized).resolve().as_posix().rstrip("/").lower()
    except Exception:
        return normalized.rstrip("/").lower()


def _sessions_file() -> Path:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    return STATE_DIR / "sessions.json"


def _path_exists_on_disk(spec: str) -> bool:
    raw = str(spec or "").split("|", 1)[0].strip()
    return bool(raw) and Path(raw).exists()


def _save_session_sync(payload: dict[str, Any]) -> str:
    import json

    sf = _sessions_file()
    data: dict[str, Any] = {}
    if sf.exists():
        try:
            data = json.loads(sf.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    key = _normalize_workspace_key(payload.get("workspace", ""))
    data[key] = payload
    if payload.get("author_info"):
        data["__author_info__"] = payload["author_info"]
    _atomic_write_text(sf, json.dumps(data, ensure_ascii=False, indent=2))
    return key


def _load_session_sync(workspace: str) -> dict[str, Any]:
    import json

    sf = _sessions_file()
    if not sf.exists():
        return {"ok": True, "found": False, "session": None, "author_info": ""}
    try:
        data = json.loads(sf.read_text(encoding="utf-8"))
    except Exception:
        return {"ok": True, "found": False, "session": None, "author_info": ""}

    raw_key = workspace.strip() or "__default__"
    norm_key = _normalize_workspace_key(workspace)
    sess = data.get(norm_key) or data.get(raw_key)
    global_author = str(data.get("__author_info__") or "")
    if not isinstance(sess, dict):
        return {"ok": True, "found": False, "session": None, "author_info": global_author}

    clean_active = [p for p in (sess.get("active_order") or []) if _path_exists_on_disk(p)]
    clean_hidden = [p for p in (sess.get("hidden_paths") or []) if p in clean_active]
    clean_produced = [it for it in (sess.get("produced_items") or []) if isinstance(it, dict) and _path_exists_on_disk(it.get("path", ""))]
    clean_gallery = list((sess.get("pub_gallery") or [])[-12:])

    return {
        "ok": True,
        "found": True,
        "author_info": str(sess.get("author_info") or global_author),
        "session": {
            "workspace": norm_key,
            "active_order": clean_active,
            "hidden_paths": clean_hidden,
            "layer_styles": sess.get("layer_styles") or {},
            "produced_items": clean_produced,
            "pub_gallery": clean_gallery,
        },
    }


@app.post("/api/session/save")
async def api_session_save(req: SessionSavePayload) -> dict[str, Any]:
    key = await asyncio.to_thread(_save_session_sync, req.model_dump())
    return {"ok": True, "workspace": key}


@app.get("/api/session/load")
async def api_session_load(workspace: str = "") -> dict[str, Any]:
    return await asyncio.to_thread(_load_session_sync, workspace)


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
