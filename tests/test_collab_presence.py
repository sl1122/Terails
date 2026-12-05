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


def test_heartbeat_without_fields_keeps_previous(tmp_path: Path):
    """只报活的心跳不能把 status / quota / ttl / tokens / task / integrated 清成默认值。

    旧实现每次都从空载荷重建记录：status 被重置成 idle、presence_ttl_s 回到 600、
    tokens 归零，于是“在办”的 Agent 看起来一直在待命。
    """
    store = CollabStore()
    ws = str(tmp_path)
    store.heartbeat(
        ws,
        {
            "agent_id": "trae",
            "name": "TraeCode",
            "presence_ttl_s": 1800,
            "heartbeat_interval_s": 30,
            "status": "running",
            "task": "T-02",
            "tokens": 1234,
            "quota_status": "low",
            "integrated": True,
            "role": "协调 Agent",
        },
    )

    rec = store.heartbeat(ws, {"agent_id": "trae"})
    assert rec["presence_ttl_s"] == 1800
    assert rec["heartbeat_interval_s"] == 30
    assert rec["status"] == "running"
    assert rec["task"] == "T-02"
    assert rec["tokens"] == 1234
    assert rec["quota_status"] == "low"
    assert rec["integrated"] is True
    assert rec["role"] == "协调 Agent"
    assert rec["name"] == "TraeCode"

    # 显式传值仍然生效（不是把字段冻住）
    rec = store.heartbeat(ws, {"agent_id": "trae", "status": "idle", "tokens": 0, "presence_ttl_s": 900})
    assert rec["status"] == "idle" and rec["tokens"] == 0 and rec["presence_ttl_s"] == 900


def test_http_heartbeat_keeps_previous_ttl(tmp_path: Path):
    """HTTP 侧同样：模型默认值不能顶掉上次的 TTL。"""
    ws = str(tmp_path)
    first = client.post(
        "/api/collab/heartbeat",
        json={"workspace": ws, "agent_id": "wb", "name": "WorkBuddy", "presence_ttl_s": 1800, "status": "running"},
    ).json()["agent"]
    assert first["presence_ttl_s"] == 1800 and first["status"] == "running"

    second = client.post("/api/collab/heartbeat", json={"workspace": ws, "agent_id": "wb"}).json()["agent"]
    assert second["presence_ttl_s"] == 1800
    assert second["status"] == "running"
    assert second["name"] == "WorkBuddy"


def test_ws_disconnect_goes_offline_immediately(tmp_path: Path):
    """长连接断开要立刻离线，不能等 TTL；改走 HTTP 心跳再回落到 TTL 判定。"""
    store = CollabStore()
    ws = str(tmp_path)
    store.heartbeat(ws, {"agent_id": "trae", "name": "TraeCode", "presence_ttl_s": 1800})
    assert store.snapshot(ws)["agents"][0]["presence"] == "online"

    assert store.set_ws_presence(ws, "trae", True)["ok"] is True
    online = store.snapshot(ws)["agents"][0]
    assert online["presence"] == "online" and online["ws_online"] is True
    assert "ws_connected" not in online, "在场状态不该再落盘到 agents.json"

    assert store.set_ws_presence(ws, "trae", False)["ok"] is True
    dropped = store.snapshot(ws)["agents"][0]
    assert dropped["presence"] == "offline"
    assert dropped["offline_reason"] == "长连接已断开"
    assert dropped["ws_dropped"] is True and dropped["ws_online"] is False

    # HTTP 心跳显式回退到轮询：断开标记清掉，TTL 内重新算在线
    store.heartbeat(ws, {"agent_id": "trae"})
    back = store.snapshot(ws)["agents"][0]
    assert back["presence"] == "online" and back["ws_dropped"] is False


def test_active_writers_counts_non_web_leases(tmp_path: Path):
    """在写人数统计所有目录的租约，不再只看 terails/web/。"""
    store = CollabStore()
    ws = str(tmp_path)
    store.heartbeat(ws, {"agent_id": "trae", "name": "TraeCode"})
    assert store.acquire_lease(ws, "docs/agents/A-02.md", "TraeCode", 900)["ok"] is True
    assert store.acquire_lease(ws, "terails/web/app.js", "WorkBuddy", 900)["ok"] is True

    stats = store.snapshot(ws)["stats"]
    assert stats["active_writers"] == 2
    # 老口径只数前端，保留但不再是摘要依据
    assert stats["web_writers"] == 1
