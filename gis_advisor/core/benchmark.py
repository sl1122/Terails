from __future__ import annotations

from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any

import pandas as pd

from .capabilities import probe_capabilities
from .inspector import _inspect_raster, _inspect_vector
from .memory.engine import record_provenance_memory


@dataclass
class DiffItem:
    metric: str
    reference_value: Any
    candidate_value: Any
    relative_diff: float | None
    status: str  # PASS | WARN | FAIL
    note: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class BenchmarkDiffReport:
    ok: bool
    overall_status: str  # PASS | WARN | FAIL
    reference_path: str
    candidate_path: str
    items: list[DiffItem]
    memory_record_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "overall_status": self.overall_status,
            "reference_path": self.reference_path,
            "candidate_path": self.candidate_path,
            "items": [i.to_dict() for i in self.items],
            "memory_record_id": self.memory_record_id,
        }


def _compare_numeric(metric: str, ref: float, cand: float, tol_pass: float = 0.01, tol_warn: float = 0.05) -> DiffItem:
    denom = abs(ref) if abs(ref) > 1e-9 else 1.0
    rel = abs(cand - ref) / denom
    if rel <= tol_pass:
        status, note = "PASS", f"相对误差 {rel:.2%}，高度一致"
    elif rel <= tol_warn:
        status, note = "WARN", f"相对误差 {rel:.2%}，存在轻微算法/参数差异"
    else:
        status, note = "FAIL", f"相对误差 {rel:.2%}，超出容忍阈值，需排查算法等价性或前置步骤"
    return DiffItem(metric, round(ref, 6), round(cand, 6), round(rel, 6), status, note)


def compare_datasets(
    reference_path: str | Path,
    candidate_path: str | Path,
    task_label: str = "",
    save_to_memory: bool = True,
) -> BenchmarkDiffReport:
    """
    对比用户已完成的标准结果与系统新产出结果：
    支持 表格(.csv/.xlsx) / 栅格(.tif) / 矢量(.shp/.gpkg/.geojson)。
    """
    ref = Path(reference_path)
    cand = Path(candidate_path)
    if not ref.exists():
        raise FileNotFoundError(f"基准文件不存在: {reference_path}")
    if not cand.exists():
        raise FileNotFoundError(f"待校验文件不存在: {candidate_path}")

    items: list[DiffItem] = []
    ext = ref.suffix.lower()
    caps = probe_capabilities(fast=True)
    gdalinfo = caps.engines["gdal"].executable
    ogrinfo = str(Path(gdalinfo).with_name("ogrinfo.exe")) if gdalinfo and Path(gdalinfo).with_name("ogrinfo.exe").exists() else None

    if ext in {".csv", ".xlsx", ".xls"}:
        df_ref = pd.read_csv(ref) if ext == ".csv" else pd.read_excel(ref)
        df_cand = pd.read_csv(cand) if cand.suffix.lower() == ".csv" else pd.read_excel(cand)
        items.append(_compare_numeric("row_count", float(len(df_ref)), float(len(df_cand)), 0.0, 0.02))
        common_cols = [c for c in df_ref.columns if c in df_cand.columns]
        items.append(
            DiffItem(
                "common_columns",
                len(df_ref.columns),
                len(common_cols),
                None,
                "PASS" if len(common_cols) == len(df_ref.columns) else "WARN",
                f"共有字段 {len(common_cols)}/{len(df_ref.columns)}",
            )
        )
        for col in common_cols[:10]:
            if pd.api.types.is_numeric_dtype(df_ref[col]) and pd.api.types.is_numeric_dtype(df_cand[col]):
                ref_mean = float(df_ref[col].dropna().mean()) if not df_ref[col].dropna().empty else 0.0
                cand_mean = float(df_cand[col].dropna().mean()) if not df_cand[col].dropna().empty else 0.0
                items.append(_compare_numeric(f"mean({col})", ref_mean, cand_mean))

    elif ext in {".tif", ".tiff", ".img"}:
        r_crs, _, r_sum = _inspect_raster(ref, gdalinfo)
        c_crs, _, c_sum = _inspect_raster(cand, gdalinfo)
        items.append(
            DiffItem(
                "crs",
                r_crs,
                c_crs,
                None,
                "PASS" if r_crs == c_crs else "FAIL",
                "坐标系一致" if r_crs == c_crs else "坐标系不一致，会导致空间错位",
            )
        )
        items.append(
            DiffItem(
                "raster_size",
                r_sum.get("size"),
                c_sum.get("size"),
                None,
                "PASS" if r_sum.get("size") == c_sum.get("size") else "WARN",
                "行列数一致" if r_sum.get("size") == c_sum.get("size") else "行列数不同，请检查 Extent 与 Snap Raster",
            )
        )
        items.append(
            DiffItem(
                "cell_size",
                r_sum.get("cell_size"),
                c_sum.get("cell_size"),
                None,
                "PASS" if r_sum.get("cell_size") == c_sum.get("cell_size") else "FAIL",
                "像元大小一致" if r_sum.get("cell_size") == c_sum.get("cell_size") else "像元分辨率不一致",
            )
        )

    elif ext in {".shp", ".gpkg", ".geojson"}:
        r_crs, _, r_sum = _inspect_vector(ref, ogrinfo)
        c_crs, _, c_sum = _inspect_vector(cand, ogrinfo)
        items.append(
            DiffItem(
                "crs",
                r_crs,
                c_crs,
                None,
                "PASS" if r_crs == c_crs else "FAIL",
                "坐标系一致" if r_crs == c_crs else "坐标系不一致",
            )
        )
        if r_sum.get("feature_count") is not None and c_sum.get("feature_count") is not None:
            items.append(
                _compare_numeric("feature_count", float(r_sum["feature_count"]), float(c_sum["feature_count"]), 0.0, 0.05)
            )
    else:
        items.append(
            DiffItem("file_format", ext, cand.suffix.lower(), None, "WARN", "暂不支持该格式的深度空间比对，仅核验存在性。")
        )

    statuses = {i.status for i in items}
    if "FAIL" in statuses:
        overall = "FAIL"
    elif "WARN" in statuses:
        overall = "WARN"
    else:
        overall = "PASS"

    mem_id = None
    if save_to_memory:
        rec = record_provenance_memory(
            {
                "query": task_label or f"结果比对: {ref.name} vs {cand.name}",
                "categories": ["结果校验"],
                "parameters": {"reference": str(ref), "candidate": str(cand)},
                "verification_status": overall.lower(),
                "notes": "; ".join(f"{i.metric}={i.status}" for i in items[:5]),
            }
        )
        mem_id = rec["id"]

    return BenchmarkDiffReport(
        ok=(overall != "FAIL"),
        overall_status=overall,
        reference_path=str(ref),
        candidate_path=str(cand),
        items=items,
        memory_record_id=mem_id,
    )
