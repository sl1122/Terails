from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from gis_advisor.core.benchmark import compare_datasets
from gis_advisor.core.capabilities import probe_capabilities
from gis_advisor.core.memory.engine import analyze_with_provenance, record_provenance_memory
from gis_advisor.server import app


client = TestClient(app)


def test_capabilities_matrix_structure():
    matrix = probe_capabilities(fast=True).to_dict()
    assert "engines" in matrix
    assert set(matrix["engines"].keys()) >= {"arcgis_pro", "qgis", "gdal", "whitebox", "python_sci"}
    assert matrix["engines"]["python_sci"]["available"] is True


def test_anti_pattern_road_noise_not_network():
    report = analyze_with_provenance("根据道路噪声影响距离进行缓冲区分析并擦除不适宜区域")
    assert "矢量选址" in report.matched_categories
    assert "可达性与空间公平" not in report.matched_categories
    assert any(ap["id"] == "anti_road_distance_as_network" for ap in report.anti_pattern_alerts)
    assert len(report.evidence_chain) > 0


def test_anti_pattern_hillshade_not_building_sunlight():
    report = analyze_with_provenance("对 DEM 进行坡度、坡向和山体阴影地形晕渲分析")
    assert "地形水文" in report.matched_categories
    assert "建筑日照" not in report.matched_categories
    assert any(ap["id"] == "anti_hillshade_as_sunlight" for ap in report.anti_pattern_alerts)


def test_research_ecosystem_corridor_grounding():
    report = analyze_with_provenance("基于 InVEST 模型开展生境质量评估，构建阻力面并提取生态廊道")
    assert "生态格局" in report.matched_categories
    assert len(report.recommended_steps) >= 1
    assert all(len(step.evidence_refs) > 0 for step in report.recommended_steps)
    assert any("【待人工确认】" in item for item in report.confirmation_checklist)


def test_memory_recall_roundtrip():
    rec = record_provenance_memory(
        {
            "query": "国土空间规划双评价水环境容量短板法测试",
            "categories": ["双评价"],
            "parameters": {"classes": 5},
            "verification_status": "verified",
            "notes": "短板合成与自然断点五级划分校验通过",
        }
    )
    assert rec["id"].startswith("mem_")
    report = analyze_with_provenance("双评价 水环境容量 短板法")
    assert any(m["id"] == rec["id"] for m in report.memory_recall)


def test_benchmark_diff_csv_pass_and_fail(tmp_path: Path):
    ref_csv = tmp_path / "ref.csv"
    ok_csv = tmp_path / "ok.csv"
    bad_csv = tmp_path / "bad.csv"

    ref_csv.write_text("id,area,score\n1,100.0,0.8\n2,200.0,0.6\n", encoding="utf-8")
    ok_csv.write_text("id,area,score\n1,100.2,0.8\n2,199.8,0.6\n", encoding="utf-8")
    bad_csv.write_text("id,area,score\n1,500.0,0.2\n2,900.0,0.1\n", encoding="utf-8")

    pass_res = compare_datasets(ref_csv, ok_csv, task_label="test_pass", save_to_memory=False)
    assert pass_res.overall_status == "PASS"

    fail_res = compare_datasets(ref_csv, bad_csv, task_label="test_fail", save_to_memory=False)
    assert fail_res.overall_status == "FAIL"


def test_api_end_to_end_and_cartography_render():
    r_health = client.get("/api/health")
    assert r_health.status_code == 200
    assert r_health.json()["ok"] is True

    r_cat = client.get("/api/cartography/catalog")
    assert r_cat.status_code == 200
    assert len(r_cat.json()["presets"]) >= 4

    r_render = client.post(
        "/api/cartography/render",
        json={
            "title": "生态安全格局与廊道空间分布",
            "preset_id": "acta_geographica",
            "palette_id": "eco_corridor",
            "classes": 5,
            "export_dpi": 300,
        },
    )
    assert r_render.status_code == 200
    payload = r_render.json()
    assert payload["ok"] is True
    assert Path(payload["preview_png"]).exists()
    assert Path(payload["publication_pdf"]).exists()
    assert Path(payload["native_aprx_script"]).exists()

    r_img = client.get(payload["preview_url"])
    assert r_img.status_code == 200
    assert r_img.headers["content-type"].startswith("image/png")
