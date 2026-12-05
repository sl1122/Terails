#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""bridge_gui.py —— AI 协作桥接器（图形界面，纯标准库 tkinter）

把 web_bridge.py 的五个动作做成按钮：全景决策打包 / 开工并打包 / 预览并落盘 /
合规提交 / 收工并回推。所有 Git 与网络操作都在后台线程执行，界面只负责展示与
确认；写盘与推送一律先弹窗预览，再让人点「确认」。

依赖：Python 3.10+ 标准库（tkinter / threading / queue），零外部包。
启动：pythonw tools/bridge_gui.py   （或双击桌面快捷方式「AI 协作桥接器」）

安全约束完全沿用 web_bridge.py：
- 落盘只走 `git apply`（先 --check 预检，绝不执行补丁里的任何内容）；
- 路径红线：仓库内 + 非 `..` / 绝对路径 / `.git/` / `.env` / `*.key` / `*.pem`；
- 项目保护目录：Terails 内置 `01_原始数据/`，另有 `.bridge.json` 的 readonly_dirs；
- 全链路 UTF-8；打包文本经 7 类正则脱敏后写剪贴板。
"""

from __future__ import annotations

import argparse
import contextlib
import importlib.util
import json
import os
import queue
import sys
import tempfile
import threading
import traceback
from pathlib import Path
try:
    import tkinter as tk
    from tkinter import filedialog, font as tkfont, messagebox, ttk
except ModuleNotFoundError:  # 例如精简版 / 便携版 Python 未带 tcl-tk
    sys.stderr.write(
        "当前 Python 缺少 tkinter，无法启动图形界面。\n"
        "请改用带 tcl-tk 的解释器，例如：\n"
        "    py -3.12 tools\\bridge_gui.py\n"
        "或先运行 tools\\create_gui_shortcut.ps1 由脚本自动挑选可用解释器。\n"
    )
    raise SystemExit(2)

APP_DIR = Path(__file__).resolve().parent
HISTORY_PATH = Path.home() / ".ai_bridge_history.json"
HISTORY_MAX = 12

FONT_FAMILY = "Microsoft YaHei UI"
FONT_SIZE = 9
MONO_FAMILY = "Consolas"

# 日志配色（浅色主题，对比度足够）
COLOR_OK = "#1a7f37"
COLOR_WARN = "#8a6100"
COLOR_ERR = "#b3261e"
COLOR_DIM = "#6b6b6b"
COLOR_BODY = "#202124"
COLOR_HEAD = "#1f4e79"


def _load_bridge():
    """把同目录的 web_bridge.py 作为模块加载（不依赖 sys.path）。"""
    target = APP_DIR / "web_bridge.py"
    if not target.is_file():
        raise SystemExit(f"找不到 {target}，请确认 bridge_gui.py 与 web_bridge.py 在同一目录")
    spec = importlib.util.spec_from_file_location("web_bridge", target)
    if spec is None or spec.loader is None:
        raise SystemExit(f"无法加载 {target}")
    module = importlib.util.module_from_spec(spec)
    sys.modules["web_bridge"] = module
    spec.loader.exec_module(module)
    return module


wb = _load_bridge()


def _enable_dpi() -> None:
    """Windows 高分屏：按系统 DPI 渲染，避免字体发虚。"""
    if os.name != "nt":
        return
    try:
        import ctypes

        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)  # type: ignore[attr-defined]
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()  # type: ignore[attr-defined]
    except Exception:
        pass


class _StreamWriter:
    """把 print 的输出按行塞进队列，交给主线程渲染。"""

    def __init__(self, sink: "queue.Queue[tuple[str, object]]") -> None:
        self._sink = sink
        self._buf = ""

    def write(self, text: str) -> int:
        if not text:
            return 0
        self._buf += text.replace("\r\n", "\n")
        while "\n" in self._buf:
            line, self._buf = self._buf.split("\n", 1)
            self._sink.put(("line", line))
        return len(text)

    def flush(self) -> None:
        if self._buf:
            self._sink.put(("line", self._buf))
            self._buf = ""


class CommitDialog(tk.Toplevel):
    """合规提交表单：说明 + Scope + 轮次 +（可选）Agent。"""

    def __init__(self, master: "BridgeApp", terails: bool) -> None:
        super().__init__(master)
        self.title("合规提交")
        self.resizable(False, False)
        self.transient(master)
        self.result: dict[str, str] | None = None
        self._terails = terails

        body = ttk.Frame(self, padding=14)
        body.pack(fill="both", expand=True)
        body.columnconfigure(1, weight=1)

        self.var_message = tk.StringVar()
        self.var_scope = tk.StringVar(value=master.scope_hint())
        self.var_ledger = tk.StringVar(value=master.ledger_hint())
        self.var_agent = tk.StringVar(value=master.agent_var.get().strip() or "Gemini-Web")

        row = 0
        ttk.Label(body, text="提交说明").grid(row=row, column=0, sticky="w", pady=6)
        entry = ttk.Entry(body, textvariable=self.var_message, width=52)
        entry.grid(row=row, column=1, sticky="we", pady=6, padx=(8, 0))
        row += 1

        ttk.Label(body, text="Scope").grid(row=row, column=0, sticky="w", pady=6)
        ttk.Entry(body, textvariable=self.var_scope, width=52).grid(
            row=row, column=1, sticky="we", pady=6, padx=(8, 0)
        )
        row += 1

        if terails:
            ttk.Label(body, text="台账轮次").grid(row=row, column=0, sticky="w", pady=6)
            ttk.Entry(body, textvariable=self.var_ledger, width=52).grid(
                row=row, column=1, sticky="we", pady=6, padx=(8, 0)
            )
            row += 1

            ttk.Label(body, text="Agent 名").grid(row=row, column=0, sticky="w", pady=6)
            ttk.Entry(body, textvariable=self.var_agent, width=52).grid(
                row=row, column=1, sticky="we", pady=6, padx=(8, 0)
            )
            row += 1

        hint = (
            "Terails：提交说明首行写 type(scope): 一句话，会自动补三行 trailer"
            if terails
            else "通用模式：只提交说明；Scope / 轮次留空即可"
        )
        ttk.Label(body, text=hint, foreground=COLOR_DIM).grid(
            row=row, column=0, columnspan=2, sticky="w", pady=(2, 8)
        )
        row += 1

        self.preview = tk.Text(body, height=7, width=62, wrap="word", font=(MONO_FAMILY, 9))
        self.preview.grid(row=row, column=0, columnspan=2, sticky="we", pady=(0, 8))
        self.preview.configure(state="disabled")
        row += 1

        bar = ttk.Frame(body)
        bar.grid(row=row, column=0, columnspan=2, sticky="e")
        ttk.Button(bar, text="刷新预览", command=self._refresh_preview).pack(side="left", padx=4)
        ttk.Button(bar, text="取消", command=self.destroy).pack(side="left", padx=4)
        ttk.Button(bar, text="确认提交", command=self._submit).pack(side="left", padx=4)

        self.bind("<Escape>", lambda _event: self.destroy())
        self.bind("<Return>", lambda _event: self._submit())
        self._refresh_preview()
        entry.focus_set()
        self.grab_set()
        self.update_idletasks()
        self._center_on(master)

    def _center_on(self, master: tk.Misc) -> None:
        self.update_idletasks()
        width, height = self.winfo_width(), self.winfo_height()
        x = master.winfo_rootx() + max(0, (master.winfo_width() - width) // 2)
        y = master.winfo_rooty() + max(0, (master.winfo_height() - height) // 3)
        self.geometry(f"+{x}+{y}")

    def _refresh_preview(self) -> None:
        try:
            message = wb.build_commit_message(
                self.var_message.get().strip(),
                self.var_agent.get().strip() if self._terails else "",
                self.var_scope.get().strip() if self._terails else "",
                self.var_ledger.get().strip() if self._terails else "",
            )
        except Exception as exc:  # noqa: BLE001
            message = f"（提交说明为空：{exc}）"
        self.preview.configure(state="normal")
        self.preview.delete("1.0", "end")
        self.preview.insert("1.0", message)
        self.preview.configure(state="disabled")

    def _submit(self) -> None:
        if not self.var_message.get().strip():
            messagebox.showwarning("缺少提交说明", "请填写提交说明首行，例如 fix(web): 修滚动", parent=self)
            return
        if self._terails and not self.var_ledger.get().strip():
            messagebox.showwarning("缺少轮次", "Terails 模式必须填写台账轮次，例如 A-05/R1", parent=self)
            return
        self.result = {
            "message": self.var_message.get().strip(),
            "scope": self.var_scope.get().strip(),
            "ledger": self.var_ledger.get().strip(),
            "agent": self.var_agent.get().strip(),
        }
        self.destroy()


class BridgeApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("AI 协作桥接器")
        self.minsize(760, 560)
        self.configure(bg="#f7f8fa")

        # 先定 tk scaling 再建控件：字体与控件请求尺寸都依赖它，顺序反了会量错
        try:
            self.tk.call("tk", "scaling", max(1.0, self.winfo_fpixels("1i") / 72.0))
        except Exception:
            pass

        self.root: Path | None = None
        self.files: list[str] = []
        self.busy = False
        self._queue: "queue.Queue[tuple[str, object]]" = queue.Queue()
        self._history: list[str] = []
        self._on_done = None
        self._last_merge_cmd = ""
        self.action_buttons: list[ttk.Button] = []

        self._init_style()
        self._build_ui()
        self._fit_window()
        self._load_history()
        self._restore_project()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _fit_window(self) -> None:
        """按实际 DPI 开窗：920×680 是 100% 缩放下的设计基准，高 DPI 下等比放大。

        内容比窗口更大时以内容为准；屏幕装不下时先压缩日志区（可滚动），
        保证五个按钮与日志工具条不被挤出可视区域。
        """
        self.update_idletasks()
        try:
            factor = self.winfo_fpixels("1i") / 96.0
        except Exception:
            factor = 1.0
        factor = max(1.0, min(factor, 3.0))
        width = max(int(920 * factor), self.winfo_reqwidth() + 16)
        height = max(int(680 * factor), self.winfo_reqheight() + 16)
        max_w = max(760, self.winfo_screenwidth() - 40)
        max_h = max(560, self.winfo_screenheight() - 80)
        if height > max_h:
            deficit = height - max_h
            line = 22
            new_height = int(self.log.cget("height")) - max(1, deficit // line)
            self.log.configure(height=max(3, new_height))
            self.update_idletasks()
            height = max(self.winfo_reqheight() + 16, max_h)
        self.geometry(f"{min(width, max_w)}x{min(height, max_h)}")

    # ------------------------------------------------------------ 外观
    def _init_style(self) -> None:
        try:
            families = set(tkfont.families(self))
        except Exception:
            families = set()
        family = FONT_FAMILY if FONT_FAMILY in families else "Segoe UI"
        self._family = family
        self.option_add("*Font", (family, FONT_SIZE))
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure(".", font=(family, FONT_SIZE))
        style.configure("TButton", padding=(8, 5))
        style.configure("Action.TButton", padding=(8, 7), font=(family, FONT_SIZE))
        style.configure("TLabelframe.Label", font=(family, FONT_SIZE, "bold"))
        style.configure("TLabel", background="#f7f8fa")
        style.configure("TFrame", background="#f7f8fa")
        style.configure("TLabelframe", background="#f7f8fa")

    def _build_ui(self) -> None:
        outer = ttk.Frame(self, padding=(12, 10, 12, 8))
        outer.pack(fill="both", expand=True)

        # ---- 顶部项目栏
        proj = ttk.LabelFrame(outer, text="项目", padding=(10, 6))
        proj.pack(fill="x")
        proj.columnconfigure(1, weight=1)

        ttk.Label(proj, text="项目目录").grid(row=0, column=0, sticky="w")
        self.project_var = tk.StringVar()
        self.cmb_project = ttk.Combobox(proj, textvariable=self.project_var, state="readonly")
        self.cmb_project.grid(row=0, column=1, sticky="we", padx=8)
        self.cmb_project.bind("<<ComboboxSelected>>", self._on_project_selected)
        ttk.Button(proj, text="浏览…", command=self._browse_project).grid(row=0, column=2, padx=(0, 6))
        self.mode_label = tk.Label(
            proj, text="未选择项目", bg="#eeeeee", fg="#555555", padx=10, pady=2, font=(self._family, FONT_SIZE)
        )
        self.mode_label.grid(row=0, column=3, sticky="e")

        # ---- 协作状态栏
        stat = ttk.LabelFrame(outer, text="协作状态", padding=(10, 6))
        stat.pack(fill="x", pady=(8, 0))
        stat.columnconfigure(5, weight=1)

        ttk.Label(stat, text="分区").grid(row=0, column=0, sticky="w")
        self.agent_var = tk.StringVar(value="A-05")
        self.ent_agent = ttk.Entry(stat, textvariable=self.agent_var, width=8)
        self.ent_agent.grid(row=0, column=1, sticky="w", padx=(4, 12))

        ttk.Label(stat, text="Agent 名").grid(row=0, column=2, sticky="w")
        self.agent_name_var = tk.StringVar(value="Gemini-Web")
        self.ent_agent_name = ttk.Entry(stat, textvariable=self.agent_name_var, width=16)
        self.ent_agent_name.grid(row=0, column=3, sticky="w", padx=(4, 12))

        self.btn_refresh = ttk.Button(stat, text="刷新状态", command=self.action_refresh)
        self.btn_refresh.grid(row=0, column=4, sticky="w")

        self.status_var = tk.StringVar(value="请选择项目目录")
        self.status_label = ttk.Label(
            stat, textvariable=self.status_var, foreground=COLOR_DIM, justify="left"
        )
        self.status_label.grid(row=1, column=0, columnspan=7, sticky="we", pady=(6, 0))
        # 分支名很长时按可用宽度折行，避免把窗口撑宽
        stat.bind(
            "<Configure>",
            lambda event: self.status_label.configure(wraplength=max(240, event.width - 28)),
        )

        # ---- 白名单文件
        files_box = ttk.LabelFrame(outer, text="白名单文件（随包附带，逐个校验路径与红线）", padding=(10, 6))
        files_box.pack(fill="both", expand=False, pady=(8, 0))
        files_box.columnconfigure(0, weight=1)

        list_wrap = ttk.Frame(files_box)
        list_wrap.grid(row=0, column=0, sticky="nsew")
        list_wrap.columnconfigure(0, weight=1)
        self.lst_files = tk.Listbox(
            list_wrap, height=4, activestyle="none", selectmode="extended", font=(MONO_FAMILY, 9)
        )
        self.lst_files.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(list_wrap, orient="vertical", command=self.lst_files.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        self.lst_files.configure(yscrollcommand=scroll.set)

        btn_col = ttk.Frame(files_box)
        btn_col.grid(row=0, column=1, sticky="ns", padx=(8, 0))
        ttk.Button(btn_col, text="添加文件", command=self._add_files).pack(fill="x", pady=2)
        ttk.Button(btn_col, text="移除选中", command=self._remove_files).pack(fill="x", pady=2)
        ttk.Button(btn_col, text="清空", command=self._clear_files).pack(fill="x", pady=2)

        # ---- 五个核心动作
        actions = ttk.LabelFrame(outer, text="操作", padding=(10, 6))
        actions.pack(fill="x", pady=(8, 0))
        for idx in range(5):
            actions.columnconfigure(idx, weight=1)

        specs = [
            ("全景决策打包", "Decision", self.action_decision),
            ("开工并打包", "Start", self.action_start),
            ("预览并落盘", "Apply", self.action_apply),
            ("合规提交", "Commit", self.action_commit),
            ("收工并回推", "Finish", self.action_finish),
        ]
        for idx, (title, tag, handler) in enumerate(specs):
            btn = ttk.Button(
                actions, text=f"{title}\n{tag}", style="Action.TButton", command=handler
            )
            btn.grid(row=0, column=idx, sticky="we", padx=3)
            self.action_buttons.append(btn)

        bar = ttk.Frame(outer)
        bar.pack(fill="x", pady=(6, 0))
        self.btn_copy_merge = ttk.Button(
            bar, text="复制主树合入命令", command=self._copy_merge_command, state="disabled"
        )
        self.btn_copy_merge.pack(side="left")
        ttk.Label(
            bar, text="写盘/推送前都会弹窗预览；不会自动合并到 main。", foreground=COLOR_DIM
        ).pack(side="left", padx=(10, 0))

        # ---- 日志
        log_box = ttk.LabelFrame(outer, text="实时日志", padding=(10, 6))
        log_box.pack(fill="both", expand=True, pady=(8, 0))
        log_box.columnconfigure(0, weight=1)
        log_box.rowconfigure(0, weight=1)

        self.log = tk.Text(
            log_box,
            wrap="word",
            height=8,
            state="disabled",
            font=(MONO_FAMILY, 9),
            bg="#ffffff",
            relief="flat",
            highlightthickness=1,
            highlightbackground="#d9dce1",
        )
        self.log.grid(row=0, column=0, sticky="nsew")
        log_scroll = ttk.Scrollbar(log_box, orient="vertical", command=self.log.yview)
        log_scroll.grid(row=0, column=1, sticky="ns")
        self.log.configure(yscrollcommand=log_scroll.set)

        self.log.tag_configure("ok", foreground=COLOR_OK)
        self.log.tag_configure("warn", foreground=COLOR_WARN)
        self.log.tag_configure("err", foreground=COLOR_ERR)
        self.log.tag_configure("dim", foreground=COLOR_DIM)
        self.log.tag_configure("head", foreground=COLOR_HEAD, font=(MONO_FAMILY, 9, "bold"))

        log_bar = ttk.Frame(log_box)
        log_bar.grid(row=1, column=0, columnspan=2, sticky="e", pady=(6, 0))
        ttk.Button(log_bar, text="清空日志", command=self._clear_log).pack(side="left", padx=4)
        ttk.Button(log_bar, text="复制日志", command=self._copy_log).pack(side="left", padx=4)

    # ------------------------------------------------------------ 历史项目
    def _load_history(self) -> None:
        try:
            data = json.loads(HISTORY_PATH.read_text(encoding="utf-8"))
        except Exception:
            data = {}
        recent = [item for item in (data.get("recent") or []) if isinstance(item, str)]
        self._history = recent[:HISTORY_MAX]
        last = data.get("last") if isinstance(data.get("last"), str) else (self._history[0] if self._history else "")
        self._last_project = last
        self.cmb_project["values"] = self._history

    def _save_history(self) -> None:
        payload = {"recent": self._history[:HISTORY_MAX], "last": str(self.root) if self.root else ""}
        try:
            HISTORY_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            pass

    def _push_history(self, root: Path) -> None:
        text = str(root)
        self._history = [item for item in self._history if os.path.normcase(item) != os.path.normcase(text)]
        self._history.insert(0, text)
        del self._history[HISTORY_MAX:]
        self.cmb_project["values"] = self._history
        self._save_history()

    def _restore_project(self) -> None:
        candidates: list[str] = []
        if getattr(self, "_last_project", ""):
            candidates.append(self._last_project)
        candidates.extend(self._history)
        candidates.extend([str(Path.cwd()), str(APP_DIR.parent)])

        for candidate in candidates:
            try:
                if not candidate or not Path(candidate).exists():
                    continue
                self._apply_project(Path(candidate), announce=False)
                return
            except Exception:
                continue
        self._append_log("未找到可用的 Git 项目，请点「浏览…」选择仓库目录。", "warn")

    # ------------------------------------------------------------ 项目切换
    def _browse_project(self) -> None:
        initial = str(self.root) if self.root else str(Path.home())
        chosen = filedialog.askdirectory(title="选择 Git 项目目录", initialdir=initial)
        if chosen:
            self._apply_project(Path(chosen))

    def _on_project_selected(self, _event: object = None) -> None:
        value = self.project_var.get().strip()
        if value:
            self._apply_project(Path(value))

    def _apply_project(self, path: Path, announce: bool = True) -> None:
        if self.busy:
            messagebox.showinfo("请稍候", "当前有任务在执行，完成后再切换项目")
            return
        root = wb.set_repo(path)
        wb.use_root(root)
        self.root = root
        self.project_var.set(str(root))
        self._push_history(root)

        terails = wb.is_terails_mode(root)
        if terails:
            self.mode_label.configure(text="Terails 模式", bg="#e6f0fb", fg="#1f4e79")
            self.ent_agent.configure(state="normal")
        else:
            self.mode_label.configure(text="通用 Git 模式", bg="#f0f0f0", fg="#555555")
            self.ent_agent.configure(state="disabled")

        self.files.clear()
        self._refresh_file_list()
        self.btn_copy_merge.configure(state="disabled")
        self._last_merge_cmd = ""
        if announce:
            self._append_log(f"切换到项目：{root}（{wb.mode_label(root)}）", "head")
        # 延后刷新：__init__ 阶段还没有 mainloop，直接跑会阻塞启动流程
        self.after(60, self.action_refresh)

    def _require_root(self) -> Path:
        if self.root is None:
            raise wb.BridgeError("请先选择项目目录")
        return self.root

    def _sync_root(self) -> Path:
        root = self._require_root()
        wb.set_repo(root)
        wb.use_root(root)
        return root

    # ------------------------------------------------------------ 文件列表
    def _refresh_file_list(self) -> None:
        self.lst_files.delete(0, "end")
        for item in self.files:
            self.lst_files.insert("end", item)

    def _add_files(self) -> None:
        try:
            root = self._require_root()
        except wb.BridgeError as exc:
            messagebox.showwarning("未选择项目", str(exc))
            return
        picked = filedialog.askopenfilenames(
            title="选择要附带的白名单文件（仅限仓库内）",
            initialdir=str(root),
        )
        rejected: list[str] = []
        added = 0
        for raw in picked:
            try:
                target = Path(raw).resolve()
                rel = target.relative_to(root).as_posix()
                wb.check_target(rel, must_exist=True, root=root)
            except wb.BridgeError as exc:
                rejected.append(f"{Path(raw).name}：{exc}")
                continue
            except ValueError:
                rejected.append(f"{Path(raw).name}：不在仓库内（{root}）")
                continue
            except OSError as exc:
                rejected.append(f"{Path(raw).name}：{exc}")
                continue
            if rel not in self.files:
                self.files.append(rel)
                added += 1
        self._refresh_file_list()
        if added:
            self._append_log(f"已加入白名单：{added} 个文件", "ok")
        for item in rejected:
            self._append_log(f"拦截 {item}", "err")
        if rejected:
            messagebox.showerror("部分文件被拦截", "以下文件未加入：\n\n" + "\n".join(rejected[:8]))

    def _remove_files(self) -> None:
        for index in sorted(self.lst_files.curselection(), reverse=True):
            del self.files[index]
        self._refresh_file_list()

    def _clear_files(self) -> None:
        self.files.clear()
        self._refresh_file_list()

    # ------------------------------------------------------------ 日志
    def _append_log(self, line: str, tag: str | None = None) -> None:
        if tag is None:
            stripped = line.lstrip()
            if stripped.startswith("✔"):
                tag = "ok"
            elif stripped.startswith("✘"):
                tag = "err"
            elif stripped.startswith("!"):
                tag = "warn"
            elif stripped.startswith(("·", "?")):
                tag = "dim"
            elif stripped.startswith("──"):
                tag = "head"
            else:
                tag = "body"
        self.log.configure(state="normal")
        self.log.insert("end", line + "\n", tag)
        self.log.see("end")
        self.log.configure(state="disabled")

    def _clear_log(self) -> None:
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")

    def _copy_log(self) -> None:
        text = self.log.get("1.0", "end").strip()
        if not text:
            return
        self.clipboard_clear()
        self.clipboard_append(text)
        self._append_log("日志已复制到剪贴板", "ok")

    # ------------------------------------------------------------ 线程调度
    def _set_actions_enabled(self, enabled: bool) -> None:
        state = "normal" if enabled else "disabled"
        for btn in self.action_buttons:
            btn.configure(state=state)
        self.btn_refresh.configure(state=state)

    def _run(self, title: str, worker, on_done=None) -> None:
        if self.busy:
            messagebox.showinfo("请稍候", "上一个任务还没结束")
            return
        try:
            self._sync_root()
        except wb.BridgeError as exc:
            messagebox.showwarning("未选择项目", str(exc))
            return
        self.busy = True
        self._set_actions_enabled(False)
        self._queue = queue.Queue()
        self._on_done = on_done
        self._append_log("")
        self._append_log(f"▶ {title}", "head")

        sink = self._queue

        def runner() -> None:
            writer = _StreamWriter(sink)
            try:
                with contextlib.redirect_stdout(writer), contextlib.redirect_stderr(writer):
                    result = worker()
                writer.flush()
                sink.put(("done", result))
            except wb.BridgeError as exc:
                writer.flush()
                sink.put(("fail", str(exc)))
            except Exception as exc:  # noqa: BLE001 - 兜底，不炸界面
                writer.flush()
                detail = f"{exc.__class__.__name__}: {exc}"
                if os.environ.get("TB_DEBUG"):
                    traceback.print_exc()
                sink.put(("fail", detail))

        threading.Thread(target=runner, name="bridge-worker", daemon=True).start()
        self.after(60, self._poll)

    def _poll(self) -> None:
        try:
            while True:
                kind, payload = self._queue.get_nowait()
                if kind == "line":
                    self._append_log(str(payload))
                elif kind == "done":
                    self._finish(0, payload)
                    return
                elif kind == "fail":
                    self._append_log(f"✘ {payload}", "err")
                    self._finish(1, None)
                    return
        except queue.Empty:
            pass
        self.after(60, self._poll)

    def _finish(self, rc: int, payload) -> None:
        self.busy = False
        self._set_actions_enabled(True)
        self._append_log("✔ 完成" if rc == 0 else "✘ 未完成（详见上方日志）", "ok" if rc == 0 else "err")
        callback, self._on_done = self._on_done, None
        if callback is not None:
            try:
                callback(rc, payload)
            except Exception as exc:  # noqa: BLE001
                self._append_log(f"✘ 后续处理失败：{exc}", "err")

    # ------------------------------------------------------------ 状态刷新
    def action_refresh(self) -> None:
        if self.busy or self.root is None:
            return

        def worker():
            root = self._require_root()
            branch = wb.current_branch(root)
            head = ""
            try:
                head = wb.git_text("rev-parse", "--short", "HEAD", root=root)
            except wb.BridgeError:
                head = "?"
            terails = wb.is_terails_mode(root)
            parts = [f"分支 {branch} @ {head}"]
            merge_cmd = ""
            if terails:
                agent = self.agent_var.get().strip()
                try:
                    normalized = wb.normalize_agent_id(agent)
                    tree, _ = wb.find_worktree(normalized)
                except wb.BridgeError:
                    tree = None
                if tree is None:
                    parts.append(f"工作树 未创建（tb start {agent or 'A-xx'}）")
                else:
                    port = wb.read_worktree_port(tree)
                    parts.append(f"工作树 {tree.name}{' :' + str(port) if port else ''}")
                    merge_cmd = self._merge_command(normalized, tree)
                base, reason = wb.desktop_base()
                online = False
                if base:
                    good, _, _ = wb._http_json(f"{base}/api/health", timeout=1.5)
                    online = bool(good)
                parts.append("桌面端 在线" if online else f"桌面端 离线（{reason or base}）")
            else:
                parts.append("工作树 不适用（通用模式）")
            return {"text": " ｜ ".join(parts), "merge": merge_cmd}

        def done(rc: int, payload) -> None:
            if rc != 0 or not isinstance(payload, dict):
                return
            self.status_var.set(payload.get("text") or "")
            merge_cmd = payload.get("merge") or ""
            self._last_merge_cmd = merge_cmd
            self.btn_copy_merge.configure(state="normal" if merge_cmd else "disabled")

        self._run("刷新状态", worker, done)

    def _merge_command(self, agent: str, worktree: Path) -> str:
        try:
            main_root = wb.base_root()
        except Exception:
            main_root = self.root
        return (
            f'cd "{main_root}"\n'
            f"git merge --no-ff agent/{agent}\n"
            f'git worktree remove "{worktree}"\n'
            f"git branch -d agent/{agent}"
        )

    def _copy_merge_command(self) -> None:
        if not self._last_merge_cmd:
            return
        self.clipboard_clear()
        self.clipboard_append(self._last_merge_cmd)
        self._append_log("已复制主树合入与清理命令到剪贴板", "ok")

    # ------------------------------------------------------------ 五个动作
    def action_decision(self) -> None:
        def worker():
            root = self._require_root()
            ns = argparse.Namespace(depth=wb.DECISION_TREE_DEPTH, fetch=False, no_clip=False)
            return wb.cmd_pack_decision(ns)

        self._run("全景决策打包", worker)

    def action_start(self) -> None:
        agent = self.agent_var.get().strip()

        def worker():
            root = self._require_root()
            if wb.is_terails_mode(root) and not agent:
                raise wb.BridgeError("Terails 模式需要填写分区编号（如 A-05）")
            ns = argparse.Namespace(agent_id=agent or None, files=list(self.files), no_clip=False)
            return wb.cmd_start(ns)

        self._run("开工并打包", worker, lambda rc, _p: self.action_refresh() if rc == 0 else None)

    def action_apply(self) -> None:
        agent = self.agent_var.get().strip()

        def prepare():
            root = self._require_root()
            # 预检必须落在真正会落盘的那棵树上：Terails 模式下 cmd_apply 会把作用域切到
            # 分区 worktree，若这里拿主树做 git apply --check，预检通过也可能在工作树失败。
            check_root = root
            if wb.is_terails_mode(root) and agent:
                check_root = wb.require_worktree(wb.normalize_agent_id(agent))
                print(f"· 预检目标：分区 {agent} 的工作树 {check_root}")
            raw = wb.clipboard_read()
            if not raw.strip():
                raise wb.BridgeError("剪贴板是空的：先把网页端 AI 返回的补丁复制下来")
            patch = wb.extract_unified_diff(raw)
            patch, fixed = wb.normalize_new_file_mode(patch)
            if fixed:
                print(f"· 补全 {fixed} 处缺失的 new file mode（AI 输出常见遗漏）")
            deltas = wb.parse_patch(patch)  # 内部逐个路径做红线校验
            handle, name = tempfile.mkstemp(prefix="terails-gui-", suffix=".diff")
            os.close(handle)
            tmp = Path(name)
            tmp.write_text(patch, encoding="utf-8", newline="\n")
            check = wb.git("apply", "--check", "--whitespace=nowarn", str(tmp), root=check_root)
            if check.returncode != 0:
                tmp.unlink(missing_ok=True)
                detail = (check.stderr or check.stdout).strip()
                raise wb.BridgeError(f"预检未通过（{check_root} 未改动）：\n" + detail)
            print(f"✔ 预检通过：{len(deltas)} 个文件待应用")
            for delta in deltas:
                tags = []
                if delta.new_file:
                    tags.append("新增")
                if delta.deleted:
                    tags.append("删除")
                suffix = f"（{'/'.join(tags)}）" if tags else ""
                print(f"  {delta.path}  +{delta.added} / -{delta.removed} {suffix}")
            return {"tmp": str(tmp), "deltas": deltas}

        def ready(rc: int, payload) -> None:
            if rc != 0 or not isinstance(payload, dict):
                return
            deltas = payload["deltas"]
            total_add = sum(d.added for d in deltas)
            total_del = sum(d.removed for d in deltas)
            lines = [f"{len(deltas)} 个文件，+{total_add} / -{total_del}", ""]
            for delta in deltas[:18]:
                tags = []
                if delta.new_file:
                    tags.append("新增")
                if delta.deleted:
                    tags.append("删除")
                mark = f" [{'/'.join(tags)}]" if tags else ""
                lines.append(f"  {delta.path}   +{delta.added} / -{delta.removed}{mark}")
            if len(deltas) > 18:
                lines.append(f"  … 另有 {len(deltas) - 18} 个文件")
            lines.append("")
            lines.append("确认后只会执行 git apply（不提交、不推送）。")
            if not messagebox.askyesno("确认落盘", "\n".join(lines)):
                Path(payload["tmp"]).unlink(missing_ok=True)
                self._append_log("已取消落盘，工作区未改动", "warn")
                return

            tmp = payload["tmp"]

            def worker():
                root = self._require_root()
                terails = wb.is_terails_mode(root)
                ns = argparse.Namespace(
                    agent=None,
                    agent_id=(agent or None) if terails else None,
                    from_file=tmp,
                    yes=True,
                )
                try:
                    return wb.cmd_apply(ns)
                finally:
                    Path(tmp).unlink(missing_ok=True)

            self._run("预览并落盘", worker, lambda rc2, _p: self.action_refresh() if rc2 == 0 else None)

        self._run("读取剪贴板补丁并预检", prepare, ready)

    def action_commit(self) -> None:
        try:
            root = self._require_root()
        except wb.BridgeError as exc:
            messagebox.showwarning("未选择项目", str(exc))
            return
        terails = wb.is_terails_mode(root)
        dialog = CommitDialog(self, terails)
        self.wait_window(dialog)
        if not dialog.result:
            return
        form = dialog.result
        agent = self.agent_var.get().strip()

        def worker():
            root_inner = self._require_root()
            is_terails = wb.is_terails_mode(root_inner)
            ns = argparse.Namespace(
                agent_ref=None,
                agent_id=(agent or None) if is_terails else None,
                agent=form["agent"] if is_terails else "",
                scope=form["scope"] if is_terails else "",
                ledger=form["ledger"] if is_terails else "",
                message=form["message"],
                dry_run=False,
                yes=True,
            )
            return wb.cmd_commit(ns)

        self._run("合规提交", worker, lambda rc, _p: self.action_refresh() if rc == 0 else None)

    def action_finish(self) -> None:
        agent = self.agent_var.get().strip()

        def collect() -> dict[str, str] | None:
            root = self._require_root()
            terails = wb.is_terails_mode(root)
            if terails and not agent:
                messagebox.showwarning("缺少分区", "Terails 模式请先填写分区编号（如 A-05）")
                return None
            # 收工推的是分区分支，弹窗里必须显示工作树的真实分支与路径，不能拿主树的 main 糊弄
            target_root = root
            branch = wb.current_branch(root)
            if terails:
                try:
                    target_root = wb.require_worktree(wb.normalize_agent_id(agent))
                except wb.BridgeError as exc:
                    messagebox.showwarning("未找到工作树", str(exc))
                    return None
                branch = wb.current_branch(target_root)
            detail = f"将要推送分支：{branch}\n仓库：{target_root}\n"
            if terails:
                detail += f"主树：{root}\n分区：{wb.normalize_agent_id(agent)}\n"
            if not messagebox.askyesno(
                "确认收工",
                detail + "\n推送前会先检查工作区是否干净，并核对远端 HEAD。\n继续？",
            ):
                return None
            return {"agent": agent, "terails": terails}

        plan = collect()
        if plan is None:
            self._append_log("已取消收工", "warn")
            return
        terails = plan["terails"]
        if terails and not agent:
            messagebox.showwarning("缺少分区", "Terails 模式请先填写分区编号（如 A-05）")
            return

        # 结论必须在主线程收集，工作线程里弹窗会卡死界面
        if terails:
            summary = self._ask_summary()
            if summary is None:
                self._append_log("已取消收工（未填写结论）", "warn")
                return
        else:
            summary = ""

        def worker2():
            root_inner = self._require_root()
            is_terails = wb.is_terails_mode(root_inner)
            ns = argparse.Namespace(
                agent_id=(agent or None) if is_terails else None,
                ledger=self.ledger_hint() if is_terails else "",
                summary=summary,
                agent_name=self.agent_name_var.get().strip() or agent,
                yes=True,
            )
            return wb.cmd_finish(ns)

        def done(rc: int, _payload) -> None:
            if rc == 0 and terails:
                try:
                    normalized = wb.normalize_agent_id(agent)
                    tree, _ = wb.find_worktree(normalized)
                    if tree is not None:
                        self._last_merge_cmd = self._merge_command(normalized, tree)
                        self.btn_copy_merge.configure(state="normal")
                        self._append_log("可用「复制主树合入命令」获取合入与清理指令", "dim")
                except wb.BridgeError:
                    pass
            self.action_refresh()

        self._run("收工并回推", worker2, done)

    # ------------------------------------------------------------ 提示辅助
    def ledger_hint(self) -> str:
        agent = self.agent_var.get().strip() or "A-05"
        return f"{agent}/R1"

    def scope_hint(self) -> str:
        return self.files[0] if self.files else ""

    def _ask_summary(self) -> str | None:
        dialog = _SummaryDialog(self, self.agent_var.get().strip() or "A-05")
        self.wait_window(dialog)
        return dialog.result

    # ------------------------------------------------------------ 关闭
    def _on_close(self) -> None:
        if self.busy and not messagebox.askyesno("任务进行中", "有任务正在执行，确定退出？"):
            return
        self.destroy()


class _SummaryDialog(tk.Toplevel):
    """收工结论一句话。"""

    def __init__(self, master: "BridgeApp", agent: str) -> None:
        super().__init__(master)
        self.title(f"收工结论 · {agent}")
        self.resizable(False, False)
        self.transient(master)
        self.result: str | None = None

        body = ttk.Frame(self, padding=14)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text="一句话结论（会写进回推内容，可直接贴进群聊）").pack(anchor="w")
        self.var = tk.StringVar(value=f"{agent} 本轮完成")
        entry = ttk.Entry(body, textvariable=self.var, width=58)
        entry.pack(fill="x", pady=(6, 10))
        entry.focus_set()
        entry.select_range(0, "end")

        bar = ttk.Frame(body)
        bar.pack(anchor="e")
        ttk.Button(bar, text="取消", command=self.destroy).pack(side="left", padx=4)
        ttk.Button(bar, text="确定", command=self._ok).pack(side="left", padx=4)
        self.bind("<Return>", lambda _e: self._ok())
        self.bind("<Escape>", lambda _e: self.destroy())
        self.grab_set()

    def _ok(self) -> None:
        text = self.var.get().strip()
        if not text:
            messagebox.showwarning("缺少结论", "请填写一句话结论", parent=self)
            return
        self.result = text
        self.destroy()


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    except Exception:
        pass
    _enable_dpi()
    app = BridgeApp()
    app.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
