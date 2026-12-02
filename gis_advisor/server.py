from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .config import AdvisorConfig, load_config, save_config
from .core.benchmark import compare_datasets
from .core.capabilities import probe_capabilities
from .core.cartography import CartographySpec, get_cartography_catalog, render_publication_preview
from .core.inspector import run_workspace_checkup
from .core.memory.engine import (
    analyze_with_provenance,
    index_reflection_directories,
    load_provenance_memory,
    record_provenance_memory,
)
from .core.sandbox import generate_arcpy_template_script


WEB_DIR = Path(__file__).resolve().parent / "web"

app = FastAPI(title="GIS Advisor v2", version="0.2.0")


class CheckupRequest(BaseModel):
    folder: str = Field(..., min_length=1)
    max_files: int = Field(default=300, ge=10, le=2000)


class AnalyzeRequest(BaseModel):
    query: str = Field(..., min_length=1)
    checkup_summary: dict[str, Any] | None = None


class IndexReflectionsRequest(BaseModel):
    directories: list[str] = Field(default_factory=list)


class MemoryRecordRequest(BaseModel):
    query: str
    categories: list[str] = Field(default_factory=list)
    parameters: dict[str, Any] = Field(default_factory=dict)
    verification_status: str = "verified"
    notes: str = ""
    evidence_ids: list[str] = Field(default_factory=list)


class BenchmarkRequest(BaseModel):
    reference_path: str
    candidate_path: str
    task_label: str = ""


class ArcPyScriptRequest(BaseModel):
    task_title: str
    workspace: str
    steps: list[str] = Field(default_factory=list)
    crs_epsg: int = 4547


class CartographyRequest(BaseModel):
    title: str = "研究区空间格局专题图"
    subtitle: str = "Spatial Distribution & Statistical Verification"
    preset_id: str = "acta_geographica"
    palette_id: str = "prussian_atlas"
    classes: int = Field(default=5, ge=3, le=9)
    classification: str = "natural_breaks"
    show_graticule: bool = True
    show_north_arrow: bool = True
    show_scalebar: bool = True
    show_inset_hist: bool = True
    legend_columns: int = Field(default=1, ge=1, le=3)
    export_dpi: int = Field(default=300, ge=150, le=600)
    target_layer_path: str = ""


class ConfigUpdateRequest(BaseModel):
    knowledge_dirs: list[str] | None = None
    default_output_root: str | None = None
    preferred_software: str | None = None
    theme: str | None = None


@app.get("/api/health")
async def api_health() -> dict[str, Any]:
    return {"ok": True, "service": "gis-advisor-v2", "version": "0.2.0"}


@app.get("/api/capabilities")
async def api_capabilities(fast: bool = False) -> dict[str, Any]:
    matrix = await asyncio.to_thread(probe_capabilities, fast)
    return matrix.to_dict()


@app.get("/api/config")
async def api_get_config() -> dict[str, Any]:
    return load_config().to_dict()


@app.post("/api/config")
async def api_update_config(req: ConfigUpdateRequest) -> dict[str, Any]:
    cfg: AdvisorConfig = load_config()
    if req.knowledge_dirs is not None:
        cfg.knowledge_dirs = req.knowledge_dirs
    if req.default_output_root is not None:
        cfg.default_output_root = req.default_output_root
    if req.preferred_software is not None:
        cfg.preferred_software = req.preferred_software
    if req.theme is not None:
        cfg.theme = req.theme
    return save_config(cfg).to_dict()


@app.post("/api/checkup")
async def api_checkup(req: CheckupRequest) -> dict[str, Any]:
    try:
        report = await asyncio.to_thread(run_workspace_checkup, req.folder, req.max_files)
        return report.to_dict()
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/api/memory/index-reflections")
async def api_index_reflections(req: IndexReflectionsRequest) -> dict[str, Any]:
    dirs = req.directories or load_config().knowledge_dirs
    return await asyncio.to_thread(index_reflection_directories, dirs)


@app.get("/api/memory/history")
async def api_memory_history(limit: int = 30) -> dict[str, Any]:
    items = await asyncio.to_thread(load_provenance_memory, limit)
    return {"ok": True, "count": len(items), "items": items}


@app.post("/api/memory/record")
async def api_memory_record(req: MemoryRecordRequest) -> dict[str, Any]:
    rec = await asyncio.to_thread(record_provenance_memory, req.model_dump())
    return {"ok": True, "record": rec}


@app.post("/api/analyze")
async def api_analyze(req: AnalyzeRequest) -> dict[str, Any]:
    report = await asyncio.to_thread(analyze_with_provenance, req.query, req.checkup_summary)
    return report.to_dict()


@app.post("/api/export/arcpy")
async def api_export_arcpy(req: ArcPyScriptRequest) -> dict[str, Any]:
    script = generate_arcpy_template_script(req.task_title, req.workspace, req.steps, req.crs_epsg)
    return {"ok": True, "script": script}


@app.post("/api/benchmark/diff")
async def api_benchmark_diff(req: BenchmarkRequest) -> dict[str, Any]:
    try:
        report = await asyncio.to_thread(compare_datasets, req.reference_path, req.candidate_path, req.task_label)
        return report.to_dict()
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.get("/api/cartography/catalog")
async def api_cartography_catalog() -> dict[str, Any]:
    return await asyncio.to_thread(get_cartography_catalog)


@app.post("/api/cartography/render")
async def api_cartography_render(req: CartographyRequest) -> dict[str, Any]:
    spec = CartographySpec(**req.model_dump())
    result = await asyncio.to_thread(render_publication_preview, spec)
    preview_name = Path(result["preview_png"]).name
    result["preview_url"] = f"/api/cartography/preview/{preview_name}"
    return result


@app.get("/api/cartography/preview/{filename}")
async def api_cartography_preview_file(filename: str) -> FileResponse:
    safe_name = Path(filename).name
    out_dir = Path(load_config().default_output_root) / "cartography"
    target = out_dir / safe_name
    if not target.exists() or not target.is_file():
        raise HTTPException(status_code=404, detail="预览图不存在")
    return FileResponse(target, media_type="image/png")


if WEB_DIR.exists():
    app.mount("/", StaticFiles(directory=str(WEB_DIR), html=True), name="web")
