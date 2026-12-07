"""多 Agent 协作状态层：写意图、黑板、消息与升级记录。

设计原则（对应 docs/MULTI_AGENT_COLLABORATION.md）：
- 状态落在工作区 `.collab/` 下，与原始数据隔离，不写入任何业务数据。
- 主树与所有 linked worktree（`wt-Axx`）共享同一份 `.collab/`：经 `git-common-dir`
  归一化到主仓库根，否则各树各写一份 `tasks.json`，认领在 A 树、B 树查不到。
- 单写多读（方案 A）：**任务即写意图**——`running` 任务的 `scope` 就是当前占用，
  不再单独维护租约生命周期；`/api/collab/lease/*` 仅作老客户端兼容保留。
- 黑板只认已登记版本：产物带版本、哈希与 QA 状态。
- 仅记录与裁决，不代替 Agent 执行分析。
"""

from __future__ import annotations

import json
import os
import posixpath
import re
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

DEFAULT_LEASE_TTL_S = 900
# 在场有效期：300 秒 ≈ 10 个 30s 心跳窗口，够容忍两次丢包；再长就会出现
# 「进程已被杀、界面还显示在线一小时」的假象。
DEFAULT_PRESENCE_TTL_S = 300
# 客户端自带 TTL 时给个上限：老版本客户端报 3600，判定时按 900 截断（记录仍原样保存，
# 便于排查「它到底以为自己多久没心跳」）。
MAX_PRESENCE_TTL_S = 900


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
    """路径归一：反斜杠改斜杠、消掉 `./` 与 `a/../`、去尾部斜杠、统一小写。

    冲突判定、scope 微胶囊、预检回包都走这一个口径，避免「`./app.js` 与 `app.js`
    不算同一个文件」这类假阴性——Windows 下大小写不敏感，统一 lower 才能对齐。
    """
    text = str(value or "").strip().replace("\\", "/")
    if not text:
        return ""
    text = posixpath.normpath(text)
    if text in ("", ".", "/"):
        return ""
    return text.lstrip("/").lower()


def _scope_hit(raw: list[str], scope: list[str]) -> str:
    """返回第一对与 `scope` 重叠的请求路径原文；无重叠返回空串。

    重叠含两种情况：同一文件，或一方是另一方的目录前缀（写 `terails/web` 与写
    `terails/web/app.js` 会互相踩）。
    """
    wanted = [(_norm_scope(item), str(item)) for item in raw if _norm_scope(item)]
    existing = [_norm_scope(item) for item in scope if _norm_scope(item)]
    for norm, original in wanted:
        for other in existing:
            if norm == other or norm.startswith(other + "/") or other.startswith(norm + "/"):
                return original
    return ""


def _scopes_overlap(left: list[str], right: list[str]) -> bool:
    """按独占资源名判定冲突；前缀目录视为同一资源。"""
    return bool(_scope_hit(list(left or []), list(right or [])))


def _git_common_root(start: Path) -> Path | None:
    """向上找到 `.git`，返回**主仓库根**；linked worktree 经 `commondir` 归一。

    不走 `git rev-parse` 子进程：桌面端可能在无 git 的机器上跑，而且每次心跳都
    起进程太贵。`.git` 是目录即普通仓库；是文件则内容为 `gitdir: <path>`，
    worktree 的 `<path>/commondir` 指回主仓库 `.git`，其父目录即主树根。
    """
    cur = start
    for _ in range(16):
        dot = cur / ".git"
        if dot.is_dir():
            return cur
        if dot.is_file():
            try:
                text = dot.read_text(encoding="utf-8", errors="replace").strip()
            except OSError:
                return None
            if not text.lower().startswith("gitdir:"):
                return None
            raw = text.split(":", 1)[1].strip().strip('"')
            if not raw:
                return None
            gitdir = Path(raw)
            if not gitdir.is_absolute():
                gitdir = cur / gitdir
            common = gitdir
            try:
                cd = (gitdir / "commondir").read_text(encoding="utf-8", errors="replace").strip()
                if cd:
                    common = gitdir / cd
            except OSError:
                pass
            try:
                common = Path(os.path.normpath(str(common)))
            except (OSError, ValueError):
                return None
            return common.parent if common.name.lower() == ".git" else None
        parent = cur.parent
        if parent == cur:
            break
        cur = parent
    return None


def _intent_from_task(task: dict[str, Any], now: datetime) -> dict[str, Any] | None:
    """把 `running` 任务折成一条写意图；非 running / 认领已过期返回 None。

    方案 A 的单一事实源就在这里：没有 leases.json 里的第二份锁，任务结束即意图消失。
    """
    if task.get("status") != "running":
        return None
    exp = _parse_iso(task.get("claim_expires_at", ""))
    if exp is None or exp <= now:
        return None
    claimed = _parse_iso(task.get("claimed_at", ""))
    ttl = max(0, int((exp - claimed).total_seconds())) if claimed else 0
    scope = _as_list(task.get("scope"))
    return {
        "task_id": str(task.get("task_id") or ""),
        "owner": str(task.get("claimed_by") or ""),
        "owner_id": str(task.get("claimed_by_id") or ""),
        "goal": str(task.get("goal") or ""),
        "scope": scope,
        "scope_norm": [_norm_scope(item) for item in scope],
        "acquired_at": str(task.get("claimed_at") or ""),
        "expires_at": str(task.get("claim_expires_at") or ""),
        "remaining_s": max(0, int((exp - now).total_seconds())),
        "ttl_s": ttl,
    }


class CollabStore:
    """工作区级协作状态存储，线程安全。"""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        # 长连接在场状态只存内存：进程重启即清空，杜绝 ws_connected 落盘后残留成“永远在线”
        self._ws_online: set[tuple[str, str]] = set()
        # 本进程内见过 WS 的 Agent：断开后据此立即判离线，不再给 TTL 宽限
        self._ws_seen: set[tuple[str, str]] = set()

    # ---------- 基础读写 ----------

    def _base_dir(self, workspace: str) -> Path:
        """协作状态目录：`<主仓库根>/.collab`。

        传入路径只要是 Git 仓库或 linked worktree 里的任意子目录，都归一化到主树根；
        主树与 `wt-A01/wt-A02` 于是共用一份 `agents.json` / `tasks.json`。不是仓库时
        （测试的 tmp_path、纯数据目录）保持原行为，落在 `<workspace>/.collab`。
        """
        raw = str(workspace or "").strip()
        if not raw:
            return Path.home() / ".terails" / "collab"
        try:
            root = Path(raw).expanduser().resolve()
        except OSError:
            root = Path(os.path.abspath(raw))
        shared = _git_common_root(root)
        return (shared or root) / ".collab"

    def _ws_key(self, workspace: str, agent_id: str) -> tuple[str, str]:
        """长连接在场状态的键：**归一化后的协作目录** + agent_id（忽略大小写）。

        用 `_base_dir` 而不是原始 `workspace`：同一 Agent 在主树连 WS、在工作树查
        `/api/collab/state` 时，两边必须算出同一个键，否则「连着却显示离线」。
        """
        return (os.path.normcase(str(self._base_dir(workspace))), str(agent_id or "").lower())

    def _prune_ws_memory(self, base: Path, agent_ids: set[str]) -> None:
        """丢掉已不在册的 Agent 的内存在场标记。

        `_ws_seen` 只增不减的话，长跑进程里每换一批 `agt_<uuid>` 就漏一点；这里按
        当前 agents.json 收敛。agents.json 读空时**不**修剪，否则一次瞬时读失败会把
        仍然活着的长连接标记清掉、全体误判离线且再也回不来。
        """
        prefix = os.path.normcase(str(base))
        self._ws_online = {k for k in self._ws_online if k[0] != prefix or k[1] in agent_ids}
        self._ws_seen = {k for k in self._ws_seen if k[0] != prefix or k[1] in agent_ids}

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
        """Agent 心跳；`agent` 里没给的字段一律沿用上一条记录。

        调用方常常只想说“我还活着”，以前每跳一次就把 status 重置成 idle、把
        presence_ttl_s 重置成 600、tokens 清零——这些字段必须保留 prev。
        `via_ws=True` 表示这次心跳来自长连接通道，不参与“回退到轮询”的判定。
        """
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

            def keep(field: str, default: Any = None) -> Any:
                """字段缺省（None / 根本没给）时取上一条记录的值。"""
                value = agent.get(field)
                return prev.get(field, default) if value is None else value

            interval = int(keep("heartbeat_interval_s", 0) or 0)
            requested_ttl = int(keep("presence_ttl_s", 0) or 0)
            ttl = max(requested_ttl or DEFAULT_PRESENCE_TTL_S, interval * 2 if interval else 0)
            prev_sid = str(prev.get("session_id") or "").strip()
            new_sid = str(keep("session_id") or "").strip()
            session_switched = bool(prev_sid and new_sid and prev_sid != new_sid)
            record = {
                "agent_id": agent_id,
                "name": str(agent.get("name") or prev.get("name") or agent_id),
                "role": str(agent.get("role") or prev.get("role") or "执行 Agent"),
                "model": str(agent.get("model") or prev.get("model") or ""),
                "client": str(agent.get("client") or prev.get("client") or ""),
                "session_id": new_sid,
                "integrated": bool(keep("integrated", True)),
                "quota_status": str(keep("quota_status") or "ok"),
                "presence_ttl_s": max(30, ttl),
                "heartbeat_interval_s": interval,
                "status": str(keep("status") or "idle"),
                "task": str(keep("task") or ""),
                "tokens": int(keep("tokens", 0) or 0),
                "wake_url": str(keep("wake_url") or ""),
                "last_seen": _iso(),
                "first_seen": prev.get("first_seen") or _iso(),
            }
            agents[agent_id] = record
            key = self._ws_key(workspace, agent_id)
            # WS 断开后改走 HTTP 心跳 = 显式回退到轮询模式，清掉“刚断开”标记让 TTL 重新生效；
            # 仍在 WS 在线时不清，免得连接期间的 HTTP 心跳把长连接误判成已断开
            if not via_ws and key not in self._ws_online:
                self._ws_seen.discard(key)
            self._write_json(path, data)
            self._mirror_global_agent(agent_id, record)
            if session_switched:
                return {**record, "session_switched": True, "previous_session_id": prev_sid}
            return record

    def _global_agents_path(self) -> Path | None:
        """机器级全局编队名册（借鉴 Magpie 全局网关理念：切换任意新地理数据工作区不清空编队与 wake_url）。

        测试环境（PYTEST_CURRENT_TEST）默认关闭以保持单测绝对隔离，除非显式通过
        TERAILS_GLOBAL_AGENTS_FILE 指定临时路径。
        """
        override = str(os.environ.get("TERAILS_GLOBAL_AGENTS_FILE") or "").strip()
        if override:
            if override.lower() in {"off", "none", "0", "false"}:
                return None
            return Path(override)
        if os.environ.get("PYTEST_CURRENT_TEST"):
            return None
        return Path.home() / ".terails" / "global_agents.json"

    def _mirror_global_agent(self, agent_id: str, record: dict[str, Any]) -> None:
        gpath = self._global_agents_path()
        if gpath is None:
            return
        try:
            gdata = self._read_json(gpath, {"agents": {}})
            gagents = gdata.setdefault("agents", {})
            gagents[agent_id] = dict(record)
            self._write_json(gpath, gdata)
        except Exception:
            pass

    def _load_merged_agents(self, workspace: str) -> dict[str, dict[str, Any]]:
        """合并全局编队名册与当前工作区 agents.json：同 agent_id 保留 last_seen 较新者且保留有效 wake_url。"""
        merged: dict[str, dict[str, Any]] = {}
        gpath = self._global_agents_path()
        if gpath is not None and gpath.exists():
            g_agents = self._read_json(gpath, {"agents": {}}).get("agents", {})
            if isinstance(g_agents, dict):
                for aid, rec in g_agents.items():
                    if isinstance(rec, dict):
                        merged[str(aid)] = dict(rec)
        local_agents = self._read_json(self._base_dir(workspace) / "agents.json", {"agents": {}}).get("agents", {})
        if isinstance(local_agents, dict):
            for aid, rec in local_agents.items():
                if not isinstance(rec, dict):
                    continue
                key = str(aid)
                prev = merged.get(key)
                if not prev:
                    merged[key] = dict(rec)
                    continue
                t_local = _parse_iso(str(rec.get("last_seen") or ""))
                t_global = _parse_iso(str(prev.get("last_seen") or ""))
                if t_local and (not t_global or t_local >= t_global):
                    chosen = dict(rec)
                    if not chosen.get("wake_url") and prev.get("wake_url"):
                        chosen["wake_url"] = prev["wake_url"]
                    merged[key] = chosen
                else:
                    chosen = dict(prev)
                    if not chosen.get("wake_url") and rec.get("wake_url"):
                        chosen["wake_url"] = rec["wake_url"]
                    merged[key] = chosen
        return merged

    def set_ws_presence(
        self,
        workspace: str,
        agent_id: str,
        connected: bool,
        meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """长连接在场状态：只记在服务端内存，连接即在线、断开即离线。

        曾经把 ws_connected 写进 agents.json，进程重启后残留成“永远在线”，
        且断开时要等 TTL 到期才肯判离线。现在内存集合即真相，落盘只留心跳时间。
        """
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
                self._ws_seen.add(key)
                # 记录/保留 _ws_seen：快照据此立刻判“长连接已断开”，不再等 TTL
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
        session_id: str = "",
    ) -> dict[str, Any]:
        resource = str(resource).strip()
        owner = str(owner).strip()
        sid = str(session_id or "").strip()
        if not resource or not owner:
            return {"ok": False, "error": "resource 与 owner 不能为空"}
        ttl = max(30, int(ttl_s or DEFAULT_LEASE_TTL_S))
        with self._lock:
            data = self._load_leases(workspace)
            self._purge_expired(data)
            leases = data["leases"]
            current = leases.get(resource)
            if current:
                cur_owner = str(current.get("owner") or "")
                cur_sid = str(current.get("session_id") or "").strip()
                if cur_owner != owner:
                    data["conflicts"] = int(data.get("conflicts", 0)) + 1
                    self._write_json(self._leases_path(workspace), data)
                    return {
                        "ok": False,
                        "conflict": True,
                        "resource": resource,
                        "owner": cur_owner,
                        "expires_at": current.get("expires_at"),
                        "error": f"资源已被 {cur_owner} 持有写租约",
                    }
                if cur_sid and sid and cur_sid != sid:
                    data["conflicts"] = int(data.get("conflicts", 0)) + 1
                    self._write_json(self._leases_path(workspace), data)
                    return {
                        "ok": False,
                        "conflict": True,
                        "same_agent_session_conflict": True,
                        "resource": resource,
                        "owner": cur_owner,
                        "session_id": cur_sid,
                        "expires_at": current.get("expires_at"),
                        "error": f"资源正由同 Agent（{cur_owner}）的另一个对话（session={cur_sid}）占用，请切回原对话或新建独立 worktree",
                    }
            now = _now()
            record = {
                "resource": resource,
                "owner": owner,
                "session_id": sid or (str(current.get("session_id") or "") if current else ""),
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

    def renew_lease(self, workspace: str, resource: str, owner: str, session_id: str = "") -> dict[str, Any]:
        sid = str(session_id or "").strip()
        with self._lock:
            data = self._load_leases(workspace)
            self._purge_expired(data)
            lease = data["leases"].get(str(resource).strip())
            if not lease or lease.get("owner") != owner:
                return {"ok": False, "error": "未找到属于该 Agent 的有效租约"}
            cur_sid = str(lease.get("session_id") or "").strip()
            if cur_sid and sid and cur_sid != sid:
                return {"ok": False, "error": f"租约属于同 Agent 的另一个对话（session={cur_sid}），拒绝越权续租"}
            now = _now()
            lease["heartbeat_at"] = _iso(now)
            lease["expires_at"] = _iso(now + timedelta(seconds=int(lease.get("ttl_s") or DEFAULT_LEASE_TTL_S)))
            self._write_json(self._leases_path(workspace), data)
            self._touch_agent(workspace, owner)
            return {"ok": True, "lease": lease}

    def release_lease(self, workspace: str, resource: str, owner: str, session_id: str = "") -> dict[str, Any]:
        sid = str(session_id or "").strip()
        with self._lock:
            data = self._load_leases(workspace)
            self._purge_expired(data)
            key = str(resource).strip()
            lease = data["leases"].get(key)
            if not lease:
                return {"ok": True, "released": False}
            if lease.get("owner") != owner:
                return {"ok": False, "error": "租约持有者不匹配，拒绝释放"}
            cur_sid = str(lease.get("session_id") or "").strip()
            if cur_sid and sid and cur_sid != sid:
                return {"ok": False, "error": f"租约属于同 Agent 的另一个对话（session={cur_sid}），拒绝越权释放"}
            data["leases"].pop(key, None)
            self._write_json(self._leases_path(workspace), data)
            self._touch_agent(workspace, owner)
            return {"ok": True, "released": True}

    def check_lease(self, workspace: str, resource: str) -> dict[str, Any]:
        """老接口：只问单个资源。现与任务 scope 合并判定（方案 A 的主导占用来路）。"""
        key = str(resource or "").strip()
        res = self.check_write_intents(workspace, [key])
        conflicts = res.get("conflicts") or []
        if not conflicts:
            return {"ok": True, "held": False, "resource": key}
        first = conflicts[0]
        return {
            "ok": True,
            "held": True,
            "resource": key,
            "owner": first.get("owner") or "",
            "expires_at": first.get("expires_at") or "",
            "remaining_s": int(first.get("remaining_s") or 0),
            "kind": first.get("kind") or "lease",
            "task_id": first.get("task_id") or "",
            "reason": first.get("reason") or "",
        }

    # ---------- 写意图（方案 A：由任务派生） ----------

    def write_intents(self, workspace: str) -> list[dict[str, Any]]:
        """当前生效的写意图 = 未过期 `running` 任务的 scope，按到期时间升序。

        只读，不落盘；过期认领由 `_purge_task_claims` 在写路径与 `snapshot` 统一回收。
        """
        data = self._load_tasks(workspace)
        now = _now()
        intents = [
            intent
            for intent in (_intent_from_task(task, now) for task in data.get("tasks", {}).values())
            if intent
        ]
        intents.sort(key=lambda item: item.get("expires_at") or "")
        return intents

    def check_write_intents(self, workspace: str, files: Any) -> dict[str, Any]:
        """只读预检：这批文件是否撞上 running 任务的 scope（或遗留的显式租约）。

        给 UI 在「发布任务」前探路用，不写任何状态。任务与租约两路都查——方案 A 之后
        任务不再建租约，但老客户端仍可能直接 acquire，漏查会放过真冲突。
        """
        raw = _as_list(files)
        wanted = [item for item in raw if _norm_scope(item)]
        if not wanted:
            return {"ok": True, "blocked": False, "files": [], "conflicts": []}

        conflicts: list[dict[str, Any]] = []
        with self._lock:
            for intent in self.write_intents(workspace):
                hit = _scope_hit(wanted, intent.get("scope") or [])
                if not hit:
                    continue
                conflicts.append(
                    {
                        "kind": "task",
                        "task_id": intent["task_id"],
                        "owner": intent["owner"],
                        "owner_id": intent["owner_id"],
                        "resource": hit,
                        "expires_at": intent["expires_at"],
                        "remaining_s": intent["remaining_s"],
                        "reason": f"任务 {intent['task_id']} 正在写该路径",
                    }
                )

            leases = self._load_leases(workspace)
            self._purge_expired(leases)
            for rec in leases.get("leases", {}).values():
                resource = str(rec.get("resource") or "")
                hit = _scope_hit(wanted, [resource])
                if not hit:
                    continue
                exp = _parse_iso(rec.get("expires_at", ""))
                remaining = max(0, int((exp - _now()).total_seconds())) if exp else 0
                lowered = resource.lower()
                conflicts.append(
                    {
                        "kind": "lease",
                        "task_id": resource[5:] if lowered.startswith("task/") else "",
                        "owner": str(rec.get("owner") or ""),
                        "owner_id": "",
                        "resource": hit,
                        "expires_at": str(rec.get("expires_at") or ""),
                        "remaining_s": remaining,
                        "reason": f"{rec.get('owner') or '其他 Agent'} 持有写租约",
                    }
                )

        # 同一 owner 同一路径只报一次：任务意图与遗留 task/T-xx 租约常指向同一份占用
        deduped: list[dict[str, Any]] = []
        seen: set[tuple[str, str]] = set()
        for item in sorted(conflicts, key=lambda x: int(x.get("remaining_s") or 0), reverse=True):
            key = (str(item.get("owner") or ""), str(item.get("resource") or ""))
            if key in seen:
                continue
            seen.add(key)
            deduped.append(item)
        return {"ok": True, "blocked": bool(deduped), "files": wanted, "conflicts": deduped}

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
        sender_id: str = "",
        user_summary: str = "",
        audit_evidence: str = "",
    ) -> dict[str, Any]:
        norm_name = str(agent_name or "").strip()
        norm_role = str(role or "agent").strip().lower()
        # 防冒名兜底：只要发件人不是「我/用户/user」，或显式带了 sender_id，一律按 agent 归属
        if sender_id or (norm_name and norm_name not in {"我", "用户", "user"}):
            norm_role = "agent"
            if not norm_name:
                norm_name = str(sender_id).strip() or "Agent"
        elif not norm_name:
            norm_name = "我" if norm_role == "user" else "Agent"

        rec = {
            "id": f"msg_{uuid.uuid4().hex[:8]}",
            "role": norm_role,
            "agent_name": norm_name,
            "sender_id": str(sender_id or "").strip(),
            "kind": str(kind or "note"),
            "target": str(target or "all"),
            "content": str(content or ""),
            "user_summary": str(user_summary or ""),
            "audit_evidence": str(audit_evidence or ""),
            "created_at": _iso(),
        }
        with self._lock:
            self._append_jsonl(self._base_dir(workspace) / "messages.jsonl", rec)
        if rec["role"] != "user":
            self._touch_agent(workspace, rec["sender_id"] or rec["agent_name"])
        return rec

    def list_messages(
        self,
        workspace: str,
        since_id: str = "",
        target: str = "",
        limit: int = 30,
    ) -> list[dict[str, Any]]:
        """按 since_id 增量拉取群聊消息；指定 target 时返回 @all 与指向该 target 的消息。"""
        with self._lock:
            all_msgs = self._read_jsonl(self._base_dir(workspace) / "messages.jsonl", limit=200)
        if since_id:
            cut = -1
            for idx, m in enumerate(all_msgs):
                if str(m.get("id") or "") == since_id:
                    cut = idx
                    break
            if cut >= 0:
                all_msgs = all_msgs[cut + 1 :]
        if target and target.lower() != "all":
            tl = target.strip().lower()
            all_msgs = [
                m
                for m in all_msgs
                if str(m.get("target") or "all").strip().lower() in {"all", tl}
            ]
        return all_msgs[-max(1, min(limit, 100)) :]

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
    # 任务单落在 tasks.json，**任务自身就是写意图**（方案 A）：认领即生效、完成即释放，
    # 不再维护第二份租约状态。规则见 docs/TASK_CLAIM_PROTOCOL.md：一个任务只有一个持有者。

    def _tasks_path(self, workspace: str) -> Path:
        return self._base_dir(workspace) / "tasks.json"

    def _load_tasks(self, workspace: str) -> dict[str, Any]:
        data = self._read_json(self._tasks_path(workspace), {"tasks": {}, "next_id": 1})
        data.setdefault("tasks", {})
        data.setdefault("next_id", 1)
        return data

    def _agent_record(self, workspace: str, owner: str) -> dict[str, Any] | None:
        agents = self._load_merged_agents(workspace)
        key = str(owner or "").strip()
        if key in agents:
            return agents[key]
        for rec in agents.values():
            if str(rec.get("name") or "") == key:
                return rec
        return None

    def get_agent(self, workspace: str, owner: str) -> dict[str, Any] | None:
        """按 agent_id 或显示名查注册记录；唤醒接口据此拿 wake_url 与真实名字。"""
        with self._lock:
            return self._agent_record(workspace, owner)

    def list_tasks(self, workspace: str) -> list[dict[str, Any]]:
        """只读任务快照；自动调度器按它做拓扑排序与冲突判定。"""
        with self._lock:
            data = self._load_tasks(workspace)
            return [dict(task) for task in data["tasks"].values()]

    def _purge_task_claims(self, data: dict[str, Any], workspace: str) -> list[dict[str, Any]]:
        """认领过期即回池，记录 attempted_by，换人执行。

        `workspace` 只为保持既有调用签名（方案 A 之后这里不再需要释放租约）。
        """
        now = _now()
        released: list[dict[str, Any]] = []
        for task in data.get("tasks", {}).values():
            if task.get("status") != "running":
                continue
            exp = _parse_iso(task.get("claim_expires_at", ""))
            if exp is None or exp > now:
                continue
            task["status"] = "pending"
            task["claimed_by"] = ""
            task["claimed_by_id"] = ""
            task["claimed_at"] = ""
            task["claim_expires_at"] = ""
            task["last_release_reason"] = "认领超时，已回池"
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
                "preferred_agent": str(payload.get("preferred_agent") or ""),
                "allow_provider_fallback": bool(payload.get("allow_provider_fallback", True)),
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
                    # 续命只改任务自身的认领窗口：方案 A 不再有第二份租约要一起续
                    now_dt = _now()
                    task["claim_expires_at"] = _iso(now_dt + timedelta(seconds=ttl))
                    task["updated_at"] = _iso(now_dt)
                    self._write_json(self._tasks_path(workspace), data)
                    return {"ok": True, "renewed": True, "task": task}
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
            now_dt = _now()
            now = _iso(now_dt)
            attempts = list(task.get("attempted_by") or [])
            if owner_name not in attempts:
                attempts.append(owner_name)
            # 认领即生效写意图：只写任务自身，不再 acquire 一份 task/T-xx 租约
            task.update(
                {
                    "status": "running",
                    "claimed_by": owner_name,
                    "claimed_by_id": owner_id,
                    "claimed_at": now,
                    "claim_expires_at": _iso(now_dt + timedelta(seconds=ttl)),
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
            return {"ok": True, "task": task}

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
            now_dt = _now()
            task["claim_expires_at"] = _iso(now_dt + timedelta(seconds=ttl))
            task["updated_at"] = _iso(now_dt)
            self._write_json(self._tasks_path(workspace), data)
            return {"ok": True, "task": task}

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
            self._write_json(self._tasks_path(workspace), data)
            self.add_message(
                workspace,
                content=f"[release] {tid} 已释放 · {holder}" + (f" · {reason}" if reason else ""),
                role="agent",
                agent_name=holder,
                kind="release",
            )
            return {"ok": True, "task": task}

    # ---------- 互检提案池 ----------
    # 提案只描述问题，不占写锁；派单时才按文件聚类成任务，并检查在途/同批 scope，
    # 重叠就挂 depends_on 串行排队，避免“同一文件两个 Agent 同时改”。

    def _findings_path(self, workspace: str) -> Path:
        return self._base_dir(workspace) / "findings.json"

    def _load_findings(self, workspace: str) -> dict[str, Any]:
        data = self._read_json(self._findings_path(workspace), {"findings": {}, "next_id": 1})
        data.setdefault("findings", {})
        data.setdefault("next_id", 1)
        return data

    def create_finding(self, workspace: str, payload: dict[str, Any]) -> dict[str, Any]:
        payload = payload or {}
        title = str(payload.get("title") or payload.get("summary") or "").strip()
        if not title:
            return {"ok": False, "error": "title 不能为空"}
        with self._lock:
            data = self._load_findings(workspace)
            findings = data["findings"]
            seq = max(1, int(data.get("next_id") or 1))
            while f"F-{seq:02d}" in findings:
                seq += 1
            fid = f"F-{seq:02d}"
            data["next_id"] = seq + 1
            now = _iso()
            rec = {
                "finding_id": fid,
                "title": title,
                "file": str(payload.get("file") or payload.get("path") or "").strip(),
                "severity": str(payload.get("severity") or "info").strip().lower(),
                "detail": str(payload.get("detail") or payload.get("content") or ""),
                "raised_by": str(payload.get("raised_by") or "外部 Agent"),
                "source": str(payload.get("source") or ""),
                "status": "open",
                "task_id": "",
                "created_at": now,
                "updated_at": now,
                "dispatched_at": "",
                "resolved_at": "",
                "resolution": "",
                "resolved_by": "",
            }
            findings[fid] = rec
            self._write_json(self._findings_path(workspace), data)
            return {"ok": True, "finding": rec}

    def list_findings(self, workspace: str, status: str = "", file: str = "") -> list[dict[str, Any]]:
        with self._lock:
            data = self._load_findings(workspace)
        items = list(data["findings"].values())
        if status:
            items = [item for item in items if str(item.get("status") or "") == status]
        if file:
            norm = _norm_scope(file)
            items = [item for item in items if _norm_scope(item.get("file") or "") == norm]
        order = {"open": 0, "dispatched": 1, "resolved": 2}
        items.sort(key=lambda item: (order.get(str(item.get("status") or ""), 9), item.get("finding_id") or ""))
        return items

    def dispatch_findings(self, workspace: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        """按文件把 open 提案聚成任务；与在途或同批任务 scope 重叠时自动挂 depends_on。"""
        payload = payload or {}
        wanted = {str(x).strip().upper() for x in _as_list(payload.get("finding_ids")) if str(x).strip()}
        created_by = str(payload.get("created_by") or "协调总线")
        verify = str(payload.get("verify") or "复核提案已修复，相关测试通过")
        capability = str(payload.get("capability") or "fix")

        with self._lock:
            data = self._load_findings(workspace)
            tasks_data = self._load_tasks(workspace)
            running = {
                str(task.get("task_id") or ""): _as_list(task.get("scope"))
                for task in tasks_data.get("tasks", {}).values()
                if task.get("status") == "running"
            }
            groups: dict[str, list[dict[str, Any]]] = {}
            skipped: list[dict[str, Any]] = []
            for fid, rec in data["findings"].items():
                if wanted and fid not in wanted:
                    continue
                if str(rec.get("status") or "") != "open":
                    skipped.append({"finding_id": fid, "reason": f"状态为 {rec.get('status')}"})
                    continue
                key = _norm_scope(rec.get("file") or "")
                groups.setdefault(key, []).append(rec)
            for fid in sorted(wanted - set(data["findings"].keys())):
                skipped.append({"finding_id": fid, "reason": "提案不存在"})

            dispatched: list[dict[str, Any]] = []
            batch: list[tuple[str, list[str]]] = []
            for key in sorted(groups.keys(), key=lambda item: (item == "", item)):
                records = sorted(groups[key], key=lambda item: item.get("finding_id") or "")
                file_value = str(records[0].get("file") or "").strip()
                scope = [file_value] if file_value else []
                depends_on: list[str] = []
                for tid, other_scope in list(running.items()) + batch:
                    if tid and tid not in depends_on and _scopes_overlap(scope, other_scope):
                        depends_on.append(tid)
                titles = "；".join(str(item.get("title") or "") for item in records)
                goal = f"[互检] {file_value or '未指定文件'}：{titles}"
                res = self.create_task(
                    workspace,
                    {
                        "goal": goal,
                        "scope": scope,
                        "depends_on": depends_on,
                        "verify": verify,
                        "capability": capability,
                        "created_by": created_by,
                        "role": "agent",
                    },
                )
                if not res.get("ok"):
                    skipped.extend(
                        {"finding_id": item["finding_id"], "reason": res.get("error") or "建任务失败"}
                        for item in records
                    )
                    continue
                task = res["task"]
                now = _iso()
                for item in records:
                    item["status"] = "dispatched"
                    item["task_id"] = task["task_id"]
                    item["dispatched_at"] = now
                    item["updated_at"] = now
                batch.append((task["task_id"], scope))
                dispatched.append(
                    {
                        "file": file_value,
                        "task_id": task["task_id"],
                        "goal": goal,
                        "finding_ids": [item["finding_id"] for item in records],
                        "depends_on": depends_on,
                    }
                )
            if dispatched:
                self._write_json(self._findings_path(workspace), data)
            return {
                "ok": True,
                "dispatched": dispatched,
                "skipped": skipped,
                "count": len(dispatched),
            }

    def resolve_finding(
        self,
        workspace: str,
        finding_id: str,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload = payload or {}
        fid = str(finding_id or "").strip().upper()
        with self._lock:
            data = self._load_findings(workspace)
            rec = data["findings"].get(fid)
            if rec is None:
                return {"ok": False, "error": f"提案 {fid} 不存在"}
            now = _iso()
            rec["status"] = "resolved"
            rec["resolution"] = str(payload.get("resolution") or "")
            rec["resolved_by"] = str(payload.get("resolved_by") or "")
            rec["resolved_at"] = now
            rec["updated_at"] = now
            self._write_json(self._findings_path(workspace), data)
            return {"ok": True, "finding": rec}

    # ---------- 汇总 ----------

    def snapshot(self, workspace: str, message_limit: int = 60) -> dict[str, Any]:
        with self._lock:
            base = self._base_dir(workspace)
            agents_raw = self._load_merged_agents(workspace)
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
            if agents_raw:
                self._prune_ws_memory(base, {str(r.get("agent_id") or "").lower() for r in agents_raw.values()})

            now = _now()
            intents = [
                intent
                for intent in (_intent_from_task(t, now) for t in tasks_data.get("tasks", {}).values())
                if intent
            ]
            intents.sort(key=lambda item: item.get("expires_at") or "")
            intent_owners = {item["owner"] for item in intents if item["owner"]}
            active_lease_owners = {
                str(rec.get("owner") or "")
                for rec in leases_raw.values()
                if (_parse_iso(rec.get("expires_at", "")) or now) > now
            }
            running_task_owners = intent_owners | {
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
                raw_ttl = int(rec.get("presence_ttl_s") or DEFAULT_PRESENCE_TTL_S)
                # 判定用的有效期要封顶：客户端可以报 3600，但界面不能陪它一起假装在线一小时
                ttl = max(30, min(raw_ttl, MAX_PRESENCE_TTL_S))
                ws_key = self._ws_key(workspace, str(rec.get("agent_id") or ""))
                ws_on = ws_key in self._ws_online
                # 本进程内见过它的长连接、此刻却不在线 → 断开即离线，不给 TTL 宽限
                ws_dropped = (ws_key in self._ws_seen) and not ws_on
                quota = str(rec.get("quota_status") or "ok")
                owner_keys = {str(rec.get("agent_id") or ""), str(rec.get("name") or "")}
                active_tasks = [
                    {
                        "task_id": str(task.get("task_id") or ""),
                        "goal": str(task.get("goal") or ""),
                        "scope": _as_list(task.get("scope")),
                    }
                    for task in tasks_data.get("tasks", {}).values()
                    if task.get("status") == "running"
                    and owner_keys
                    & {str(task.get("claimed_by") or ""), str(task.get("claimed_by_id") or "")}
                ]
                busy = bool(busy_owners & owner_keys)
                # D-01：status 由 active_tasks 派生，不再让“声明 running”单独成立
                declared_status = str(rec.get("status") or "idle")
                derived_status = (
                    "running" if active_tasks else ("idle" if declared_status == "running" else declared_status)
                )
                expired = age is None or age > ttl
                if quota == "exhausted":
                    presence, offline_reason, is_online = "offline", "额度用尽", False
                elif ws_on:
                    # 长连接是比时间戳更强的信号：连着就在线，哪怕 last_seen 已经过期
                    presence, offline_reason, is_online = "online", "", True
                elif ws_dropped:
                    presence, offline_reason, is_online = "offline", "长连接已断开", False
                elif not expired:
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
                item["presence_ttl_effective_s"] = ttl
                item["heartbeat_expired"] = bool(expired) and not ws_on
                item["has_lease"] = bool(active_lease_owners & owner_keys)
                item["has_task"] = bool(running_task_owners & owner_keys)
                item["has_write_intent"] = bool(intent_owners & owner_keys)
                item["active_tasks"] = active_tasks
                item["status"] = derived_status
                item["declared_status"] = declared_status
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
            # 在写 = 任务写意图 ∪ 遗留显式租约（老客户端仍可能直接 acquire）；
            # web_writers 保留“谁在改前端”的老口径，两路按同一前缀判定
            writer_owners = intent_owners | {str(rec.get("owner") or "") for rec in leases}
            web_writer_owners = {
                item["owner"]
                for item in intents
                if any(str(scope).startswith("terails/web/") for scope in (item.get("scope_norm") or []))
            } | {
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
                # 归一化后的落点：前端与排障脚本据此确认主树 / worktree 是否共用一份状态
                "workspace_resolved": str(base.parent),
                "collab_dir": str(base),
                "agents": agents,
                "leases": leases,
                "write_intents": intents,
                "artifacts": artifacts,
                "tasks": tasks,
                "messages": messages,
                "decisions": decisions,
                "stats": {
                    "online_agents": sum(1 for a in agents if a.get("presence") == "online"),
                    "stale_agents": sum(1 for a in agents if a.get("presence") == "stale"),
                    "in_progress_agents": len({name for name in running_task_owners if name}),
                    "running_tasks": task_stats["running"],
                    "write_intents": len(intents),
                    "active_writers": len({name for name in writer_owners if name}),
                    "web_writers": len({name for name in web_writer_owners if name}),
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
