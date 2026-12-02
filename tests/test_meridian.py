from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from meridian.core.capabilities import detect_toolchain
from meridian.server import app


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
    assert "roads.shp" in names
    assert "dem.tif" in names
    assert "points.csv" in names
    assert "roads.dbf" not in names
    assert "dem.tif.vat.dbf" not in names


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

    img_r = client.get(data["preview_url"])
    assert img_r.status_code == 200
    assert img_r.headers["content-type"].startswith("image/png")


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
