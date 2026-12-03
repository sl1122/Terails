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
    """隔离测试配置与输出目录，避免单元测试覆盖用户真实成图或污染配置。"""
    cfg_path = tmp_path / "test_config.json"
    out_dir = tmp_path / "test_outputs"
    out_dir.mkdir(parents=True, exist_ok=True)
    cfg_path.write_text(json.dumps({"output_root": str(out_dir)}), encoding="utf-8")
    monkeypatch.setenv("MERIDIAN_CONFIG_PATH", str(cfg_path))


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


def test_mcp_server_and_entropy_recipe(tmp_path: Path):
    from meridian.mcp_server import handle_rpc

    init_resp = handle_rpc({"jsonrpc": "2.0", "id": 1, "method": "initialize"})
    assert init_resp is not None and init_resp["result"]["serverInfo"]["name"] == "meridian-gis"

    list_resp = handle_rpc({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    assert list_resp is not None and len(list_resp["result"]["tools"]) >= 8

    csv_p = tmp_path / "indicators.csv"
    csv_p.write_text("region,a,b\nR1,10,100\nR2,20,200\nR3,30,150\n", encoding="utf-8")
    r_ent = client.post("/api/recipes/entropy-weight", json={"table_path": str(csv_p)})
    assert r_ent.status_code == 200
    assert r_ent.json()["ok"] is True
    assert Path(r_ent.json()["output"]).exists()


def test_bidirectional_sync_actions_and_ui_state(tmp_path: Path):
    from meridian.core.control_bus import control_bus
    from meridian.core.copilot import _execute_tool
    from meridian.mcp_server import handle_rpc

    (tmp_path / "demo.csv").write_text("id,val\n1,42\n", encoding="utf-8")
    fx: dict = {}
    res, actions = _execute_tool("inspect_workspace", {"folder": str(tmp_path)}, fx)
    assert res["count"] >= 1
    assert any(a["action"] == "open_folder" and a["payload"]["folder"] == str(tmp_path.resolve()) for a in actions)

    tbl_res, tbl_actions = _execute_tool("read_layer_table", {"path": str(tmp_path / "demo.csv")}, fx)
    assert tbl_res["columns"] == ["id", "val"]
    assert any(a["action"] == "open_table" for a in tbl_actions)

    control_bus.update_ui_state(
        {
            "workspace": str(tmp_path),
            "active_mode": "auto",
            "checked_layers": [{"path": str(tmp_path / "demo.csv"), "label": "示例表", "color": "#64b587", "label_field": ""}],
            "selected_table": str(tmp_path / "demo.csv"),
        }
    )
    st = client.get("/api/control/state").json()
    assert st["active_mode"] == "auto"
    assert st["checked_layer_count"] == 1
    assert len(st["checked_layers"]) == 1

    tools_resp = handle_rpc({"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
    tool_names = {t["name"] for t in tools_resp["result"]["tools"]}
    assert "meridian_get_ui_state" in tool_names
    assert "meridian_poll_user_messages" in tool_names
    assert "meridian_post_assistant_message" in tool_names


def test_agent_bridge_bidirectional_chat():
    r_send = client.post(
        "/api/agent-bridge/send",
        json={"text": "帮我提取生态廊道并出图", "context": {"workspace": "D:\\Exp19"}},
    )
    assert r_send.status_code == 200
    assert r_send.json()["ok"] is True

    r_inbox = client.get("/api/agent-bridge/inbox?only_pending=true&mark_read=true")
    assert r_inbox.status_code == 200
    msgs = r_inbox.json()["messages"]
    assert any("生态廊道" in m["text"] for m in msgs)

    r_reply = client.post(
        "/api/agent-bridge/reply",
        json={"content": "已收到指令，正在执行坡度与阻力面分析。", "agent_name": "Antigravity", "tools": ["meridian_qgis_run"]},
    )
    assert r_reply.status_code == 200
    assert r_reply.json()["ok"] is True


def test_qa_gate_and_extended_toolchain():
    tc = detect_toolchain(fast=True)
    assert "invest" in tc["engines"]
    assert "whitebox" in tc["engines"]

    r_pass = client.post(
        "/api/qa/run",
        json={"metrics": {"r_base_min": 1.0, "road_corr": -0.92, "water_corr": 0.91, "corridor_components": 1, "corridor_count": 63, "buffer_count": 63}},
    )
    assert r_pass.status_code == 200
    assert r_pass.json()["passed"] is True

    r_fail = client.post(
        "/api/qa/run",
        json={"metrics": {"r_base_min": 0.4, "road_corr": 0.5, "corridor_components": 3}},
    )
    assert r_fail.status_code == 200
    assert r_fail.json()["passed"] is False
