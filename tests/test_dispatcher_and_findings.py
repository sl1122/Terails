"""T-04：双层回报字段、一键授权自动调度器、findings 联动。

测试隔离红线：全部状态落在 tmp_path，绝不向主工作区群聊写入假样本。
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from terails.core.collab import CollabStore
from terails.core.dispatcher import AutoDispatcher, overlap_pairs, topo_order
from terails.server import app

client = TestClient(app)


def _tasks_map(store: CollabStore, ws: str) -> dict[str, dict]:
    return {task["task_id"]: task for task in store.list_tasks(ws)}


def test_message_dual_layer_fields_and_backward_compat(tmp_path: Path):
    ws = str(tmp_path)
    summary = "做了什么：补了双层字段\n界面变化：群聊出现三行简报\n下一步：无需操作"
    evidence = "commit=abc123 pytest=40 passed files=collab.py,server.py"
    r = client.post(
        "/api/collab/message",
        json={
            "workspace": ws,
            "role": "agent",
            "agent_name": "WorkBuddy",
            "content": "双层回报自测",
            "user_summary": summary,
            "audit_evidence": evidence,
        },
    )
    assert r.status_code == 200
    msg = r.json()["message"]
    assert msg["user_summary"] == summary
    assert msg["audit_evidence"] == evidence

    old = client.post(
        "/api/collab/message",
        json={"workspace": ws, "role": "agent", "agent_name": "WorkBuddy", "content": "老消息"},
    ).json()["message"]
    assert old["user_summary"] == "" and old["audit_evidence"] == ""

    listed = client.get("/api/collab/messages", params={"workspace": ws}).json()["messages"]
    assert any(item["user_summary"] == summary for item in listed)
    assert any(item["content"] == "老消息" and item["audit_evidence"] == "" for item in listed)


def test_topo_order_and_cycle_detection():
    tasks = {
        "T-01": {"task_id": "T-01", "depends_on": []},
        "T-02": {"task_id": "T-02", "depends_on": ["T-01"]},
        "T-03": {"task_id": "T-03", "depends_on": ["T-02"]},
    }
    res = topo_order(tasks, {"T-03", "T-01", "T-02"})
    assert res["order"] == ["T-01", "T-02", "T-03"]
    assert res["cycle"] == [] and res["missing"] == []

    cyclic = {
        "T-01": {"task_id": "T-01", "depends_on": ["T-02"]},
        "T-02": {"task_id": "T-02", "depends_on": ["T-01"]},
    }
    bad = topo_order(cyclic, {"T-01", "T-02"})
    assert bad["cycle"] == ["T-01", "T-02"]


def test_overlap_pairs_are_serialized():
    tasks = {
        "T-01": {"task_id": "T-01", "scope": ["terails/web/app.js"]},
        "T-02": {"task_id": "T-02", "scope": ["terails/web/"]},
        "T-03": {"task_id": "T-03", "scope": ["terails/core/x.py"]},
    }
    pairs = overlap_pairs(tasks, ["T-01", "T-02", "T-03"])
    assert {"tasks": ["T-01", "T-02"]} in pairs
    assert len(pairs) == 1


def test_auto_dispatch_waves_and_dual_reports(tmp_path: Path):
    async def scenario() -> None:
        store = CollabStore()
        ws = str(tmp_path)
        store.heartbeat(ws, {"agent_id": "wb", "name": "WorkBuddy"})
        store.heartbeat(ws, {"agent_id": "doubao", "name": "豆包"})

        a = store.create_task(ws, {"goal": "A", "scope": "terails/core/x.py", "capability": "backend"})["task"]
        b = store.create_task(ws, {"goal": "B", "scope": "terails/core/y.py"})["task"]
        c = store.create_task(
            ws, {"goal": "C", "scope": "terails/core/x.py", "depends_on": a["task_id"]}
        )["task"]
        d = store.create_task(ws, {"goal": "D", "scope": "terails/core/z.py", "depends_on": b["task_id"]})["task"]

        agents = [
            {"agent_id": "wb", "name": "WorkBuddy", "role": "backend", "presence": "online", "ws_online": True},
            {"agent_id": "doubao", "name": "豆包", "role": "frontend", "presence": "online", "wake_url": "http://127.0.0.1:1/hook"},
        ]
        calls: list[str] = []
        reports: list[tuple[str, str]] = []

        async def fake_dispatch(workspace: str, task: dict, assignee: dict) -> dict:
            res = store.claim_task(workspace, task["task_id"], assignee["name"], ttl_s=600)
            calls.append(f"{task['task_id']}:{assignee['name']}")
            return {"ok": bool(res.get("ok")), "error": res.get("error")}

        async def fake_report(workspace: str, task: dict, run: dict, kind: str) -> None:
            reports.append((kind, task.get("task_id") or ""))

        dispatcher = AutoDispatcher(
            store,
            agents_fn=lambda _ws: agents,
            providers_fn=lambda: [],
            dispatch_fn=fake_dispatch,
            report_fn=fake_report,
            poll_s=60,
        )
        started = await dispatcher.start(ws, mode="auto")
        assert started["ok"] is True
        assert started["run"]["state"] == "running"
        assert set(calls) == {f"{a['task_id']}:WorkBuddy", f"{b['task_id']}:豆包"}
        assert c["task_id"] not in [item.split(":")[0] for item in calls], "依赖未完成不得派发"

        assert store.complete_task(ws, a["task_id"], "WorkBuddy", result="A 完成")["ok"] is True
        assert store.complete_task(ws, b["task_id"], "豆包", result="B 完成")["ok"] is True

        advanced = await dispatcher.status(ws)
        assert advanced["run"]["state"] == "running"
        assert f"{c['task_id']}:WorkBuddy" in calls
        assert f"{d['task_id']}:豆包" in calls
        assert ("task_done", a["task_id"]) in reports and ("task_done", b["task_id"]) in reports

        assert store.complete_task(ws, c["task_id"], "WorkBuddy", result="C 完成")["ok"] is True
        assert store.complete_task(ws, d["task_id"], "豆包", result="D 完成")["ok"] is True
        finished = await dispatcher.status(ws)
        assert finished["run"]["state"] == "done"
        assert any(kind == "run_done" for kind, _ in reports)

    asyncio.run(scenario())


def test_auto_dispatch_provider_fallback(tmp_path: Path):
    async def scenario() -> None:
        store = CollabStore()
        ws = str(tmp_path)
        store.create_task(ws, {"goal": "交给模型 API", "scope": "terails/core/p.py"})
        calls: list[str] = []

        async def fake_dispatch(workspace: str, item: dict, assignee: dict) -> dict:
            calls.append(assignee["channel"])
            return {"ok": True}

        dispatcher = AutoDispatcher(
            store,
            agents_fn=lambda _ws: [],
            providers_fn=lambda: [{"id": "deepseek-chat", "name": "DeepSeek", "has_key": True}],
            dispatch_fn=fake_dispatch,
            report_fn=None,
            poll_s=60,
        )
        started = await dispatcher.start(ws, mode="auto")
        assert started["ok"] is True
        assert calls == ["provider:deepseek-chat"]
        assert started["run"]["dispatched"][0]["channel"] == "provider:deepseek-chat"
        assert store.list_tasks(ws)[0]["status"] == "pending", "provider 派发不改任务归属"

    asyncio.run(scenario())


def test_findings_dispatch_then_authorize(tmp_path: Path):
    async def scenario() -> None:
        store = CollabStore()
        ws = str(tmp_path)
        store.heartbeat(ws, {"agent_id": "wb", "name": "WorkBuddy"})
        store.create_finding(ws, {"title": "图例重复", "file": "terails/web/app.js"})
        dispatched = store.dispatch_findings(ws)
        task_id = dispatched["dispatched"][0]["task_id"]

        calls: list[str] = []

        async def fake_dispatch(workspace: str, task: dict, assignee: dict) -> dict:
            calls.append(task["task_id"])
            store.claim_task(workspace, task["task_id"], assignee["name"], ttl_s=600)
            return {"ok": True}

        dispatcher = AutoDispatcher(
            store,
            agents_fn=lambda _ws: [
                {"agent_id": "wb", "name": "WorkBuddy", "presence": "online", "ws_online": True}
            ],
            providers_fn=lambda: [],
            dispatch_fn=fake_dispatch,
            poll_s=60,
        )
        started = await dispatcher.start(ws, mode="auto")
        assert started["ok"] is True
        assert calls == [task_id]
        assert store.list_tasks(ws)[0]["status"] == "running"

    asyncio.run(scenario())


def test_authorize_http_blocked_without_worker(tmp_path: Path):
    from terails import server as server_mod

    ws = str(tmp_path)
    client.post("/api/collab/task", json={"workspace": ws, "goal": "无人调度", "scope": "a.py"})
    original = server_mod.auto_dispatcher._providers_fn
    server_mod.auto_dispatcher._providers_fn = lambda: []
    try:
        r = client.post("/api/collab/authorize", json={"workspace": ws, "mode": "auto"})
        body = r.json()
        assert r.status_code == 200 and body["ok"] is True
        assert body["run"]["state"] == "blocked"
        assert body["run"]["skipped"]

        status = client.get("/api/collab/authorize/status", params={"workspace": ws}).json()
        assert status["ok"] is True
        assert status["run"]["run_id"] == body["run"]["run_id"]
    finally:
        server_mod.auto_dispatcher._providers_fn = original


def test_preferred_agent_priority_and_no_misroute(tmp_path: Path):
    async def scenario() -> None:
        store = CollabStore()
        ws = str(tmp_path)
        store.heartbeat(ws, {"agent_id": "wb", "name": "WorkBuddy"})
        store.heartbeat(ws, {"agent_id": "doubao", "name": "豆包"})
        task = store.create_task(
            ws,
            {
                "goal": "只给豆包",
                "scope": "terails/web/app.js",
                "preferred_agent": "豆包",
                "allow_provider_fallback": False,
            },
        )["task"]
        assert task["preferred_agent"] == "豆包"
        assert task["allow_provider_fallback"] is False

        agents = [
            {"agent_id": "wb", "name": "WorkBuddy", "presence": "online", "ws_online": True},
            {"agent_id": "doubao", "name": "豆包", "presence": "online", "ws_online": True},
        ]
        calls: list[str] = []

        async def fake_dispatch(workspace: str, item: dict, assignee: dict) -> dict:
            calls.append(assignee["name"])
            store.claim_task(workspace, item["task_id"], assignee["name"], ttl_s=600)
            return {"ok": True}

        dispatcher = AutoDispatcher(
            store,
            agents_fn=lambda _ws: agents,
            providers_fn=lambda: [{"id": "deepseek-chat", "has_key": True}],
            dispatch_fn=fake_dispatch,
            poll_s=60,
        )
        started = await dispatcher.start(ws, mode="auto")
        assert started["ok"] is True
        assert calls == ["豆包"], "指名任务不得错派给其他 Agent"

    asyncio.run(scenario())


def test_preferred_offline_respects_provider_switch(tmp_path: Path):
    async def scenario() -> None:
        store = CollabStore()
        ws = str(tmp_path)
        store.create_task(
            ws,
            {
                "goal": "离线指名任务",
                "scope": "terails/core/x.py",
                "preferred_agent": "不在线",
                "allow_provider_fallback": False,
            },
        )
        calls: list[str] = []

        async def fake_dispatch(workspace: str, item: dict, assignee: dict) -> dict:
            calls.append(assignee["channel"])
            return {"ok": True}

        dispatcher = AutoDispatcher(
            store,
            agents_fn=lambda _ws: [
                {"agent_id": "wb", "name": "WorkBuddy", "presence": "online", "ws_online": True}
            ],
            providers_fn=lambda: [{"id": "deepseek-chat", "has_key": True}],
            dispatch_fn=fake_dispatch,
            poll_s=60,
        )
        blocked = await dispatcher.start(ws, mode="auto")
        assert blocked["ok"] is True and blocked["run"]["state"] == "blocked"
        assert calls == [], "关闭回落时不得派给其他人或模型"

        # 打开回落开关后重新授权（换一个 workspace，避免复用已阻塞的 run）
        ws2 = str(tmp_path / "ws2")
        store.create_task(
            ws2,
            {
                "goal": "允许回落的指名任务",
                "scope": "terails/core/x.py",
                "preferred_agent": "不在线",
                "allow_provider_fallback": True,
            },
        )
        allowed = await dispatcher.start(ws2, mode="auto")
        assert allowed["ok"] is True
        assert calls == ["provider:deepseek-chat"]

    asyncio.run(scenario())


def test_snapshot_status_derived_from_active_tasks(tmp_path: Path):
    store = CollabStore()
    ws = str(tmp_path)
    store.heartbeat(ws, {"agent_id": "rr", "name": "Reviewer", "status": "running", "task": "空跑"})
    agent = next(item for item in store.snapshot(ws)["agents"] if item["agent_id"] == "rr")
    assert agent["status"] == "idle" and agent["declared_status"] == "running"
    assert agent["active_tasks"] == []

    tid = store.create_task(ws, {"goal": "真实任务", "scope": "a.py"})["task"]["task_id"]
    store.claim_task(ws, tid, "Reviewer", ttl_s=600)
    agent = next(item for item in store.snapshot(ws)["agents"] if item["agent_id"] == "rr")
    assert agent["status"] == "running"
    assert agent["active_tasks"][0]["task_id"] == tid


def test_active_plan_isolated_by_workspace_and_stale_running_degraded(
    tmp_path: Path, monkeypatch
):
    import terails.config as cfg_mod
    from terails.core import recipes

    monkeypatch.setattr(cfg_mod, "STATE_DIR", tmp_path / "state")
    ws_a = str(tmp_path / "ws_a")
    ws_b = str(tmp_path / "ws_b")
    old = (datetime.now() - timedelta(hours=2)).isoformat(timespec="seconds")
    recipes.set_interactive_plan(
        [{"id": "s1", "title": "旧 running 步骤", "status": "running", "started_at": old}],
        {"title": "A 方案"},
        ws_a,
    )

    assert recipes.load_active_plan(workspace=ws_b)["steps"] == [], "B 工作区不得看到 A 的幽灵步骤"
    steps = recipes.load_active_plan(workspace=ws_a)["steps"]
    assert len(steps) == 1
    assert steps[0]["status"] != "running"
    assert "超时自动降级" in steps[0]["note"]

    persisted = recipes.load_active_plan(workspace=ws_a)["steps"][0]
    assert persisted["status"] != "running", "降级结果必须落盘，不能每次加载重新幽灵"


def test_authorize_provider_calls_builtin_worker(tmp_path: Path, monkeypatch):
    from terails import server as server_mod

    ws = str(tmp_path)
    client.post(
        "/api/collab/task",
        json={"workspace": ws, "goal": "模型兜底执行", "scope": "b.py"},
    )
    calls: list[str] = []
    original_providers = server_mod.auto_dispatcher._providers_fn
    original_agents = server_mod.auto_dispatcher._agents_fn

    async def fake_worker(workspace: str, task: dict) -> dict:
        calls.append(task["task_id"])
        server_mod.collab_store.heartbeat(
            workspace,
            {
                "agent_id": "builtin-worker",
                "name": "内置模型 Worker",
                "status": "running",
                "task": task["task_id"],
            },
        )
        server_mod.collab_store.claim_task(workspace, task["task_id"], "内置模型 Worker", 900)
        server_mod.collab_store.complete_task(
            workspace, task["task_id"], "内置模型 Worker", "模型已执行", ""
        )
        return {"ok": True}

    server_mod.auto_dispatcher._providers_fn = lambda: [
        {"id": "deepseek-chat", "has_key": True}
    ]
    server_mod.auto_dispatcher._agents_fn = lambda _ws: []
    monkeypatch.setattr(server_mod, "_run_builtin_worker", fake_worker)
    try:
        body = client.post("/api/collab/authorize", json={"workspace": ws}).json()
        assert body["ok"] is True
        assert calls, "外部不可达且允许回落时应真正调用内置模型 Worker"
        tasks = client.get("/api/collab/state", params={"workspace": ws}).json()["tasks"]
        assert tasks[0]["status"] == "done"
    finally:
        server_mod.auto_dispatcher._providers_fn = original_providers
        server_mod.auto_dispatcher._agents_fn = original_agents


def test_release_notifies_dispatcher_and_reauthorize_not_stuck(tmp_path: Path):
    """task/release 成功后解除占位；再次 authorize 不得被上一轮 run 卡死。"""

    async def scenario() -> None:
        store = CollabStore()
        ws = str(tmp_path)
        store.heartbeat(ws, {"agent_id": "wb", "name": "WorkBuddy"})
        task = store.create_task(ws, {"goal": "可释放任务", "scope": "terails/core/x.py"})["task"]
        calls: list[str] = []

        async def fake_dispatch(workspace: str, item: dict, assignee: dict) -> dict:
            calls.append(item["task_id"])
            store.claim_task(workspace, item["task_id"], assignee["name"], ttl_s=600)
            return {"ok": True}

        dispatcher = AutoDispatcher(
            store,
            agents_fn=lambda _ws: [
                {"agent_id": "wb", "name": "WorkBuddy", "presence": "online", "ws_online": True}
            ],
            providers_fn=lambda: [],
            dispatch_fn=fake_dispatch,
            poll_s=60,
        )
        started = await dispatcher.start(ws, mode="auto")
        assert started["run"]["state"] == "running"

        released = store.release_task(ws, task["task_id"], "WorkBuddy", "手动释放")
        assert released["ok"] is True
        note = await dispatcher.notify_release(ws, task["task_id"], "手动释放")
        assert note["state"] == "done"
        assert note["run"]["dispatched"] == []

        again = await dispatcher.start(ws, mode="auto")
        assert again["ok"] is True, again
        assert again["run"]["state"] == "running"
        assert calls == [task["task_id"], task["task_id"]]

    asyncio.run(scenario())


def test_advance_prunes_zombie_placeholder(tmp_path: Path):
    """绕过 release 通知直接改 tasks.json，_advance/status 也必须自检清僵尸占位。"""

    async def scenario() -> None:
        store = CollabStore()
        ws = str(tmp_path)
        store.heartbeat(ws, {"agent_id": "wb", "name": "WorkBuddy"})
        task = store.create_task(ws, {"goal": "僵尸占位任务", "scope": "terails/core/y.py"})["task"]

        async def fake_dispatch(workspace: str, item: dict, assignee: dict) -> dict:
            store.claim_task(workspace, item["task_id"], assignee["name"], ttl_s=600)
            return {"ok": True}

        dispatcher = AutoDispatcher(
            store,
            agents_fn=lambda _ws: [
                {"agent_id": "wb", "name": "WorkBuddy", "presence": "online", "ws_online": True}
            ],
            providers_fn=lambda: [],
            dispatch_fn=fake_dispatch,
            poll_s=60,
        )
        await dispatcher.start(ws, mode="auto")
        store.release_task(ws, task["task_id"], "WorkBuddy", "静默释放")

        status = await dispatcher.status(ws)
        assert status["run"]["state"] != "running"
        assert status["run"]["dispatched"] == []
        assert any(item["task_id"] == task["task_id"] for item in status["run"]["released"])

        again = await dispatcher.start(ws, mode="auto")
        assert again["ok"] is True, again

    asyncio.run(scenario())


def test_cancel_stops_run_and_allows_redispatch(tmp_path: Path):
    async def scenario() -> None:
        store = CollabStore()
        ws = str(tmp_path)
        store.heartbeat(ws, {"agent_id": "wb", "name": "WorkBuddy"})
        task = store.create_task(ws, {"goal": "可取消任务", "scope": "terails/core/z.py"})["task"]
        calls: list[str] = []

        async def fake_dispatch(workspace: str, item: dict, assignee: dict) -> dict:
            calls.append(item["task_id"])
            store.claim_task(workspace, item["task_id"], assignee["name"], ttl_s=600)
            return {"ok": True}

        dispatcher = AutoDispatcher(
            store,
            agents_fn=lambda _ws: [
                {"agent_id": "wb", "name": "WorkBuddy", "presence": "online", "ws_online": True}
            ],
            providers_fn=lambda: [],
            dispatch_fn=fake_dispatch,
            poll_s=60,
        )
        await dispatcher.start(ws, mode="auto")
        cancelled = await dispatcher.cancel(ws, "测试取消")
        assert cancelled["state"] == "cancelled"
        assert cancelled["released"] and cancelled["released"][0]["ok"] is True
        assert store.list_tasks(ws)[0]["status"] == "pending"

        again = await dispatcher.start(ws, mode="auto")
        assert again["ok"] is True
        assert calls == [task["task_id"], task["task_id"]]

    asyncio.run(scenario())


def test_release_and_cancel_http_unblock_authorize(tmp_path: Path):
    from terails import server as server_mod

    ws = str(tmp_path)
    client.post(
        "/api/collab/heartbeat",
        json={"workspace": ws, "agent_id": "wb", "name": "WorkBuddy"},
    )
    client.post(
        "/api/collab/task",
        json={"workspace": ws, "goal": "HTTP 释放回归", "scope": "terails/core/h.py"},
    )
    original_agents = server_mod.auto_dispatcher._agents_fn
    original_dispatch = server_mod.auto_dispatcher._dispatch_fn

    async def fake_dispatch(workspace: str, task: dict, assignee: dict) -> dict:
        server_mod.collab_store.claim_task(
            workspace, task["task_id"], assignee["name"], 900
        )
        return {"ok": True}

    server_mod.auto_dispatcher._agents_fn = lambda _ws: [
        {"agent_id": "wb", "name": "WorkBuddy", "presence": "online", "ws_online": True}
    ]
    server_mod.auto_dispatcher._dispatch_fn = fake_dispatch
    try:
        started = client.post("/api/collab/authorize", json={"workspace": ws}).json()
        assert started["ok"] is True and started["run"]["state"] == "running"
        tid = started["run"]["order"][0]

        released = client.post(
            "/api/collab/task/release",
            json={"workspace": ws, "task_id": tid, "owner": "WorkBuddy", "reason": "回归释放"},
        ).json()
        assert released["ok"] is True
        assert released["dispatcher"]["state"] == "done"

        again = client.post("/api/collab/authorize", json={"workspace": ws}).json()
        assert again["ok"] is True, "release 后再次 authorize 不得卡死"

        cancelled = client.post(
            "/api/collab/authorize/cancel", json={"workspace": ws, "reason": "回归取消"}
        ).json()
        assert cancelled["state"] == "cancelled"

        redispatch = client.post("/api/collab/authorize", json={"workspace": ws}).json()
        assert redispatch["ok"] is True, "cancel 后应允许重新派发"
        client.post("/api/collab/authorize/cancel", json={"workspace": ws})
    finally:
        server_mod.auto_dispatcher._agents_fn = original_agents
        server_mod.auto_dispatcher._dispatch_fn = original_dispatch
