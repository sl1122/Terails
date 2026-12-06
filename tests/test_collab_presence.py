from __future__ import annotations

import json
import os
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


# ---------- 多工作树 / 默认 TTL / 重启残留 ----------


def _make_worktree(tmp_path: Path) -> tuple[Path, Path]:
    """造一个「主仓库 + linked worktree」的目录结构，不依赖 git 可执行文件。

    git 在 linked worktree 里的做法就是：主树 `.git/` 是目录，工作树的 `.git` 是文本
    文件（`gitdir: ...`），被指向的目录里有 `commondir` 指回主 `.git`。
    """
    main = tmp_path / "mainrepo"
    main.mkdir()
    (main / ".git").mkdir()
    admin = main / ".git" / "worktrees" / "wt-A01"
    admin.mkdir(parents=True)
    (admin / "commondir").write_text("../..", encoding="utf-8")
    wtree = tmp_path / "wt-A01"
    wtree.mkdir()
    (wtree / ".git").write_text(f"gitdir: {admin}", encoding="utf-8")
    return main, wtree


def test_worktree_shares_one_collab_dir(tmp_path: Path):
    """主树、子目录、linked worktree 三处必须落到同一个 `.collab`。"""
    main, wtree = _make_worktree(tmp_path)
    store = CollabStore()

    assert store._base_dir(str(main)) == main / ".collab"
    assert store._base_dir(str(main / "terails" / "web")) == main / ".collab"
    assert store._base_dir(str(wtree)) == main / ".collab"
    assert store._base_dir(str(wtree / "terails" / "core")) == main / ".collab"

    # 在工作树里报心跳，主树查状态必须看得见
    store.heartbeat(str(wtree / "terails"), {"agent_id": "wt-bird", "name": "工作树鸟"})
    snap = store.snapshot(str(main))
    assert [a["agent_id"] for a in snap["agents"]] == ["wt-bird"]
    assert Path(snap["collab_dir"]) == main / ".collab"
    assert Path(snap["workspace_resolved"]) == main


def test_ws_key_normalizes_across_worktree(tmp_path: Path):
    """同一 Agent 在主树连 WS、在工作树查 state，键必须相同，否则「连着却显示离线」。"""
    main, wtree = _make_worktree(tmp_path)
    store = CollabStore()
    store.heartbeat(str(main), {"agent_id": "bridge", "name": "Bridge"})

    assert store._ws_key(str(main), "bridge") == store._ws_key(str(wtree), "bridge")

    store.set_ws_presence(str(wtree), "bridge", True)
    assert store.snapshot(str(main))["agents"][0]["ws_online"] is True

    # 从另一侧断开也要落到同一条记录上
    store.set_ws_presence(str(main), "bridge", False)
    dropped = store.snapshot(str(wtree))["agents"][0]
    assert dropped["presence"] == "offline"
    assert dropped["offline_reason"] == "长连接已断开"


def test_default_presence_ttl_is_300_with_capped_judgement(tmp_path: Path):
    """默认 TTL 收敛到 300；客户端报 3600 时记录照存但判定按 900 封顶。"""
    store = CollabStore()
    ws = str(tmp_path)

    fresh = store.heartbeat(ws, {"agent_id": "fresh", "name": "Fresh"})
    assert fresh["presence_ttl_s"] == 300

    legacy = store.heartbeat(ws, {"agent_id": "legacy", "name": "Legacy", "presence_ttl_s": 3600})
    assert legacy["presence_ttl_s"] == 3600

    _set_last_seen(ws, "fresh", _past_iso(400))
    _set_last_seen(ws, "legacy", _past_iso(1000))

    snap = store.snapshot(ws)
    expired = _agent(snap, "Fresh")
    assert expired["presence"] == "offline" and expired["offline_reason"] == "心跳超时"
    assert expired["presence_ttl_effective_s"] == 300

    capped = _agent(snap, "Legacy")
    assert capped["presence"] == "offline", "报 3600 也不能真的在线一小时"
    assert capped["presence_ttl_s"] == 3600
    assert capped["presence_ttl_effective_s"] == 900


def test_ws_online_cleared_on_restart(tmp_path: Path):
    """长连接在场只存内存：进程重启后不得残留成「永远在线 / 永远已断开」。"""
    ws = str(tmp_path)
    first = CollabStore()
    first.heartbeat(ws, {"agent_id": "trae", "name": "TraeCode"})
    first.set_ws_presence(ws, "trae", True)
    assert first.snapshot(ws)["agents"][0]["ws_online"] is True

    # 模拟重启：新 Store 的内存集合是空的，只剩磁盘上的 last_seen
    second = CollabStore()
    agent = second.snapshot(ws)["agents"][0]
    assert agent["ws_online"] is False
    assert agent["ws_dropped"] is False
    assert agent["presence"] == "online", "仍在 TTL 内，应按时间戳判在线"
    raw = json.loads((Path(ws) / ".collab" / "agents.json").read_text(encoding="utf-8"))
    assert "ws_connected" not in raw["agents"]["trae"], "在场状态不该落盘"

    # 断开后再重启：也不能一直挂着「长连接已断开」
    second.set_ws_presence(ws, "trae", False)
    assert second.snapshot(ws)["agents"][0]["offline_reason"] == "长连接已断开"
    third = CollabStore()
    assert third.snapshot(ws)["agents"][0]["offline_reason"] == ""


def test_stale_needs_task_or_lease_after_ttl(tmp_path: Path):
    """超时后仍有进行中任务 = 挂起（不是离线），任务结束才变离线。"""
    store = CollabStore()
    ws = str(tmp_path)
    store.heartbeat(ws, {"agent_id": "worker", "name": "Worker"})
    task = store.create_task(ws, {"goal": "改前端", "scope": ["terails/web/"]})
    tid = task["task"]["task_id"] if "task" in task else task["task_id"]
    store.claim_task(ws, tid, "Worker", 600)
    _set_last_seen(ws, "worker", _past_iso(1200))

    agent = _agent(store.snapshot(ws), "Worker")
    assert agent["presence"] == "stale"
    assert agent["offline_reason"] == ""
    assert agent["has_write_intent"] is True

    store.complete_task(ws, tid, "Worker", result="done")
    _set_last_seen(ws, "worker", _past_iso(1200))
    assert _agent(store.snapshot(ws), "Worker")["presence"] == "offline"


def test_empty_workspace_uses_fallback_chain(monkeypatch, tmp_path: Path):
    """/api/collab/* 不带 workspace 时按 ui_state → last_workspace 回退，不能落到空目录。"""
    from types import SimpleNamespace

    import terails.server as srv

    live = tmp_path / "live-proj"
    last = tmp_path / "last-proj"
    live.mkdir()
    last.mkdir()

    monkeypatch.setitem(srv.control_bus.ui_state, "workspace", "")
    monkeypatch.setattr(srv, "load_config", lambda: SimpleNamespace(last_workspace=str(last)))

    assert srv._collab_workspace("") == str(last)
    # ui_state 有值时优先，且显式参数永远最高
    monkeypatch.setitem(srv.control_bus.ui_state, "workspace", str(live))
    assert srv._collab_workspace("") == str(live)
    assert srv._collab_workspace("  ") == str(live)
    assert srv._collab_workspace(str(last)) == str(last)


def test_http_heartbeat_without_workspace_lands_in_fallback(monkeypatch, tmp_path: Path):
    """不带 workspace 的心跳与查询必须命中同一份状态，否则界面显示 0 人在线。"""
    from types import SimpleNamespace

    import terails.server as srv

    ws = tmp_path / "proj"
    ws.mkdir()
    monkeypatch.setitem(srv.control_bus.ui_state, "workspace", "")
    monkeypatch.setattr(srv, "load_config", lambda: SimpleNamespace(last_workspace=str(ws)))

    r = client.post("/api/collab/heartbeat", json={"agent_id": "cfg", "name": "ConfigOnly"})
    assert r.status_code == 200

    state = client.get("/api/collab/state").json()
    assert os.path.normcase(state["workspace_resolved"]) == os.path.normcase(str(ws))
    assert [a["agent_id"] for a in state["agents"]] == ["cfg"]
    assert state["stats"]["online_agents"] == 1
