from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from terails.core.collab import CollabStore
from terails.server import app

client = TestClient(app)


def _past_iso(seconds: int = 3600) -> str:
    return (datetime.now(timezone.utc) - timedelta(seconds=seconds)).astimezone().isoformat(timespec="seconds")


def _set_last_seen(ws: str, agent_id: str, value: str) -> None:
    path = Path(ws) / ".collab" / "agents.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["agents"][agent_id]["last_seen"] = value
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def _agent(snap: dict, name: str) -> dict:
    return next(item for item in snap["agents"] if item["name"] == name)


def test_lease_write_touches_last_seen(tmp_path: Path):
    store = CollabStore()
    ws = str(tmp_path)
    store.heartbeat(ws, {"agent_id": "trae", "name": "TraeCode", "presence_ttl_s": 600})
    _set_last_seen(ws, "trae", _past_iso(1200))

    assert store.snapshot(ws)["agents"][0]["presence"] == "offline"
    assert store.acquire_lease(ws, "terails/web/app.js", "TraeCode", 900)["ok"] is True

    snap = store.snapshot(ws)
    agent = _agent(snap, "TraeCode")
    assert agent["presence"] == "online"
    assert agent["seconds_since_seen"] < 5

    _set_last_seen(ws, "trae", _past_iso(1200))
    assert store.renew_lease(ws, "terails/web/app.js", "TraeCode")["ok"] is True
    assert _agent(store.snapshot(ws), "TraeCode")["presence"] == "online"


def test_artifact_and_message_touch_last_seen(tmp_path: Path):
    store = CollabStore()
    ws = str(tmp_path)
    store.heartbeat(ws, {"agent_id": "workbuddy", "name": "WorkBuddy", "presence_ttl_s": 600})

    _set_last_seen(ws, "workbuddy", _past_iso(1200))
    store.register_artifact(
        ws,
        {"path": "04_成果数据/测试.shp", "kind": "vector", "produced_by": "WorkBuddy", "qa_status": "PASS"},
    )
    assert _agent(store.snapshot(ws), "WorkBuddy")["presence"] == "online"

    _set_last_seen(ws, "workbuddy", _past_iso(1200))
    store.add_message(ws, "进度 50%", role="agent", agent_name="WorkBuddy", kind="progress")
    assert _agent(store.snapshot(ws), "WorkBuddy")["presence"] == "online"

    _set_last_seen(ws, "workbuddy", _past_iso(1200))
    store.add_message(ws, "用户消息不应替 Agent 续命", role="user", agent_name="我", kind="note")
    assert _agent(store.snapshot(ws), "WorkBuddy")["presence"] == "offline"


def test_three_presence_states(tmp_path: Path):
    store = CollabStore()
    ws = str(tmp_path)
    store.heartbeat(ws, {"agent_id": "online", "name": "Online", "presence_ttl_s": 600})
    store.heartbeat(ws, {"agent_id": "stale", "name": "Stale", "presence_ttl_s": 600})
    store.heartbeat(ws, {"agent_id": "offline", "name": "Offline", "presence_ttl_s": 600})

    assert store.acquire_lease(ws, "terails/web/app.js", "Stale", 1800)["ok"] is True
    _set_last_seen(ws, "stale", _past_iso(1200))
    _set_last_seen(ws, "offline", _past_iso(2400))

    snap = store.snapshot(ws)
    assert _agent(snap, "Online")["presence"] == "online"
    stale = _agent(snap, "Stale")
    assert stale["presence"] == "stale"
    assert stale["presence_label"] == "挂起"
    assert stale["offline_reason"] == ""
    assert _agent(snap, "Offline")["presence"] == "offline"
    assert snap["stats"]["online_agents"] == 1
    assert snap["stats"]["stale_agents"] == 1
    assert snap["stats"]["web_writers"] == 1


def test_last_seen_within_ttl_is_not_stale(tmp_path: Path):
    store = CollabStore()
    ws = str(tmp_path)
    store.heartbeat(ws, {"agent_id": "doubao", "name": "豆包", "presence_ttl_s": 600})
    _set_last_seen(ws, "doubao", _past_iso(300))
    snap = store.snapshot(ws)
    assert _agent(snap, "豆包")["presence"] == "online"


def test_quota_exhausted_is_offline_with_reason(tmp_path: Path):
    store = CollabStore()
    ws = str(tmp_path)
    store.heartbeat(
        ws,
        {"agent_id": "codex", "name": "Codex", "presence_ttl_s": 600, "quota_status": "exhausted"},
    )
    snap = store.snapshot(ws)
    agent = _agent(snap, "Codex")
    assert agent["presence"] == "offline"
    assert agent["offline_reason"] == "额度用尽"


def test_lease_check_http(tmp_path: Path):
    ws = str(tmp_path)
    assert client.post("/api/collab/heartbeat", json={"workspace": ws, "agent_id": "trae", "name": "TraeCode"}).status_code == 200
    assert (
        client.post(
            "/api/collab/lease/acquire",
            json={"workspace": ws, "resource": "terails/web/app.js", "owner": "TraeCode", "ttl_s": 600},
        ).json()["ok"]
        is True
    )
    body = client.post(
        "/api/collab/lease/check",
        json={"workspace": ws, "resource": "terails/web/app.js"},
    ).json()
    assert body["held"] is True and body["owner"] == "TraeCode" and body["remaining_s"] > 0

    free = client.post(
        "/api/collab/lease/check",
        json={"workspace": ws, "resource": "terails/web/styles.css"},
    ).json()
    assert free["held"] is False


def test_heartbeat_without_optional_fields_preserves_previous(tmp_path: Path):
    store = CollabStore()
    ws = str(tmp_path)
    store.heartbeat(
        ws,
        {
            "agent_id": "preserve",
            "name": "Preserve",
            "presence_ttl_s": 1800,
            "status": "running",
            "task": "T-UI",
            "tokens": 123,
            "integrated": False,
            "quota_status": "ok",
        },
    )

    rec = store.heartbeat(ws, {"agent_id": "preserve"})
    assert rec["presence_ttl_s"] == 1800
    assert rec["status"] == "running"
    assert rec["task"] == "T-UI"
    assert rec["tokens"] == 123
    assert rec["integrated"] is False
    assert rec["quota_status"] == "ok"


def test_heartbeat_http_without_ttl_preserves_previous(tmp_path: Path):
    ws = str(tmp_path)
    first = client.post(
        "/api/collab/heartbeat",
        json={
            "workspace": ws,
            "agent_id": "http",
            "name": "HTTP",
            "presence_ttl_s": 1800,
            "status": "running",
        },
    )
    assert first.status_code == 200
    second = client.post(
        "/api/collab/heartbeat",
        json={"workspace": ws, "agent_id": "http"},
    )
    assert second.status_code == 200
    assert second.json()["agent"]["presence_ttl_s"] == 1800
    assert second.json()["agent"]["status"] == "running"


def test_ws_memory_disconnect_is_immediately_offline(tmp_path: Path):
    store = CollabStore()
    ws = str(tmp_path)
    store.heartbeat(ws, {"agent_id": "wsagent", "name": "WS", "presence_ttl_s": 600})
    assert store.set_ws_presence(ws, "wsagent", True)["ok"] is True
    _set_last_seen(ws, "wsagent", _past_iso(1200))

    snap = store.snapshot(ws)
    agent = _agent(snap, "WS")
    assert agent["presence"] == "online"
    assert agent["ws_online"] is True

    store.set_ws_presence(ws, "wsagent", False)
    snap = store.snapshot(ws)
    agent = _agent(snap, "WS")
    assert agent["presence"] == "offline"
    assert agent["offline_reason"] == "长连接已断开"
    assert agent["ws_online"] is False
    assert agent["ws_dropped"] is True

    # WS 断开后改走 HTTP 心跳：视为回退轮询模式，重新按 TTL 判定
    store.heartbeat(ws, {"agent_id": "wsagent"})
    snap = store.snapshot(ws)
    agent = _agent(snap, "WS")
    assert agent["presence"] == "online"
    assert agent["ws_dropped"] is False


def test_active_writers_counts_all_leases(tmp_path: Path):
    store = CollabStore()
    ws = str(tmp_path)
    store.heartbeat(ws, {"agent_id": "trae", "name": "TraeCode"})
    assert store.acquire_lease(ws, "docs/notes.md", "TraeCode", 600)["ok"] is True

    snap = store.snapshot(ws)
    assert snap["stats"]["active_writers"] == 1
    assert snap["stats"]["web_writers"] == 0
