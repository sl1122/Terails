from __future__ import annotations

import json
import uuid
from datetime import datetime
from typing import Any

from fastapi import WebSocket

from ..config import STATE_DIR


class ControlBus:
    """
    AI-Operable 双向事件总线 + Agent Bridge 双向消息队列：
    - 外部 AI / 自动化自检器通过 dispatch() 像真实用户一样操作 Meridian 桌面端（无需虚拟桌面）
    - 桌面前端通过 WebSocket 实时同步执行动作，并回传真实界面状态与前端异常
    - 支持用户直接在桌面 AI 助手发消息进入 Agent 收件箱，并接收外部 Agent 实时推回的回复
    """

    def __init__(self) -> None:
        self._clients: set[WebSocket] = set()
        self._inbox: list[dict[str, Any]] = []
        self._agent_messages: list[dict[str, Any]] = []
        self.ui_state: dict[str, Any] = {
            "connected_clients": 0,
            "active_tab": "interactive",
            "active_mode": "assist",
            "workspace": "",
            "checked_layer_count": 0,
            "checked_layers": [],
            "selected_table": "",
            "last_output": "",
            "basemap": "esri_dark_gray",
            "ui_errors": [],
            "updated_at": "",
        }

    def enqueue_user_message(self, text: str, context: dict[str, Any] | None = None) -> dict[str, Any]:
        msg = {
            "id": f"usr_{uuid.uuid4().hex[:8]}",
            "role": "user",
            "text": text,
            "context": context or {},
            "status": "pending",
            "created_at": datetime.now().isoformat(timespec="seconds"),
        }
        self._inbox.append(msg)
        self._inbox = self._inbox[-50:]
        try:
            STATE_DIR.mkdir(parents=True, exist_ok=True)
            with (STATE_DIR / "agent_inbox.jsonl").open("a", encoding="utf-8") as f:
                f.write(json.dumps(msg, ensure_ascii=False) + "\n")
        except Exception:
            pass
        return msg

    def poll_user_messages(self, only_pending: bool = True, mark_read: bool = True) -> list[dict[str, Any]]:
        out = [m for m in self._inbox if (not only_pending or m.get("status") == "pending")]
        if mark_read:
            for m in out:
                m["status"] = "read"
        return out

    async def post_agent_reply(
        self,
        content: str,
        agent_name: str = "External Agent",
        reasoning: str = "",
        tools: list[str] | None = None,
        reply_to: str = "",
    ) -> dict[str, Any]:
        entry = {
            "id": f"agt_{uuid.uuid4().hex[:8]}",
            "role": "assistant",
            "agent_name": agent_name,
            "content": content,
            "reasoning": reasoning,
            "tools": tools or [],
            "reply_to": reply_to,
            "created_at": datetime.now().isoformat(timespec="seconds"),
        }
        self._agent_messages.append(entry)
        self._agent_messages = self._agent_messages[-100:]
        disp = await self.dispatch("agent_chat_reply", entry)
        return {"ok": True, "message": entry, "delivered_clients": disp["delivered_clients"]}

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self._clients.add(ws)
        self.ui_state["connected_clients"] = len(self._clients)

    def disconnect(self, ws: WebSocket) -> None:
        self._clients.discard(ws)
        self.ui_state["connected_clients"] = len(self._clients)

    def update_ui_state(self, patch: dict[str, Any]) -> None:
        allowed = (
            "active_tab",
            "active_mode",
            "workspace",
            "checked_layer_count",
            "checked_layers",
            "selected_table",
            "last_output",
            "basemap",
            "ui_errors",
        )
        for k in allowed:
            if k in patch:
                self.ui_state[k] = patch[k]
        if "checked_layers" in patch and isinstance(patch["checked_layers"], list):
            self.ui_state["checked_layer_count"] = len(patch["checked_layers"])
        self.ui_state["connected_clients"] = len(self._clients)
        self.ui_state["updated_at"] = datetime.now().isoformat(timespec="seconds")

    async def dispatch(self, action: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        msg = {"type": "action", "action": action, "payload": payload or {}}
        delivered = 0
        stale: list[WebSocket] = []
        for ws in list(self._clients):
            try:
                await ws.send_json(msg)
                delivered += 1
            except Exception:
                stale.append(ws)
        for ws in stale:
            self.disconnect(ws)
        return {"ok": True, "action": action, "delivered_clients": delivered}


control_bus = ControlBus()
