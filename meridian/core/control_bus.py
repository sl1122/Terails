from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import WebSocket


class ControlBus:
    """
    AI-Operable 双向事件总线：
    - 外部 AI / 自动化自检器通过 dispatch() 像真实用户一样操作 Meridian 桌面端（无需虚拟桌面）
    - 桌面前端通过 WebSocket 实时同步执行动作，并回传真实界面状态与前端异常，支持反向审查代码 Bug
    """

    def __init__(self) -> None:
        self._clients: set[WebSocket] = set()
        self.ui_state: dict[str, Any] = {
            "connected_clients": 0,
            "active_tab": "interactive",
            "workspace": "",
            "checked_layer_count": 0,
            "basemap": "esri_dark_gray",
            "ui_errors": [],
            "updated_at": "",
        }

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self._clients.add(ws)
        self.ui_state["connected_clients"] = len(self._clients)

    def disconnect(self, ws: WebSocket) -> None:
        self._clients.discard(ws)
        self.ui_state["connected_clients"] = len(self._clients)

    def update_ui_state(self, patch: dict[str, Any]) -> None:
        for k in ("active_tab", "workspace", "checked_layer_count", "basemap", "ui_errors"):
            if k in patch:
                self.ui_state[k] = patch[k]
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
