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
