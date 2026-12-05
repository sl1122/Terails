from __future__ import annotations

import asyncio
import json
import re
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import WebSocket

from ..config import STATE_DIR


def _extract_decision_keyword(decision: dict[str, Any]) -> str:
    """按优先级从补充信息 / 主标题 / 首图层提取简短可读关键词，用于列表展示与 .md 文件命名。"""
    notes = str(decision.get("notes") or "").strip()
    title = str(decision.get("title") or "").strip()
    layers = decision.get("layers") or []
    first_layer = ""
    if layers and isinstance(layers[0], dict):
        lp = str(layers[0].get("label") or layers[0].get("path") or "")
        first_layer = lp.split("\\")[-1].split("/")[-1].rsplit(".", 1)[0]

    raw = ""
    if notes:
        first_line = next((ln.strip() for ln in notes.splitlines() if ln.strip()), "")
        raw = first_line
    elif title and title != "研究区空间分布专题图":
        raw = title
    elif first_layer:
        raw = first_layer
    else:
        raw = f"出图决策_{decision.get('layout_mode') or '1x1'}"

    cleaned = re.sub(r'[\\/:*?"<>|\s,，。；;、]+', "_", raw).strip("_")
    return (cleaned[:14] or "出图决策")


def _render_decision_markdown(record: dict[str, Any]) -> str:
    """将单条决策记忆渲染为带 YAML Frontmatter 的人类可读 Markdown 文件。"""
    layers = record.get("layers") or []
    layer_lines = []
    for idx, l in enumerate(layers, 1):
        if not isinstance(l, dict):
            continue
        lp = str(l.get("path") or "")
        lbl = l.get("label") or lp.split("\\")[-1].split("/")[-1]
        is_ras = bool(re.search(r"\.(tif|tiff|img)$", lp, re.I))
        sym = (l.get("cmap") if is_ras else l.get("color")) or ""
        layer_lines.append(f"{idx}. **{lbl}**（符号: `{sym}` | 透明: `{l.get('alpha', '')}`）\n   - 路径: `{lp}`")

    notes = str(record.get("notes") or "").strip() or "（无补充信息）"
    fm = [
        "---",
        f"id: {record.get('id', '')}",
        f"keyword: {record.get('keyword', '')}",
        f"status: {record.get('status', 'pending')}",
        f"layout_mode: {record.get('layout_mode', '1x1')}",
        f"generate_aprx: {str(bool(record.get('generate_aprx', False))).lower()}",
        f"export_dpi: {int(record.get('export_dpi') or 600)}",
        f"workspace: {json.dumps(record.get('workspace', ''), ensure_ascii=False)}",
        f"created_at: {record.get('created_at', '')}",
        "---",
        "",
        f"# 决策记忆：{record.get('keyword', '')}",
        "",
        "## 补充信息与需求备注",
        "",
        notes,
        "",
        "## 已选工作图层",
        "",
        ("\n".join(layer_lines) if layer_lines else "（未选择图层）"),
        "",
        "## 编译后的 Agent 决策指令",
        "",
        "```text",
        str(record.get("compiled_prompt") or ""),
        "```",
        "",
    ]
    return "\n".join(fm)


def compile_decision_prompt(decision: dict[str, Any]) -> str:
    """将用户在 Terails 界面勾选的交付配置与多行补充信息编译为自足的结构化决策提示词。"""
    layout_map = {"1x1": "单图精排 (1×1)", "1x2": "双图并列对比 (1×2, (a)/(b))", "2x2": "四联科研组图 (2×2, (a)-(d))"}
    lmode = str(decision.get("layout_mode") or "1x1")
    gen_aprx = bool(decision.get("generate_aprx", False))
    dpi = int(decision.get("export_dpi") or 600)
    preset = str(decision.get("preset_id") or "nature_double")
    workspace = str(decision.get("workspace") or "").strip()
    notes = str(decision.get("notes") or "").strip()
    layers = decision.get("layers") or []
    panel_paths = decision.get("panel_paths") or []

    lines = [
        "[Terails 交付决策确认单]",
        f"确认ID: {decision.get('id', '')} | 时间: {decision.get('created_at', '')}",
        f"出图排布: {layout_map.get(lmode, lmode)} | 规格: {preset} | 分辨率: {dpi} DPI",
        f"原生工程 (.aprx 含地图与布局): {'需要一键生成' if gen_aprx else '暂不生成，仅出图'}",
    ]
    if workspace:
        lines.append(f"工作区目录: {workspace}")
    if panel_paths:
        tags = ["(a)", "(b)", "(c)", "(d)"]
        p_desc = [f"  {tags[i]} {p}" for i, p in enumerate(panel_paths[:4]) if p]
        if p_desc:
            lines.append("指定子图映射:\n" + "\n".join(p_desc))
    if layers:
        lines.append(f"已选工作图层 ({len(layers)}):")
        for idx, l in enumerate(layers[:12], 1):
            if not isinstance(l, dict):
                continue
            lp = str(l.get("path", ""))
            lbl = l.get("label") or lp.split("\\")[-1].split("/")[-1]
            is_ras = bool(re.search(r"\.(tif|tiff|img)$", lp, re.I))
            sym = (l.get("cmap") if is_ras else l.get("color")) or ""
            alp = l.get("alpha", "")
            lines.append(f"  {idx}. {lbl} | 符号={sym} | 透明={alp} | 路径={lp}")
    if notes:
        indented_notes = "\n".join(f"  {ln}" for ln in notes.splitlines())
        lines.append(f"补充信息与需求备注（请严格按此执行）:\n{indented_notes}")
    else:
        lines.append("补充信息与需求备注: 无额外修改，直接按上述确认配置执行。")
    return "\n".join(lines)


class ControlBus:
    """
    AI-Operable 双向事件总线 + Human-in-the-Loop 决策闸门 + Agent Bridge 队列：
    - Agent 可操控 Terails 桌面端，Terails 也可通过决策闸门反过来暂停/引导 Agent 决策
    """

    def __init__(self) -> None:
        self._clients: set[WebSocket] = set()
        self._inbox: list[dict[str, Any]] = []
        self._agent_messages: list[dict[str, Any]] = []
        self._pending_gates: dict[str, dict[str, Any]] = {}
        self._latest_decision: dict[str, Any] | None = None
        self._decision_history: list[dict[str, Any]] = []
        self._ops_trace: list[dict[str, Any]] = []
        self._load_decision_history()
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

    async def request_decision(
        self,
        stage: str = "publication_delivery",
        summary: str = "请确认出图排布、是否生成 .aprx 工程及补充备注",
        defaults: dict[str, Any] | None = None,
        wait: bool = True,
        timeout_s: float = 300.0,
    ) -> dict[str, Any]:
        """Agent 发起人机决策闸门：推送至前端「出版布局」并可阻塞等待用户点击确认。"""
        gate_id = f"dec_{uuid.uuid4().hex[:8]}"
        ev = asyncio.Event()
        gate = {
            "decision_id": gate_id,
            "stage": stage,
            "summary": summary,
            "defaults": defaults or {},
            "event": ev,
            "result": None,
            "created_at": datetime.now().isoformat(timespec="seconds"),
        }
        self._pending_gates[gate_id] = gate
        await self.dispatch(
            "request_decision",
            {
                "decision_id": gate_id,
                "stage": stage,
                "summary": summary,
                "defaults": defaults or {},
            },
        )
        if not wait:
            return {"ok": True, "decision_id": gate_id, "status": "waiting"}
        try:
            await asyncio.wait_for(ev.wait(), timeout=max(1.0, float(timeout_s)))
            return {"ok": True, "status": "confirmed", "decision": gate["result"]}
        except asyncio.TimeoutError:
            return {"ok": False, "status": "timeout", "decision_id": gate_id, "error": "等待用户确认超时"}
        finally:
            self._pending_gates.pop(gate_id, None)

    def _decisions_dir(self) -> Path:
        d = STATE_DIR / "decisions"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def _load_decision_history(self) -> None:
        p = STATE_DIR / "decision_history.json"
        if p.exists():
            try:
                items = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(items, list):
                    for it in items:
                        if isinstance(it, dict) and not it.get("keyword"):
                            it["keyword"] = _extract_decision_keyword(it)
                    self._decision_history = items[-30:]
                    if self._decision_history:
                        self._latest_decision = self._decision_history[-1]
            except Exception:
                pass

    def _save_decision_history(self) -> None:
        import os

        try:
            STATE_DIR.mkdir(parents=True, exist_ok=True)
            hist_p = STATE_DIR / "decision_history.json"
            tmp_h = hist_p.with_suffix(".json.tmp")
            tmp_h.write_text(json.dumps(self._decision_history[-30:], ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp_h, hist_p)
            if self._latest_decision:
                inb_p = STATE_DIR / "decision_inbox.json"
                tmp_i = inb_p.with_suffix(".json.tmp")
                tmp_i.write_text(json.dumps(self._latest_decision, ensure_ascii=False, indent=2), encoding="utf-8")
                os.replace(tmp_i, inb_p)
        except Exception:
            pass

    def _write_decision_md(self, record: dict[str, Any]) -> str:
        ddir = self._decisions_dir()
        existing = record.get("file_path")
        if existing and Path(existing).parent == ddir:
            md_path = Path(existing)
        else:
            ts = datetime.now().strftime("%Y%m%d_%H%M%S")
            kw = record.get("keyword") or "出图决策"
            md_path = ddir / f"{ts}_{kw}_{record['id'][-4:]}.md"
        md_path.write_text(_render_decision_markdown(record), encoding="utf-8")
        return str(md_path)

    def delete_decision(self, decision_id: str) -> dict[str, Any]:
        """删除单条决策记忆，并同步删除 ~/.terails/decisions/ 下对应的 .md 文件。"""
        removed = None
        kept = []
        for it in self._decision_history:
            if it.get("id") == decision_id and removed is None:
                removed = it
            else:
                kept.append(it)
        if removed is None:
            return {"ok": False, "error": "未找到该决策记录"}
        fp = removed.get("file_path")
        if fp:
            try:
                Path(fp).unlink(missing_ok=True)
            except Exception:
                pass
        self._decision_history = kept
        self._latest_decision = kept[-1] if kept else None
        self._save_decision_history()
        return {
            "ok": True,
            "deleted_id": decision_id,
            "history": list(reversed(self._decision_history)),
            "decisions_dir": str(self._decisions_dir()),
        }

    def submit_decision(self, payload: dict[str, Any]) -> dict[str, Any]:
        """用户在 Terails 界面点击确认后调用：关键词命名、落盘 .md 记忆文件并唤醒阻塞中的 Agent。"""
        dec_id = str(payload.get("decision_id") or "").strip() or f"dec_{uuid.uuid4().hex[:8]}"
        record = {
            "id": dec_id,
            "stage": payload.get("stage") or "publication_delivery",
            "workspace": payload.get("workspace") or self.ui_state.get("workspace") or "",
            "layout_mode": payload.get("layout_mode") or "1x1",
            "preset_id": payload.get("preset_id") or "nature_double",
            "export_dpi": int(payload.get("export_dpi") or 600),
            "title": payload.get("title") or "",
            "subtitle": payload.get("subtitle") or "",
            "author_info": payload.get("author_info") or "",
            "panel_paths": payload.get("panel_paths") or [],
            "generate_aprx": bool(payload.get("generate_aprx", False)),
            "notes": payload.get("notes") or "",
            "layers": payload.get("layers") or [],
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "status": "pending",
        }
        record["keyword"] = _extract_decision_keyword(record)
        record["compiled_prompt"] = compile_decision_prompt(record)

        woke_agent = False
        target_gate = self._pending_gates.get(dec_id)
        if target_gate is None and self._pending_gates:
            first_key = next(iter(self._pending_gates))
            target_gate = self._pending_gates.get(first_key)
        if target_gate is not None:
            record["status"] = "consumed"
            target_gate["result"] = record
            target_gate["event"].set()
            woke_agent = True

        try:
            record["file_path"] = self._write_decision_md(record)
        except Exception:
            record["file_path"] = ""

        self._latest_decision = record
        self._decision_history.append(record)
        self._decision_history = self._decision_history[-30:]
        self._save_decision_history()
        self.enqueue_user_message(record["compiled_prompt"], {"decision": record})

        return {
            "ok": True,
            "woke_agent": woke_agent,
            "decision": record,
            "compiled_prompt": record["compiled_prompt"],
            "history": list(reversed(self._decision_history)),
            "decisions_dir": str(self._decisions_dir()),
        }

    async def get_latest_decision(self, mark_consumed: bool = False) -> dict[str, Any]:
        dec = self._latest_decision
        if dec and mark_consumed and dec.get("status") != "consumed":
            dec["status"] = "consumed"
            try:
                dec["file_path"] = self._write_decision_md(dec)
            except Exception:
                pass
            self._save_decision_history()
            await self.dispatch("decision_consumed", {"decision_id": dec.get("id", "")})
        return {
            "ok": True,
            "has_pending_gate": bool(self._pending_gates),
            "pending_gate_ids": list(self._pending_gates.keys()),
            "decision": dec,
            "history": list(reversed(self._decision_history)),
            "decisions_dir": str(self._decisions_dir()),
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

    async def emit_op(
        self,
        *,
        kind: str = "tool",
        title: str = "",
        engine: str = "Terails",
        tool_name: str = "",
        status: str = "running",
        step_id: str = "",
        args_summary: str = "",
        code: str = "",
        code_lang: str = "python",
        log: str = "",
        output: str = "",
        elapsed_ms: int | None = None,
        op_id: str = "",
    ) -> dict[str, Any]:
        """发射 AG-UI 风格结构化实时操作事件（工具调用/代码执行/产物落盘）并广播给前端。"""
        ts = datetime.now().isoformat(timespec="seconds")
        oid = op_id or f"op_{uuid.uuid4().hex[:8]}"
        entry: dict[str, Any] | None = None
        if op_id:
            for it in reversed(self._ops_trace):
                if it.get("id") == op_id:
                    entry = it
                    break
        if entry is None:
            entry = {
                "id": oid,
                "kind": kind,
                "step_id": step_id,
                "engine": engine,
                "tool_name": tool_name,
                "title": title or tool_name or kind,
                "status": status,
                "args_summary": args_summary[:260],
                "code": code[:5000],
                "code_lang": code_lang,
                "logs": [ln for ln in log.splitlines() if ln.strip()][-30:] if log else [],
                "output": output,
                "elapsed_ms": elapsed_ms,
                "created_at": ts,
                "updated_at": ts,
            }
            self._ops_trace.append(entry)
            self._ops_trace = self._ops_trace[-60:]
        else:
            if title:
                entry["title"] = title
            if status:
                entry["status"] = status
            if step_id:
                entry["step_id"] = step_id
            if engine:
                entry["engine"] = engine
            if tool_name:
                entry["tool_name"] = tool_name
            if args_summary:
                entry["args_summary"] = args_summary[:260]
            if code:
                entry["code"] = code[:5000]
            if code_lang:
                entry["code_lang"] = code_lang
            if log:
                lns = list(entry.get("logs") or [])
                lns.extend([ln for ln in log.splitlines() if ln.strip()])
                entry["logs"] = lns[-30:]
            if output:
                entry["output"] = output
            if elapsed_ms is not None:
                entry["elapsed_ms"] = int(elapsed_ms)
            entry["updated_at"] = ts

        await self.dispatch("ops_event", entry)
        return entry

    def get_ops_trace(self, limit: int = 40) -> list[dict[str, Any]]:
        return list(self._ops_trace[-max(1, min(limit, 60)) :])

    def clear_ops_trace(self) -> None:
        self._ops_trace.clear()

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
