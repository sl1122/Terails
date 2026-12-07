from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from terails.core.capabilities import detect_toolchain
from terails.server import app


@pytest.fixture(autouse=True)
def isolated_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """隔离测试配置、输出与 STATE_DIR，彻底杜绝 pytest 污染用户真实的 ~/.terails/ 规划与决策记录。"""
    import terails.config as cfg_mod
    import terails.core.control_bus as cb_mod
    import terails.server as srv_mod

    state_dir = tmp_path / "test_state"
    state_dir.mkdir(parents=True, exist_ok=True)
    cfg_path = tmp_path / "test_config.json"
    out_dir = tmp_path / "test_outputs"
    out_dir.mkdir(parents=True, exist_ok=True)
    cfg_path.write_text(json.dumps({"output_root": str(out_dir)}), encoding="utf-8")
    monkeypatch.setenv("TERAILS_CONFIG_PATH", str(cfg_path))
    monkeypatch.setattr(cfg_mod, "STATE_DIR", state_dir)
    monkeypatch.setattr(cb_mod, "STATE_DIR", state_dir)
    monkeypatch.setattr(srv_mod, "STATE_DIR", state_dir)


client = TestClient(app)


def test_health_and_toolchain():
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json()["app"] == "Terails"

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
            "title": "Terails 真实矢量多图层测试",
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

    r_py = client.post("/api/script/run", json={"code": "print('terails-ok', 2 + 3)"})
    assert r_py.status_code == 200
    assert r_py.json()["ok"] is True
    assert "terails-ok 5" in r_py.json()["stdout"]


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
    from terails.mcp_server import handle_rpc

    init_resp = handle_rpc({"jsonrpc": "2.0", "id": 1, "method": "initialize"})
    assert init_resp is not None and init_resp["result"]["serverInfo"]["name"] == "terails-gis"

    list_resp = handle_rpc({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    assert list_resp is not None and len(list_resp["result"]["tools"]) >= 8

    csv_p = tmp_path / "indicators.csv"
    csv_p.write_text("region,a,b\nR1,10,100\nR2,20,200\nR3,30,150\n", encoding="utf-8")
    r_ent = client.post("/api/recipes/entropy-weight", json={"table_path": str(csv_p)})
    assert r_ent.status_code == 200
    assert r_ent.json()["ok"] is True
    assert Path(r_ent.json()["output"]).exists()


def test_bidirectional_sync_actions_and_ui_state(tmp_path: Path):
    from terails.core.control_bus import control_bus
    from terails.core.copilot import _execute_tool
    from terails.mcp_server import handle_rpc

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
    assert "terails_get_ui_state" in tool_names
    assert "terails_poll_user_messages" in tool_names
    assert "terails_post_assistant_message" in tool_names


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
        json={"content": "已收到指令，正在执行坡度与阻力面分析。", "agent_name": "Antigravity", "tools": ["terails_qgis_run"]},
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


def test_bidirectional_decision_gate_and_prompt_compile() -> None:
    """验证 Terails 双向人机决策闸门：非阻塞发起 + 用户提交编译结构化提示词 + 最新决策查询。"""
    client = TestClient(app)
    req = client.post(
        "/api/decision/request",
        json={"stage": "publication_delivery", "summary": "请确认出图模式", "wait": False},
    )
    assert req.status_code == 200
    dec_id = req.json()["decision_id"]

    sub = client.post(
        "/api/decision/submit",
        json={
            "decision_id": dec_id,
            "layout_mode": "1x2",
            "generate_aprx": True,
            "export_dpi": 600,
            "title": "昆明市大气与水环境容量对比图",
            "notes": "加 14 县区名标注，生成含地图和布局的 .aprx",
            "layers": [{"path": "a.tif", "label": "大气环境容量"}, {"path": "b.tif", "label": "水环境容量"}],
        },
    )
    assert sub.status_code == 200
    data = sub.json()
    assert data["ok"] is True
    assert data["woke_agent"] is True
    assert data["decision"]["keyword"]
    md_file = Path(data["decision"]["file_path"])
    assert md_file.exists() and md_file.suffix == ".md"
    assert "双图并列对比 (1×2" in data["compiled_prompt"]
    assert "需要一键生成" in data["compiled_prompt"]
    assert "加 14 县区名标注" in data["compiled_prompt"]

    lat = client.get("/api/decision/latest")
    assert lat.status_code == 200
    assert lat.json()["decision"]["id"] == dec_id
    assert len(lat.json()["history"]) >= 1

    # 验证单条删除同步移除磁盘 .md 文件
    del_r = client.delete(f"/api/decision/{dec_id}")
    assert del_r.status_code == 200
    assert del_r.json()["deleted_id"] == dec_id
    assert not md_file.exists()


def test_session_persistence_and_disk_filtering(tmp_path: Path) -> None:
    """验证工作台会话持久化：保留存在的文件，自动过滤已删除的失效路径。"""
    client = TestClient(app)
    real_file = tmp_path / "layer_ok.shp"
    real_file.write_text("dummy", encoding="utf-8")
    missing_file = tmp_path / "deleted.shp"

    ws = str(tmp_path)
    save_r = client.post(
        "/api/session/save",
        json={
            "workspace": ws,
            "active_order": [str(real_file), str(missing_file)],
            "hidden_paths": [str(missing_file)],
            "layer_styles": {str(real_file): {"color": "#1a9850", "alpha": 0.7}},
            "produced_items": [{"path": str(real_file), "name": "layer_ok.shp", "kind": "vector"}],
            "author_info": "GeoLab Researcher\n20260001",
        },
    )
    assert save_r.status_code == 200
    load_r = client.get("/api/session/load", params={"workspace": ws})
    assert load_r.status_code == 200
    body = load_r.json()
    assert body["found"] is True
    assert body["session"]["active_order"] == [str(real_file)]
    assert body["session"]["hidden_paths"] == []
    assert "20260001" in body["author_info"]


def test_plan_markdown_archive_and_standard_workspace(tmp_path: Path) -> None:
    """验证执行规划按关键词 .md 归档、切换、删除以及 5 段式标准科研目录初始化。"""
    c = TestClient(app)
    r_init = c.post("/api/workspace/init-standard", json={"folder": str(tmp_path)})
    assert r_init.status_code == 200
    body_init = r_init.json()
    assert body_init["ok"] is True
    for sub in ("01_原始数据", "02_规划与决策", "03_过程与脚本", "04_成果数据", "05_出版与工程"):
        assert (tmp_path / sub).is_dir()

    r_plan = c.post(
        "/api/pipeline/plan",
        json={
            "meta": {
                "title": "武汉汉阳社区生活圈可步性测度",
                "crs": "EPSG:4547",
                "scope": "纯步行路网 + POI去重双口径核验",
                "workspace": str(tmp_path),
            },
            "steps": [
                {"id": "step_1", "title": "路网拓扑清洗", "engine": "Python", "status": "completed"},
                {"id": "step_2", "title": "五分位分级出图", "engine": "Terails", "status": "pending"},
            ],
        },
    )
    assert r_plan.status_code == 200

    r_list = c.get("/api/pipeline/steps")
    assert r_list.status_code == 200
    list_body = r_list.json()
    plans = list_body.get("plans") or []
    assert len(plans) >= 1
    plan_rec = next(p for p in plans if "可步性" in (p.get("title", "") + p.get("keyword", "")))
    plan_id = plan_rec["id"]
    md_path = Path(plan_rec["file_path"])
    assert md_path.exists() and md_path.suffix == ".md"

    r_act = c.post(f"/api/pipeline/plans/{plan_id}/activate")
    assert r_act.status_code == 200
    assert r_act.json()["meta"]["title"] == "武汉汉阳社区生活圈可步性测度"

    r_del = c.delete(f"/api/pipeline/plans/{plan_id}")
    assert r_del.status_code == 200
    assert not md_path.exists()


def test_human_friendly_output_naming(tmp_path: Path) -> None:
    """验证产物文件自然中文语义命名：去除机械前缀/非法字符，仅同名冲突时轻量递增 (2)。"""
    from terails.core.recipes import sanitize_output_stem, unique_output_path

    assert sanitize_output_stem("Terails_Exp10_Walkability") == "Exp10_Walkability"
    assert sanitize_output_stem("Terails_Publication") == "空间分析专题图"
    assert sanitize_output_stem("武汉汉阳：社区可步性/分布图") == "武汉汉阳：社区可步性 分布图"

    p1 = unique_output_path(tmp_path, "武汉汉阳社区生活圈可步性测度", ".aprx")
    assert p1.name == "武汉汉阳社区生活圈可步性测度.aprx"
    p1.write_text("ok", encoding="utf-8")
    p2 = unique_output_path(tmp_path, "武汉汉阳社区生活圈可步性测度", ".aprx")
    assert p2.name == "武汉汉阳社区生活圈可步性测度 (2).aprx"


def test_scientific_map_styles_and_fast_preview(tmp_path: Path) -> None:
    """验证科研期刊风格、经纬网模式、多摆位要素与极速实时预览接口。"""
    csv_f = tmp_path / "pts.csv"
    csv_f.write_text("name,lon,lat,N_score\nA,114.21,30.55,12.5\nB,114.24,30.57,48.2\nC,114.26,30.56,85.4\n", encoding="utf-8")
    c = TestClient(app)
    r = c.post(
        "/api/map/render",
        json={
            "title": "武汉汉阳科研风格实测",
            "journal_style": "geog_acta",
            "graticule_mode": "lonlat_grid",
            "graticule_density": 4,
            "legend_loc": "inside_br",
            "north_style": "classic_swallow",
            "north_loc": "tr",
            "scale_style": "alternating",
            "scale_loc": "bl",
            "fast_preview": True,
            "layers": [{"path": str(csv_f), "label": "采样点", "visible": True}],
        },
    )
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["fast_preview"] is True
    assert Path(body["preview_png"]).exists()


def test_capabilities_introspection_and_mcp_carto_tools() -> None:
    """验证 /api/capabilities 能力自省接口与 MCP 科研制图联动工具注册。"""
    from terails.mcp_server import handle_rpc

    c = TestClient(app)
    r = c.get("/api/capabilities")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert len(body["cartography"]["journal_styles"]) >= 3
    assert "update_carto_style" in body["ui_actions"]
    assert "agent_spotlight" in body["ui_actions"]

    tools_resp = handle_rpc({"jsonrpc": "2.0", "id": 99, "method": "tools/list"})
    names = {t["name"] for t in tools_resp["result"]["tools"]}
    assert "terails_get_capabilities" in names
    assert "terails_apply_carto_style" in names
    assert "terails_analyze_layout" in names


def test_layout_analysis_and_free_drag_coords(tmp_path: Path) -> None:
    """验证 16×16 占用网格版面感知器与任意连续归一化坐标渲染。"""
    gj = tmp_path / "demo.geojson"
    gj.write_text(
        json.dumps(
            {
                "type": "FeatureCollection",
                "features": [
                    {"type": "Feature", "properties": {"N_score": 20}, "geometry": {"type": "Point", "coordinates": [114.20, 30.58]}},
                    {"type": "Feature", "properties": {"N_score": 55}, "geometry": {"type": "Point", "coordinates": [114.22, 30.59]}},
                    {"type": "Feature", "properties": {"N_score": 90}, "geometry": {"type": "Point", "coordinates": [114.25, 30.60]}},
                ],
            }
        ),
        encoding="utf-8",
    )
    c = TestClient(app)
    ra = c.post("/api/map/layout-analysis", json={"layer_paths": [str(gj)]})
    assert ra.status_code == 200
    la = ra.json()
    assert la["ok"] is True
    assert len(la["centroid_norm"]) == 2
    rec = la["recommended"]
    assert len({rec["legend_corner"], rec["north_corner"], rec["scale_corner"]}) == 3

    rr = c.post(
        "/api/map/render",
        json={
            "title": "自由拖拽坐标测试图",
            "legend_xy": rec["legend_xy"],
            "north_xy": rec["north_xy"],
            "scale_xy": rec["scale_xy"],
            "fast_preview": True,
            "layers": [{"path": str(gj), "label": "点位", "visible": True}],
        },
    )
    assert rr.status_code == 200
    assert Path(rr.json()["preview_png"]).exists()


def test_open_file_blocks_executables_and_session_key_normalized(tmp_path: Path) -> None:
    """验证 /api/system/open-file 拦截可执行文件，以及会话路径大小写/末尾斜杠归一化。"""
    c = TestClient(app)
    bad = tmp_path / "danger.bat"
    bad.write_text("echo hi", encoding="utf-8")
    r_blk = c.post("/api/system/open-file", json={"path": str(bad)})
    assert r_blk.status_code == 403

    real_f = tmp_path / "ok.shp"
    real_f.write_text("dummy", encoding="utf-8")
    ws_a = str(tmp_path) + "\\"
    ws_b = str(tmp_path).upper()
    ws_c = str(tmp_path).replace("\\", "/") + "/"
    assert c.post("/api/session/save", json={"workspace": ws_a, "active_order": [str(real_f)]}).status_code == 200
    r_ld = c.get("/api/session/load", params={"workspace": ws_b})
    assert r_ld.status_code == 200 and r_ld.json()["found"] is True
    assert r_ld.json()["session"]["active_order"] == [str(real_f)]
    r_ld_slash = c.get("/api/session/load", params={"workspace": ws_c})
    assert r_ld_slash.status_code == 200 and r_ld_slash.json()["found"] is True


def test_polygon_choropleth_and_local_author_pref(tmp_path: Path) -> None:
    """验证 Polygon 五分位属性分级填色、Cividis 色盲安全色带与本地常驻落款开关。"""
    from terails.core.symbology import DISCRETE_PALETTES, OKABE_ITO_COLORS

    assert "cividis_lv" in DISCRETE_PALETTES
    assert len(OKABE_ITO_COLORS) >= 7

    c = TestClient(app)
    r_auth = c.post("/api/config/author", json={"auto_attach_author": True, "default_author_info": "GeoLab Team"})
    assert r_auth.status_code == 200 and r_auth.json()["auto_attach_author"] is True
    assert c.get("/api/config").json()["default_author_info"] == "GeoLab Team"

    feats = []
    for i in range(6):
        x0 = 114.10 + i * 0.02
        feats.append(
            {
                "type": "Feature",
                "properties": {"NAME": f"D{i+1}", "score": float((i + 1) * 15)},
                "geometry": {"type": "Polygon", "coordinates": [[[x0, 30.50], [x0 + 0.018, 30.50], [x0 + 0.018, 30.54], [x0, 30.54], [x0, 30.50]]]},
            }
        )
    gj = tmp_path / "zones.geojson"
    gj.write_text(json.dumps({"type": "FeatureCollection", "features": feats}), encoding="utf-8")
    rr = c.post(
        "/api/map/render",
        json={
            "title": "分区分位数分级填色测试",
            "journal_style": "nature_minimal",
            "graticule_mode": "lonlat_ticks",
            "fast_preview": True,
            "layers": [{"path": str(gj), "label": "评价分区", "cmap": "cividis_lv", "alpha": 0.85, "visible": True}],
        },
    )
    assert rr.status_code == 200
    assert Path(rr.json()["preview_png"]).exists()


def test_declarative_custom_journal_style_hot_reload() -> None:
    """验证声明式自定义期刊风格注册至 ~/.terails/styles/*.json 并即时热加载进目录。"""
    c = TestClient(app)
    r_reg = c.post(
        "/api/map/styles/register",
        json={
            "id": "acta_ecologica",
            "name": "《生态学报》学术双栏风",
            "bg": "#FCFDFB",
            "ink": "#1B4332",
            "double_frame": True,
        },
    )
    assert r_reg.status_code == 200
    body = r_reg.json()
    assert body["ok"] is True
    assert Path(body["file_path"]).exists()

    cat = c.get("/api/map/catalog").json()
    assert any(s["id"] == "acta_ecologica" for s in cat["journal_styles"])


def test_discrete_raster_resolver_and_pub_gallery_controls() -> None:
    """验证任意 N 类离散栅格语义解析、LayerPayload 新字段与出版底部画廊关闭/清空控件。"""
    import numpy as np
    from terails.core.map_engine import MapLayerSpec, _resolve_discrete_raster
    from terails.server import LayerPayload

    lp = LayerPayload(
        path="demo.tif",
        value_field="ANN_CHG_HA",
        discrete_labels=["水体", "林草地", "耕地", "建设用地", "未利用地", "背景区"],
        discrete_colors=["#2563eb", "#16a34a", "#eab308", "#dc2626", "#a8a29e", "#e2e8f0"],
    )
    spec = MapLayerSpec(**lp.model_dump())
    vals = np.array([1, 2, 3, 4, 5, 6], dtype=np.uint8)
    is_disc, cm_obj, norm, entries = _resolve_discrete_raster(vals, spec, "土地利用", "lulc.tif")
    assert is_disc is True
    assert cm_obj is not None and norm is not None
    assert [lbl for _, lbl in entries] == ["水体", "林草地", "耕地", "建设用地", "未利用地", "背景区"]

    # 无自定义标签的 6 类整型分类栅格同样不退化为连续色条
    spec_auto = MapLayerSpec(path="auto.tif")
    is_disc2, _, _, entries2 = _resolve_discrete_raster(vals, spec_auto, "分类", "auto.tif")
    assert is_disc2 is True and len(entries2) == 6

    # 前端底部画廊控制条与单图关闭按钮存在性
    html = (Path(__file__).resolve().parents[1] / "terails" / "web" / "index.html").read_text(encoding="utf-8")
    js = (Path(__file__).resolve().parents[1] / "terails" / "web" / "app.js").read_text(encoding="utf-8")
    assert "pubGalleryWrap" in html and "btnClearPubGallery" in html and "btnTogglePubGallery" in html
    assert "removePubGalleryAt" in js and "clearPubGallery" in js and "pub-thumb-close" in js


def test_live_pipeline_step_delta_and_ops_trace() -> None:
    """验证大局规划单步增量更新（含工具链/实时代码/日志）与 AG-UI 风格实况轨迹 API。"""
    c = TestClient(app)
    r_plan = c.post(
        "/api/pipeline/plan",
        json={
            "meta": {"title": "实况协同测试规划", "crs": "EPSG:32649"},
            "steps": [
                {"id": "s1", "title": "影像几何校正", "engine": "GDAL", "status": "pending"},
                {"id": "s2", "title": "水文流域提取", "engine": "ArcPy", "status": "pending"},
            ],
        },
    )
    assert r_plan.status_code == 200 and r_plan.json()["ok"] is True

    r_upd = c.post(
        "/api/pipeline/step/update",
        json={
            "step_id": "s1",
            "status": "running",
            "code": "gdal.Warp('jztm02.tif', 'tm02.vrt', dstSRS='EPSG:32649')",
            "code_lang": "python",
            "log_line": "[GCP] 31 inliers, RMS=0.0956 px",
            "tool_event": {"id": "t1", "name": "gdal.Warp", "engine": "GDAL", "status": "running", "args": "EPSG:32649"},
        },
    )
    assert r_upd.status_code == 200
    st = r_upd.json()["step"]
    assert st["status"] == "running"
    assert "gdal.Warp" in st["code"]
    assert len(st["tools"]) == 1 and st["tools"][0]["name"] == "gdal.Warp"
    assert any("0.0956" in ln for ln in st["logs"])

    # 验证自动同步进了 ops_trace 且可查询/清空
    r_ops = c.get("/api/control/ops")
    assert r_ops.status_code == 200 and len(r_ops.json()["ops"]) >= 1
    assert c.post("/api/control/ops/clear").status_code == 200
    assert c.get("/api/control/ops").json()["ops"] == []

    # 验证前端实况抽屉元素与处理器存在
    html = (Path(__file__).resolve().parents[1] / "terails" / "web" / "index.html").read_text(encoding="utf-8")
    js = (Path(__file__).resolve().parents[1] / "terails" / "web" / "app.js").read_text(encoding="utf-8")
    assert "opsDrawer" in html and "opsMiniPlan" in html and "opsTraceList" in html and "btnToggleOpsDrawer" in html
    assert "pipeline_step_delta" in js and "ops_event" in js and "renderOpsDrawer" in js








def test_default_inside_legend_actually_renders(tmp_path: Path, monkeypatch) -> None:
    """默认图内摆位必须真的调到 ax.legend。

    历史 bug：render_real_map() 里 `if spec.legend_xy:` 与 `elif leg_loc == "outside_right":`
    之间被插了一段重复的包围盒碰撞校验，把分支劈成两半，默认的 inside_br/bl/tr 走进第一个
    分支后 leg 未定义、异常被 except 吞掉，图内图例从来没画出来过。这里直接拿 legend 调用
    次数与 loc 当判据——只看「渲染成功」是抓不到的。
    """
    matplotlib = pytest.importorskip("matplotlib")
    matplotlib.use("Agg")
    from matplotlib.axes import Axes

    from terails.core import map_engine as me

    csv_f = tmp_path / "legend_pts.csv"
    csv_f.write_text(
        "name,lon,lat,N_score\nA,114.21,30.55,12.5\nB,114.24,30.57,48.2\nC,114.26,30.56,85.4\n",
        encoding="utf-8",
    )

    calls: list[dict] = []
    real_legend = Axes.legend

    def spy(self, *args, **kwargs):
        calls.append(dict(kwargs))
        return real_legend(self, *args, **kwargs)

    monkeypatch.setattr(Axes, "legend", spy)

    for loc, expect in (
        ("inside_br", "lower right"),
        ("inside_bl", "lower left"),
        ("inside_tr", "upper right"),
    ):
        calls.clear()
        spec = me.MapRenderSpec(
            title=f"图内图例 {loc}",
            layers=[me.MapLayerSpec(path=str(csv_f), label="采样点", value_field="N_score")],
            legend_loc=loc,
            fast_preview=True,
        )
        out = me.render_real_map(spec, output_dir=tmp_path / f"legend_{loc}")
        assert Path(out["preview_png"]).exists(), loc
        assert len(calls) == 1, f"{loc} 应恰好画一次图例，实际 {len(calls)} 次"
        assert calls[0].get("loc") == expect, loc


def test_mcp_carto_style_and_capabilities_fallback(monkeypatch) -> None:
    """terails_apply_carto_style 要真的走 _notify_desktop；get_capabilities 要能本地兜底。

    历史 bug：前者调用不存在的 _push_to_desktop（NameError），后者缺 detect_toolchain 导入，
    桌面端不在线时兜底分支必抛 NameError。
    """
    from terails import mcp_server as ms

    dispatched: list[tuple[str, dict]] = []
    monkeypatch.setattr(ms, "_notify_desktop", lambda action, payload: dispatched.append((action, dict(payload))))

    args = {"legend_loc": "inside_tr", "palette_id": "eco_atlas"}
    res = ms._call_tool("terails_apply_carto_style", args)
    assert res["ok"] is True
    assert res["dispatched"] == "update_carto_style"
    assert res["params"] == args
    assert dispatched == [("update_carto_style", args)]

    # 走一遍 JSON-RPC 的 tools/call，确认结果能被序列化回 text content
    rpc = ms.handle_rpc(
        {
            "jsonrpc": "2.0",
            "id": 7,
            "method": "tools/call",
            "params": {"name": "terails_apply_carto_style", "arguments": {"journal_style": "geog_acta"}},
        }
    )
    payload = json.loads(rpc["result"]["content"][0]["text"])
    assert payload["ok"] is True and payload["params"]["journal_style"] == "geog_acta"

    # 桌面端不可达时必须回落本地能力表，而不是抛 NameError
    monkeypatch.setattr(ms, "_resolve_desktop_url", lambda: "http://127.0.0.1:9")
    caps = ms._call_tool("terails_get_capabilities", {})
    assert caps["ok"] is True
    assert "journal_styles" in caps["cartography"]
    assert caps["engines"], "本地兜底应带出引擎探测结果"


def test_desktop_ensure_std_streams_fallback_on_permission_error(tmp_path, monkeypatch):
    import builtins
    import os
    import sys
    from terails import desktop

    monkeypatch.setattr(desktop, "STATE_DIR", tmp_path)
    real_open = builtins.open

    # 场景 1：desktop.log 被锁报 PermissionError -> 自动降级到 desktop_<pid>.log
    def open_lock_primary(path, *args, **kwargs):
        if str(path).endswith("desktop.log"):
            raise PermissionError("locked by defender")
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", open_lock_primary)
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    desktop._ensure_std_streams()
    try:
        assert sys.stdout is not None and sys.stderr is sys.stdout
        assert sys.stdout.name.endswith(f"desktop_{os.getpid()}.log")
    finally:
        if sys.stdout is not None:
            sys.stdout.close()

    # 场景 2：全部日志文件均不可写 -> 兜底降级到 os.devnull，绝不崩溃
    def open_lock_all_logs(path, *args, **kwargs):
        if str(path).endswith(".log"):
            raise PermissionError("all logs locked")
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", open_lock_all_logs)
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    desktop._ensure_std_streams()
    try:
        assert sys.stdout is not None and sys.stderr is sys.stdout
        assert sys.stdout.name == os.devnull
    finally:
        if sys.stdout is not None:
            sys.stdout.close()


def test_desktop_single_instance_focus_and_webview_retry(monkeypatch):
    import importlib
    from terails import desktop

    # 1. 复用已有实例且已有主窗口时直接前置并返回 0，不再弹开屏或导入 webview
    focused = []
    splash_called = []
    monkeypatch.setattr(desktop, "_ensure_std_streams", lambda: None)
    monkeypatch.setattr(desktop, "_resolve_port", lambda preferred=8766: (preferred, True))
    monkeypatch.setattr(desktop, "_focus_existing_window", lambda title="Terails": (focused.append(title) or True))
    monkeypatch.setattr(desktop, "start_splash", lambda: splash_called.append(True))
    assert desktop.main(["--port", "8766"]) == 0
    assert focused == ["Terails"]
    assert splash_called == []

    # 2. webview 首次加载被瞬时锁住抛出 RuntimeError 时，自动重试并成功
    attempts = {"n": 0}
    sentinel = object()

    def fake_import(name):
        assert name == "webview"
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise RuntimeError("Failed to resolve Python.Runtime.Loader.Initialize")
        return sentinel

    monkeypatch.setattr(importlib, "import_module", fake_import)
    assert desktop._import_webview_with_retry(retries=2, delay_s=0.01) is sentinel
    assert attempts["n"] == 2

    # 3. webview.start() 内部延迟加载 pythonnet 失败时，静默关开屏并降级浏览器，绝不抛未处理异常
    opened_urls = []
    closed = []

    class FakeSplash:
        def set_progress(self, *a, **k):
            pass

        def close_now(self):
            closed.append(True)

    class FakeWebview:
        def create_window(self, **kwargs):
            return object()

        def start(self, **kwargs):
            raise RuntimeError("Failed to resolve Python.Runtime.Loader.Initialize")

    import webbrowser

    monkeypatch.setattr(desktop, "_focus_existing_window", lambda title="Terails": False)
    monkeypatch.setattr(desktop, "_ensure_wake_bridge_running", lambda port=8788: None)
    monkeypatch.setattr(desktop, "enable_windows_dpi_awareness", lambda: None)
    monkeypatch.setattr(desktop, "start_splash", lambda: FakeSplash())
    monkeypatch.setattr(desktop, "_import_webview_with_retry", lambda **k: FakeWebview())
    monkeypatch.setattr(desktop, "_wait_for_port", lambda port, timeout=15.0: True)
    monkeypatch.setattr(webbrowser, "open", lambda u: (opened_urls.append(u) or True))
    assert desktop.main(["--port", "8766"]) == 0
    assert opened_urls == ["http://127.0.0.1:8766/"]
    assert closed


def test_preview_file_route_and_1x2_vector_faceting(tmp_path):
    """GIS 出图预览契约门禁：覆盖 /api/map/preview-file（200/双问号兼容/403拦截）、show_publication 补全与 1x2 矢量分面。"""
    import json as _json
    from urllib.parse import quote
    from fastapi.testclient import TestClient
    from PIL import Image
    from terails.server import app

    client = TestClient(app)

    # 1. 创建临时 PNG 并验证正常 200 与旧前端双问号 ?t= 兼容 200
    png_path = tmp_path / "测试专题图.png"
    Image.new("RGB", (64, 48), color=(30, 77, 107)).save(png_path)
    q = quote(str(png_path), safe="")

    r1 = client.get(f"/api/map/preview-file?path={q}")
    assert r1.status_code == 200
    assert "image/png" in r1.headers.get("content-type", "")

    r2 = client.get(f"/api/map/preview-file?path={q}?t=1796643798064")
    assert r2.status_code == 200
    assert "image/png" in r2.headers.get("content-type", "")

    # 2. 非图片后缀必须 403 拦截
    py_path = tmp_path / "secret.py"
    py_path.write_text("print('no')", encoding="utf-8")
    r3 = client.get(f"/api/map/preview-file?path={quote(str(py_path), safe='')}")
    assert r3.status_code == 403

    # 3. show_publication 传旧 /api/files/raw 或空 preview_url 时自动补全为 /api/map/preview-file
    r4 = client.post(
        "/api/control/dispatch",
        json={
            "action": "show_publication",
            "payload": {
                "title": "契约测试专题图",
                "preview_url": f"/api/files/raw?path={q}",
                "png_path": str(png_path),
            },
        },
    )
    assert r4.status_code == 200

    # 4. 1x2 双矢量面层（同路径不同 value_field）应正确走 1x2 分面渲染
    gj_path = tmp_path / "two_fields.geojson"
    gj = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {"v1": 80, "v2": 30},
                "geometry": {"type": "Polygon", "coordinates": [[[114.35, 30.52], [114.36, 30.52], [114.36, 30.53], [114.35, 30.53], [114.35, 30.52]]]},
            },
            {
                "type": "Feature",
                "properties": {"v1": 50, "v2": 60},
                "geometry": {"type": "Polygon", "coordinates": [[[114.36, 30.52], [114.37, 30.52], [114.37, 30.53], [114.36, 30.53], [114.36, 30.52]]]},
            },
        ],
    }
    gj_path.write_text(_json.dumps(gj), encoding="utf-8")
    r5 = client.post(
        "/api/map/render",
        json={
            "title": "矢量1x2契约验证",
            "layout_mode": "1x2",
            "graticule_mode": "none",
            "fast_preview": True,
            "layers": [
                {"path": str(gj_path), "label": "模型A", "value_field": "v1"},
                {"path": str(gj_path), "label": "模型B", "value_field": "v2"},
            ],
        },
    )
    assert r5.status_code == 200
    body = r5.json()
    assert body.get("ok") is True
    assert body.get("layout_mode") == "1x2"


def test_session_id_lease_isolation_and_honest_wake_mode(tmp_path):
    """防同 Agent 多对话互踩（session_id 租约隔离 + 心跳切换告警）与诚实 wake_mode 分流测试。"""
    from fastapi.testclient import TestClient
    from terails.server import app

    client = TestClient(app)
    ws = str(tmp_path)

    # 1. 心跳切换 session_id 应显式告警
    h1 = client.post("/api/collab/heartbeat", json={"workspace": ws, "agent_id": "antigravity", "name": "Antigravity", "session_id": "conv-A"})
    assert h1.status_code == 200 and not h1.json()["agent"].get("session_switched")
    h2 = client.post("/api/collab/heartbeat", json={"workspace": ws, "agent_id": "antigravity", "name": "Antigravity", "session_id": "conv-B"})
    assert h2.status_code == 200 and h2.json()["agent"].get("session_switched") is True
    assert h2.json()["agent"].get("previous_session_id") == "conv-A"

    # 2. 同 owner 不同 session_id 申请同一资源写租约必须冲突拦截
    l1 = client.post("/api/collab/lease/acquire", json={"workspace": ws, "resource": "terails/server.py", "owner": "Antigravity", "session_id": "conv-A"})
    assert l1.status_code == 200 and l1.json()["ok"] is True

    l2 = client.post("/api/collab/lease/acquire", json={"workspace": ws, "resource": "terails/server.py", "owner": "Antigravity", "session_id": "conv-B"})
    assert l2.status_code == 200 and l2.json()["ok"] is False
    assert l2.json().get("same_agent_session_conflict") is True

    # 3. 同一 session_id 可正常重入续租与释放；不同 session_id 禁止越权释放
    r_bad = client.post("/api/collab/lease/release", json={"workspace": ws, "resource": "terails/server.py", "owner": "Antigravity", "session_id": "conv-B"})
    assert r_bad.status_code == 200 and r_bad.json()["ok"] is False

    l1_re = client.post("/api/collab/lease/acquire", json={"workspace": ws, "resource": "terails/server.py", "owner": "Antigravity", "session_id": "conv-A"})
    assert l1_re.status_code == 200 and l1_re.json()["ok"] is True

    r_ok = client.post("/api/collab/lease/release", json={"workspace": ws, "resource": "terails/server.py", "owner": "Antigravity", "session_id": "conv-A"})
    assert r_ok.status_code == 200 and r_ok.json()["ok"] is True and r_ok.json()["released"] is True

    # 4. 无 WS、无 webhook 的桌面交互 Agent 唤醒应诚实返回 wake_mode="manual_copy"
    w = client.post("/api/collab/wake", json={"workspace": ws, "target_agent_id": "antigravity", "reason": "请接手检查", "task_id": "T-99"})
    assert w.status_code == 200
    wbody = w.json()
    assert wbody["ok"] is True
    assert wbody["wake_mode"] == "manual_copy"
    assert "T-99" in wbody["wake_prompt"]


