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
DEFAULT_PRESENCE_TTL_S = 600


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


def _as_list(value: Any) -> list[str]:
    """把逗号/分号/换行分隔的字符串或列表统一成去空的字符串列表。"""
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        parts = [str(item) for item in value]
    else:
        parts = re.split(r"[,，;；\n]+", str(value))
    return [part.strip() for part in parts if part.strip()]


def _norm_scope(value: str) -> str:
    return str(value or "").strip().replace("\\", "/").rstrip("/").lower()


def _scopes_overlap(left: list[str], right: list[str]) -> bool:
    """按独占资源名判定冲突；前缀目录视为同一资源。"""
    lhs = {_norm_scope(item) for item in left if _norm_scope(item)}
    rhs = {_norm_scope(item) for item in right if _norm_scope(item)}
    for a in lhs:
        for b in rhs:
            if a == b or a.startswith(b + "/") or b.startswith(a + "/"):
                return True
    return False


class CollabStore:
    """工作区级协作状态存储，线程安全。"""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        # 长连接在场状态只存内存：进程重启即清空，杜绝 ws_connected 落盘残留
        self._ws_online: set[tuple[str, str]] = set()
        # 本进程内曾经连过 WS 的 Agent；断开后用于立即判离线
        self._ws_seen: set[tuple[str, str]] = set()

    # ---------- 基础读写 ----------

    def _base_dir(self, workspace: str) -> Path:
        raw = str(workspace or "").strip()
        if not raw:
            return Path.home() / ".terails" / "collab"
        return Path(raw) / ".collab"

    def _ws_key(self, workspace: str, agent_id: str) -> tuple[str, str]:
        return (os.path.normcase(str(self._base_dir(workspace))), str(agent_id or "").lower())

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

    def heartbeat(self, workspace: str, agent: dict[str, Any], *, via_ws: bool = False) -> dict[str, Any]:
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

            interval_raw = agent.get("heartbeat_interval_s")
            interval = int(prev.get("heartbeat_interval_s", 0) if interval_raw is None else interval_raw or 0)
            ttl_raw = agent.get("presence_ttl_s")
            requested_ttl = int(prev.get("presence_ttl_s", 0) if ttl_raw is None else ttl_raw or 0)
            ttl = max(requested_ttl or DEFAULT_PRESENCE_TTL_S, interval * 2 if interval else 0)

            integrated_raw = agent.get("integrated")
            integrated = bool(prev.get("integrated", True) if integrated_raw is None else integrated_raw)

            quota_raw = agent.get("quota_status")
            if quota_raw is None:
                quota = str(prev.get("quota_status") or "ok")
            else:
                quota = str(quota_raw or prev.get("quota_status") or "ok")

            status_raw = agent.get("status")
            if status_raw is None:
                status = str(prev.get("status") or "idle")
            else:
                status = str(status_raw or "idle")

            task_raw = agent.get("task")
            if task_raw is None:
                task = str(prev.get("task") or "")
            else:
                task = str(task_raw or "")

            tokens_raw = agent.get("tokens")
            if tokens_raw is None:
                tokens = int(prev.get("tokens") or 0)
            else:
                tokens = int(tokens_raw or 0)

            record = {
                "agent_id": agent_id,
                "name": str(agent.get("name") or prev.get("name") or agent_id),
                "role": str(agent.get("role") or prev.get("role") or "执行 Agent"),
                "model": str(agent.get("model") or prev.get("model") or ""),
                "client": str(agent.get("client") or prev.get("client") or ""),
                "integrated": integrated,
                "quota_status": quota,
                "presence_ttl_s": max(30, ttl),
                "heartbeat_interval_s": interval,
                "status": status,
                "task": task,
                "tokens": tokens,
                "last_seen": _iso(),
                "first_seen": prev.get("first_seen") or _iso(),
            }
            agents[agent_id] = record
            key = self._ws_key(workspace, agent_id)
            # WS 断开后若改走 HTTP 心跳，视为显式回退到轮询模式；仍在 WS 在线时不清除
            if not via_ws and key not in self._ws_online:
                self._ws_seen.discard(key)
            self._write_json(path, data)
            return record

    def set_ws_presence(
        self,
        workspace: str,
        agent_id: str,
        connected: bool,
        meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """长连接在场状态只存内存：连接即在线，断开即离线，重启不残留。"""
        with self._lock:
            path = self._base_dir(workspace) / "agents.json"
            data = self._read_json(path, {"agents": {}})
            agents = data.setdefault("agents", {})
            rec = agents.get(agent_id)
            if not rec:
                return {"ok": False, "error": "Agent 未注册，请先发送心跳"}
            key = self._ws_key(workspace, agent_id)
            if connected:
                self._ws_online.add(key)
                self._ws_seen.add(key)
                rec["last_seen"] = _iso()
                for field in ("name", "role", "model", "client"):
                    if meta and meta.get(field):
                        rec[field] = str(meta[field])
            else:
                self._ws_online.discard(key)
                # 保留 _ws_seen：快照据此立即判“长连接已断开”
            self._write_json(path, data)
            return {"ok": True, "agent": rec}

    def _touch_agent(self, workspace: str, owner: str, meta: dict[str, Any] | None = None) -> None:
        """任一写操作都刷新 last_seen，避免把“在写”误判成“心跳超时”。"""
        key = str(owner or "").strip()
        if not key or key in {"我", "用户", "系统"}:
            return
        with self._lock:
            path = self._base_dir(workspace) / "agents.json"
            data = self._read_json(path, {"agents": {}})
            agents = data.setdefault("agents", {})
            rec = agents.get(key)
            if rec is None:
                for candidate in agents.values():
                    if str(candidate.get("name") or "") == key:
                        rec = candidate
                        break
            if rec is None:
                return
            rec["last_seen"] = _iso()
            if meta:
                for name in ("name", "role", "model", "client", "task"):
                    if meta.get(name):
                        rec[name] = str(meta[name])
                if meta.get("quota_status"):
                    rec["quota_status"] = str(meta["quota_status"])
                if meta.get("integrated") is not None:
                    rec["integrated"] = bool(meta["integrated"])
            self._write_json(path, data)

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
            self._touch_agent(workspace, owner)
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
            self._touch_agent(workspace, owner)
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
            self._touch_agent(workspace, owner)
            return {"ok": True, "released": True}

    def check_lease(self, workspace: str, resource: str) -> dict[str, Any]:
        key = str(resource or "").strip()
        with self._lock:
            data = self._load_leases(workspace)
            self._purge_expired(data)
            lease = data["leases"].get(key)
            if not lease:
                return {"ok": True, "held": False, "resource": key}
            exp = _parse_iso(lease.get("expires_at", ""))
            remaining = max(0, int((exp - _now()).total_seconds())) if exp else 0
            return {
                "ok": True,
                "held": True,
                "resource": key,
                "owner": lease.get("owner") or "",
                "expires_at": lease.get("expires_at") or "",
                "remaining_s": remaining,
            }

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
            self._touch_agent(workspace, record.get("produced_by", ""))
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
        if rec["role"] != "user":
            self._touch_agent(workspace, rec["agent_name"])
        return rec

    def create_escalation(self, workspace: str, payload: dict[str, Any]) -> dict[str, Any]:
        rec = {
            "escalation_id": f"esc_{uuid.uuid4().hex[:8]}",
            "raised_by": str(payload.get("raised_by") or "协调 Agent"),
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

    # ---------- 任务卡与自主认领 ----------
    # 任务单落在 tasks.json，认领锁复用 leases.json 的 task/T-0x 租约。
    # 规则见 docs/TASK_CLAIM_PROTOCOL.md：一个任务只有一个持有者，认领即承诺。

    def _tasks_path(self, workspace: str) -> Path:
        return self._base_dir(workspace) / "tasks.json"

    def _load_tasks(self, workspace: str) -> dict[str, Any]:
        data = self._read_json(self._tasks_path(workspace), {"tasks": {}, "next_id": 1})
        data.setdefault("tasks", {})
        data.setdefault("next_id", 1)
        return data

    def _agent_record(self, workspace: str, owner: str) -> dict[str, Any] | None:
        agents = self._read_json(self._base_dir(workspace) / "agents.json", {"agents": {}}).get("agents", {})
        key = str(owner or "").strip()
        if key in agents:
            return agents[key]
        for rec in agents.values():
            if str(rec.get("name") or "") == key:
                return rec
        return None

    def _purge_task_claims(self, data: dict[str, Any], workspace: str) -> list[dict[str, Any]]:
        """认领租约过期即回池，记录 attempted_by，换人执行。"""
        now = _now()
        released: list[dict[str, Any]] = []
        for task in data.get("tasks", {}).values():
            if task.get("status") != "running":
                continue
            exp = _parse_iso(task.get("claim_expires_at", ""))
            if exp is None or exp > now:
                continue
            holder = str(task.get("claimed_by") or "")
            if holder:
                self.release_lease(workspace, f"task/{task['task_id']}", holder)
            task["status"] = "pending"
            task["claimed_by"] = ""
            task["claimed_by_id"] = ""
            task["claimed_at"] = ""
            task["claim_expires_at"] = ""
            task["last_release_reason"] = "认领租约过期，已回池"
            task["updated_at"] = _iso(now)
            released.append(task)
        return released

    @staticmethod
    def _task_holder(task: dict[str, Any], owner: str) -> bool:
        key = str(owner or "").strip()
        return key in {str(task.get("claimed_by") or ""), str(task.get("claimed_by_id") or "")}

    def create_task(self, workspace: str, payload: dict[str, Any]) -> dict[str, Any]:
        goal = str(payload.get("goal") or "").strip()
        if not goal:
            return {"ok": False, "error": "goal 不能为空"}
        with self._lock:
            data = self._load_tasks(workspace)
            tasks = data["tasks"]
            for task in self._purge_task_claims(data, workspace):
                self.add_message(
                    workspace,
                    content=f"[release] {task['task_id']} 认领超时，任务已回池",
                    role="agent",
                    agent_name=task.get("attempted_by", ["系统"])[-1] if task.get("attempted_by") else "系统",
                    kind="release",
                )
            task_id = str(payload.get("task_id") or "").strip().upper()
            if task_id and task_id in tasks:
                return {"ok": False, "error": f"任务号 {task_id} 已存在"}
            if not task_id:
                seq = max(1, int(data.get("next_id") or 1))
                while True:
                    candidate = f"T-{seq:02d}"
                    if candidate not in tasks:
                        task_id = candidate
                        data["next_id"] = seq + 1
                        break
                    seq += 1
            now = _iso()
            record = {
                "task_id": task_id,
                "goal": goal,
                "scope": _as_list(payload.get("scope")),
                "depends_on": _as_list(payload.get("depends_on")),
                "verify": str(payload.get("verify") or ""),
                "capability": str(payload.get("capability") or ""),
                "budget": str(payload.get("budget") or ""),
                "status": "pending",
                "created_by": str(payload.get("created_by") or "我"),
                "created_at": now,
                "updated_at": now,
                "claimed_by": "",
                "claimed_by_id": "",
                "claimed_at": "",
                "claim_expires_at": "",
                "attempted_by": [],
                "result": "",
                "completed_at": "",
                "last_release_reason": "",
            }
            tasks[task_id] = record
            self._write_json(self._tasks_path(workspace), data)
            scope_text = "、".join(record["scope"]) or "未限定"
            self.add_message(
                workspace,
                content=f"[task] {task_id} {goal}\nscope：{scope_text}",
                role=str(payload.get("role") or "user"),
                agent_name=str(payload.get("created_by") or "我"),
                kind="task",
            )
            return {"ok": True, "task": record}

    def claim_task(
        self,
        workspace: str,
        task_id: str,
        owner: str,
        ttl_s: int = DEFAULT_LEASE_TTL_S,
        note: str = "",
    ) -> dict[str, Any]:
        tid = str(task_id or "").strip().upper()
        owner = str(owner or "").strip()
        if not tid or not owner:
            return {"ok": False, "error": "task_id 与 owner 不能为空"}
        ttl = max(30, int(ttl_s or DEFAULT_LEASE_TTL_S))
        with self._lock:
            data = self._load_tasks(workspace)
            for task in self._purge_task_claims(data, workspace):
                self.add_message(
                    workspace,
                    content=f"[release] {task['task_id']} 认领超时，任务已回池",
                    role="agent",
                    agent_name=task.get("attempted_by", ["系统"])[-1] if task.get("attempted_by") else "系统",
                    kind="release",
                )
            task = data["tasks"].get(tid)
            if not task:
                return {"ok": False, "error": f"任务 {tid} 不存在"}
            if task.get("status") == "done":
                return {"ok": False, "error": f"任务 {tid} 已完成"}
            if task.get("status") == "running":
                if self._task_holder(task, owner):
                    holder = str(task.get("claimed_by") or owner)
                    lease = self.renew_lease(workspace, f"task/{tid}", holder)
                    if not lease.get("ok"):
                        lease = self.acquire_lease(workspace, f"task/{tid}", holder, ttl, note or task.get("goal", ""))
                    if not lease.get("ok"):
                        return lease
                    task["claim_expires_at"] = str(lease.get("lease", {}).get("expires_at") or "")
                    task["updated_at"] = _iso()
                    self._write_json(self._tasks_path(workspace), data)
                    return {"ok": True, "renewed": True, "task": task, "lease": lease.get("lease")}
                return {
                    "ok": False,
                    "conflict": True,
                    "task_id": tid,
                    "owner": task.get("claimed_by"),
                    "expires_at": task.get("claim_expires_at"),
                    "error": f"任务 {tid} 已被 {task.get('claimed_by')} 认领，请排队",
                }

            agent = self._agent_record(workspace, owner)
            if agent is None:
                return {"ok": False, "error": "Agent 未注册：请先 POST /api/collab/heartbeat"}
            if agent.get("integrated", True) is False:
                return {"ok": False, "error": "该 Agent 尚未完成项目对接，不能认领任务"}
            if str(agent.get("quota_status") or "ok") != "ok":
                return {"ok": False, "error": "该 Agent 额度不可用，不能认领任务"}

            pending_deps = [
                dep for dep in _as_list(task.get("depends_on"))
                if str(data["tasks"].get(dep.upper(), {}).get("status") or "") != "done"
            ]
            if pending_deps:
                return {"ok": False, "error": f"前置任务未完成：{'、'.join(pending_deps)}"}

            my_scope = _as_list(task.get("scope"))
            for other in data["tasks"].values():
                if other.get("task_id") == tid or other.get("status") != "running":
                    continue
                if _scopes_overlap(my_scope, _as_list(other.get("scope"))):
                    return {
                        "ok": False,
                        "conflict": True,
                        "task_id": other.get("task_id"),
                        "owner": other.get("claimed_by"),
                        "error": f"scope 与 {other.get('task_id')} 重叠，禁止并行写入",
                    }

            owner_name = str(agent.get("name") or owner)
            owner_id = str(agent.get("agent_id") or owner)
            lease = self.acquire_lease(
                workspace,
                f"task/{tid}",
                owner_name,
                ttl,
                note or f"认领 {tid}：{task.get('goal')}",
            )
            if not lease.get("ok"):
                return lease
            now = _iso()
            attempts = list(task.get("attempted_by") or [])
            if owner_name not in attempts:
                attempts.append(owner_name)
            task.update(
                {
                    "status": "running",
                    "claimed_by": owner_name,
                    "claimed_by_id": owner_id,
                    "claimed_at": now,
                    "claim_expires_at": str(lease.get("lease", {}).get("expires_at") or ""),
                    "updated_at": now,
                    "attempted_by": attempts,
                }
            )
            self._write_json(self._tasks_path(workspace), data)
            scope_text = "、".join(my_scope) or "未限定"
            minutes = max(1, ttl // 60)
            self.add_message(
                workspace,
                content=(
                    f"[claim] {tid} 已认领 · {owner_name} · 预计 {minutes} 分钟 · scope：{scope_text}"
                    + (f"\n{note}" if note else "")
                ),
                role="agent",
                agent_name=owner_name,
                kind="claim",
            )
            return {"ok": True, "task": task, "lease": lease.get("lease")}

    def renew_task(
        self,
        workspace: str,
        task_id: str,
        owner: str,
        ttl_s: int = DEFAULT_LEASE_TTL_S,
    ) -> dict[str, Any]:
        tid = str(task_id or "").strip().upper()
        ttl = max(30, int(ttl_s or DEFAULT_LEASE_TTL_S))
        with self._lock:
            data = self._load_tasks(workspace)
            self._purge_task_claims(data, workspace)
            task = data["tasks"].get(tid)
            if not task:
                return {"ok": False, "error": f"任务 {tid} 不存在"}
            if task.get("status") != "running" or not self._task_holder(task, owner):
                return {"ok": False, "error": "只有当前持有者可以续约"}
            holder = str(task.get("claimed_by") or owner)
            lease = self.renew_lease(workspace, f"task/{tid}", holder)
            if not lease.get("ok"):
                lease = self.acquire_lease(workspace, f"task/{tid}", holder, ttl, task.get("goal", ""))
            if not lease.get("ok"):
                return lease
            task["claim_expires_at"] = str(lease.get("lease", {}).get("expires_at") or "")
            task["updated_at"] = _iso()
            self._write_json(self._tasks_path(workspace), data)
            return {"ok": True, "task": task, "lease": lease.get("lease")}

    def complete_task(
        self,
        workspace: str,
        task_id: str,
        owner: str,
        result: str = "",
        artifact_path: str = "",
    ) -> dict[str, Any]:
        tid = str(task_id or "").strip().upper()
        with self._lock:
            data = self._load_tasks(workspace)
            self._purge_task_claims(data, workspace)
            task = data["tasks"].get(tid)
            if not task:
                return {"ok": False, "error": f"任务 {tid} 不存在"}
            if task.get("status") == "done":
                return {"ok": False, "error": f"任务 {tid} 已完成"}
            if task.get("status") != "running" or not self._task_holder(task, owner):
                return {"ok": False, "error": "只有当前持有者可以完成任务"}
            holder = str(task.get("claimed_by") or owner)
            now = _iso()
            task.update(
                {
                    "status": "done",
                    "result": str(result or ""),
                    "artifact_path": str(artifact_path or ""),
                    "completed_at": now,
                    "claim_expires_at": "",
                    "updated_at": now,
                }
            )
            self.release_lease(workspace, f"task/{tid}", holder)
            self._write_json(self._tasks_path(workspace), data)
            body = f"[done] {tid} 完成 · {holder}"
            if result:
                body += f"\n结果：{result}"
            self.add_message(workspace, content=body, role="agent", agent_name=holder, kind="done")
            return {"ok": True, "task": task}

    def release_task(
        self,
        workspace: str,
        task_id: str,
        owner: str,
        reason: str = "",
    ) -> dict[str, Any]:
        tid = str(task_id or "").strip().upper()
        with self._lock:
            data = self._load_tasks(workspace)
            self._purge_task_claims(data, workspace)
            task = data["tasks"].get(tid)
            if not task:
                return {"ok": False, "error": f"任务 {tid} 不存在"}
            if task.get("status") != "running" or not self._task_holder(task, owner):
                return {"ok": False, "error": "只有当前持有者可以释放任务"}
            holder = str(task.get("claimed_by") or owner)
            task.update(
                {
                    "status": "pending",
                    "claimed_by": "",
                    "claimed_by_id": "",
                    "claimed_at": "",
                    "claim_expires_at": "",
                    "last_release_reason": str(reason or "持有者主动释放"),
                    "updated_at": _iso(),
                }
            )
            self.release_lease(workspace, f"task/{tid}", holder)
            self._write_json(self._tasks_path(workspace), data)
            self.add_message(
                workspace,
                content=f"[release] {tid} 已释放 · {holder}" + (f" · {reason}" if reason else ""),
                role="agent",
                agent_name=holder,
                kind="release",
            )
            return {"ok": True, "task": task}

    # ---------- 汇总 ----------

    def snapshot(self, workspace: str, message_limit: int = 60) -> dict[str, Any]:
        with self._lock:
            base = self._base_dir(workspace)
            agents_raw = self._read_json(base / "agents.json", {"agents": {}}).get("agents", {})
            leases_data = self._load_leases(workspace)
            leases_raw = leases_data.get("leases", {})
            artifacts_raw = self._read_json(base / "registry.json", {"artifacts": {}}).get("artifacts", {})
            tasks_data = self._load_tasks(workspace)
            released_tasks = self._purge_task_claims(tasks_data, workspace)
            if released_tasks:
                self._write_json(self._tasks_path(workspace), tasks_data)
                for task in released_tasks:
                    self.add_message(
                        workspace,
                        content=f"[release] {task['task_id']} 认领超时，任务已回池",
                        role="agent",
                        agent_name=(task.get("attempted_by") or ["系统"])[-1],
                        kind="release",
                    )
            messages = self._read_jsonl(base / "messages.jsonl", limit=message_limit)
            decisions = self._read_jsonl(base / "decisions.jsonl", limit=30)

            now = _now()
            active_lease_owners = {
                str(rec.get("owner") or "")
                for rec in leases_raw.values()
                if (_parse_iso(rec.get("expires_at", "")) or now) > now
            }
            running_task_owners = {
                str(rec.get("claimed_by") or "")
                for rec in tasks_data.get("tasks", {}).values()
                if rec.get("status") == "running"
            }
            busy_owners = {name for name in (active_lease_owners | running_task_owners) if name}

            agents = []
            for rec in agents_raw.values():
                if rec.get("integrated", True) is False:
                    continue
                seen = _parse_iso(rec.get("last_seen", ""))
                age = int((now - seen).total_seconds()) if seen else None
                ttl = int(rec.get("presence_ttl_s") or DEFAULT_PRESENCE_TTL_S)
                ws_key = self._ws_key(workspace, str(rec.get("agent_id") or ""))
                ws_on = ws_key in self._ws_online
                # 本进程内连过 WS 且当前不在线：立即离线，不再给 TTL 宽限
                ws_dropped = (ws_key in self._ws_seen) and not ws_on
                quota = str(rec.get("quota_status") or "ok")
                owner_keys = {str(rec.get("agent_id") or ""), str(rec.get("name") or "")}
                busy = bool(busy_owners & owner_keys)
                if quota == "exhausted":
                    presence, offline_reason, is_online = "offline", "额度用尽", False
                elif ws_on:
                    presence, offline_reason, is_online = "online", "", True
                elif ws_dropped:
                    presence, offline_reason, is_online = "offline", "长连接已断开", False
                elif age is not None and age <= ttl:
                    presence, offline_reason, is_online = "online", "", True
                elif busy:
                    presence, offline_reason, is_online = "stale", "", False
                else:
                    presence, offline_reason, is_online = "offline", "心跳超时", False
                item = dict(rec)
                item["online"] = is_online
                item["presence"] = presence
                item["presence_label"] = {"online": "在线", "stale": "挂起", "offline": "离线"}[presence]
                item["offline_reason"] = offline_reason
                item["has_lease"] = bool(active_lease_owners & owner_keys)
                item["has_task"] = bool(running_task_owners & owner_keys)
                item["seconds_since_seen"] = age
                item["ws_online"] = ws_on
                item["ws_dropped"] = ws_dropped
                agents.append(item)
            agents.sort(
                key=lambda x: (
                    {"online": 0, "stale": 1, "offline": 2}.get(x.get("presence"), 9),
                    x.get("name") or "",
                )
            )

            leases = []
            for rec in leases_raw.values():
                exp = _parse_iso(rec.get("expires_at", ""))
                if exp is None or exp <= now:
                    continue
                item = dict(rec)
                item["remaining_s"] = max(0, int((exp - now).total_seconds()))
                leases.append(item)
            leases.sort(key=lambda x: x.get("expires_at") or "")
            active_writers = {str(rec.get("owner") or "") for rec in leases}
            web_writers = {
                str(rec.get("owner") or "")
                for rec in leases
                if str(rec.get("resource") or "").replace("\\", "/").startswith("terails/web/")
            }

            artifacts = list(artifacts_raw.values())
            artifacts.sort(key=lambda x: x.get("produced_at") or "", reverse=True)

            tasks = []
            task_order = {"running": 0, "pending": 1, "blocked": 2, "done": 3}
            for rec in tasks_data.get("tasks", {}).values():
                item = dict(rec)
                exp = _parse_iso(item.get("claim_expires_at", ""))
                item["remaining_s"] = max(0, int((exp - now).total_seconds())) if exp else 0
                tasks.append(item)
            tasks.sort(key=lambda x: (task_order.get(x.get("status"), 9), x.get("task_id") or ""))

            tokens_total = sum(int(a.get("tokens") or 0) for a in agents)
            task_stats = {status: sum(1 for t in tasks if t.get("status") == status) for status in ("pending", "running", "done", "blocked")}
            return {
                "ok": True,
                "workspace": str(workspace or ""),
                "agents": agents,
                "leases": leases,
                "artifacts": artifacts,
                "tasks": tasks,
                "messages": messages,
                "decisions": decisions,
                "stats": {
                    "online_agents": sum(1 for a in agents if a.get("presence") == "online"),
                    "stale_agents": sum(1 for a in agents if a.get("presence") == "stale"),
                    "in_progress_agents": len({name for name in running_task_owners if name}),
                    "active_writers": len({name for name in active_writers if name}),
                    "web_writers": len({name for name in web_writers if name}),
                    "total_agents": len(agents),
                    "active_leases": len(leases),
                    "artifacts": len(artifacts),
                    "messages": len(messages),
                    "tasks_pending": task_stats["pending"],
                    "tasks_running": task_stats["running"],
                    "tasks_done": task_stats["done"],
                    "tasks_blocked": task_stats["blocked"],
                    "open_tasks": task_stats["pending"] + task_stats["running"] + task_stats["blocked"],
                    "conflicts_blocked": int(leases_data.get("conflicts", 0)),
                    "tokens_total": tokens_total,
                },
            }


collab_store = CollabStore()
