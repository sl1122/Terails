"""tools/wake_bridge.py 单元测试（严格隔离，绝不触碰主工作区总线）。"""

from __future__ import annotations

import subprocess
import threading
import time

from tools import wake_bridge as wb


def test_wake_bridge_heartbeat_and_sync_execution(tmp_path):
    posted: list[tuple[str, dict]] = []

    def fake_post(url: str, payload: dict, timeout: float = 5.0):
        posted.append((url, payload))
        return True, '{"ok":true}'

    executed_cmds: list[list[str]] = []

    def fake_runner(cmd, *, cwd, env, timeout):
        executed_cmds.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout="已收到唤醒并完成报到", stderr="")

    bridge = wb.WakeBridge(
        workspace=str(tmp_path),
        bridge_port=18788,
        terails_url="http://127.0.0.1:18766",
        agents=["daweibayu", "workbuddy"],
        runner=fake_runner,
        post_fn=fake_post,
    )

    hb_res = bridge.send_heartbeats_once()
    assert hb_res == {"daweibayu": True, "workbuddy": True}
    hb_urls = {p["agent_id"]: p["wake_url"] for u, p in posted if u.endswith("/api/collab/heartbeat")}
    assert hb_urls["daweibayu"] == "http://127.0.0.1:18788/wake/daweibayu"
    assert hb_urls["workbuddy"] == "http://127.0.0.1:18788/wake/workbuddy"

    code, data = bridge.trigger_wake("daweibayu", {"message": "报到测试", "sender": "Antigravity"}, sync=True)
    assert code == 200 and data["ok"] is True and data["status"] == "done"
    assert len(executed_cmds) == 1
    assert "--profile" in executed_cmds[0] and "headless" in executed_cmds[0]

    msg_posts = [p for u, p in posted if u.endswith("/api/collab/message")]
    assert len(msg_posts) == 1
    assert msg_posts[0]["agent_id"] == "daweibayu"
    assert "自动拉起并完成执行" in msg_posts[0]["user_summary"]


def test_wake_bridge_rejects_concurrent_reentry_and_unknown_agent(tmp_path):
    started = threading.Event()
    release = threading.Event()

    def slow_runner(cmd, *, cwd, env, timeout):
        started.set()
        release.wait(timeout=5.0)
        return subprocess.CompletedProcess(cmd, 0, stdout="ok", stderr="")

    bridge = wb.WakeBridge(
        workspace=str(tmp_path),
        bridge_port=18789,
        terails_url="http://127.0.0.1:18766",
        agents=["daweibayu"],
        runner=slow_runner,
        post_fn=lambda u, p, t=5.0: (True, "{}"),
    )

    c404, d404 = bridge.trigger_wake("unknown_bot", {})
    assert c404 == 404 and d404["ok"] is False

    c202, d202 = bridge.trigger_wake("daweibayu", {"message": "任务1"})
    assert c202 == 202 and d202["accepted"] is True
    assert started.wait(timeout=2.0)

    c409, d409 = bridge.trigger_wake("daweibayu", {"message": "任务2"})
    assert c409 == 409 and d409["busy"] is True

    release.set()
    for _ in range(30):
        if not bridge.health()["agents"]["daweibayu"]["busy"]:
            break
        time.sleep(0.05)
    assert bridge.health()["agents"]["daweibayu"]["busy"] is False


def test_wake_bridge_codebuddy_json_extract_and_app_launch_specs(tmp_path):
    posted: list[tuple[str, dict]] = []

    def fake_runner(cmd, *, cwd, env, timeout):
        assert env.get("ELECTRON_RUN_AS_NODE") == "1"
        assert "--cli" in cmd and "-y" in cmd and "--add-dir" in cmd
        return subprocess.CompletedProcess(
            cmd,
            0,
            stdout='{"type":"result","subtype":"success","is_error":false,"result":"收到，已接入总线"}',
            stderr="",
        )

    bridge = wb.WakeBridge(
        workspace=str(tmp_path),
        bridge_port=18790,
        terails_url="http://127.0.0.1:18766",
        agents=["codebuddy", "workbuddy", "doubao"],
        runner=fake_runner,
        post_fn=lambda u, p, t=5.0: (posted.append((u, p)) or (True, "{}")),
    )

    code, data = bridge.trigger_wake("codebuddy", {"message": "报到"}, sync=True)
    assert code == 200 and data["status"] == "done"
    msg_posts = [p for u, p in posted if u.endswith("/api/collab/message")]
    assert len(msg_posts) == 1
    assert "收到，已接入总线" in msg_posts[0]["user_summary"]

    # 豆包与 WorkBuddy 配置为唤醒即前台打开桌面程序（fire_and_forget + launch_as_gui）
    assert bridge.specs["doubao"].fire_and_forget is True
    assert bridge.specs["doubao"].launch_as_gui is True
    assert bridge.specs["workbuddy"].fire_and_forget is True
    assert bridge.specs["workbuddy"].launch_as_gui is True
    assert bridge.specs["codebuddy"].prelaunch_exe is not None
    db_cmd, _ = bridge.specs["doubao"].build_cmd("hi", str(tmp_path))
    wb_cmd, _ = bridge.specs["workbuddy"].build_cmd("hi", str(tmp_path))
    assert db_cmd[0].endswith("Doubao.exe")
    assert wb_cmd[0].endswith("WorkBuddy-app.exe")
