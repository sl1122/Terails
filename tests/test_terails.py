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
    assert c.post("/api/session/save", json={"workspace": ws_a, "active_order": [str(real_f)]}).status_code == 200
    r_ld = c.get("/api/session/load", params={"workspace": ws_b})
    assert r_ld.status_code == 200 and r_ld.json()["found"] is True
    assert r_ld.json()["session"]["active_order"] == [str(real_f)]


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


def test_custom_declarative_journal_style_and_lru_prune(tmp_path: Path) -> None:
    """验证声明式 ~/.terails/styles/*.json 热注册与缓存 LRU 清理逻辑。"""
    from terails.server import _prune_dir_lru

    c = TestClient(app)
    r_reg = c.post(
        "/api/map/styles/register",
        json={
            "id": "acta_ecologica",
            "name": "《生态学报》双栏极简",
            "bg": "#FFFFFF",
            "ink": "#14532D",
            "double_frame": True,
        },
    )
    assert r_reg.status_code == 200
    assert Path(r_reg.json()["file_path"]).exists()

    cat = c.get("/api/map/catalog").json()
    assert any(s["id"] == "acta_ecologica" for s in cat["journal_styles"])

    cache_d = tmp_path / "cache"
    cache_d.mkdir()
    for i in range(6):
        (cache_d / f"f{i}.png").write_bytes(b"x" * 1024)
    removed = _prune_dir_lru(cache_d, max_files=3, max_mb=10.0)
    assert removed == 3
    assert len(list(cache_d.glob("*.png"))) == 3








