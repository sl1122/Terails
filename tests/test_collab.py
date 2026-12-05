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
