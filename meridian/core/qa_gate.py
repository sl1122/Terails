from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from ..config import STATE_DIR
from .capabilities import detect_toolchain
from .proc import run_silent


QA_REPORT_FILE = STATE_DIR / "qa_report.json"


def _gdalinfo_bin() -> str:
    bins = detect_toolchain(fast=True).get("binaries") or {}
    return str(bins.get("gdalinfo") or "gdalinfo")


def _ogrinfo_bin() -> str:
    bins = detect_toolchain(fast=True).get("binaries") or {}
    return str(bins.get("ogrinfo") or "ogrinfo")


def audit_raster_file(tif_path: str | Path) -> dict[str, Any]:
    """
    确定性栅格体检（基于 gdalinfo -json -stats）：
    - 检出 CRS、像元分辨率、波段数据类型、NoData 声明
    - 检出 U16(65535) / S8(-128/128) 假 NoData 哨兵值风险与合法负高程保护提示
    """
    p = Path(tif_path)
    if not p.exists():
        return {"ok": False, "path": str(p), "error": "文件不存在", "warnings": ["文件不存在"]}

    res = run_silent([_gdalinfo_bin(), "-json", "-stats", str(p)], timeout=30)
    if res.returncode != 0 or not res.stdout.strip():
        return {"ok": False, "path": str(p), "error": res.stderr[:240], "warnings": ["gdalinfo 读取失败"]}

    info = json.loads(res.stdout)
    size = info.get("size") or [0, 0]
    gt = info.get("geoTransform") or [0, 0, 0, 0, 0, 0]
    band = (info.get("bands") or [{}])[0]
    dtype = str(band.get("type") or "")
    nodata = band.get("noDataValue")
    vmin = band.get("minimum")
    vmax = band.get("maximum")
    vmean = band.get("mean")

    warnings: list[str] = []
    if dtype in {"UInt16"} and vmax is not None and float(vmax) >= 65530:
        warnings.append(f"UInt16 最大值={vmax}，疑似包含 65535 假 NoData 哨兵值，计算前必须掩膜")
    if dtype in {"Int8", "Byte"} and vmin is not None and float(vmin) <= -127:
        warnings.append(f"S8/Byte 最小值={vmin}，疑似包含 -128 假 NoData 哨兵值")
    if vmax is not None and abs(float(vmax)) > 1e20:
        warnings.append(f"存在极端溢出值 ({vmax})，疑似 Float32 NoData 泄漏")
    if vmin is not None and float(vmin) < 0 and ("dem" in p.name.lower() or "高程" in p.name):
        warnings.append(f"DEM 含负高程 (min={vmin})，若为海岸低洼区严禁按 <0 误删")
    if nodata is None:
        warnings.append("未声明官方 NoData 值，裁剪/计算时需显式指定掩膜")

    return {
        "ok": True,
        "name": p.name,
        "path": str(p),
        "size": size,
        "pixel_size": [round(abs(float(gt[1])), 4), round(abs(float(gt[5])), 4)],
        "dtype": dtype,
        "nodata": nodata,
        "min": vmin,
        "max": vmax,
        "mean": vmean,
        "warnings": warnings,
    }


def run_qa_gate(spec: dict[str, Any]) -> dict[str, Any]:
    """
    Meridian 硬性 QA 门禁校验器（借鉴 superpowers: verification-before-completion）：
    绝不依赖大模型口头宣称完成，必须对磁盘真实产物执行机器断言并落盘 qa_report.json。
    支持断言项：
    - rasters: [{name, path, min_allowed?, max_allowed?, require_nodata_nonzero?}]
    - vectors: [{name, path, min_features?}]
    - metrics: {r_base_min?, road_corr?, water_corr?, corridor_components?, corridor_count?, buffer_count?}
    """
    checks: list[dict[str, Any]] = []
    all_passed = True

    def add_check(gate: str, ok: bool, detail: str) -> None:
        nonlocal all_passed
        if not ok:
            all_passed = False
        checks.append({"gate": gate, "status": "PASS" if ok else "FAIL", "detail": detail})

    for item in spec.get("rasters") or []:
        r_info = audit_raster_file(item["path"])
        name = item.get("name") or Path(item["path"]).name
        if not r_info.get("ok"):
            add_check(f"QA-栅格存在性 ({name})", False, r_info.get("error", "无法读取"))
            continue
        vmin, vmax = r_info.get("min"), r_info.get("max")
        ok = True
        reasons: list[str] = []
        if vmin is None or vmax is None:
            ok = False
            reasons.append("无有效像元")
        else:
            if abs(float(vmax)) > 1e20 or abs(float(vmin)) > 1e20:
                ok = False
                reasons.append(f"存在 NoData 溢出 ({vmin}, {vmax})")
            if item.get("min_allowed") is not None and float(vmin) < float(item["min_allowed"]) - 1e-5:
                ok = False
                reasons.append(f"min={vmin} < 允许下界 {item['min_allowed']}")
            if item.get("max_allowed") is not None and float(vmax) > float(item["max_allowed"]) + 1e-5:
                ok = False
                reasons.append(f"max={vmax} > 允许上界 {item['max_allowed']}")
        if item.get("require_nodata_nonzero") and r_info.get("nodata") == 0:
            ok = False
            reasons.append("差值栅格 nodata 不得为 0")
        detail = f"range=[{vmin}, {vmax}], mean={r_info.get('mean')}, nodata={r_info.get('nodata')}"
        if reasons:
            detail += " | " + "; ".join(reasons)
        add_check(f"QA-栅格值域 ({name})", ok, detail)

    for item in spec.get("vectors") or []:
        vp = Path(str(item["path"]).split("|layername=")[0])
        name = item.get("name") or vp.name
        if not vp.exists():
            add_check(f"QA-矢量存在性 ({name})", False, "文件不存在")
            continue
        res = run_silent([_ogrinfo_bin(), "-json", "-so", str(vp)], timeout=20)
        fcount = -1
        if res.returncode == 0 and res.stdout.strip():
            try:
                raw = json.loads(res.stdout)
                lyrs = raw.get("layers") or []
                if lyrs:
                    fcount = int(lyrs[0].get("featureCount", 0))
            except Exception:
                pass
        min_req = int(item.get("min_features", 1))
        ok = fcount >= min_req
        add_check(f"QA-矢量要素 ({name})", ok, f"features={fcount} (要求 >= {min_req})")

    m = spec.get("metrics") or {}
    if "r_base_min" in m:
        val = float(m["r_base_min"])
        add_check("QA-综合阻力下界 (>=1.0)", val >= 1.0 - 1e-5, f"r_base_min={val}")
    if "road_corr" in m:
        val = float(m["road_corr"])
        add_check("QA-道路阻力方向 (近路高阻)", val < -0.7, f"corr={val} (要求 < -0.7)")
    if "water_corr" in m:
        val = float(m["water_corr"])
        add_check("QA-水域阻力方向 (近水低阻)", val > 0.7, f"corr={val} (要求 > 0.7)")
    if "corridor_components" in m:
        val = int(m["corridor_components"])
        add_check("QA-廊道全网单连通", val == 1, f"components={val} (要求 == 1)")
    if "corridor_count" in m and "buffer_count" in m:
        c1, c2 = int(m["corridor_count"]), int(m["buffer_count"])
        add_check("QA-缓冲区与廊道同步", c1 > 0 and c1 == c2, f"corridors={c1}, buffers={c2}")

    report = {
        "ok": True,
        "passed": all_passed,
        "checked_at": datetime.now().isoformat(timespec="seconds"),
        "passed_count": sum(1 for c in checks if c["status"] == "PASS"),
        "total_count": len(checks),
        "checks": checks,
    }
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    QA_REPORT_FILE.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report
