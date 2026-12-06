"""一键授权自动调度器。

职责边界：
- 只做编排：拓扑排序、scope 零冲突波次、选人/选模型 API、派发与汇报；
- 不直接执行任务，也不直接写业务代码；
- 所有状态只落在内存（单进程），任务真相仍以 `.collab/tasks.json` 为准。
"""

from __future__ import annotations

import asyncio
import time
import uuid
from datetime import datetime
from typing import Any, Awaitable, Callable

from .collab import _as_list, _scopes_overlap

DEFAULT_POLL_S = 5.0
DEFAULT_TIMEOUT_S = 1800.0

DispatchFn = Callable[[str, dict[str, Any], dict[str, Any]], Awaitable[dict[str, Any]]]
ReportFn = Callable[[str, dict[str, Any], dict[str, Any], str], Awaitable[None]]


def _iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def topo_order(tasks: dict[str, dict[str, Any]], selected: set[str]) -> dict[str, Any]:
    """Kahn 拓扑排序；环、缺失任务显式返回，不静默丢单。"""
    order: list[str] = []
    indegree: dict[str, int] = {}
    children: dict[str, list[str]] = {}
    missing: list[str] = []
    for tid in sorted(selected):
        task = tasks.get(tid)
        if task is None:
            missing.append(tid)
            continue
        deps = [dep for dep in _as_list(task.get("depends_on")) if dep in selected and dep != tid]
        indegree[tid] = len(deps)
        for dep in deps:
            children.setdefault(dep, []).append(tid)
    ready = sorted(tid for tid in selected if tid in indegree and indegree[tid] == 0)
    while ready:
        tid = ready.pop(0)
        order.append(tid)
        for child in sorted(children.get(tid, [])):
            indegree[child] -= 1
            if indegree[child] == 0:
                ready.append(child)
                ready.sort()
    cycle = sorted(tid for tid in selected if tid in tasks and tid not in order)
    return {"order": order, "cycle": cycle, "missing": missing}


def overlap_pairs(tasks: dict[str, dict[str, Any]], order: list[str]) -> list[dict[str, Any]]:
    """列出会被串行化的 scope 重叠任务对，作为“零冲突”证据。"""
    pairs: list[dict[str, Any]] = []
    for idx, left in enumerate(order):
        left_task = tasks.get(left) or {}
        for right in order[idx + 1 :]:
            right_task = tasks.get(right) or {}
            if _scopes_overlap(_as_list(left_task.get("scope")), _as_list(right_task.get("scope"))):
                pairs.append({"tasks": [left, right]})
    return pairs


class AutoDispatcher:
    def __init__(
        self,
        store: Any,
        *,
        agents_fn: Callable[[str], list[dict[str, Any]]],
        providers_fn: Callable[[], list[dict[str, Any]]],
        dispatch_fn: DispatchFn,
        report_fn: ReportFn | None = None,
        poll_s: float = DEFAULT_POLL_S,
        timeout_s: float = DEFAULT_TIMEOUT_S,
    ) -> None:
        self._store = store
        self._agents_fn = agents_fn
        self._providers_fn = providers_fn
        self._dispatch_fn = dispatch_fn
        self._report_fn = report_fn
        self._poll_s = max(0.1, float(poll_s))
        self._timeout_s = max(1.0, float(timeout_s))
        self._runs: dict[str, dict[str, Any]] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._monitors: dict[str, asyncio.Task[Any]] = {}

    def _lock(self, workspace: str) -> asyncio.Lock:
        return self._locks.setdefault(workspace, asyncio.Lock())

    def _tasks(self, workspace: str) -> dict[str, dict[str, Any]]:
        return {str(task.get("task_id") or ""): task for task in self._store.list_tasks(workspace)}

    async def start(
        self,
        workspace: str,
        task_ids: list[str] | str | None = None,
        mode: str = "auto",
    ) -> dict[str, Any]:
        if mode != "auto":
            return {"ok": False, "error": f"不支持的 mode：{mode}"}
        tasks = self._tasks(workspace)
        wanted = [str(item).strip().upper() for item in _as_list(task_ids) if str(item).strip()]
        if wanted:
            selected = set(wanted)
        else:
            selected = {tid for tid, task in tasks.items() if task.get("status") == "pending"}
        unknown = sorted(tid for tid in selected if tid not in tasks)
        if unknown:
            return {"ok": False, "error": f"任务不存在：{'、'.join(unknown)}"}
        topo = topo_order(tasks, selected)
        if topo["cycle"]:
            return {"ok": False, "error": f"依赖成环：{'、'.join(topo['cycle'])}", "cycle": topo["cycle"]}
        if not topo["order"]:
            return {"ok": False, "error": "没有可调度的任务"}
        now = _iso()
        run: dict[str, Any] = {
            "run_id": f"run_{uuid.uuid4().hex[:8]}",
            "workspace": workspace,
            "mode": mode,
            "task_ids": topo["order"],
            "order": topo["order"],
            "state": "running",
            "reason": "",
            "conflicts": overlap_pairs(tasks, topo["order"]),
            "dispatched": {},
            "completed": [],
            "skipped": [],
            "serialized": [],
            "blocked_by": {},
            "created_at": now,
            "updated_at": now,
        }
        async with self._lock(workspace):
            current = self._runs.get(workspace)
            if current and current.get("state") == "running":
                return {"ok": False, "error": "已有调度运行中", "run": self._public(current)}
            self._runs[workspace] = run
            await self._advance_locked(workspace, run)
        if run["state"] == "running":
            self._ensure_monitor(workspace)
        return {
            "ok": True,
            "order": run["order"],
            "conflicts": run["conflicts"],
            "run": self._public(run),
        }

    async def status(self, workspace: str) -> dict[str, Any]:
        async with self._lock(workspace):
            run = self._runs.get(workspace)
            if not run:
                return {"ok": True, "state": "idle", "run": None}
            if run.get("state") == "running":
                await self._advance_locked(workspace, run)
            return {"ok": True, "run": self._public(run)}

    def _public(self, run: dict[str, Any]) -> dict[str, Any]:
        return {
            "run_id": run.get("run_id"),
            "state": run.get("state"),
            "mode": run.get("mode"),
            "reason": run.get("reason") or "",
            "order": list(run.get("order") or []),
            "conflicts": list(run.get("conflicts") or []),
            "completed": list(run.get("completed") or []),
            "skipped": list(run.get("skipped") or []),
            "serialized": list(run.get("serialized") or []),
            "blocked_by": dict(run.get("blocked_by") or {}),
            "dispatched": [dict(item) for item in (run.get("dispatched") or {}).values()],
            "created_at": run.get("created_at"),
            "updated_at": run.get("updated_at"),
        }

    def _pick_assignee(self, workspace: str, task: dict[str, Any], run: dict[str, Any]) -> dict[str, Any] | None:
        # 只避让“本轮仍在执行”的 Agent；已完成上一波的人可以接着做下一波
        assigned = {
            str(entry.get("assignee") or "")
            for entry in (run.get("dispatched") or {}).values()
            if not entry.get("reported")
        }
        preferred = str(task.get("preferred_agent") or "").strip().lower()
        capability = str(task.get("capability") or "").lower()
        candidates: list[tuple[int, dict[str, Any]]] = []
        for agent in self._agents_fn(workspace) or []:
            if agent.get("integrated", True) is False:
                continue
            if str(agent.get("quota_status") or "ok") != "ok":
                continue
            if agent.get("presence") not in (None, "", "online"):
                continue
            if agent.get("active_tasks"):
                continue
            name = str(agent.get("name") or agent.get("agent_id") or "")
            agent_id = str(agent.get("agent_id") or "")
            if not name or name in assigned:
                continue
            if preferred and preferred not in {name.lower(), agent_id.lower()}:
                continue
            if agent.get("ws_online"):
                candidates.append((0, agent))
            elif agent.get("wake_url"):
                candidates.append((1, agent))

        def score(item: tuple[int, dict[str, Any]]) -> tuple[int, int, str]:
            rank, agent = item
            text = f"{agent.get('role') or ''} {agent.get('name') or ''}".lower()
            return (rank, 0 if capability and capability in text else 1, agent.get("name") or "")

        if candidates:
            rank, agent = sorted(candidates, key=score)[0]
            return {
                "channel": "ws" if rank == 0 else "wake_url",
                "agent_id": str(agent.get("agent_id") or ""),
                "name": str(agent.get("name") or agent.get("agent_id") or ""),
            }
        # 外部 Worker 不可达：只有显式允许时才回落到内置模型 Worker；指名任务绝不错派
        if task.get("allow_provider_fallback", True) is False:
            return None
        for provider in self._providers_fn() or []:
            if provider.get("has_key"):
                pid = str(provider.get("id") or provider.get("name") or "provider")
                return {
                    "channel": f"provider:{pid}",
                    "name": str(provider.get("name") or pid),
                    "provider": provider,
                }
        return None

    async def _advance_locked(self, workspace: str, run: dict[str, Any]) -> None:
        tasks = self._tasks(workspace)
        run["updated_at"] = _iso()
        selected = set(run.get("task_ids") or [])

        for tid, entry in (run.get("dispatched") or {}).items():
            task = tasks.get(tid)
            if not task or task.get("status") != "done" or entry.get("reported"):
                continue
            entry["reported"] = True
            entry["state"] = "done"
            if tid not in run["completed"]:
                run["completed"].append(tid)
            if self._report_fn:
                await self._report_fn(workspace, task, run, "task_done")

        if selected and all(tasks.get(tid, {}).get("status") == "done" for tid in selected):
            run["state"] = "done"
            run["reason"] = "全部任务已完成"
            if self._report_fn and not run.get("finished_reported"):
                run["finished_reported"] = True
                last = tasks.get(run["order"][-1]) if run.get("order") else {}
                await self._report_fn(workspace, last or {}, run, "run_done")
            return

        busy: list[list[str]] = [
            _as_list(task.get("scope")) for task in tasks.values() if task.get("status") == "running"
        ]
        for tid, entry in (run.get("dispatched") or {}).items():
            task = tasks.get(tid)
            if task and task.get("status") != "done" and not entry.get("reported"):
                busy.append(_as_list(task.get("scope")))

        for tid in run.get("order") or []:
            if tid not in selected or tid in run["dispatched"]:
                continue
            task = tasks.get(tid)
            if not task or task.get("status") != "pending":
                continue
            pending_deps = [dep for dep in _as_list(task.get("depends_on")) if tasks.get(dep, {}).get("status") != "done"]
            if pending_deps:
                run["blocked_by"][tid] = pending_deps
                continue
            scope = _as_list(task.get("scope"))
            if any(_scopes_overlap(scope, other) for other in busy):
                run["serialized"].append({"task_id": tid, "reason": "scope 与在途任务重叠，排队等待"})
                continue
            assignee = self._pick_assignee(workspace, task, run)
            if assignee is None:
                run["skipped"].append({"task_id": tid, "reason": "无可用 Worker 或模型 API"})
                continue
            result = await self._dispatch_fn(workspace, task, assignee)
            if not result.get("ok"):
                run["skipped"].append({"task_id": tid, "reason": str(result.get("error") or "派发失败")})
                continue
            run["dispatched"][tid] = {
                "task_id": tid,
                "channel": assignee.get("channel"),
                "assignee": assignee.get("name") or assignee.get("agent_id"),
                "ok": True,
                "at": _iso(),
                "state": "running",
                "reported": False,
            }
            busy.append(scope)

        remaining = [tid for tid in run["order"] if tid in selected and tasks.get(tid, {}).get("status") != "done"]
        inflight = [
            tid
            for tid in remaining
            if tasks.get(tid, {}).get("status") == "running"
            or (tid in run["dispatched"] and not run["dispatched"][tid].get("reported"))
        ]
        if not remaining:
            run["state"] = "done"
            run["reason"] = "全部任务已完成"
        elif inflight:
            run["state"] = "running"
        else:
            run["state"] = "blocked"
            run["reason"] = "没有可推进的任务：依赖未完成、scope 冲突或无可用 Worker"

    def _ensure_monitor(self, workspace: str) -> None:
        existing = self._monitors.get(workspace)
        if existing and not existing.done():
            return
        self._monitors[workspace] = asyncio.create_task(self._monitor(workspace))

    async def _monitor(self, workspace: str) -> None:
        started = time.monotonic()
        while True:
            await asyncio.sleep(self._poll_s)
            async with self._lock(workspace):
                run = self._runs.get(workspace)
                if not run or run.get("state") != "running":
                    return
                if time.monotonic() - started > self._timeout_s:
                    run["state"] = "timeout"
                    run["reason"] = "调度超时"
                    run["updated_at"] = _iso()
                    return
                await self._advance_locked(workspace, run)
                if run.get("state") != "running":
                    return
