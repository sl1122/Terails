from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .config import load_config, save_config
from .core.capabilities import detect_toolchain
from .core.copilot import _run_python_sandbox, chat_with_copilot
from .core.map_engine import MapLayerSpec, MapRenderSpec, get_map_catalog, render_real_map
from .core.workspace import read_attribute_table, scan_workspace


WEB_DIR = Path(__file__).resolve().parent / "web"

app = FastAPI(title="Meridian", version="1.0.0")


class ScanRequest(BaseModel):
    folder: str = Field(..., min_length=1)


class TableRequest(BaseModel):
    path: str = Field(..., min_length=1)
    limit: int = Field(default=100, ge=1, le=500)


class LayerPayload(BaseModel):
    path: str
    label: str = ""
    color: str = ""
    marker: str = "o"
    size: float = 24.0
    alpha: float = 0.88
    visible: bool = True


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
    export_dpi: int = Field(default=300, ge=150, le=600)


class ChatRequest(BaseModel):
    messages: list[dict[str, Any]]
    workspace_context: dict[str, Any] | None = None


class ScriptRunRequest(BaseModel):
    code: str = Field(..., min_length=1)


class ConfigUpdateRequest(BaseModel):
    last_workspace: str | None = None
    theme: str | None = None
    llm_base_url: str | None = None
    llm_model: str | None = None
    llm_api_key: str | None = None


@app.get("/api/health")
async def api_health() -> dict[str, Any]:
    return {"ok": True, "app": "Meridian", "version": "1.0.0"}


@app.get("/api/toolchain")
async def api_toolchain(fast: bool = True) -> dict[str, Any]:
    return await asyncio.to_thread(detect_toolchain, fast)


@app.get("/api/config")
async def api_get_config() -> dict[str, Any]:
    return load_config().to_public_dict()


@app.post("/api/config")
async def api_set_config(req: ConfigUpdateRequest) -> dict[str, Any]:
    cfg = load_config()
    if req.last_workspace is not None:
        cfg.last_workspace = req.last_workspace
    if req.theme is not None:
        cfg.theme = req.theme
    if req.llm_base_url is not None and req.llm_base_url.strip():
        cfg.llm_base_url = req.llm_base_url.strip()
    if req.llm_model is not None and req.llm_model.strip():
        cfg.llm_model = req.llm_model.strip()
    if req.llm_api_key is not None and req.llm_api_key.strip():
        cfg.llm_api_key = req.llm_api_key.strip()
    save_config(cfg)
    return cfg.to_public_dict()


@app.post("/api/workspace/scan")
async def api_scan_workspace(req: ScanRequest) -> dict[str, Any]:
    try:
        res = await asyncio.to_thread(scan_workspace, req.folder)
        cfg = load_config()
        cfg.last_workspace = res["root"]
        save_config(cfg)
        return res
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/workspace/table")
async def api_read_table(req: TableRequest) -> dict[str, Any]:
    try:
        return await asyncio.to_thread(read_attribute_table, req.path, req.limit)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/map/catalog")
async def api_map_catalog() -> dict[str, Any]:
    return get_map_catalog()


@app.post("/api/map/render")
async def api_render_map(req: RenderMapRequest) -> dict[str, Any]:
    try:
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


@app.post("/api/copilot/chat")
async def api_copilot_chat(req: ChatRequest) -> dict[str, Any]:
    return await asyncio.to_thread(chat_with_copilot, req.messages, req.workspace_context)


@app.post("/api/script/run")
async def api_script_run(req: ScriptRunRequest) -> dict[str, Any]:
    return await asyncio.to_thread(_run_python_sandbox, req.code, 60)


if WEB_DIR.exists():
    app.mount("/", StaticFiles(directory=str(WEB_DIR), html=True), name="web")
