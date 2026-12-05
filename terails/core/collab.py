"""多 Agent 协作状态层：租约、黑板、消息与升级记录。

设计原则（对应 docs/MULTI_AGENT_COLLABORATION.md）：
- 状态落在工作区 `.collab/` 下，与原始数据隔离，不写入任何业务数据。
- 单写多读：同一资源同一时刻只允许一个未过期的 write 租约。
- 黑板只认已登记版本：产物带版本、哈希与 QA 状态。
- 仅记录与裁决，不代替 Agent 执行分析。
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

DEFAULT_LEASE_TTL_S = 900
DEFAULT_PRESENCE_TTL_S = 180


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime | None = None) -> str:
    return (dt or _now()).astimezone().isoformat(timespec="seconds")


def _parse_iso(value: str) -> datetime | None:
    try:
        dt = datetime.fromisoformat(str(value))
    except Exception:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


class CollabStore:
    """工作区级协作状态存储，线程安全。"""

    def __init__(self) -> None:
        self._lock = threading.RLock()

    # ---------- 基础读写 ----------

    def _base_dir(self, workspace: str) -> Path:
        raw = str(workspace or "").strip()
        if not raw:
            return Path.home() / ".terails" / "collab"
        return Path(raw) / ".collab"

    def _read_json(self, path: Path, default: dict[str, Any]) -> dict[str, Any]:
        if not path.exists():
            return default
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else default
        except Exception:
            return default

    def _write_json(self, path: Path, data: dict[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(data, ensure_ascii=False, indent=2)
        tmp = path.with_suffix(path.suffix + f".{uuid.uuid4().hex[:6]}.tmp")
        tmp.write_text(text, encoding="utf-8")
        for attempt in range(6):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                time.sleep(0.05 * (attempt + 1))
        # 并发读写时目标文件可能被短暂占用，退化为直接覆盖
        try:
            path.write_text(text, encoding="utf-8")
        finally:
            try:
                tmp.unlink()
            except OSError:
                pass

    def _append_jsonl(self, path: Path, record: dict[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")

    def _read_jsonl(self, path: Path, limit: int = 50) -> list[dict[str, Any]]:
        if not path.exists():
            return []
        items: list[dict[str, Any]] = []
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except Exception:
            return []
        for line in lines[-max(1, limit) :]:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except Exception:
                continue
            if isinstance(rec, dict):
                items.append(rec)
        return items

    # ---------- Agent 心跳 ----------

    def heartbeat(self, workspace: str, agent: dict[str, Any]) -> dict[str, Any]:
        raw_id = str(agent.get("agent_id") or agent.get("id") or "").strip()
        if not raw_id:
            seed = f"{agent.get('client') or ''}-{agent.get('name') or ''}".strip("-")
            raw_id = seed or f"agt_{uuid.uuid4().hex[:8]}"
        agent_id = re.sub(r"[^a-z0-9._-]+", "-", raw_id.lower()).strip("-") or f"agt_{uuid.uuid4().hex[:8]}"
        with self._lock:
            path = self._base_dir(workspace) / "agents.json"
            data = self._read_json(path, {"agents": {}})
            agents = data.setdefault("agents", {})
            prev = agents.get(agent_id) or {}
            record = {
                "agent_id": agent_id,
                "name": str(agent.get("name") or prev.get("name") or agent_id),
                "role": str(agent.get("role") or prev.get("role") or "执行 Agent"),
                "model": str(agent.get("model") or prev.get("model") or ""),
                "client": str(agent.get("client") or prev.get("client") or ""),
                "integrated": bool(agent.get("integrated", prev.get("integrated", True))),
                "quota_status": str(agent.get("quota_status") or prev.get("quota_status") or "ok"),
                "presence_ttl_s": int(agent.get("presence_ttl_s", prev.get("presence_ttl_s", DEFAULT_PRESENCE_TTL_S)) or DEFAULT_PRESENCE_TTL_S),
                "ws_connected": bool(prev.get("ws_connected", False)),
                "status": str(agent.get("status") or "idle"),
                "task": str(agent.get("task") or ""),
                "tokens": int(agent.get("tokens", prev.get("tokens") or 0) or 0),
                "last_seen": _iso(),
                "first_seen": prev.get("first_seen") or _iso(),
            }
            agents[agent_id] = record
            self._write_json(path, data)
            return record

    def set_ws_presence(
        self,
        workspace: str,
        agent_id: str,
        connected: bool,
        meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """长连接在线状态：WebSocket 打开即在线，断开即离线，避免纯心跳误判。"""
        with self._lock:
            path = self._base_dir(workspace) / "agents.json"
            data = self._read_json(path, {"agents": {}})
            agents = data.setdefault("agents", {})
            rec = agents.get(agent_id)
            if not rec:
                return {"ok": False, "error": "Agent 未注册，请先发送心跳"}
            rec["ws_connected"] = bool(connected)
            if connected:
                rec["last_seen"] = _iso()
                for key in ("name", "role", "model", "client"):
                    if meta and meta.get(key):
                        rec[key] = str(meta[key])
            self._write_json(path, data)
            return {"ok": True, "agent": rec}

    # ---------- 写租约 ----------

    def _leases_path(self, workspace: str) -> Path:
        return self._base_dir(workspace) / "leases.json"

    def _load_leases(self, workspace: str) -> dict[str, Any]:
        data = self._read_json(self._leases_path(workspace), {"leases": {}, "conflicts": 0})
        data.setdefault("leases", {})
        data.setdefault("conflicts", 0)
        return data

    def _purge_expired(self, data: dict[str, Any]) -> None:
        now = _now()
        leases = data.get("leases", {})
        for key in list(leases.keys()):
            exp = _parse_iso(leases[key].get("expires_at", ""))
            if exp is not None and exp <= now:
                leases.pop(key, None)

    def acquire_lease(
        self,
        workspace: str,
        resource: str,
        owner: str,
        ttl_s: int = DEFAULT_LEASE_TTL_S,
        reason: str = "",
    ) -> dict[str, Any]:
        resource = str(resource).strip()
        owner = str(owner).strip()
        if not resource or not owner:
            return {"ok": False, "error": "resource 与 owner 不能为空"}
        ttl = max(30, int(ttl_s or DEFAULT_LEASE_TTL_S))
        with self._lock:
            data = self._load_leases(workspace)
            self._purge_expired(data)
            leases = data["leases"]
            current = leases.get(resource)
            if current and current.get("owner") != owner:
                data["conflicts"] = int(data.get("conflicts", 0)) + 1
                self._write_json(self._leases_path(workspace), data)
                return {
                    "ok": False,
                    "conflict": True,
                    "resource": resource,
                    "owner": current.get("owner"),
                    "expires_at": current.get("expires_at"),
                    "error": f"资源已被 {current.get('owner')} 持有写租约",
                }
            now = _now()
            record = {
                "resource": resource,
                "owner": owner,
                "mode": "write",
                "reason": str(reason or ""),
                "acquired_at": current.get("acquired_at") if current else _iso(now),
                "heartbeat_at": _iso(now),
                "ttl_s": ttl,
                "expires_at": _iso(now + timedelta(seconds=ttl)),
            }
            leases[resource] = record
            self._write_json(self._leases_path(workspace), data)
            return {"ok": True, "lease": record}

    def renew_lease(self, workspace: str, resource: str, owner: str) -> dict[str, Any]:
        with self._lock:
            data = self._load_leases(workspace)
            self._purge_expired(data)
            lease = data["leases"].get(str(resource).strip())
            if not lease or lease.get("owner") != owner:
                return {"ok": False, "error": "未找到属于该 Agent 的有效租约"}
            now = _now()
            lease["heartbeat_at"] = _iso(now)
            lease["expires_at"] = _iso(now + timedelta(seconds=int(lease.get("ttl_s") or DEFAULT_LEASE_TTL_S)))
            self._write_json(self._leases_path(workspace), data)
            return {"ok": True, "lease": lease}

    def release_lease(self, workspace: str, resource: str, owner: str) -> dict[str, Any]:
        with self._lock:
            data = self._load_leases(workspace)
            self._purge_expired(data)
            key = str(resource).strip()
            lease = data["leases"].get(key)
            if not lease:
                return {"ok": True, "released": False}
            if lease.get("owner") != owner:
                return {"ok": False, "error": "租约持有者不匹配，拒绝释放"}
            data["leases"].pop(key, None)
            self._write_json(self._leases_path(workspace), data)
            return {"ok": True, "released": True}

    # ---------- 黑板 ----------

    def register_artifact(self, workspace: str, artifact: dict[str, Any]) -> dict[str, Any]:
        path_value = str(artifact.get("path") or "").strip()
        if not path_value:
            return {"ok": False, "error": "path 不能为空"}
        with self._lock:
            path = self._base_dir(workspace) / "registry.json"
            data = self._read_json(path, {"artifacts": {}})
            artifacts = data.setdefault("artifacts", {})
            prev = artifacts.get(path_value) or {}
            version = int(artifact.get("version") or 0)
            if version <= 0:
                version = int(prev.get("version") or 0) + 1
            record = {
                "path": path_value,
                "kind": str(artifact.get("kind") or prev.get("kind") or "unknown"),
                "version": version,
                "crs": str(artifact.get("crs") or ""),
                "feature_count": artifact.get("feature_count"),
                "sha256": str(artifact.get("sha256") or ""),
                "produced_by": str(artifact.get("produced_by") or ""),
                "qa_status": str(artifact.get("qa_status") or "PENDING").upper(),
                "depends_on": [str(x) for x in (artifact.get("depends_on") or [])],
                "produced_at": _iso(),
            }
            artifacts[path_value] = record
            self._write_json(path, data)
            return {"ok": True, "artifact": record}

    # ---------- 消息与升级 ----------

    def add_message(
        self,
        workspace: str,
        content: str,
        role: str = "agent",
        agent_name: str = "Agent",
        kind: str = "note",
        target: str = "all",
    ) -> dict[str, Any]:
        rec = {
            "id": f"msg_{uuid.uuid4().hex[:8]}",
            "role": str(role or "agent"),
            "agent_name": str(agent_name or "Agent"),
            "kind": str(kind or "note"),
            "target": str(target or "all"),
            "content": str(content or ""),
            "created_at": _iso(),
        }
        with self._lock:
            self._append_jsonl(self._base_dir(workspace) / "messages.jsonl", rec)
        return rec

    def create_escalation(self, workspace: str, payload: dict[str, Any]) -> dict[str, Any]:
        rec = {
            "escalation_id": f"esc_{uuid.uuid4().hex[:8]}",
            "raised_by": str(payload.get("raised_by") or "领航鸟"),
            "topic": str(payload.get("topic") or ""),
            "options": payload.get("options") or [],
            "recommend": str(payload.get("recommend") or ""),
            "deadline": str(payload.get("deadline") or ""),
            "on_timeout": str(payload.get("on_timeout") or "保持 pending，只读任务可继续"),
            "status": "pending",
            "created_at": _iso(),
        }
        with self._lock:
            self._append_jsonl(self._base_dir(workspace) / "decisions.jsonl", rec)
        self.add_message(
            workspace,
            content=f"升级：{rec['topic']}（发起：{rec['raised_by']}）",
            role="agent",
            agent_name=rec["raised_by"],
            kind="escalation",
        )
        return rec

    # ---------- 汇总 ----------

    def snapshot(self, workspace: str, message_limit: int = 60) -> dict[str, Any]:
        with self._lock:
            base = self._base_dir(workspace)
            agents_raw = self._read_json(base / "agents.json", {"agents": {}}).get("agents", {})
            leases_data = self._load_leases(workspace)
            leases_raw = leases_data.get("leases", {})
            artifacts_raw = self._read_json(base / "registry.json", {"artifacts": {}}).get("artifacts", {})
            messages = self._read_jsonl(base / "messages.jsonl", limit=message_limit)
            decisions = self._read_jsonl(base / "decisions.jsonl", limit=30)

            now = _now()
            agents = []
            for rec in agents_raw.values():
                if rec.get("integrated", True) is False:
                    continue
                seen = _parse_iso(rec.get("last_seen", ""))
                age = int((now - seen).total_seconds()) if seen else None
                ttl = int(rec.get("presence_ttl_s") or DEFAULT_PRESENCE_TTL_S)
                ws_on = bool(rec.get("ws_connected")) and (age is not None and age <= max(ttl, 600))
                is_online = ws_on or (age is not None and age <= ttl)
                quota = str(rec.get("quota_status") or "ok")
                if is_online:
                    presence = "online"
                    offline_reason = ""
                else:
                    presence = "offline"
                    offline_reason = "额度用尽" if quota == "exhausted" else "心跳超时"
                item = dict(rec)
                item["online"] = is_online
                item["presence"] = presence
                item["offline_reason"] = offline_reason
                item["seconds_since_seen"] = age
                agents.append(item)
            agents.sort(key=lambda x: (not x.get("online"), x.get("name") or ""))

            leases = []
            for rec in leases_raw.values():
                exp = _parse_iso(rec.get("expires_at", ""))
                if exp is None or exp <= now:
                    continue
                item = dict(rec)
                item["remaining_s"] = max(0, int((exp - now).total_seconds()))
                leases.append(item)
            leases.sort(key=lambda x: x.get("expires_at") or "")

            artifacts = list(artifacts_raw.values())
            artifacts.sort(key=lambda x: x.get("produced_at") or "", reverse=True)

            tokens_total = sum(int(a.get("tokens") or 0) for a in agents)
            return {
                "ok": True,
                "workspace": str(workspace or ""),
                "agents": agents,
                "leases": leases,
                "artifacts": artifacts,
                "messages": messages,
                "decisions": decisions,
                "stats": {
                    "online_agents": sum(1 for a in agents if a.get("online")),
                    "total_agents": len(agents),
                    "active_leases": len(leases),
                    "artifacts": len(artifacts),
                    "messages": len(messages),
                    "conflicts_blocked": int(leases_data.get("conflicts", 0)),
                    "tokens_total": tokens_total,
                },
            }


collab_store = CollabStore()
