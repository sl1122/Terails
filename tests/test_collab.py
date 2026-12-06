from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from terails.core.collab import CollabStore
from terails.server import app

client = TestClient(app)


def _past_iso(seconds: int = 10) -> str:
    return (datetime.now(timezone.utc) - timedelta(seconds=seconds)).astimezone().isoformat(timespec="seconds")


def _make_worktree_layout(root: Path) -> tuple[Path, Path]:
    """手工造「主树 + linked worktree」布局，不依赖 git 可执行文件。

    主树：`<root>/main/.git/` 是目录，`worktrees/wt-a01/commondir` 写 `../..`；
    工作树：`<root>/wt-a01/.git` 是文件，内容 `gitdir: <主树>/.git/worktrees/wt-a01`。
    这正是 `git worktree add` 在磁盘上的真实形态。
    """
    main = root / "main"
    gitdir = main / ".git" / "worktrees" / "wt-a01"
    gitdir.mkdir(parents=True)
    (gitdir / "commondir").write_text("../..", encoding="utf-8")

    wt = root / "wt-a01"
    (wt / "terails").mkdir(parents=True)
    (wt / ".git").write_text(f"gitdir: {gitdir.as_posix()}\n", encoding="utf-8")
    return main, wt


def test_single_writer_lease(tmp_path: Path):
    store = CollabStore()
    ws = str(tmp_path)
    first = store.acquire_lease(ws, "04_成果数据/a.shp", "agent-a", ttl_s=300)
    assert first["ok"] is True

    second = store.acquire_lease(ws, "04_成果数据/a.shp", "agent-b", ttl_s=300)
    assert second["ok"] is False and second["conflict"] is True
    assert second["owner"] == "agent-a"

    denied = store.release_lease(ws, "04_成果数据/a.shp", "agent-b")
    assert denied["ok"] is False

    released = store.release_lease(ws, "04_成果数据/a.shp", "agent-a")
    assert released["ok"] is True
    assert store.acquire_lease(ws, "04_成果数据/a.shp", "agent-b", ttl_s=300)["ok"] is True


def test_expired_lease_is_purged(tmp_path: Path):
    store = CollabStore()
    ws = str(tmp_path)
    store.acquire_lease(ws, "a.tif", "agent-a", ttl_s=300)
    leases_path = tmp_path / ".collab" / "leases.json"
    data = json.loads(leases_path.read_text(encoding="utf-8"))
    data["leases"]["a.tif"]["expires_at"] = _past_iso(5)
    leases_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    snap = store.snapshot(ws)
    assert snap["leases"] == []
    assert snap["stats"]["conflicts_blocked"] == 0


def test_artifact_versioning(tmp_path: Path):
    store = CollabStore()
    ws = str(tmp_path)
    first = store.register_artifact(
        ws,
        {"path": "04_成果数据/b.shp", "kind": "vector", "qa_status": "pass", "sha256": "x"},
    )
    assert first["ok"] is True and first["artifact"]["version"] == 1
    assert first["artifact"]["qa_status"] == "PASS"

    second = store.register_artifact(ws, {"path": "04_成果数据/b.shp", "kind": "vector"})
    assert second["artifact"]["version"] == 2

    snap = store.snapshot(ws)
    assert len(snap["artifacts"]) == 1
    assert snap["artifacts"][0]["version"] == 2


def test_heartbeat_messages_and_escalation(tmp_path: Path):
    store = CollabStore()
    ws = str(tmp_path)
    store.heartbeat(ws, {"agent_id": "a1", "name": "侦察鸟", "role": "侦察鸟", "status": "running", "tokens": 120})
    snap = store.snapshot(ws)
    assert snap["stats"]["online_agents"] == 1
    assert snap["agents"][0]["name"] == "侦察鸟"

    store.add_message(ws, "先做只读盘点", role="user", agent_name="我", kind="note")
    esc = store.create_escalation(
        ws,
        {"raised_by": "侦察鸟", "topic": "坐标系是否统一到 49N", "options": [{"id": "A"}]},
    )
    assert esc["status"] == "pending"
    snap = store.snapshot(ws)
    assert len(snap["messages"]) == 2
    assert snap["decisions"][0]["topic"] == "坐标系是否统一到 49N"


def test_presence_filter_and_quota_offline(tmp_path: Path):
    store = CollabStore()
    ws = str(tmp_path)
    store.heartbeat(ws, {"agent_id": "trae", "name": "TraeCode", "presence_ttl_s": 600})
    store.heartbeat(ws, {"agent_id": "doubao", "name": "Doubao", "integrated": False})
    store.heartbeat(
        ws,
        {
            "agent_id": "workbuddy",
            "name": "WorkBuddy",
            "quota_status": "exhausted",
            "presence_ttl_s": 60,
        },
    )
    agents_path = tmp_path / ".collab" / "agents.json"
    data = json.loads(agents_path.read_text(encoding="utf-8"))
    data["agents"]["workbuddy"]["last_seen"] = _past_iso(120)
    agents_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    snap = store.snapshot(ws)
    names = [a["name"] for a in snap["agents"]]
    assert "Doubao" not in names
    assert "TraeCode" in names
    wb = next(a for a in snap["agents"] if a["name"] == "WorkBuddy")
    assert wb["online"] is False
    assert wb["offline_reason"] == "额度用尽"


def test_message_target_and_kind(tmp_path: Path):
    store = CollabStore()
    ws = str(tmp_path)
    rec = store.add_message(ws, "请复核面积字段", role="user", agent_name="我", kind="question", target="trae")
    assert rec["target"] == "trae"
    assert rec["kind"] == "question"


def test_task_claim_conflict_and_completion(tmp_path: Path):
    store = CollabStore()
    ws = str(tmp_path)
    store.heartbeat(ws, {"agent_id": "trae", "name": "TraeCode", "role": "协调 Agent"})
    store.heartbeat(ws, {"agent_id": "doubao", "name": "豆包", "role": "校核"})

    created = store.create_task(
        ws,
        {"goal": "重算建设用地面积", "scope": "04_成果数据/a.shp", "verify": "面积复算误差 <0.1%"},
    )
    assert created["ok"] is True
    task_id = created["task"]["task_id"]
    assert task_id == "T-01"

    claimed = store.claim_task(ws, task_id, "TraeCode", ttl_s=300)
    assert claimed["ok"] is True
    assert claimed["task"]["status"] == "running"
    assert claimed["task"]["claimed_by"] == "TraeCode"

    blocked = store.claim_task(ws, task_id, "豆包", ttl_s=300)
    assert blocked["ok"] is False and blocked["conflict"] is True
    assert blocked["owner"] == "TraeCode"

    assert store.complete_task(ws, task_id, "豆包", result="越权完成")["ok"] is False
    done = store.complete_task(ws, task_id, "TraeCode", result="面积字段已重算")
    assert done["ok"] is True and done["task"]["status"] == "done"

    snap = store.snapshot(ws)
    assert snap["tasks"][0]["status"] == "done"
    assert snap["stats"]["tasks_done"] == 1
    assert snap["leases"] == []


def test_task_capability_gate_and_scope_conflict(tmp_path: Path):
    store = CollabStore()
    ws = str(tmp_path)
    store.heartbeat(ws, {"agent_id": "workbuddy", "name": "WorkBuddy"})
    store.heartbeat(ws, {"agent_id": "antigravity", "name": "Antigravity", "integrated": False})
    store.heartbeat(ws, {"agent_id": "codex", "name": "Codex", "quota_status": "exhausted"})

    first = store.create_task(ws, {"goal": "切片 A", "scope": "subject2/河网.shp"})["task"]
    second = store.create_task(ws, {"goal": "切片 B", "scope": "subject2/河网.shp"})["task"]

    assert store.claim_task(ws, first["task_id"], "WorkBuddy", 300)["ok"] is True

    overlap = store.claim_task(ws, second["task_id"], "WorkBuddy", 300)
    assert overlap["ok"] is False and overlap["conflict"] is True
    assert overlap["task_id"] == first["task_id"]

    unknown = store.claim_task(ws, second["task_id"], "未注册 Agent", 300)
    assert unknown["ok"] is False and "未注册" in unknown["error"]

    not_integrated = store.claim_task(ws, second["task_id"], "Antigravity", 300)
    assert not_integrated["ok"] is False and "对接" in not_integrated["error"]

    exhausted = store.claim_task(ws, second["task_id"], "Codex", 300)
    assert exhausted["ok"] is False and "额度" in exhausted["error"]


def test_task_claim_expiry_returns_to_pool(tmp_path: Path):
    store = CollabStore()
    ws = str(tmp_path)
    store.heartbeat(ws, {"agent_id": "workbuddy", "name": "WorkBuddy"})
    store.heartbeat(ws, {"agent_id": "doubao", "name": "豆包"})

    task_id = store.create_task(ws, {"goal": "临时任务", "scope": "tmp/out.shp"})["task"]["task_id"]
    assert store.claim_task(ws, task_id, "WorkBuddy", ttl_s=300)["ok"] is True

    tasks_path = tmp_path / ".collab" / "tasks.json"
    data = json.loads(tasks_path.read_text(encoding="utf-8"))
    data["tasks"][task_id]["claim_expires_at"] = _past_iso(5)
    tasks_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    snap = store.snapshot(ws)
    task = next(item for item in snap["tasks"] if item["task_id"] == task_id)
    assert task["status"] == "pending"
    assert task["claimed_by"] == ""
    assert task["last_release_reason"]
    assert "WorkBuddy" in task["attempted_by"]
    assert any("认领超时" in m.get("content", "") for m in snap["messages"])

    again = store.claim_task(ws, task_id, "豆包", ttl_s=300)
    assert again["ok"] is True and again["task"]["claimed_by"] == "豆包"


def test_task_http_endpoints(tmp_path: Path):
    ws = str(tmp_path)
    r = client.post("/api/collab/heartbeat", json={"workspace": ws, "agent_id": "doubao", "name": "豆包"})
    assert r.status_code == 200

    r = client.post(
        "/api/collab/task",
        json={"workspace": ws, "goal": "复算面积", "scope": "a.shp", "verify": "误差 <0.1%"},
    )
    assert r.status_code == 200 and r.json()["ok"] is True
    task_id = r.json()["task"]["task_id"]

    r = client.post(
        "/api/collab/task/claim",
        json={"workspace": ws, "task_id": task_id, "owner": "豆包", "ttl_s": 120},
    )
    assert r.status_code == 200 and r.json()["ok"] is True

    r = client.post(
        "/api/collab/task/complete",
        json={"workspace": ws, "task_id": task_id, "owner": "豆包", "result": "完成"},
    )
    assert r.status_code == 200 and r.json()["task"]["status"] == "done"

    r = client.get("/api/collab/state", params={"workspace": ws})
    body = r.json()
    assert body["stats"]["tasks_done"] == 1
    assert body["tasks"][0]["task_id"] == task_id


def test_collab_http_endpoints(tmp_path: Path):
    ws = str(tmp_path)
    r = client.post(
        "/api/collab/heartbeat",
        json={"workspace": ws, "agent_id": "carto", "name": "制图鸟", "role": "执行鸟", "tokens": 88},
    )
    assert r.status_code == 200 and r.json()["ok"] is True

    r = client.post(
        "/api/collab/lease/acquire",
        json={"workspace": ws, "resource": "c.shp", "owner": "carto", "ttl_s": 120, "reason": "重算面积"},
    )
    assert r.status_code == 200 and r.json()["ok"] is True

    r = client.post(
        "/api/collab/lease/acquire",
        json={"workspace": ws, "resource": "c.shp", "owner": "other", "ttl_s": 120},
    )
    assert r.json()["ok"] is False and r.json()["conflict"] is True

    r = client.post(
        "/api/collab/artifact",
        json={"workspace": ws, "path": "c.shp", "kind": "vector", "qa_status": "PASS"},
    )
    assert r.status_code == 200 and r.json()["artifact"]["version"] == 1

    r = client.post(
        "/api/collab/message",
        json={"workspace": ws, "content": "开始执行", "role": "user", "agent_name": "我"},
    )
    assert r.status_code == 200 and r.json()["ok"] is True

    r = client.get("/api/collab/state", params={"workspace": ws})
    body = r.json()
    assert r.status_code == 200 and body["ok"] is True
    assert body["stats"]["online_agents"] == 1
    assert body["stats"]["active_leases"] == 1
    assert body["stats"]["artifacts"] == 1


# ---------- 方案 A：worktree 目录归一 + 写意图由任务派生 ----------


def test_base_dir_shares_state_across_worktrees(tmp_path: Path):
    """主树与 linked worktree 必须落到同一份 `.collab/`，否则各写一份 tasks.json。"""
    main, wt = _make_worktree_layout(tmp_path)
    store = CollabStore()
    expected = (main / ".collab").resolve()

    assert store._base_dir(str(main)).resolve() == expected
    assert store._base_dir(str(main / "terails")).resolve() == expected, "主树子目录"
    assert store._base_dir(str(wt)).resolve() == expected, "linked worktree 根"
    assert store._base_dir(str(wt / "terails")).resolve() == expected, "worktree 子目录"

    # 在工作树里发心跳，主树侧读到的必须是同一个 Agent
    store.heartbeat(str(wt), {"agent_id": "a01", "name": "A-01"})
    assert [a["agent_id"] for a in store.snapshot(str(main))["agents"]] == ["a01"]
    assert (main / ".collab" / "agents.json").exists()
    assert not (wt / ".collab").exists(), "工作树内不应再长出第二份 .collab"


def test_base_dir_keeps_plain_directory_behavior(tmp_path: Path):
    """非 Git 目录保持原行为，落在 `<workspace>/.collab`（测试与纯数据目录靠这条）。"""
    plain = tmp_path / "data"
    plain.mkdir()
    store = CollabStore()
    assert store._base_dir(str(plain)).resolve() == (plain / ".collab").resolve()


def test_write_intent_derived_from_running_task(tmp_path: Path):
    """认领即生效写意图：只写任务自身，不再产出第二份租约。"""
    store = CollabStore()
    ws = str(tmp_path)
    store.heartbeat(ws, {"agent_id": "trae", "name": "TraeCode", "role": "协调 Agent"})

    task = store.create_task(ws, {"goal": "重做协作抽屉", "scope": "./terails/web/", "verify": "无横向溢出"})["task"]
    assert store.claim_task(ws, task["task_id"], "TraeCode", ttl_s=600)["ok"] is True

    snap = store.snapshot(ws)
    assert snap["stats"]["running_tasks"] == 1
    assert len(snap["write_intents"]) == 1
    intent = snap["write_intents"][0]
    assert intent["task_id"] == task["task_id"]
    assert intent["owner"] == "TraeCode"
    assert intent["scope_norm"] == ["terails/web"], "`./` 与尾斜杠要归一掉"
    assert intent["remaining_s"] > 0 and intent["ttl_s"] >= 590
    assert snap["leases"] == [] and snap["stats"]["active_leases"] == 0
    assert snap["stats"]["active_writers"] == 1
    assert snap["agents"][0]["has_write_intent"] is True


def test_write_intent_precheck_normalizes_paths(tmp_path: Path):
    """预检要认 `./`、`\\`、大小写与目录前缀重叠，任务完成即放行。"""
    store = CollabStore()
    ws = str(tmp_path)
    store.heartbeat(ws, {"agent_id": "wb", "name": "WorkBuddy"})
    tid = store.create_task(ws, {"goal": "改前端", "scope": "terails/web/"})["task"]["task_id"]
    assert store.claim_task(ws, tid, "WorkBuddy", ttl_s=600)["ok"] is True

    for probe in ("terails/web/app.js", "TERAILS\\WEB\\app.js", "./terails/web/styles.css", "terails\\web"):
        res = store.check_write_intents(ws, [probe])
        assert res["blocked"] is True, probe
        assert res["conflicts"][0]["kind"] == "task"
        assert res["conflicts"][0]["task_id"] == tid
        assert res["conflicts"][0]["owner"] == "WorkBuddy"

    assert store.check_write_intents(ws, ["terails/core/collab.py"])["blocked"] is False
    assert store.check_write_intents(ws, [])["blocked"] is False

    # 老接口向后兼容：单资源查询也要看得见任务占用
    held = store.check_lease(ws, "terails/web/app.js")
    assert held["held"] is True and held["kind"] == "task" and held["task_id"] == tid

    # 换成反斜杠 + 全大写的 scope 去抢同一目录，必须被拦
    second = store.create_task(ws, {"goal": "改样式", "scope": "TERAILS\\WEB\\STYLES.CSS"})["task"]
    blocked = store.claim_task(ws, second["task_id"], "WorkBuddy", 600)
    assert blocked["ok"] is False and blocked["conflict"] is True
    assert blocked["task_id"] == tid

    assert store.complete_task(ws, tid, "WorkBuddy", result="完成")["ok"] is True
    assert store.check_write_intents(ws, ["terails/web/app.js"])["blocked"] is False
    assert store.snapshot(ws)["write_intents"] == []


def test_write_intent_check_endpoint(tmp_path: Path):
    ws = str(tmp_path)
    client.post("/api/collab/heartbeat", json={"workspace": ws, "agent_id": "wb", "name": "WorkBuddy"})
    tid = client.post(
        "/api/collab/task", json={"workspace": ws, "goal": "改前端", "scope": "terails/web/"}
    ).json()["task"]["task_id"]
    client.post(
        "/api/collab/task/claim", json={"workspace": ws, "task_id": tid, "owner": "WorkBuddy", "ttl_s": 300}
    )

    r = client.get(
        "/api/collab/write-intents/check",
        params=[("workspace", ws), ("files", "terails/web/app.js"), ("files", "terails/web/styles.css")],
    )
    body = r.json()
    assert r.status_code == 200 and body["ok"] is True
    assert body["blocked"] is True and body["conflicts"][0]["task_id"] == tid

    r = client.get("/api/collab/write-intents/check", params={"workspace": ws, "files": "terails/core/x.py"})
    assert r.json()["blocked"] is False


def test_collab_message_sender_normalization_and_inbox_bridge(tmp_path: Path):
    """Agent 传 sender/agent_id 别名不得冒充「我」；用户群聊自动入队 agent-bridge/inbox；支持 since_id 增量拉取。"""
    ws = str(tmp_path)
    # 1) 仅传 sender（未传 role / agent_name）必须归一为 role=agent, agent_name=TraeCode
    r1 = client.post(
        "/api/collab/message",
        json={"workspace": ws, "sender": "TraeCode", "content": "TraeCode 已接入协作总线"},
    )
    assert r1.status_code == 200
    m1 = r1.json()["message"]
    assert m1["role"] == "agent" and m1["agent_name"] == "TraeCode"
    assert r1.json()["enqueued_inbox"] is False

    # 2) 用户发送群聊必须保留 role=user 且同步入队 agent-bridge/inbox
    r2 = client.post(
        "/api/collab/message",
        json={"workspace": ws, "role": "user", "agent_name": "我", "target": "all", "content": "以后antigravity为总线"},
    )
    assert r2.status_code == 200
    m2 = r2.json()["message"]
    assert m2["role"] == "user" and m2["agent_name"] == "我"
    assert r2.json()["enqueued_inbox"] is True

    inbox = client.get("/api/agent-bridge/inbox", params={"only_pending": True, "mark_read": True}).json()
    assert any("以后antigravity为总线" in (item.get("text") or "") for item in inbox["messages"])

    # 3) GET /api/collab/messages 支持 since_id 增量拉取
    r_inc = client.get("/api/collab/messages", params={"workspace": ws, "since_id": m1["id"]})
    assert r_inc.status_code == 200
    inc_ids = [m["id"] for m in r_inc.json()["messages"]]
    assert inc_ids == [m2["id"]]


def test_collab_message_ws_realtime_broadcast(tmp_path: Path):
    """在线长连接 Agent 应实时收到用户发往 @all 或 @自己的群聊消息。"""
    ws = str(tmp_path)
    with client.websocket_connect(f"/ws/agent/antigravity?workspace={ws}&name=Antigravity") as sock:
        sock.send_text("ping")
        assert sock.receive_text() == "pong"
        r = client.post(
            "/api/collab/message",
            json={"workspace": ws, "role": "user", "agent_name": "我", "target": "all", "content": "全员集结"},
        )
        assert r.status_code == 200
        assert r.json()["ws_delivered"] >= 1
        pushed = sock.receive_json()
        assert pushed["type"] == "collab_message"
        assert pushed["message"]["content"] == "全员集结"
        assert pushed["message"]["role"] == "user"


# ---------- T-01：互检提案池、三级唤醒、active_tasks ----------


def test_findings_cluster_depends_on_inflight_and_resolve(tmp_path: Path):
    """同文件提案聚成一个任务；与在途任务 scope 重叠时自动挂 depends_on。"""
    store = CollabStore()
    ws = str(tmp_path)
    store.heartbeat(ws, {"agent_id": "wb", "name": "WorkBuddy"})
    running = store.create_task(ws, {"goal": "改前端", "scope": "terails/web/"})["task"]
    assert store.claim_task(ws, running["task_id"], "WorkBuddy", ttl_s=600)["ok"] is True

    store.create_finding(ws, {"title": "按钮缺 aria-label", "file": "./terails/web/app.js", "raised_by": "豆包"})
    store.create_finding(ws, {"title": "样式横向溢出", "file": "TERAILS\\WEB\\APP.JS"})
    store.create_finding(ws, {"title": "心跳字段被重置", "file": "terails/core/collab.py"})

    res = store.dispatch_findings(ws)
    assert res["ok"] is True and res["count"] == 2, res
    web = next(item for item in res["dispatched"] if item["file"].endswith("app.js"))
    core = next(item for item in res["dispatched"] if item["file"].endswith("collab.py"))
    assert web["finding_ids"] == ["F-01", "F-02"]
    assert web["depends_on"] == [running["task_id"]], "同文件在途任务必须串行"
    assert core["depends_on"] == []

    assert len(store.list_findings(ws, status="dispatched")) == 3
    resolved = store.resolve_finding(ws, "F-01", {"resolution": "已补 aria-label", "resolved_by": "WorkBuddy"})
    assert resolved["ok"] is True and resolved["finding"]["status"] == "resolved"
    assert store.resolve_finding(ws, "F-99")["ok"] is False


def test_findings_dispatch_serializes_same_batch_overlap(tmp_path: Path):
    """同批派单里目录与前缀文件互相重叠时，后建任务也要挂 depends_on。"""
    store = CollabStore()
    ws = str(tmp_path)
    store.create_finding(ws, {"title": "目录级问题", "file": "terails/web"})
    store.create_finding(ws, {"title": "单文件问题", "file": "terails/web/app.js"})

    res = store.dispatch_findings(ws)
    assert res["count"] == 2, res
    by_file = {item["file"]: item for item in res["dispatched"]}
    assert "terails/web" in by_file and "terails/web/app.js" in by_file
    assert by_file["terails/web"]["depends_on"] == []
    assert by_file["terails/web/app.js"]["depends_on"] == [by_file["terails/web"]["task_id"]]


def test_findings_http_endpoints(tmp_path: Path):
    ws = str(tmp_path)
    r = client.post(
        "/api/collab/finding",
        json={"workspace": ws, "title": "重复图例", "file": "terails/web/app.js", "raised_by": "豆包"},
    )
    assert r.status_code == 200 and r.json()["ok"] is True
    fid = r.json()["finding"]["finding_id"]

    r = client.get("/api/collab/findings", params={"workspace": ws, "status": "open"})
    assert r.status_code == 200 and r.json()["count"] == 1

    r = client.post("/api/collab/findings/dispatch", json={"workspace": ws})
    body = r.json()
    assert r.status_code == 200 and body["ok"] is True and body["count"] == 1
    tid = body["dispatched"][0]["task_id"]
    assert body["dispatched"][0]["depends_on"] == []

    tasks = client.get("/api/collab/state", params={"workspace": ws}).json()["tasks"]
    assert any(task["task_id"] == tid for task in tasks)

    r = client.post(
        f"/api/collab/finding/{fid}/resolve",
        json={"workspace": ws, "resolution": "已去重", "resolved_by": "豆包"},
    )
    assert r.status_code == 200 and r.json()["finding"]["status"] == "resolved"


def test_snapshot_agent_active_tasks(tmp_path: Path):
    store = CollabStore()
    ws = str(tmp_path)
    store.heartbeat(ws, {"agent_id": "trae", "name": "TraeCode"})
    tid = store.create_task(ws, {"goal": "实现 findings", "scope": "terails/core/collab.py"})["task"]["task_id"]
    assert store.claim_task(ws, tid, "TraeCode", ttl_s=600)["ok"] is True

    agent = next(item for item in store.snapshot(ws)["agents"] if item["agent_id"] == "trae")
    assert agent["active_tasks"] == [
        {"task_id": tid, "goal": "实现 findings", "scope": ["terails/core/collab.py"]}
    ]

    assert store.complete_task(ws, tid, "TraeCode", result="完成")["ok"] is True
    agent = next(item for item in store.snapshot(ws)["agents"] if item["agent_id"] == "trae")
    assert agent["active_tasks"] == []


def test_wake_ws_delivery_and_inbox_fallback(tmp_path: Path):
    ws = str(tmp_path)
    with client.websocket_connect(f"/ws/agent/workbuddy?workspace={ws}&name=WorkBuddy") as sock:
        sock.send_text("ping")
        assert sock.receive_text() == "pong"
        r = client.post(
            "/api/collab/wake",
            json={
                "workspace": ws,
                "target_agent_id": "workbuddy",
                "reason": "接力 T-02 抽屉改造",
                "task_id": "T-02",
            },
        )
        body = r.json()
        assert r.status_code == 200 and body["ok"] is True
        assert body["ws_delivered"] >= 1 and body["enqueued_inbox"] is True
        assert "接力 T-02 抽屉改造" in body["wake_prompt"] and "T-02" in body["wake_prompt"]
        pushed = sock.receive_json()
        assert pushed["type"] == "wake" and pushed["task_id"] == "T-02"

    inbox = client.get("/api/agent-bridge/inbox", params={"only_pending": True, "mark_read": True}).json()
    assert any("接力 T-02 抽屉改造" in (item.get("text") or "") for item in inbox["messages"])

    msgs = client.get("/api/collab/messages", params={"workspace": ws, "target": "workbuddy"}).json()
    assert any(m["kind"] == "wake" and "接力 T-02" in m["content"] for m in msgs["messages"])

    ghost = client.post(
        "/api/collab/wake",
        json={"workspace": ws, "target_agent_id": "ghost", "reason": "无人应答复测"},
    ).json()
    assert ghost["ws_delivered"] == 0 and ghost["webhook_ok"] is False
    assert ghost["enqueued_inbox"] is True
