from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from meridian.core.capabilities import detect_toolchain
from meridian.server import app


@pytest.fixture(autouse=True)
def isolated_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """隔离测试配置，避免测试临时路径污染用户真实 .meridian/config.json。"""
    monkeypatch.setenv("MERIDIAN_CONFIG_PATH", str(tmp_path / "test_config.json"))


client = TestClient(app)


def test_health_and_toolchain():
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json()["app"] == "Meridian"

    tc = detect_toolchain(fast=True)
    assert tc["engines"]["python"]["available"] is True


def test_workspace_scan_filters_sidecar_dbf(tmp_path: Path):
    (tmp_path / "roads.shp").write_bytes(b"")
    (tmp_path / "roads.dbf").write_bytes(b"")
    (tmp_path / "dem.tif").write_bytes(b"")
    (tmp_path / "dem.tif.vat.dbf").write_bytes(b"")
    (tmp_path / "points.csv").write_text("id,X,Y\n1,528734,2510887\n", encoding="utf-8")

    r = client.post("/api/workspace/scan", json={"folder": str(tmp_path)})
    assert r.status_code == 200
    names = {item["name"] for item in r.json()["items"]}
    assert {"roads.shp", "dem.tif", "points.csv"}.issubset(names)
    assert "roads.dbf" not in names
    assert "dem.tif.vat.dbf" not in names


def test_multi_provider_import_env_and_text():
    r_env = client.post(
        "/api/providers/import-text",
        json={"raw_text": "DEEPSEEK_API_KEY=sk-test-123\nOPENAI_API_KEY=sk-test-456\n"},
    )
    assert r_env.status_code == 200
    assert "DeepSeek" in r_env.json()["imported"]
    assert "OpenAI" in r_env.json()["imported"]

    r_json = client.post(
        "/api/providers/import-text",
        json={
            "raw_text": json.dumps(
                [{"id": "custom_relay", "name": "自建中转", "base_url": "https://relay.example/v1", "model": "gpt-4.1", "api_key": "sk-999"}]
            )
        },
    )
    assert r_json.status_code == 200
    assert "自建中转" in r_json.json()["imported"]


def test_real_geojson_and_csv_map_render(tmp_path: Path):
    poly = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {"name": "ZoneA"},
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [[[520000, 2510000], [530000, 2510000], [530000, 2520000], [520000, 2520000], [520000, 2510000]]],
                },
            }
        ],
    }
    gj_path = tmp_path / "study_area.geojson"
    gj_path.write_text(json.dumps(poly), encoding="utf-8")

    pts_csv = tmp_path / "sites.csv"
    pts_csv.write_text("PointID,X,Y\n1,524000,2514000\n2,527000,2517000\n", encoding="utf-8")

    r = client.post(
        "/api/map/render",
        json={
            "title": "Meridian 真实矢量多图层测试",
            "preset_id": "nature_double",
            "palette_id": "eco_atlas",
            "layers": [
                {"path": str(gj_path), "label": "研究区边界", "visible": True},
                {"path": str(pts_csv), "label": "优化选址点", "visible": True},
            ],
            "export_dpi": 300,
        },
    )
    assert r.status_code == 200
    data = r.json()
    assert data["ok"] is True
    assert Path(data["preview_png"]).exists()
    assert Path(data["publication_pdf"]).exists()
    assert Path(data["native_aprx_script"]).exists()


def test_attribute_table_and_script_sandbox(tmp_path: Path):
    csv_p = tmp_path / "sample.csv"
    csv_p.write_text("name,val\nA,10\nB,20\n", encoding="utf-8")
    r_tbl = client.post("/api/workspace/table", json={"path": str(csv_p), "limit": 10})
    assert r_tbl.status_code == 200
    assert r_tbl.json()["columns"] == ["name", "val"]

    r_py = client.post("/api/script/run", json={"code": "print('meridian-ok', 2 + 3)"})
    assert r_py.status_code == 200
    assert r_py.json()["ok"] is True
    assert "meridian-ok 5" in r_py.json()["stdout"]


def test_control_bus_and_permission_gate():
    r_state = client.get("/api/control/state")
    assert r_state.status_code == 200
    assert "active_tab" in r_state.json()

    r_disp = client.post("/api/control/dispatch", json={"action": "switch_tab", "payload": {"tab": "table"}})
    assert r_disp.status_code == 200
    assert r_disp.json()["ok"] is True

    r_perm = client.post("/api/copilot/permission", json={"request_id": "nonexistent", "decision": "deny"})
    assert r_perm.status_code == 200
    assert r_perm.json()["ok"] is False
