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
        agents=["daweibayu", "codebuddy"],
        runner=fake_runner,
        post_fn=fake_post,
    )

    hb_res = bridge.send_heartbeats_once()
    assert hb_res == {"daweibayu": True, "codebuddy": True}
    hb_urls = {p["agent_id"]: p["wake_url"] for u, p in posted if u.endswith("/api/collab/heartbeat")}
    assert hb_urls["daweibayu"] == "http://127.0.0.1:18788/wake/daweibayu"
    assert hb_urls["codebuddy"] == "http://127.0.0.1:18788/wake/codebuddy"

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


def test_pick_main_window_prefers_target_process_and_ignores_title_lookalikes():
    candidates = [
        {
            "hwnd": 11,
            "pid": 111,
            "image": "chrome.exe",
            "title": "WorkBuddy 使用文档",
            "visible": True,
            "iconic": False,
            "owned": False,
            "tool_window": False,
        },
        {
            "hwnd": 22,
            "pid": 222,
            "image": "WorkBuddy-app.exe",
            "title": "",
            "visible": False,  # 收进托盘后不可见
            "iconic": False,
            "owned": False,
            "tool_window": False,
        },
        {
            "hwnd": 33,
            "pid": 222,
            "image": "WorkBuddy-app.exe",
            "title": "WorkBuddy",
            "visible": True,
            "iconic": False,
            "owned": False,
            "tool_window": False,
        },
    ]
    assert wb._pick_main_window(candidates, ("WorkBuddy-app.exe",), ("workbuddy",)) == 33
    # 只剩托盘隐藏窗口（不可见、无标题）时也必须能选中并恢复
    assert wb._pick_main_window([candidates[1]], ("WorkBuddy-app.exe",)) == 22
    # 进程名不匹配时不得退回关键词误伤浏览器
    assert wb._pick_main_window(candidates, ("Doubao.exe",), ("workbuddy",)) == 0
    # 仅关键词的兼容路径仍可用
    assert wb._pick_main_window(candidates, (), ("workbuddy",)) == 11
    # 进程名匹配优先于标题命中
    assert wb._pick_main_window(candidates, ("WorkBuddy-app.exe",), ("使用文档",)) == 33


def test_launch_gui_foreground_retries_until_foreground(monkeypatch):
    launched: list[str] = []
    finder_calls: list[tuple] = []
    hwnds = [0, 0, 4242]

    def fake_finder(process_names=(), keywords=()):
        finder_calls.append((process_names, keywords))
        return hwnds.pop(0) if hwnds else 0

    monkeypatch.setattr(wb.os, "name", "nt")
    monkeypatch.setattr(wb.os, "startfile", lambda path: launched.append(path), raising=False)
    monkeypatch.setattr(wb, "_find_main_window_hwnd", fake_finder)
    monkeypatch.setattr(wb, "_force_foreground_window", lambda hwnd: int(hwnd) == 4242)
    monkeypatch.setattr(wb.time, "sleep", lambda _s: None)

    ok = wb._launch_gui_foreground(
        r"C:\fake\WorkBuddy-app.exe",
        ("workbuddy",),
        ("WorkBuddy-app.exe",),
        foreground_timeout_s=5.0,
    )
    assert ok is True
    assert launched == [r"C:\fake\WorkBuddy-app.exe"]
    assert finder_calls == [
        (("WorkBuddy-app.exe",), ("workbuddy",)),
        (("WorkBuddy-app.exe",), ("workbuddy",)),
        (("WorkBuddy-app.exe",), ("workbuddy",)),
    ]


def test_launch_gui_foreground_gives_up_after_timeout(monkeypatch):
    clock = {"t": 0.0}

    def fake_monotonic():
        clock["t"] += 0.25
        return clock["t"]

    calls = {"n": 0}

    def never_found(process_names=(), keywords=()):
        calls["n"] += 1
        return 0

    monkeypatch.setattr(wb.os, "name", "nt")
    monkeypatch.setattr(wb.os, "startfile", lambda _path: None, raising=False)
    monkeypatch.setattr(wb.time, "monotonic", fake_monotonic)
    monkeypatch.setattr(wb.time, "sleep", lambda _s: None)
    monkeypatch.setattr(wb, "_find_main_window_hwnd", never_found)

    assert wb._launch_gui_foreground(r"C:\fake\Doubao.exe", ("豆包",), ("Doubao.exe",)) is False
    assert calls["n"] > 1
    assert wb._force_foreground_window(0) is False


def test_is_process_running_quotes_image_names_with_spaces(monkeypatch):
    seen: list[list[str]] = []

    def fake_run(cmd, **kwargs):
        seen.append(list(cmd))
        return subprocess.CompletedProcess(cmd, 0, stdout="Trae CN.exe  1234 Console  1  100 K", stderr="")

    monkeypatch.setattr(wb.os, "name", "nt")
    monkeypatch.setattr(wb.subprocess, "run", fake_run)
    assert wb._is_process_running("Trae CN.exe") is True
    assert seen[0][2] == 'IMAGENAME eq "Trae CN.exe"'


def test_specs_declare_gui_process_names():
    assert wb.DEFAULT_SPECS["doubao"].meta["process_names"] == ("Doubao.exe",)
    assert wb.DEFAULT_SPECS["workbuddy"].meta["process_names"] == ("WorkBuddy-app.exe",)
    assert "Trae CN.exe" in wb.DEFAULT_SPECS["traecode"].meta["process_names"]
    assert wb.DEFAULT_SPECS["codebuddy"].meta["process_names"] == ("CodeBuddy CN.exe",)


def test_fire_and_forget_gui_wake_uses_process_scan(tmp_path, monkeypatch):
    posted: list[tuple[str, dict]] = []
    launches: list[tuple] = []

    def fake_launch(exe, keywords=(), process_names=(), **_kwargs):
        launches.append((exe, tuple(keywords), tuple(process_names)))
        return True

    spec = wb.AgentSpec(
        agent_id="doubao",
        name="豆包",
        role="测试",
        build_cmd=lambda prompt, ws: ([r"C:\fake\Doubao.exe"], {}),
        fire_and_forget=True,
        launch_as_gui=True,
        meta={"window_keywords": ("豆包", "doubao"), "process_names": ("Doubao.exe",)},
    )
    bridge = wb.WakeBridge(
        workspace=str(tmp_path),
        bridge_port=18791,
        terails_url="http://127.0.0.1:18766",
        specs={"doubao": spec},
        post_fn=lambda u, p, t=5.0: (posted.append((u, p)) or (True, "{}")),
    )
    monkeypatch.setattr(wb, "_launch_gui_foreground", fake_launch)
    monkeypatch.setattr(
        wb,
        "_cua_deliver_prompt",
        lambda proc, kw, prompt: {"ok": True, "delivered": True, "clipboard_written": True, "reason": "ok"},
    )

    code, data = bridge.trigger_wake("doubao", {"message": "报到"}, sync=True)

    assert code == 200 and data["status"] == "launched"
    assert launches == [(r"C:\fake\Doubao.exe", ("豆包", "doubao"), ("Doubao.exe",))]
    msg_posts = [p for u, p in posted if u.endswith("/api/collab/message")]
    assert len(msg_posts) == 1
    assert "foreground_confirmed=true" in msg_posts[0]["audit_evidence"]
    assert "cua_delivered=true" in msg_posts[0]["audit_evidence"]


def test_wake_bridge_ensure_std_streams_handles_none_stdout(tmp_path, monkeypatch):
    import sys

    monkeypatch.setattr(wb, "STATE_DIR", tmp_path)
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    wb._ensure_std_streams()
    try:
        assert sys.stdout is not None and sys.stderr is sys.stdout
        assert sys.stdout.name.endswith("wake_bridge.log")
    finally:
        if sys.stdout is not None:
            sys.stdout.close()


def test_collab_global_agents_inherited_across_new_gis_workspace(tmp_path, monkeypatch):
    from terails.core.collab import CollabStore

    global_file = tmp_path / "global_agents.json"
    monkeypatch.setenv("TERAILS_GLOBAL_AGENTS_FILE", str(global_file))
    store = CollabStore()

    ws_code = str(tmp_path / "repo_code")
    ws_new_gis = str(tmp_path / "new_gis_project")
    (tmp_path / "repo_code").mkdir()
    (tmp_path / "new_gis_project").mkdir()

    # 在旧代码工作区登记编队心跳与 wake_url
    store.heartbeat(
        ws_code,
        {
            "agent_id": "daweibayu",
            "name": "大尾巴鱼",
            "role": "深度排查 Agent",
            "wake_url": "http://127.0.0.1:8788/wake/daweibayu",
        },
    )
    assert global_file.exists()

    # 切换到全新的空地理数据目录：编队与 wake_url 必须自动继承，不清空
    snap = store.snapshot(ws_new_gis)
    ids = {a["agent_id"]: a for a in snap["agents"]}
    assert "daweibayu" in ids
    assert ids["daweibayu"]["wake_url"] == "http://127.0.0.1:8788/wake/daweibayu"
    rec = store.get_agent(ws_new_gis, "daweibayu")
    assert rec is not None and rec["wake_url"] == "http://127.0.0.1:8788/wake/daweibayu"


def test_cua_deliver_prompt_picks_bottom_input_and_escalates(monkeypatch):
    calls: list[tuple[str, dict]] = []

    monkeypatch.setattr(wb, "_find_cua_driver_exe", lambda: r"C:\fake\cua-driver.exe")
    monkeypatch.setattr(
        wb,
        "_collect_window_candidates",
        lambda: [
            {
                "hwnd": 9001,
                "pid": 4321,
                "image": "Doubao.exe",
                "title": "豆包",
                "visible": True,
                "iconic": False,
                "owned": False,
                "tool_window": False,
            }
        ],
    )
    monkeypatch.setattr(wb.time, "sleep", lambda _s: None)

    def fake_cua_call(tool, args, timeout=8.0):
        calls.append((tool, dict(args)))
        if tool == "get_window_state":
            return {
                "elements": [
                    {"role": "Edit", "name": "搜索历史", "element_token": "s00000001:3", "y": 40},
                    {"role": "Edit", "name": "给豆包发消息", "element_token": "s00000001:18", "y": 760},
                ]
            }
        if tool == "hotkey" and args.get("delivery_mode") == "background":
            return {"ok": False, "error": "background_unavailable"}
        return {"ok": True}

    monkeypatch.setattr(wb, "_cua_call", fake_cua_call)

    res = wb._cua_deliver_prompt(("Doubao.exe",), ("豆包",), "请认领 T-10")
    assert res["ok"] is True and res["delivered"] is True and res["clipboard_written"] is True
    # 必须选中靠底部的“给豆包发消息”输入框，且 hotkey 按规范先 background 后升级 foreground
    hotkey_calls = [a for t, a in calls if t == "hotkey"]
    assert len(hotkey_calls) == 2
    assert hotkey_calls[0]["delivery_mode"] == "background"
    assert hotkey_calls[1]["delivery_mode"] == "foreground"
    assert hotkey_calls[1]["element_token"] == "s00000001:18"
    press_calls = [a for t, a in calls if t == "press_key"]
    assert press_calls and press_calls[-1]["key"] == "return"


def test_wake_bridge_no_fake_online_and_no_impersonation(tmp_path, monkeypatch):
    posted: list[tuple[str, dict]] = []
    spec = wb.AgentSpec(
        agent_id="doubao",
        name="豆包",
        role="手动窗口",
        build_cmd=lambda prompt, ws: ([r"C:\fake\Doubao.exe"], {}),
        fire_and_forget=True,
        launch_as_gui=True,
        meta={"window_keywords": ("豆包",), "process_names": ("Doubao.exe",)},
    )
    bridge = wb.WakeBridge(
        workspace=str(tmp_path),
        bridge_port=18792,
        terails_url="http://127.0.0.1:18766",
        specs={"doubao": spec},
        post_fn=lambda u, p, t=5.0: (posted.append((u, p)) or (True, "{}")),
    )

    # 豆包进程已关闭时，绝不替其代发假在线心跳
    monkeypatch.setattr(wb, "_is_process_running", lambda img: False)
    assert bridge.send_heartbeats_once() == {"doubao": False}
    assert posted == []

    # 即使触发 GUI 唤醒通知，系统回执署名必须为「唤醒桥」，绝不冒充「豆包」发言
    monkeypatch.setattr(wb, "_launch_gui_foreground", lambda *a, **k: True)
    monkeypatch.setattr(
        wb,
        "_cua_deliver_prompt",
        lambda *a, **k: {"ok": False, "delivered": False, "clipboard_written": False, "reason": "skipped"},
    )
    code, _ = bridge.trigger_wake("doubao", {"message": "测试"}, sync=True)
    assert code == 200
    assert posted[-1][1]["sender"] == "唤醒桥"
    assert posted[-1][1]["agent_id"] == "wake_bridge"


def test_desktop_ensure_wake_bridge_running_has_path_import(monkeypatch):
    from terails import desktop

    spawned: list[list[str]] = []

    class DummySock:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def connect_ex(self, addr):
            return 1  # 模拟 8788 未监听

    monkeypatch.setattr(desktop.socket, "socket", lambda *a, **k: DummySock())
    import subprocess as _sp

    monkeypatch.setattr(_sp, "Popen", lambda cmd, **k: spawned.append(list(cmd)))
    desktop._ensure_wake_bridge_running(port=18788)
    assert spawned and any("wake_bridge.py" in part for part in spawned[0])
