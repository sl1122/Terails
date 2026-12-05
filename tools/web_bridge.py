#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""web_bridge.py —— AI 协作桥接命令行（纯本地、零外部依赖）

两种模式，同一套护栏
--------------------
- **Terails 协作模式**：目标仓库存在 `AGENTS.md` 或 `docs/AGENT_CONTRIBUTIONS.md` 时启用，
  带台账摘要、桌面端租约/收件箱、`../wt-Axx` 独立工作树与 `Agent / Scope / Ledger` 三行 trailer。
- **通用 Git 模式**：两者都不存在时自动降级，只保留 Git 日志/状态、白名单源码打包、
  安全 `git apply` 落盘与标准 `git commit`（台账/桌面端/工作树全部跳过）。

目标仓库用 `--repo <路径>` 指定（默认从当前目录向上查找 `.git`），因此同一个 `tb`
既能服务 Terails，也能服务任意本地 Git 项目。

0→5 全流程（`py -3.12 tools/web_bridge.py <cmd>`；装过 tb 后直接用 tb）：

    0) start  A-05   git fetch + 建/进 ../wt-A05 + 端口探测 + 打包现场到剪贴板
    1)        （网页端）粘现场，让 AI 只回 unified diff
    2) apply  A-05   预检 + 人工确认 + 落盘到工作树（不污染主树）
    3) commit A-05   三行 trailer + 预览 + 本地提交
    4) finish A-05   push + 核对远端 + 回推结论 + 打印合入命令

图形界面：`tools/bridge_gui.py`（tkinter，把上面五步做成按钮）。

更多用法：

    # 决策快照：目录树 + 状态 + 分支/工作树 + 近期提交 + 台账决策摘要（或 README）
    py -3.12 tools/web_bridge.py pack-decision
    py -3.12 tools/web_bridge.py --repo D:\\proj pack-decision --fetch

    # 通用 Git 项目：无台账、无工作树，直接在当前仓库操作
    py -3.12 tools/web_bridge.py --repo D:\\proj start
    py -3.12 tools/web_bridge.py --repo D:\\proj commit -m "fix: 一句话"

    # 自动化场景跳过 y/N（会真的落盘/推送，慎用）
    py -3.12 tools/web_bridge.py apply --from-file fix.diff --yes

安装全局快捷命令（写入各 PowerShell 的 $PROFILE，幂等）：

    py -3.12 tools/web_bridge.py install-tb
    . $PROFILE          # 或重开终端；之后任意目录可用 tb ...

安全硬护栏（不可妥协，升级后一条未减）
--------------------------------------
1. 绝不执行任意 Shell：apply 只接受标准 unified diff，经 `git apply` 落盘；
2. 路径红线：所有路径必须落在目标工作树内，拒绝 `..` 穿越与绝对路径；
   `.git/`、`.env`、`*.key`、`*.pem` 一律拦截；项目保护目录（Terails 内置
   `01_原始数据/`，另可由仓库根 `.bridge.json` 的 `readonly_dirs` 追加）双向拦截；
3. 敏感信息脱敏：打包文本经正则扫描后，密钥/令牌一律替换成 `[REDACTED]` 并告警；
4. UTF-8 全链路：文件读写、git 子进程、剪贴板交互统一 UTF-8，避免 PowerShell 乱码；
5. 写/外发一律确认：apply / commit / push / reply 默认先预览再问 y/N；绝不自动合并到 main。

退出码：0 成功；1 执行失败或被取消；2 参数或护栏拦截。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Sequence
from urllib import error as urlerror
from urllib import request as urlrequest

# ---------------------------------------------------------------- 常量与配置

SCRIPT_PATH = Path(__file__).resolve()
REPO_ROOT = SCRIPT_PATH.parent.parent

AGENTS_REL = "AGENTS.md"
LEDGER_REL = "docs/AGENT_CONTRIBUTIONS.md"
RUNTIME_REL = Path.home() / ".terails" / "runtime.json"

# 红线：禁止打包、禁止写入/修改/删除
BLOCKED_DIRS = ("01_原始数据",)
BLOCKED_NAMES = {".env", ".git", "id_rsa", "id_ed25519", ".netrc", ".npmrc", ".pypirc"}
BLOCKED_SUFFIXES = (".key", ".pem", ".pfx", ".p12", ".jks", ".keystore", ".ppk", ".kdbx")

AGENT_MD_MAX_LINES = 200
LEDGER_ROUND_MAX_LINES = 40
EXTRA_FILE_MAX_LINES = 1200
PACK_WARN_CHARS = 120_000

LEDGER_PREFIXES = ("docs/AGENT_CONTRIBUTIONS.md", "docs/agents/", ".agents/ledger/")

# 多项目适配：项目级配置、目录树排除项、决策打包体量
BRIDGE_CONFIG_REL = ".bridge.json"
TREE_EXCLUDES = {
    ".git", ".hg", ".svn", "node_modules", "dist", "build", "out", "target",
    "__pycache__", ".venv", "venv", "env", ".mypy_cache", ".pytest_cache",
    ".ruff_cache", ".idea", ".vscode", ".next", ".nuxt", ".cache", "coverage",
    ".eggs", "site-packages", "vendor", "01_原始数据",
}
DECISION_LOG_COUNT = 12
DECISION_TREE_DEPTH = 3
DECISION_STATUS_LINES = 80
README_MAX_LINES = 150

# 协作协议 0→5：分区编号、工作树命名、端口起点
AGENT_ID_RE = re.compile(r"^A-\d{2}$")
AGENT_ID_LOOSE_RE = re.compile(r"^[Aa]-?(\d{1,2})$")
WORKTREE_PREFIX = "wt-"
PORT_START = 8800
PORT_SPAN = 20

# 全局快捷命令 tb 在 $PROFILE 里的受管区块（幂等更新用）
TB_MARK_BEGIN = "# >>> terails-bridge:tb >>>"
TB_MARK_END = "# <<< terails-bridge:tb <<<"


class BridgeError(RuntimeError):
    """可预期的失败：打印成一条错误信息并非零退出，不吐 traceback。"""


# ---------------------------------------------------------------- 终端输出

_COLOR = False


def _enable_ansi() -> None:
    global _COLOR
    if os.environ.get("NO_COLOR") is not None:
        return
    if not sys.stdout.isatty():
        return
    if os.name == "nt":
        try:
            import ctypes

            kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
            for handle_id in (-11, -12):
                handle = kernel32.GetStdHandle(handle_id)
                mode = ctypes.c_uint32()
                if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
                    kernel32.SetConsoleMode(handle, mode.value | 0x0004)
        except Exception:
            return
    _COLOR = True


def _paint(text: str, code: str) -> str:
    return f"\033[{code}m{text}\033[0m" if _COLOR else text


def red(text: str) -> str:
    return _paint(text, "31")


def yellow(text: str) -> str:
    return _paint(text, "33")


def green(text: str) -> str:
    return _paint(text, "32")


def cyan(text: str) -> str:
    return _paint(text, "36")


def dim(text: str) -> str:
    return _paint(text, "2")


def _disp_width(text: str) -> int:
    """终端显示宽度：中文等全角字符按 2 列算，否则表格错位。"""
    return sum(2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in text)


def _pad(text: str, width: int) -> str:
    return text + " " * max(0, width - _disp_width(text))


def say(text: str = "") -> None:
    print(text)


def info(text: str) -> None:
    print(f"{cyan('·')} {text}")


def ok(text: str) -> None:
    print(f"{green('✔')} {text}")


def warn(text: str) -> None:
    print(f"{yellow('!')} {yellow(text)}")


def error(text: str) -> None:
    try:
        sys.stdout.flush()  # 保证与 stdout 的先后顺序不乱
    except Exception:
        pass
    print(f"{red('✘')} {red(text)}", file=sys.stderr)


def rule(title: str = "") -> None:
    line = "─" * 66
    print(dim(line))
    if title:
        print(title)
        print(dim(line))


def confirm(prompt: str, assume_yes: bool = False) -> bool:
    if assume_yes:
        info("已指定 --yes，跳过交互确认")
        return True
    try:
        answer = input(f"{yellow('?')} {prompt} [y/N] ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        print()
        return False
    return answer in {"y", "yes", "是", "确认", "ok"}


# ---------------------------------------------------------------- 子进程

def _base_env() -> dict[str, str]:
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    env["GIT_TERMINAL_PROMPT"] = "0"
    env.setdefault("GIT_PAGER", "cat")
    return env


def run(
    cmd: Sequence[str],
    *,
    cwd: Path | None = None,
    stdin_text: str | None = None,
    timeout: float = 120.0,
) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            list(cmd),
            cwd=str(cwd) if cwd else str(repo_root()),
            input=stdin_text,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=_base_env(),
            timeout=timeout,
        )
    except FileNotFoundError as exc:
        raise BridgeError(f"找不到可执行文件：{cmd[0]}（{exc}）") from exc
    except subprocess.TimeoutExpired as exc:
        raise BridgeError(f"命令超时（{timeout:g}s）：{' '.join(cmd)}") from exc


_BASE_ROOT: Path | None = None
_BASE_ROOT_OVERRIDE: Path | None = None
_ACTIVE_ROOT: Path | None = None
_CONFIG_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}


def find_git_root(start: Path) -> Path | None:
    """从 start 向上找最近的 `.git`（目录，或 worktree 里的 gitfile）。"""
    try:
        cur = Path(start).resolve()
    except OSError:
        return None
    if cur.is_file():
        cur = cur.parent
    for candidate in (cur, *cur.parents):
        if (candidate / ".git").exists():
            return candidate
    return None


def _main_worktree_of(root: Path) -> Path:
    """若 root 是 linked worktree，返回其所属主树；否则原样返回。"""
    if (root / ".git").is_dir() or not (root / ".git").is_file():
        return root
    try:
        cp = subprocess.run(
            ["git", "worktree", "list", "--porcelain"],
            cwd=str(root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=_base_env(),
            timeout=20,
        )
        for line in cp.stdout.splitlines():
            if line.startswith("worktree "):
                return Path(line[9:].strip()).resolve()
    except Exception:
        pass
    return root


def set_repo(path: str | Path) -> Path:
    """指定本次操作的目标仓库（--repo / GUI 切换项目）；返回主树根。"""
    global _BASE_ROOT, _BASE_ROOT_OVERRIDE, _ACTIVE_ROOT
    raw = Path(str(path)).expanduser()
    if not raw.exists():
        raise BridgeError(f"目录不存在：{raw}")
    found = find_git_root(raw if raw.is_dir() else raw.parent)
    if found is None:
        raise BridgeError(f"不是 Git 仓库（向上未找到 .git）：{raw}")
    root = _main_worktree_of(found)
    _BASE_ROOT_OVERRIDE = root
    _BASE_ROOT = root
    _ACTIVE_ROOT = None
    _CONFIG_CACHE.clear()
    return root


def base_root() -> Path:
    """目标仓库主树根：--repo 优先，其次从当前目录向上找 .git。"""
    global _BASE_ROOT
    if _BASE_ROOT is not None:
        return _BASE_ROOT
    found = find_git_root(Path.cwd()) or find_git_root(REPO_ROOT)
    _BASE_ROOT = found or REPO_ROOT
    return _BASE_ROOT


def active_root() -> Path:
    """当前命令的作用域根：默认主树，--agent-id 时切换到对应工作树。"""
    return _ACTIVE_ROOT or base_root()


def use_root(path: Path) -> Path:
    """切换作用域根（git 子进程 cwd、路径红线基准都跟着走）。"""
    global _ACTIVE_ROOT
    resolved = Path(path).resolve()
    if not resolved.is_dir():
        raise BridgeError(f"目录不存在：{resolved}")
    _ACTIVE_ROOT = resolved
    return _ACTIVE_ROOT


def repo_root() -> Path:
    """兼容旧调用：等同 active_root()。"""
    return active_root()


# ---------------------------------------------------------------- 模式识别与项目配置

def is_terails_mode(root: Path | None = None) -> bool:
    """存在 AGENTS.md 或台账时按 Terails 协作模式；否则退回通用 Git 模式。"""
    target = Path(root) if root else active_root()
    return (target / AGENTS_REL).is_file() or (target / LEDGER_REL).is_file()


def mode_label(root: Path | None = None) -> str:
    return "Terails 协作模式" if is_terails_mode(root) else "通用 Git 模式"


def load_bridge_config(root: Path | None = None) -> dict[str, Any]:
    """读取仓库根下可选的 `.bridge.json`（按 mtime 缓存）。"""
    target = Path(root) if root else active_root()
    cfg_path = target / BRIDGE_CONFIG_REL
    key = str(cfg_path)
    try:
        mtime = cfg_path.stat().st_mtime
    except OSError:
        _CONFIG_CACHE.pop(key, None)
        return {}
    cached = _CONFIG_CACHE.get(key)
    if cached and cached[0] == mtime:
        return cached[1]
    try:
        data = json.loads(read_utf8(cfg_path))
        if not isinstance(data, dict):
            warn(f"{BRIDGE_CONFIG_REL} 顶层应为对象，已忽略")
            data = {}
    except Exception as exc:  # noqa: BLE001
        warn(f"{BRIDGE_CONFIG_REL} 解析失败，按无配置处理：{exc}")
        data = {}
    _CONFIG_CACHE[key] = (mtime, data)
    return data


def readonly_dirs_for(root: Path | None = None) -> tuple[str, ...]:
    """项目保护目录：Terails 内置 01_原始数据/，外加 `.bridge.json` 的 readonly_dirs。"""
    target = Path(root) if root else active_root()
    dirs: list[str] = []
    if is_terails_mode(target):
        dirs.extend(BLOCKED_DIRS)
    for item in load_bridge_config(target).get("readonly_dirs") or []:
        text = str(item or "").strip().replace("\\", "/").strip("/")
        if not text or text.startswith("..") or re.match(r"^[A-Za-z]:", text):
            continue
        dirs.append(text)
    return tuple(dict.fromkeys(dirs))


GIT_CONFIG_ARGS = (
    "-c",
    "core.quotepath=false",
    "-c",
    "i18n.logOutputEncoding=utf-8",
    "-c",
    "i18n.commitEncoding=utf-8",
    "-c",
    "core.pager=cat",
)


def git(
    *args: str,
    stdin_text: str | None = None,
    check: bool = False,
    root: Path | None = None,
    timeout: float = 120.0,
) -> subprocess.CompletedProcess[str]:
    cp = run(
        ["git", *GIT_CONFIG_ARGS, *args],
        cwd=Path(root) if root else None,
        stdin_text=stdin_text,
        timeout=timeout,
    )
    if check and cp.returncode != 0:
        detail = (cp.stderr or cp.stdout).strip()
        raise BridgeError(f"git {args[0]} 失败：{detail or '未知错误'}")
    return cp


def git_text(*args: str, root: Path | None = None) -> str:
    cp = git(*args, check=True, root=root)
    return cp.stdout.rstrip("\n")


def git_ok(*args: str, root: Path | None = None) -> bool:
    """只关心成败的 git 探测，不抛异常。"""
    try:
        return git(*args, root=root, timeout=30).returncode == 0
    except BridgeError:
        return False


# ---------------------------------------------------------------- 路径红线

def _split_parts(raw: str) -> list[str]:
    return [p for p in re.split(r"[\\/]+", raw.strip()) if p not in ("", ".")]


def _is_sensitive_name(name: str) -> bool:
    low = name.lower()
    if low in BLOCKED_NAMES or low.startswith(".env"):
        return True
    return low.endswith(BLOCKED_SUFFIXES)


def check_target(raw: str, *, must_exist: bool = False, root: Path | None = None) -> str:
    """校验一个仓库相对路径；返回规范化的 posix 相对路径。

    拒绝：空路径、绝对路径（含盘符 / UNC）、`..` 穿越、`01_原始数据/`、
    `.git/`、`.env` / `*.key` / `*.pem` 等敏感文件；must_exist 时再用 resolve
    兜底，防止符号链接把写入导向仓库之外。
    """
    text = (raw or "").strip()
    if not text:
        raise BridgeError("路径为空")
    normalized = text.replace("\\", "/")
    if normalized.startswith("//") or normalized.startswith("/") or re.match(r"^[A-Za-z]:", normalized):
        raise BridgeError(f"拒绝绝对路径：{raw}")
    parts = _split_parts(normalized)
    if not parts:
        raise BridgeError(f"拒绝无效路径：{raw}")
    if any(p == ".." for p in parts):
        raise BridgeError(f"拒绝路径穿越（..）：{raw}")
    # Windows 会静默忽略结尾的空格与点（"01_原始数据." 等同 "01_原始数据"），
    # 因此红线判定用剥离后的形式，实际写入仍用原样路径。
    guarded = [p.rstrip(" .") or p for p in parts]
    if any(p.lower() == ".git" for p in guarded):
        raise BridgeError(f"拒绝访问 .git 内部路径：{raw}")
    if _is_sensitive_name(guarded[-1]):
        raise BridgeError(f"拒绝访问敏感文件：{raw}")

    rel = "/".join(parts)
    scope = Path(root).resolve() if root else active_root()
    guarded_rel = "/".join(guarded).lower()
    for protected in readonly_dirs_for(scope):
        low = protected.lower()
        if guarded_rel == low or guarded_rel.startswith(low + "/"):
            raise BridgeError(f"拒绝触碰项目保护目录 {protected}/：{raw}")
    if must_exist:
        target = scope / rel
        if not target.is_file():
            raise BridgeError(f"文件不存在或不是普通文件：{rel}")
        resolved = target.resolve()
        if resolved != scope and scope not in resolved.parents:
            raise BridgeError(f"路径解析后逃出仓库：{raw}")
    else:
        # 目标可能尚不存在（新增文件），只能做词法校验；已有父目录时再校验一次
        parent = (scope / rel).parent
        while not parent.exists() and parent != scope:
            parent = parent.parent
        resolved_parent = parent.resolve()
        if resolved_parent != scope and scope not in resolved_parent.parents:
            raise BridgeError(f"路径所在目录逃出仓库：{raw}")
    return rel


def read_utf8(path: Path) -> str:
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise BridgeError(f"读取失败：{path}（{exc}）") from exc
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    return data.decode("utf-8", "replace")


# ---------------------------------------------------------------- 分区与工作树

def normalize_agent_id(raw: str) -> str:
    """把 A5 / a-05 / A-05 统一成 A-05。"""
    text = (raw or "").strip()
    if AGENT_ID_RE.match(text.upper()):
        return text.upper()
    match = AGENT_ID_LOOSE_RE.match(text)
    if match:
        return f"A-{int(match.group(1)):02d}"
    raise BridgeError(f"分区编号格式应为 A-xx（例如 A-05），当前：{raw!r}")


def agent_slug(agent_id: str) -> str:
    return agent_id.replace("-", "")


def worktree_dir(agent_id: str) -> Path:
    """约定路径：主树的同级目录 ../wt-A05。"""
    return base_root().parent / f"{WORKTREE_PREFIX}{agent_slug(agent_id)}"


def legacy_worktree_dir(agent_id: str) -> Path:
    """兼容 tools/wt-new.sh 的实际产物（wt-A-05，连字符未去掉）。"""
    return base_root().parent / f"{WORKTREE_PREFIX}{agent_id}"


def find_worktree(agent_id: str) -> tuple[Path | None, str]:
    for path in (worktree_dir(agent_id), legacy_worktree_dir(agent_id)):
        if path.is_dir() and (path / ".git").exists():
            note = "" if path == worktree_dir(agent_id) else "（沿用旧命名 wt-A-05）"
            return path, note
    return None, ""


def require_worktree(agent_id: str) -> Path:
    path, _ = find_worktree(agent_id)
    if path is None:
        raise BridgeError(
            f"未找到分区 {agent_id} 的工作树（预期 {worktree_dir(agent_id)}）。"
            f"先执行：tb start {agent_id}"
        )
    return path


def is_main_tree(root: Path) -> bool:
    try:
        return Path(root).resolve() == base_root()
    except OSError:
        return False


def tree_dirty(root: Path) -> list[str]:
    cp = git("status", "--porcelain", root=root)
    return [line for line in cp.stdout.splitlines() if line.strip()]


def current_branch(root: Path | None = None) -> str:
    return git_text("rev-parse", "--abbrev-ref", "HEAD", root=root)


def _port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind(("127.0.0.1", port))
        except OSError:
            return False
    return True


def pick_port(start: int = PORT_START, span: int = PORT_SPAN) -> int:
    for port in range(start, start + span + 1):
        if _port_free(port):
            return port
    raise BridgeError(f"端口 {start}-{start + span} 已占满，请先释放一个再开工")


def read_worktree_port(worktree: Path) -> int | None:
    port_file = worktree / ".terails" / "port"
    if not port_file.is_file():
        return None
    try:
        port = int(read_utf8(port_file).strip().splitlines()[0])
    except (ValueError, IndexError):
        return None
    return port if 1 <= port <= 65535 else None


def write_worktree_port(worktree: Path, port: int, agent_id: str) -> None:
    state = worktree / ".terails"
    state.mkdir(parents=True, exist_ok=True)
    (state / "port").write_text(f"{port}\n", encoding="utf-8", newline="\n")
    (state / "agent").write_text(f"{agent_id}\n", encoding="utf-8", newline="\n")


def ensure_worktree(agent_id: str) -> tuple[Path, bool]:
    """确保 ../wt-A05 存在；返回 (路径, 是否新建)。纯 Python 实现，不依赖 Git Bash。"""
    existing, _ = find_worktree(agent_id)
    if existing is not None:
        return existing, False

    root = base_root()
    path = worktree_dir(agent_id)
    branch = f"agent/{agent_id}"
    if path.exists():
        raise BridgeError(f"目录已存在但不是 git 工作树：{path}（请先人工确认后清理）")

    if git_ok("show-ref", "--verify", "--quiet", f"refs/heads/{branch}", root=root):
        info(f"分支 {branch} 已存在，直接挂到新工作树")
        args = ["worktree", "add", str(path), branch]
    else:
        base_ref = "main" if git_ok("rev-parse", "--verify", "--quiet", "main", root=root) else "HEAD"
        args = ["worktree", "add", "-b", branch, str(path), base_ref]

    cp = git(*args, root=root, timeout=180)
    if cp.returncode != 0:
        detail = (cp.stderr or cp.stdout).strip()
        raise BridgeError(f"git worktree add 失败：{detail or '未知错误'}")
    return path, True


def fetch_remote(root: Path) -> tuple[bool, str]:
    """git fetch --prune origin；离线不中断。"""
    cp = git("fetch", "--prune", "origin", root=root, timeout=120)
    if cp.returncode == 0:
        return True, "成功"
    detail = (cp.stderr or cp.stdout).strip().splitlines()
    return False, detail[-1] if detail else "未知错误"


def upstream_diff(root: Path) -> str:
    """HEAD 与 origin/main 的领先/落后摘要。"""
    if not git_ok("rev-parse", "--verify", "--quiet", "origin/main", root=root):
        return "- `origin/main`：不存在（尚未 fetch 成功或无远端），无法比较领先/落后"
    behind = git("rev-list", "--count", "HEAD..origin/main", root=root).stdout.strip() or "0"
    ahead = git("rev-list", "--count", "origin/main..HEAD", root=root).stdout.strip() or "0"
    lines = [f"- 与 `origin/main` 比较：落后 {behind} 笔，领先 {ahead} 笔"]
    if behind != "0":
        log = git("log", "HEAD..origin/main", "--oneline", "-10", root=root).stdout.strip()
        if log:
            lines.append(f"- 落后的提交（最多 10 条）：\n```text\n{log}\n```")
    return "\n".join(lines)


# ---------------------------------------------------------------- 脱敏

REDACTION_RULES: list[tuple[str, re.Pattern[str], str]] = [
    ("Google API Key", re.compile(r"AIza[0-9A-Za-z_\-]{35}"), "[REDACTED]"),
    ("GitHub Token", re.compile(r"\b(?:gh[pousr]_[0-9A-Za-z]{20,}|github_pat_[0-9A-Za-z_]{20,})"), "[REDACTED]"),
    ("OpenAI/Anthropic Key", re.compile(r"\bsk-(?:proj-|ant-)?[0-9A-Za-z_\-]{16,}"), "[REDACTED]"),
    ("Slack Token", re.compile(r"\bxox[abprs]-[0-9A-Za-z\-]{10,}"), "[REDACTED]"),
    ("AWS Access Key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"), "[REDACTED]"),
    ("Bearer Token", re.compile(r"(?i)\b(Bearer\s+)[A-Za-z0-9\-._~+/]{8,}=*"), r"\1[REDACTED]"),
    (
        "私钥块",
        re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S),
        "[REDACTED]",
    ),
    (
        "口令/令牌赋值",
        re.compile(
            r"(?i)\b([A-Za-z0-9_]*(?:password|passwd|pwd|secret|token|api[_-]?key|access[_-]?key|private[_-]?key))"
            r"(\s*[:=]\s*)([\"']?)([^\s\"',;}]{4,})"
        ),
        r"\1\2\3[REDACTED]",
    ),
]


def redact(text: str) -> tuple[str, dict[str, int]]:
    """按常见密钥/令牌模式脱敏，返回 (新文本, 命中统计)。"""
    hits: dict[str, int] = {}
    out = text
    for name, pattern, repl in REDACTION_RULES:
        def _sub(match: re.Match[str], _name: str = name, _repl: str = repl) -> str:
            hits[_name] = hits.get(_name, 0) + 1
            return match.expand(_repl) if "\\" in _repl else _repl

        out = pattern.sub(_sub, out)
    return out, hits


# ---------------------------------------------------------------- 剪贴板

def _powershell() -> str | None:
    for candidate in ("pwsh", "powershell"):
        found = shutil.which(candidate)
        if found:
            return found
    return None


def _ps_command(script: str, exe: str | None = None) -> list[str]:
    ps = exe or _powershell()
    if not ps:
        raise BridgeError("未找到 PowerShell，无法读写剪贴板")
    args = [ps, "-NoProfile", "-NonInteractive"]
    if Path(ps).name.lower().startswith("powershell"):
        args.append("-STA")
    args += ["-Command", script]
    return args


def _ps_run(script: str, exe: str | None = None) -> subprocess.CompletedProcess[str]:
    return run(_ps_command(script, exe), timeout=40)


def _ps_eval(script: str, exe: str | None = None) -> str:
    """执行一段 PowerShell 表达式并把结果经临时文件读回（UTF-8，绕开控制台代码页）。"""
    if os.name != "nt":
        return ""
    tmp = _ps_temp()
    try:
        quoted = str(tmp).replace("'", "''")
        code = (
            f"$v = & {{ {script} }}; "
            f"[IO.File]::WriteAllText('{quoted}', [string]$v, "
            "(New-Object System.Text.UTF8Encoding($false)))"
        )
        cp = _ps_run(code, exe)
        if cp.returncode != 0:
            return ""
        return tmp.read_text(encoding="utf-8", errors="replace").strip()
    finally:
        tmp.unlink(missing_ok=True)


def _ps_temp() -> Path:
    handle, name = tempfile.mkstemp(prefix="terails-clip-", suffix=".txt")
    os.close(handle)
    return Path(name)


def clipboard_read() -> str:
    """读剪贴板。Windows 走 PowerShell + 临时文件，彻底绕开控制台代码页。"""
    if os.name != "nt":
        return _clip_read_other()
    tmp = _ps_temp()
    try:
        quoted = str(tmp).replace("'", "''")
        script = (
            "$c = Get-Clipboard -Raw -ErrorAction SilentlyContinue; "
            "if ($null -eq $c) { $c = '' }; "
            f"[IO.File]::WriteAllText('{quoted}', $c, (New-Object System.Text.UTF8Encoding($false)))"
        )
        cp = _ps_run(script)
        if cp.returncode != 0:
            raise BridgeError(f"读取剪贴板失败：{(cp.stderr or cp.stdout).strip()}")
        return tmp.read_text(encoding="utf-8", errors="replace")
    finally:
        tmp.unlink(missing_ok=True)


def _clip_read_other() -> str:
    for cmd in (["pbpaste"], ["xclip", "-selection", "clipboard", "-o"], ["xsel", "--clipboard", "--output"]):
        if not shutil.which(cmd[0]):
            continue
        cp = run(cmd, timeout=15)
        if cp.returncode == 0:
            return cp.stdout
    try:
        import tkinter

        root = tkinter.Tk()
        root.withdraw()
        try:
            return str(root.clipboard_get())
        finally:
            root.destroy()
    except Exception as exc:
        raise BridgeError(f"无法读取剪贴板：{exc}") from exc


def clipboard_write(text: str) -> None:
    if os.name != "nt":
        for cmd in (["pbcopy"], ["xclip", "-selection", "clipboard"], ["xsel", "--clipboard", "--input"]):
            if not shutil.which(cmd[0]):
                continue
            cp = run(cmd, stdin_text=text, timeout=20)
            if cp.returncode == 0:
                return
        try:
            import tkinter

            root = tkinter.Tk()
            root.withdraw()
            try:
                root.clipboard_clear()
                root.clipboard_append(text)
                root.update()
            finally:
                root.destroy()
            return
        except Exception as exc:
            raise BridgeError(f"无法写入剪贴板：{exc}") from exc
        return

    tmp = _ps_temp()
    try:
        tmp.write_text(text, encoding="utf-8", newline="")
        quoted = str(tmp).replace("'", "''")
        script = (
            f"$t = [IO.File]::ReadAllText('{quoted}', (New-Object System.Text.UTF8Encoding($false))); "
            "Set-Clipboard -Value $t"
        )
        cp = _ps_run(script)
        if cp.returncode != 0:
            raise BridgeError(f"写入剪贴板失败：{(cp.stderr or cp.stdout).strip()}")
    finally:
        tmp.unlink(missing_ok=True)


# ---------------------------------------------------------------- 协作接口

def _http_json(url: str, timeout: float = 1.8) -> tuple[bool, Any, str]:
    opener = urlrequest.build_opener(urlrequest.ProxyHandler({}))  # 忽略系统代理
    try:
        with opener.open(url, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
        return True, json.loads(raw), ""
    except urlerror.HTTPError as exc:
        return False, None, f"HTTP {exc.code}"
    except urlerror.URLError as exc:
        return False, None, f"{exc.reason}"
    except json.JSONDecodeError as exc:
        return False, None, f"响应不是合法 JSON（{exc}）"
    except Exception as exc:  # noqa: BLE001 - 网络层异常一律降级为提示
        return False, None, str(exc)


def _http_post_json(
    url: str, payload: dict[str, Any], timeout: float = 6.0
) -> tuple[bool, Any, str]:
    opener = urlrequest.build_opener(urlrequest.ProxyHandler({}))
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urlrequest.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    try:
        with opener.open(request, timeout=timeout) as resp:
            return True, json.loads(resp.read().decode("utf-8", "replace")), ""
    except urlerror.HTTPError as exc:
        body = ""
        try:
            body = exc.read().decode("utf-8", "replace")[:300]
        except Exception:
            pass
        return False, None, f"HTTP {exc.code} {body}".strip()
    except urlerror.URLError as exc:
        return False, None, f"{exc.reason}"
    except Exception as exc:  # noqa: BLE001
        return False, None, str(exc)


def desktop_base() -> tuple[str | None, str]:
    """获取桌面端地址：优先 TERAILS_DESKTOP_URL，其次 ~/.terails/runtime.json。"""
    env_url = os.environ.get("TERAILS_DESKTOP_URL", "").strip()
    if env_url:
        return env_url.rstrip("/"), ""
    if not RUNTIME_REL.exists():
        return None, f"未找到 {RUNTIME_REL}（桌面端可能未启动）"
    try:
        data = json.loads(RUNTIME_REL.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        return None, f"runtime.json 解析失败（{exc}）"
    url = str(data.get("url") or "").strip()
    if not url and data.get("port"):
        url = f"http://127.0.0.1:{int(data['port'])}"
    if not url:
        return None, "runtime.json 缺少 url / port 字段"
    return url.rstrip("/"), ""


def _short(text: Any, limit: int = 100) -> str:
    s = " ".join(str(text or "").split())
    return s if len(s) <= limit else s[: limit - 1] + "…"


def fmt_collab_state(data: dict[str, Any]) -> str:
    stats = data.get("stats") or {}
    lines = [
        "stats: "
        f"在线 {stats.get('online_agents', 0)} / 挂起 {stats.get('stale_agents', 0)} / "
        f"在册 {stats.get('total_agents', 0)}；租约 {stats.get('active_leases', 0)}；"
        f"任务 待认领 {stats.get('tasks_pending', 0)} 进行中 {stats.get('tasks_running', 0)} "
        f"阻塞 {stats.get('tasks_blocked', 0)}；冲突计数 {stats.get('conflicts_blocked', 0)}",
    ]

    agents = data.get("agents") or []
    lines.append("agents:")
    if agents:
        for a in agents:
            flags = []
            if a.get("has_lease"):
                flags.append("持租约")
            if a.get("has_task"):
                flags.append("有任务")
            lines.append(
                f"- {a.get('name') or a.get('agent_id')}：{a.get('presence_label')}"
                f"{'（' + '/'.join(flags) + '）' if flags else ''}"
            )
    else:
        lines.append("- （无）")

    leases = data.get("leases") or []
    lines.append("leases:")
    if leases:
        for lease in leases:
            lines.append(
                f"- {lease.get('resource')} ← {lease.get('owner')}（剩余 {lease.get('remaining_s', 0)}s）"
            )
    else:
        lines.append("- （无活跃租约）")

    tasks = data.get("tasks") or []
    active_tasks = [t for t in tasks if t.get("status") in {"pending", "running", "blocked"}]
    lines.append("tasks（未完成）:")
    if active_tasks:
        for t in active_tasks[:12]:
            owner = f" ← {t.get('claimed_by')}" if t.get("claimed_by") else ""
            lines.append(
                f"- {t.get('task_id')} [{t.get('status')}] "
                f"{_short(t.get('title') or t.get('summary'), 60)}{owner}"
            )
    elif tasks:
        lines.append("- （无未完成任务；最近已完成见下）")
        for t in tasks[:5]:
            lines.append(f"- {t.get('task_id')} [done] {_short(t.get('title') or t.get('summary'), 60)}")
    else:
        lines.append("- （无）")

    messages = data.get("messages") or []
    if messages:
        lines.append("recent messages:")
        for m in messages[-6:]:
            tag = m.get("kind") or m.get("role") or ""
            speaker = str(m.get("agent_name") or "").strip()
            head = f"- [{tag}] {speaker}：" if speaker else f"- [{tag}] "
            lines.append(head + _short(m.get("content"), 120))
    return "\n".join(lines)


def fmt_inbox(items: list[dict[str, Any]]) -> str:
    if not items:
        return "0 条待处理消息。"
    lines = [f"{len(items)} 条待处理消息（已标记为已读）："]
    for i, item in enumerate(items, 1):
        lines.append(
            f"{i}. [{item.get('created_at') or '?'}] {_short(item.get('content') or item.get('text'), 400)}"
        )
        ctx = item.get("context")
        if ctx:
            try:
                rendered = json.dumps(ctx, ensure_ascii=False)
            except (TypeError, ValueError):
                rendered = str(ctx)
            lines.append(f"   context: {_short(rendered, 240)}")
    return "\n".join(lines)


# ---------------------------------------------------------------- 台账摘要

PART_RE = re.compile(r"^###\s+(A-\d{2})\b(.*)$")
ROUND_RE = re.compile(r"^####\s+(R\d+[^\s]*)\s*(.*)$")
ROSTER_RE = re.compile(r"^###\s+4\.0\b")
HEADING_RE = re.compile(r"^(#{1,6})\s+")


AGENTS_DIR_REL = "docs/agents"
PART_FILE_RE = re.compile(r"^A-\d{2}\.md$")


def partition_files(root: Path) -> list[Path]:
    """方案 B 的分区文件 `docs/agents/A-0x.md`，按分区号升序；未迁移时为空。"""
    directory = root / AGENTS_DIR_REL
    if not directory.is_dir():
        return []
    return sorted(
        (p for p in directory.iterdir() if p.is_file() and PART_FILE_RE.match(p.name)),
        key=lambda p: p.name,
    )


def _partition_units(lines: list[str]) -> list[dict[str, Any]]:
    """把「`### A-xx` 标题 + 其下正文」切成单元，正文到下一个同级标题为止。"""
    units: list[dict[str, Any]] = []
    cursor = 0
    while cursor < len(lines):
        if not PART_RE.match(lines[cursor]):
            cursor += 1
            continue
        header = lines[cursor]
        cursor += 1
        start = cursor
        while cursor < len(lines) and not re.match(r"^###\s+", lines[cursor]):
            cursor += 1
        units.append({"header": header, "body": lines[start:cursor]})
    return units


def ledger_units(path: Path, root: Path | None = None) -> tuple[list[dict[str, Any]], bool]:
    """台账分区单元，布局自适应。

    方案 B（台账拆分后）：正文在各 `docs/agents/A-0x.md`，逐个文件取；总览只剩索引表，
    不能再从总览拿分区。未迁移：仍从单文件总览取。返回 (units, 是否方案 B)，
    units 每项带 `src`，供截断提示指向真正的位置。
    """
    root = root or path.parent.parent
    files = partition_files(root)
    if files:
        units: list[dict[str, Any]] = []
        for item in files:
            for unit in _partition_units(read_utf8(item).splitlines()):
                unit["src"] = f"{AGENTS_DIR_REL}/{item.name}"
                units.append(unit)
        return units, True

    units = _partition_units((read_utf8(path) if path.is_file() else "").splitlines())
    for unit in units:
        unit["src"] = LEDGER_REL
    return units, False


def _roster_block(lines: list[str]) -> str | None:
    """取 4.0 在册名册：到下一个同级或更高级标题为止。"""
    for idx, line in enumerate(lines):
        if not ROSTER_RE.match(line):
            continue
        roster = [line]
        for follow in lines[idx + 1:]:
            if HEADING_RE.match(follow):
                break
            # 方案 B 总览里的生成注记不属于名册
            if "本文件由" in follow and "生成" in follow:
                continue
            roster.append(follow)
        return "\n".join(roster).strip()
    return None


def ledger_digest(
    path: Path, max_round_lines: int = LEDGER_ROUND_MAX_LINES, root: Path | None = None
) -> tuple[str, dict[str, Any]]:
    """提取「4.0 在册名册 + 各分区最近一轮记录」，避免整份台账超长。"""
    blocks: list[str] = []

    # 1) 4.0 名册（两种布局都在总览里）
    roster = _roster_block((read_utf8(path) if path.is_file() else "").splitlines())
    if roster:
        blocks.append(roster)

    # 2) 各分区最近一轮
    units, split = ledger_units(path, root)
    part_count = 0
    round_count = 0
    for unit in units:
        header = unit["header"]
        body = unit["body"]
        part_count += 1

        last_round = -1
        for i, line in enumerate(body):
            if ROUND_RE.match(line):
                last_round = i
        if last_round < 0:
            blocks.append(header.strip() + "\n（本分区暂无 R 轮次记录）")
            continue

        chunk = body[last_round:]
        end = len(chunk)
        for i in range(1, len(chunk)):
            if HEADING_RE.match(chunk[i]):
                end = i
                break
        chunk = chunk[:end]
        # 去掉轮次块尾部空行与分隔线
        while chunk and chunk[-1].strip() in {"", "---", "***", "___"}:
            chunk.pop()
        round_count += 1
        if len(chunk) > max_round_lines:
            kept = chunk[:max_round_lines]
            kept.append(f"…（本轮记录已截断，原 {len(chunk)} 行；完整内容见 {unit['src']}）")
            chunk = kept
        blocks.append(header.strip() + "\n\n" + "\n".join(chunk).strip())

    if not blocks:
        return f"（未能解析 {LEDGER_REL}，请人工确认文件结构）", {"parts": 0, "rounds": 0, "split": split}

    meta = {"parts": part_count, "rounds": round_count, "split": split}
    return "\n\n".join(blocks), meta


# ---------------------------------------------------------------- pack-decision

DECISION_HEAD_RE = re.compile(r"^#{4,6}\s*.*(?:后续安排|后续计划|未完成|风险|下一步|待办|TODO|Blockers?)", re.I)
DECISION_BOLD_RE = re.compile(
    r"^\*\*[^*\n]{0,24}(?:后续安排|后续计划|未完成|风险|下一步|待办|TODO)[^*\n]{0,16}\*\*", re.I
)


def _clip_line(text: str, limit: int = 120) -> str:
    stripped = text.rstrip()
    return stripped if len(stripped) <= limit else stripped[: limit - 1] + "…"


def _tree_text(root: Path, depth: int, max_lines: int = 400) -> str:
    """精简目录树：排除构建产物、缓存、隐藏目录与项目保护目录。"""
    blocked = {name.lower() for name in TREE_EXCLUDES}
    blocked |= {p.split("/")[0].lower() for p in readonly_dirs_for(root)}
    lines: list[str] = [f"{root.name}/"]
    truncated = False

    def walk(cur: Path, prefix: str, level: int) -> None:
        nonlocal truncated
        if level > depth or truncated:
            return
        try:
            entries = sorted(cur.iterdir(), key=lambda p: (p.is_file(), p.name.lower()))
        except OSError:
            return
        for entry in entries:
            if truncated:
                return
            if entry.name.startswith(".") or entry.name.lower() in blocked:
                continue
            if len(lines) >= max_lines:
                truncated = True
                return
            try:
                is_dir = entry.is_dir()
            except OSError:
                is_dir = False
            lines.append(f"{prefix}{entry.name}{'/' if is_dir else ''}")
            if is_dir:
                walk(entry, prefix + "  ", level + 1)

    walk(root, "  ", 1)
    if truncated:
        lines.append(f"…（目录树超过 {max_lines} 行，已截断）")
    return "\n".join(lines)


def ledger_decision_digest(
    path: Path, fallback_lines: int = 6, root: Path | None = None
) -> tuple[str, dict[str, Any]]:
    """决策版台账：4.0 名册 + 各分区最近一轮的「后续安排 / 未完成与风险」。"""
    blocks: list[str] = []

    roster = _roster_block((read_utf8(path) if path.is_file() else "").splitlines())
    if roster:
        blocks.append(roster)

    units, split = ledger_units(path, root)
    parts = 0
    with_plan = 0
    for unit in units:
        header = unit["header"]
        body = unit["body"]
        parts += 1

        last_round = -1
        for i, line in enumerate(body):
            if ROUND_RE.match(line):
                last_round = i
        chunk = body[last_round:] if last_round >= 0 else []

        picked: list[str] = []
        i = 0
        while i < len(chunk):
            line = chunk[i]
            if DECISION_HEAD_RE.match(line) or DECISION_BOLD_RE.match(line):
                picked.append(line.strip())
                j = i + 1
                while j < len(chunk):
                    nxt = chunk[j]
                    # 遇到标题或新的加粗小节标签就收尾（避免把「证据」「修改位置」整段卷进来）
                    if HEADING_RE.match(nxt) or nxt.lstrip().startswith("**"):
                        break
                    text = nxt.strip()
                    if text and text not in {"---", "***", "___"}:
                        picked.append(_clip_line(nxt))
                    j += 1
                i = j
                continue
            i += 1
        if not picked:
            # 兜底：最近一轮开头几行（截断到可读长度），够 AI 判断上下文
            picked = [_clip_line(line) for line in chunk[:fallback_lines] if line.strip()]
        if picked:
            with_plan += 1
            blocks.append(header.strip() + "\n\n" + "\n".join(picked).strip())
        else:
            blocks.append(header.strip() + "\n（本分区暂无轮次记录）")

    meta = {"parts": parts, "with_plan": with_plan, "split": split}
    if not blocks:
        return f"（未能解析 {LEDGER_REL}，请人工确认文件结构）", meta
    return "\n\n".join(blocks), meta


def _emit_pack(text: str, included: list[str], no_clip: bool, title: str = "打包结果") -> int:
    text, hits = redact(text)
    rule(title)
    print(f"总字符数：{cyan(f'{len(text):,}')}")
    print("包含：")
    for item in included:
        print(f"  - {item}")
    if hits:
        detail = "，".join(f"{name} ×{count}" for name, count in hits.items())
        warn(f"已脱敏 {sum(hits.values())} 处敏感信息：{detail}")
    else:
        info("敏感信息扫描：未命中")
    if len(text) > PACK_WARN_CHARS:
        warn(f"文本超过 {PACK_WARN_CHARS:,} 字符，网页端可能截断；建议减小深度或拆包")
    if no_clip:
        rule("打包内容（--no-clip，未写剪贴板）")
        print(text)
    else:
        clipboard_write(text)
        ok("已复制到剪贴板，可直接粘贴给网页端 AI")
    return 0


def cmd_pack_decision(args: argparse.Namespace) -> int:
    root = repo_root()
    terails = is_terails_mode(root)
    depth = max(1, min(int(getattr(args, "depth", DECISION_TREE_DEPTH) or DECISION_TREE_DEPTH), 4))
    branch = git_text("rev-parse", "--abbrev-ref", "HEAD")
    head = git_text("rev-parse", "--short", "HEAD")
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")

    parts: list[str] = []
    included: list[str] = []

    parts.append(
        "# 项目全景决策快照\n\n"
        f"- 仓库：`{root}`\n"
        f"- 模式：{mode_label(root)}\n"
        f"- 分支：`{branch}` @ `{head}`\n"
        f"- 生成：{stamp}\n"
        "- 用途：让 AI 判断「下一步做什么、先做哪件、有哪些风险」；以下均为只读信息。\n"
    )

    tree = _tree_text(root, depth)
    parts.append(f"## 0. 目录树（深度 {depth}，已排除构建/缓存/保护目录）\n\n```text\n{tree}\n```\n")
    included.append(f"目录树（深度 {depth}，{len(tree.splitlines())} 行）")

    status = git("status", "-sb").stdout.strip() or "（工作区干净）"
    status_lines = status.splitlines()
    if len(status_lines) > DECISION_STATUS_LINES:
        status = "\n".join(status_lines[:DECISION_STATUS_LINES]) + f"\n…（共 {len(status_lines)} 行，已截断）"
    parts.append(f"## 1. 工作区状态 git status -sb\n\n```text\n{status}\n```\n")
    included.append(f"git status -sb（{len(status_lines)} 行）")

    branches = git("branch", "-vv").stdout.strip() or "（无分支信息）"
    parts.append(f"## 2. 本地分支 git branch -vv\n\n```text\n{branches}\n```\n")
    included.append("git branch -vv")

    worktrees = git("worktree", "list").stdout.strip() or "（单个工作树）"
    parts.append(f"## 3. 工作树 git worktree list\n\n```text\n{worktrees}\n```\n")
    included.append(f"git worktree list（{len(worktrees.splitlines())} 项）")

    if getattr(args, "fetch", False):
        fetched, note = fetch_remote(root)
        prefix = "- `git fetch --prune origin`：" + ("成功" if fetched else f"失败（{note}），按本地状态继续") + "\n"
        if not fetched:
            warn(f"远程对齐失败：{note}（已继续）")
    else:
        prefix = "- 未执行 git fetch（加 --fetch 可先对齐远端）\n"
    parts.append(f"## 4. 与 origin/main 的差异\n\n{prefix}{upstream_diff(root)}\n")
    included.append("HEAD..origin/main 差异")

    log = git(
        "log", f"-{DECISION_LOG_COUNT}", "--pretty=%h|%ad|%an|%s", "--date=format:%m-%d %H:%M"
    ).stdout.strip()
    parts.append(f"## 5. 最近 {DECISION_LOG_COUNT} 笔提交\n\n```text\n{log or '（无提交记录）'}\n```\n")
    included.append(f"git log -{DECISION_LOG_COUNT}")

    if terails:
        ledger_path = root / LEDGER_REL
        if ledger_path.is_file() or partition_files(root):
            digest, meta = ledger_decision_digest(ledger_path, root=root)
            src = f"{AGENTS_DIR_REL}/A-0x.md" if meta.get("split") else LEDGER_REL
            parts.append(
                f"## 6. 台账决策摘要：名册 + 各分区「后续安排 / 未完成与风险」（源：{src}）\n\n{digest}\n"
            )
            included.append(
                f"{src}（名册 + {meta['parts']} 个分区，{meta['with_plan']} 个有后续安排/风险）"
            )
        else:
            parts.append(f"## 6. 台账决策摘要\n\n（未找到 {LEDGER_REL}）\n")
            warn(f"未找到 {LEDGER_REL}，已跳过")

        base, reason = desktop_base()
        if base:
            alive, _, health_err = _http_json(f"{base}/api/health", timeout=1.5)
            if not alive:
                base, reason = None, f"{base} 无响应（{health_err}）"
        if not base:
            parts.append(f"## 7. 协作看板 /api/collab/state\n\n（跳过：{reason}）\n")
            warn(f"桌面端不可用，租约与任务看板未纳入：{reason}")
            included.append("协作看板（跳过：桌面端不可用）")
        else:
            good, state, why = _http_json(f"{base}/api/collab/state?limit=30")
            if good and isinstance(state, dict):
                parts.append(
                    f"## 7. 协作看板：在线 Agent / 租约 / 任务（{base}）\n\n```text\n{fmt_collab_state(state)}\n```\n"
                )
                stats = state.get("stats") or {}
                included.append(
                    f"/api/collab/state（在线 {stats.get('online_agents', 0)} / 租约 {stats.get('active_leases', 0)}）"
                )
            else:
                parts.append(f"## 7. 协作看板\n\n（不可达：{why}）\n")
                warn(f"/api/collab/state 不可达：{why}")
                included.append("/api/collab/state（不可达）")
    else:
        readme = root / "README.md"
        if readme.is_file():
            lines = read_utf8(readme).splitlines()
            kept = lines[:README_MAX_LINES]
            note = (
                f"\n\n…（已截断：原文 {len(lines)} 行，仅保留前 {README_MAX_LINES} 行）"
                if len(lines) > README_MAX_LINES
                else ""
            )
            parts.append("## 6. README.md（项目自述）\n\n```markdown\n" + "\n".join(kept) + note + "\n```\n")
            included.append(f"README.md（{len(kept)}/{len(lines)} 行{'，已截断' if note else ''}）")
        else:
            parts.append("## 6. README.md\n\n（文件不存在）\n")
            info("通用 Git 模式：无台账，未找到 README.md")

    text = "\n".join(part.rstrip() + "\n" for part in parts)
    return _emit_pack(text, included, bool(getattr(args, "no_clip", False)), "决策打包结果")


# ---------------------------------------------------------------- pack

def _numbered(rel: str, text: str, max_lines: int) -> tuple[str, int, bool]:
    lines = text.splitlines()
    truncated = len(lines) > max_lines
    if truncated:
        lines = lines[:max_lines]
    width = max(4, len(str(len(lines))))
    body = "\n".join(f"{i:>{width}}| {line}" for i, line in enumerate(lines, 1))
    if truncated:
        body += f"\n{' ' * width}… （已截断，仅前 {max_lines} 行）"
    return body, len(lines), truncated


def cmd_pack(args: argparse.Namespace) -> int:
    root = repo_root()

    # 先校验并读取额外白名单文件：路径不合规就立刻失败，不做任何网络与 git 动作
    prepared: list[tuple[str, str]] = []
    for raw in args.files or []:
        rel = check_target(raw, must_exist=True)
        target = root / rel
        with target.open("rb") as fh:
            head = fh.read(8192)
        if b"\x00" in head:
            raise BridgeError(f"疑似二进制文件，拒绝打包：{rel}（只接受文本文件）")
        prepared.append((rel, read_utf8(target)))

    branch = git_text("rev-parse", "--abbrev-ref", "HEAD")
    head = git_text("rev-parse", "--short", "HEAD")
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")

    parts: list[str] = []
    included: list[str] = []

    terails = is_terails_mode(root)
    parts.append(
        f"# {'Terails 现场打包' if terails else '项目现场打包'}\n\n"
        f"- 仓库：`{root}`\n"
        f"- 模式：{mode_label(root)}" + ("" if terails else "（无台账 / 无桌面端协作）") + "\n"
        f"- 分支：`{branch}` @ `{head}`\n"
        f"- 生成：{stamp}\n"
        "- 说明：以下均为只读快照，供网页端 AI 阅读；请勿在回复中回传任何密钥。\n"
    )

    # 0) 远程对齐（仅 start 或 --with-remote 时出现，避免日常 pack 联网）
    remote_text = getattr(args, "remote_text", "") or ""
    if not remote_text and getattr(args, "with_remote", False):
        fetched, note = fetch_remote(root)
        remote_text = (
            f"- `git fetch --prune origin`：{'成功' if fetched else '失败（' + note + '），按本地状态继续'}\n"
            + upstream_diff(root)
        )
        if not fetched:
            warn(f"远程对齐失败：{note}（已继续，打包按本地状态）")
    if remote_text:
        parts.append("## 0. 远程对齐（fetch / HEAD..origin/main）\n\n" + remote_text + "\n")
        included.append("git fetch + HEAD..origin/main 差异摘要")

    # 1) 最近提交
    log_recent = git("log", "-8", "--pretty=%h|%ad|%an|%s", "--date=format:%m-%d %H:%M").stdout.strip()
    parts.append("## 1. 最近 8 笔提交\n\n```text\n" + (log_recent or "（无提交记录）") + "\n```\n")
    included.append(f"git log -8（{len(log_recent.splitlines()) if log_recent else 0} 笔）")

    # 2) 可归因提交
    log_agent = git("log", "--all", "--grep=^Agent: ", "-n", "10", "--pretty=%h|%s").stdout.strip()
    parts.append(
        "## 2. 可归因提交（`Agent:` trailer，最多 10 笔）\n\n```text\n"
        + (log_agent or "（没有带 Agent: trailer 的提交）")
        + "\n```\n"
    )
    included.append(f"git log --grep ^Agent:（{len(log_agent.splitlines()) if log_agent else 0} 笔）")

    # 3) AGENTS.md（Terails）／README.md（通用）
    if terails:
        agents_md = root / AGENTS_REL
        if agents_md.is_file():
            lines = read_utf8(agents_md).splitlines()
            kept = lines[:AGENT_MD_MAX_LINES]
            note = (
                f"\n\n…（已截断：原文 {len(lines)} 行，仅保留前 {AGENT_MD_MAX_LINES} 行）"
                if len(lines) > AGENT_MD_MAX_LINES
                else ""
            )
            parts.append(f"## 3. {AGENTS_REL}\n\n```markdown\n" + "\n".join(kept) + note + "\n```\n")
            suffix = "，已截断" if note else ""
            included.append(f"{AGENTS_REL}（{len(kept)}/{len(lines)} 行{suffix}）")
        else:
            parts.append(f"## 3. {AGENTS_REL}\n\n（文件不存在）\n")
            warn(f"未找到 {AGENTS_REL}，已跳过")
    else:
        readme = root / "README.md"
        if readme.is_file():
            lines = read_utf8(readme).splitlines()
            kept = lines[:README_MAX_LINES]
            note = (
                f"\n\n…（已截断：原文 {len(lines)} 行，仅保留前 {README_MAX_LINES} 行）"
                if len(lines) > README_MAX_LINES
                else ""
            )
            parts.append("## 3. README.md\n\n```markdown\n" + "\n".join(kept) + note + "\n```\n")
            included.append(f"README.md（{len(kept)}/{len(lines)} 行{'，已截断' if note else ''}）")
        else:
            parts.append("## 3. README.md\n\n（文件不存在）\n")
            info("通用 Git 模式：未找到 README.md，已跳过")

    # 4) 台账摘要（仅 Terails）
    if terails:
        ledger_path = root / LEDGER_REL
        if ledger_path.is_file() or partition_files(root):
            digest, meta = ledger_digest(ledger_path, root=root)
            src = f"{AGENTS_DIR_REL}/A-0x.md" if meta.get("split") else LEDGER_REL
            parts.append(f"## 4. 台账摘要：4.0 名册 + 各分区最近一轮（源：{src}）\n\n" + digest + "\n")
            included.append(
                f"{src}（名册 + {meta['parts']} 个分区，其中 {meta['rounds']} 个含轮次记录）"
            )
        else:
            parts.append(f"## 4. 台账摘要\n\n（未找到 {LEDGER_REL}）\n")
            warn(f"未找到 {LEDGER_REL}，已跳过")

    # 5) / 6) 协作状态与待处理消息（仅 Terails，且桌面端在线）
    if not terails:
        parts.append("## 5. 协作状态与待处理消息\n\n（通用 Git 模式：不查询桌面端接口）\n")
        included.append("台账 / 桌面端协作（通用 Git 模式：不适用）")
    else:
        base, reason = desktop_base()
        if base:
            # 先用 /api/health 探活：runtime.json 可能是已退出实例留下的旧记录
            alive, _, health_err = _http_json(f"{base}/api/health", timeout=1.5)
            if not alive:
                reason = f"{base} 无响应（{health_err}）；runtime.json 可能是已退出实例留下的旧记录"
                base = None
        if not base:
            parts.append(f"## 5. 协作状态 /api/collab/state\n\n（跳过：{reason}）\n")
            parts.append(f"## 6. 待处理消息 /api/agent-bridge/inbox\n\n（跳过：{reason}）\n")
            warn(f"桌面端不可用，协作状态未纳入：{reason}")
            included.append("协作状态（跳过：桌面端不可用）")
        else:
            good, state, why = _http_json(f"{base}/api/collab/state?limit=20")
            if good and isinstance(state, dict):
                parts.append(
                    f"## 5. 协作状态 /api/collab/state（{base}）\n\n```text\n{fmt_collab_state(state)}\n```\n"
                )
                stats = state.get("stats") or {}
                included.append(
                    f"/api/collab/state（在线 {stats.get('online_agents', 0)} / 租约 {stats.get('active_leases', 0)}）"
                )
            else:
                parts.append(f"## 5. 协作状态 /api/collab/state\n\n（不可达：{why}）\n")
                warn(f"/api/collab/state 不可达：{why}")
                included.append(f"/api/collab/state（不可达：{why}）")

            good, inbox, why = _http_json(f"{base}/api/agent-bridge/inbox?only_pending=true&mark_read=true")
            if good and isinstance(inbox, dict):
                items = inbox.get("messages") or []
                parts.append(
                    f"## 6. 待处理消息 /api/agent-bridge/inbox（{base}，已标记已读）\n\n"
                    f"```text\n{fmt_inbox(items)}\n```\n"
                )
                included.append(f"/api/agent-bridge/inbox（{len(items)} 条待处理）")
            else:
                parts.append(f"## 6. 待处理消息 /api/agent-bridge/inbox\n\n（不可达：{why}）\n")
                warn(f"/api/agent-bridge/inbox 不可达：{why}")
                included.append(f"/api/agent-bridge/inbox（不可达：{why}）")

    # 7) 额外白名单文件
    extra_blocks: list[str] = []
    for rel, text_body in prepared:
        body, counted, truncated = _numbered(rel, text_body, args.max_lines)
        extra_blocks.append(f"### {rel}（{counted} 行{'，已截断' if truncated else ''}）\n\n```text\n{body}\n```")
        included.append(f"{rel}（{counted} 行{'，已截断' if truncated else ''}）")
    if extra_blocks:
        parts.append("## 7. 额外白名单文件\n\n" + "\n\n".join(extra_blocks) + "\n")

    text = "\n".join(part.rstrip() + "\n" for part in parts)
    text, hits = redact(text)

    rule("打包结果")
    print(f"总字符数：{cyan(f'{len(text):,}')}")
    print("包含：")
    for item in included:
        print(f"  - {item}")
    if hits:
        detail = "，".join(f"{name} ×{count}" for name, count in hits.items())
        warn(f"已脱敏 {sum(hits.values())} 处敏感信息：{detail}")
    else:
        info("敏感信息扫描：未命中")
    if len(text) > PACK_WARN_CHARS:
        warn(f"文本超过 {PACK_WARN_CHARS:,} 字符，网页端可能截断；建议减少 --files 或降低 --max-lines")

    if args.no_clip:
        rule("打包内容（--no-clip，未写剪贴板）")
        print(text)
    else:
        clipboard_write(text)
        ok("已复制到剪贴板，可直接粘贴给网页端 AI")
    return 0


# ---------------------------------------------------------------- apply

DIFF_GIT_RE = re.compile(r"^diff --git (a/.+?) (b/.+)$")
FENCE_RE = re.compile(r"```[ \t]*(?:diff|patch)?[ \t]*\n(.*?)\n?```", re.S)


@dataclass
class FileDelta:
    path: str
    added: int = 0
    removed: int = 0
    new_file: bool = False
    deleted: bool = False


def _strip_ab(raw: str, prefixes: tuple[str, ...] = ("a/", "b/")) -> str | None:
    text = raw.strip()
    if len(text) >= 2 and text[0] == '"' and text[-1] == '"':
        text = text[1:-1]
    if text == "/dev/null":
        return None
    for prefix in prefixes:
        if text.startswith(prefix):
            return text[len(prefix):]
    return text or None


def _is_diff_line(line: str) -> bool:
    if line[:1] in {" ", "+", "-", "@", "\\"}:
        return True
    return line.startswith(
        (
            "diff --git ",
            "index ",
            "new file mode",
            "deleted file mode",
            "old mode",
            "new mode",
            "similarity index",
            "dissimilarity index",
            "rename from",
            "rename to",
            "copy from",
            "copy to",
            "Binary files",
        )
    )


def extract_unified_diff(text: str) -> str:
    """从 AI 回复里抠出标准 unified diff，兼容 ```diff 代码块包裹与前后说明文字。"""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    blocks = []
    for match in FENCE_RE.finditer(normalized):
        body = match.group(1)
        if "@@" in body and ("diff --git " in body or "--- " in body):
            blocks.append(body.strip("\n"))
    if blocks:
        patch = "\n".join(blocks).rstrip("\n") + "\n"
        if "@@" not in patch:
            raise BridgeError("代码块里没有 hunk（@@），不是可应用的补丁")
        return patch

    lines = normalized.split("\n")
    start = next(
        (i for i, line in enumerate(lines) if line.startswith(("diff --git ", "--- "))),
        None,
    )
    if start is None:
        raise BridgeError(
            "未找到 unified diff：请确认剪贴板内容含 `---` / `+++` / `@@`（git diff 或 git format-patch 输出）"
        )
    body = lines[start:]
    end = len(body)
    while end > 0 and not _is_diff_line(body[end - 1]):
        end -= 1
    patch = "\n".join(body[:end]).rstrip("\n") + "\n"
    if "@@" not in patch:
        raise BridgeError("解析到的内容没有 hunk（@@），拒绝继续")
    return patch


def parse_patch(patch: str) -> list[FileDelta]:
    """解析所有目标路径并统计增删行数，逐条做红线校验。"""
    deltas: dict[str, FileDelta] = {}
    order: list[str] = []

    def touch(path: str) -> FileDelta:
        if path not in deltas:
            deltas[path] = FileDelta(path=path)
            order.append(path)
        return deltas[path]

    cur: FileDelta | None = None
    in_hunk = False
    saw_hunk = False

    for line in patch.split("\n"):
        if line.startswith("diff --git "):
            in_hunk = False
            match = DIFF_GIT_RE.match(line)
            if not match:
                raise BridgeError(f"无法解析 diff 头（路径可能含空格或格式非标准）：{line}")
            a_rel = _strip_ab(match.group(1))
            b_rel = _strip_ab(match.group(2))
            for rel in (a_rel, b_rel):
                if rel:
                    check_target(rel)
            cur = touch(b_rel or a_rel or "")
            continue

        if line.startswith("@@"):
            in_hunk = True
            saw_hunk = True
            continue

        if in_hunk:
            if line == "" or line.startswith(" "):
                continue  # 上下文行（代码块复制常把空行尾随空格吃掉，这里宽容处理）
            if line.startswith("\\"):
                continue  # "\ No newline at end of file"
            if line.startswith("+"):
                if cur:
                    cur.added += 1
                continue
            if line.startswith("-"):
                if cur:
                    cur.removed += 1
                continue
            in_hunk = False  # 非 diff 行，hunk 结束，落回文件头解析

        if not in_hunk:
            if line.startswith("--- "):
                rel = _strip_ab(line[4:])
                if rel:
                    check_target(rel)
                continue
            if line.startswith("+++ "):
                rel = _strip_ab(line[4:])
                if rel:
                    check_target(rel)
                    cur = touch(rel)
                continue
            if line.startswith("new file mode") and cur:
                cur.new_file = True
                continue
            if line.startswith("deleted file mode") and cur:
                cur.deleted = True
                continue
            if line.startswith("---") or line.startswith("+++"):
                rel = _strip_ab(line[4:])
                if rel:
                    check_target(rel)

    if not saw_hunk:
        raise BridgeError("补丁里没有 hunk（@@），拒绝执行")
    result = [deltas[key] for key in order if key]
    if not result:
        raise BridgeError("补丁未指向任何文件，拒绝执行")
    return result


def normalize_new_file_mode(patch: str) -> tuple[str, int]:
    """补全 AI 常漏的 `new file mode`。

    只做一件事：当 `diff --git` 后紧跟 `--- /dev/null`、且扩展头里没有任何
    mode / rename 行时，插入一行 `new file mode 100644`。这是纯头部补全，
    不改变补丁语义，也不会让不该新增的文件被覆盖（已存在时 git 仍会拒绝）。
    """
    lines = patch.split("\n")
    out: list[str] = []
    fixed = 0
    i = 0
    while i < len(lines):
        line = lines[i]
        out.append(line)
        if not line.startswith("diff --git "):
            i += 1
            continue

        j = i + 1
        header: list[str] = []
        while j < len(lines) and not lines[j].startswith(("--- ", "@@")):
            header.append(lines[j])
            j += 1
        is_new = j < len(lines) and lines[j].strip() == "--- /dev/null"
        has_mode = any(
            h.startswith(
                (
                    "new file mode",
                    "deleted file mode",
                    "old mode",
                    "similarity index",
                    "rename from",
                    "copy from",
                )
            )
            for h in header
        )
        if is_new and not has_mode:
            out.append("new file mode 100644")
            fixed += 1
        out.extend(header)
        i = j
    return "\n".join(out), fixed


def _merge_agent_arg(positional: str | None, flag: str | None) -> str | None:
    if positional and flag and normalize_agent_id(positional) != normalize_agent_id(flag):
        raise BridgeError(f"位置参数 {positional!r} 与 --agent-id {flag!r} 指向不同分区")
    raw = flag or positional
    return normalize_agent_id(raw) if raw else None


def resolve_scope_root(
    positional: str | None, flag: str | None, *, warn_main_dirty: bool = False
) -> tuple[Path, str | None]:
    """决定本次写操作的作用域：指定 A-xx 时进对应工作树，否则留在主树。"""
    agent = _merge_agent_arg(positional, flag)
    if agent:
        if not is_terails_mode():
            raise BridgeError(f"通用 Git 模式没有分区工作树，请去掉 {agent}，直接作用于当前仓库")
        path = require_worktree(agent)
        use_root(path)
        info(f"目标：{path}")
        info(f"分区 {agent} / 分支 {current_branch(path)}")
        return path, agent

    root = base_root()
    use_root(root)
    if warn_main_dirty and is_main_tree(root):
        dirty = tree_dirty(root)
        if dirty:
            warn(f"当前作用于主树，且有 {len(dirty)} 处在途改动；建议改用独立工作树：--agent-id A-05")
            print("  主树索引是所有人共用的，一次 git add 可能把别人的改动卷进你的提交")
    return root, None


def cmd_apply(args: argparse.Namespace) -> int:
    resolve_scope_root(
        getattr(args, "agent", None), getattr(args, "agent_id", None), warn_main_dirty=True
    )

    if args.from_file:
        source = Path(args.from_file).expanduser()
        if not source.is_file():
            raise BridgeError(f"补丁文件不存在：{source}")
        raw = read_utf8(source)
        info(f"补丁来源：{source}")
    else:
        raw = clipboard_read()
        info("补丁来源：剪贴板")

    patch = extract_unified_diff(raw)
    patch, fixed_modes = normalize_new_file_mode(patch)
    if fixed_modes:
        info(f"补全 {fixed_modes} 处缺失的 `new file mode`（AI 输出常见遗漏，仅补头部）")
    deltas = parse_patch(patch)
    total_add = sum(d.added for d in deltas)
    total_del = sum(d.removed for d in deltas)

    rule("待应用补丁")
    width = max(24, min(56, max(_disp_width(d.path) for d in deltas) + 2))
    print(f"将修改 {cyan(str(len(deltas)))} 个文件（+{total_add} / -{total_del}）：\n")
    print(f"  {_pad('文件', width)} {'+':>6} {'-':>6}")
    for delta in deltas:
        tags = []
        if delta.new_file:
            tags.append("新增")
        if delta.deleted:
            tags.append("删除")
        suffix = f"  {dim('（' + '/'.join(tags) + '）')}" if tags else ""
        print(f"  {_pad(delta.path, width)} {delta.added:>6} {delta.removed:>6}{suffix}")

    handle, name = tempfile.mkstemp(prefix="terails-patch-", suffix=".diff")
    os.close(handle)
    tmp = Path(name)
    try:
        tmp.write_text(patch, encoding="utf-8", newline="\n")
        check = git("apply", "--check", "--whitespace=nowarn", str(tmp))
        if check.returncode != 0:
            detail = (check.stderr or check.stdout).strip()
            error("预检未通过，工作区未做任何改动：")
            for line in detail.splitlines():
                print(f"  {line}")
            print()
            warn("常见原因：上下文行与当前文件不一致（文件已被改动）、补丁不完整、换行符被破坏")
            return 1

        ok("预检通过（git apply --check）")
        if not confirm(f"确认应用以上 {len(deltas)} 个文件的改动？", assume_yes=args.yes):
            warn("已取消，工作区未做任何改动")
            return 1

        applied = git("apply", "--whitespace=nowarn", str(tmp))
        if applied.returncode != 0:
            error("应用失败：")
            print((applied.stderr or applied.stdout).strip())
            return 1
    finally:
        tmp.unlink(missing_ok=True)

    ok("补丁已应用")
    print()
    stat = git("diff", "--stat").stdout.strip()
    print(stat or dim("（git diff --stat 无输出：可能只新增了未跟踪文件）"))
    untracked = [line[3:] for line in git("status", "--porcelain").stdout.splitlines() if line.startswith("??")]
    if untracked:
        print()
        print("未跟踪的新增路径（提交前需 git add）：")
        for path in untracked[:20]:
            print(f"  {green('A')} {path}")
    print()
    warn("未提交、未推送。下一步：git diff 复核 → tools/web_bridge.py commit 合规提交")
    return 0


# ---------------------------------------------------------------- commit

LEDGER_TRAILER_RE = re.compile(r"^A-\d{2}/R\d+(?:-[^\s]+)?$")


def _is_ledger_path(path: str) -> bool:
    return any(path == prefix or path.startswith(prefix) for prefix in LEDGER_PREFIXES)


def _porcelain() -> tuple[list[tuple[str, str]], list[tuple[str, str]], list[str]]:
    """返回 (已暂存, 未暂存, 未跟踪)。"""
    out = git_text("status", "--porcelain")
    staged: list[tuple[str, str]] = []
    unstaged: list[tuple[str, str]] = []
    untracked: list[str] = []
    for line in out.splitlines():
        if len(line) < 3:
            continue
        code, path = line[:2], line[3:].strip()
        if " -> " in path:
            path = path.split(" -> ")[-1]
        if code == "??":
            untracked.append(path)
            continue
        if code[0] not in " ":
            staged.append((code[0], path))
        if code[1] not in " ":
            unstaged.append((code[1], path))
    return staged, unstaged, untracked


def build_commit_message(message: str, agent: str, scope: str, ledger: str) -> str:
    """拼三行 trailer；通用模式下缺项自动省略，不硬塞空 trailer。"""
    lines = [
        line.rstrip()
        for line in message.replace("\r\n", "\n").split("\n")
        if not re.match(r"^(Agent|Scope|Ledger):", line.strip())
    ]
    subject = "\n".join(lines).strip()
    if not subject:
        raise BridgeError("提交说明为空（-m 不能只包含 trailer）")
    trailers = [f"{name}: {value}" for name, value in (("Agent", agent), ("Scope", scope), ("Ledger", ledger)) if value]
    if not trailers:
        return subject + "\n"
    return f"{subject}\n\n" + "\n".join(trailers) + "\n"


def cmd_commit(args: argparse.Namespace) -> int:
    resolve_scope_root(
        getattr(args, "agent_ref", None), getattr(args, "agent_id", None), warn_main_dirty=False
    )
    agent = (args.agent or "").strip()
    scope = (args.scope or "").strip()
    ledger = (args.ledger or "").strip()
    terails = is_terails_mode()
    if terails:
        if not agent:
            raise BridgeError("--agent 不能为空（钩子要求 `Agent: <名字>`）")
        if not scope:
            raise BridgeError("--scope 不能为空（填写主要改动路径，逗号分隔）")
        if not ledger:
            raise BridgeError("--ledger 不能为空（形如 A-04/R5）；通用项目可省略")
    if ledger and not LEDGER_TRAILER_RE.match(ledger):
        raise BridgeError(f"--ledger 格式应为 A-xx/Rn（例如 A-04/R5），当前：{ledger!r}")
    protected = readonly_dirs_for()
    for part in re.split(r"[,;]", scope):
        item = part.strip().replace("\\", "/").strip("/").lower()
        for guarded in protected:
            low = guarded.lower()
            if item and (item == low or item.startswith(low + "/")):
                raise BridgeError(f"--scope 不得引用项目保护目录 {guarded}/")

    staged, unstaged, untracked = _porcelain()
    if not staged and not unstaged and not untracked:
        info("工作区干净，没有可提交的改动")
        return 1
    if not staged:
        error("暂存区为空，git commit 会直接失败")
        print("  先挑选要提交的路径：git add <路径> …")
        if unstaged:
            print("  当前未暂存改动：")
            for _, path in unstaged[:20]:
                print(f"    - {path}")
        return 1

    rule("提交前检查")
    print("已暂存（将进入本次提交）：")
    for code, path in staged:
        print(f"  {green(code)} {path}")
    if unstaged:
        print("未暂存（不会进入本次提交）：")
        for code, path in unstaged:
            print(f"  {yellow(code)} {path}")
    if untracked:
        print("未跟踪：")
        for path in untracked[:20]:
            print(f"  {dim('?')} {path}")

    # 红线：暂存区里不许出现原始数据、密钥
    for _, path in staged:
        try:
            check_target(path)
        except BridgeError as exc:
            error(f"暂存区包含红线路径，已中止：{exc}")
            print("  请用 git restore --staged <路径> 移出暂存区")
            return 2

    staged_ledger = [p for _, p in staged if _is_ledger_path(p)]
    staged_code = [p for _, p in staged if not _is_ledger_path(p)]
    if terails:
        if staged_ledger and staged_code:
            warn("本次同时暂存了代码与台账，仓库规范要求分两笔提交")
            print("  建议：git restore --staged docs/AGENT_CONTRIBUTIONS.md  先提交代码，再单独提交台账")
        elif staged_code and not staged_ledger:
            info("本次为代码改动；台账（Agent 贡献记录）请另起一笔提交")
    if unstaged:
        warn("还有未暂存改动留在工作区，确认不是遗漏")

    message = build_commit_message(args.message, agent, scope, ledger)
    print()
    print(dim("── 提交信息预览 ──────────────────────────────────────"))
    print(message.rstrip())
    print(dim("─────────────────────────────────────────────────────"))

    if args.dry_run:
        info("--dry-run：未执行 git commit")
        return 0

    if not confirm("确认按上述信息提交？", assume_yes=args.yes):
        warn("已取消，未提交")
        return 1

    cp = git("commit", "-F", "-", stdin_text=message)
    if cp.returncode != 0:
        detail = (cp.stderr or cp.stdout).strip()
        error("提交失败：")
        for line in detail.splitlines():
            print(f"  {line}")
        print()
        warn("若被 pre-commit / commit-msg 钩子拦截，先修复问题；确需跳过时用 --no-verify 并在提交信息注明原因")
        return 1

    ok("已本地提交")
    print(git("log", "-1", "--pretty=%h %s").stdout.strip())
    warn("仅本地提交，未 push。需要发布时由你手动 git push")
    return 0


# ---------------------------------------------------------------- start / finish / install-tb

def cmd_start(args: argparse.Namespace) -> int:
    root = base_root()
    use_root(root)
    terails = is_terails_mode(root)
    agent = normalize_agent_id(args.agent_id) if terails else (getattr(args, "agent_id", None) or "").strip()
    rule(f"开工：{agent}" if terails else "开工：通用 Git 模式")
    info(f"仓库：{root}｜{mode_label(root)}")
    total = 4 if terails else 3

    print(cyan(f"[1/{total}] 远程对齐"))
    fetched, note = fetch_remote(root)
    if fetched:
        ok("git fetch --prune origin 成功")
    else:
        warn(f"git fetch 失败（{note}），不中断，按本地状态继续")

    print()
    worktree = root
    port: int | None = None
    if terails:
        print(cyan(f"[2/{total}] 工作树"))
        worktree, created = ensure_worktree(agent)
        renamed = worktree != worktree_dir(agent)
        branch = current_branch(worktree)
        if created:
            ok(f"已新建：{worktree}")
            info(f"分支 {branch}（基于 main 或 HEAD）")
        else:
            info(f"复用已有工作树：{worktree}{'（旧命名 wt-A-xx）' if renamed else ''}")
            info(f"分支 {branch}")

        port = read_worktree_port(worktree)
        if port is None:
            port = pick_port()
            write_worktree_port(worktree, port, agent)
            ok(f"端口：{port}（探测空闲，已写入 .terails/port）")
        else:
            ok(f"端口：{port}（来自 .terails/port）")
    else:
        print(cyan(f"[2/{total}] 工作树"))
        info("通用 Git 模式：不建独立工作树，直接在目标仓库内操作")

    print()
    print(cyan(f"[{3 if terails else 2}/{total}] 与 origin/main 的差异"))
    use_root(worktree)
    diff_text = upstream_diff(worktree)
    print(diff_text)

    print()
    print(cyan(f"[{4 if terails else 3}/{total}] 打包现场"))
    extras: list[str] = []
    for raw in args.files or []:
        rel = check_target(raw, root=worktree)
        if (worktree / rel).is_file():
            extras.append(rel)
        elif (root / rel).is_file():
            warn(f"{rel} 只存在于主树（可能是未提交文件），工作树里没有，已跳过")
        else:
            raise BridgeError(f"文件不存在：{rel}（工作树与主树都没有）")

    remote_text = (
        f"- `git fetch --prune origin`：{'成功' if fetched else '失败（' + note + '）'}\n" + diff_text
    )
    pack_args = argparse.Namespace(
        files=extras,
        max_lines=EXTRA_FILE_MAX_LINES,
        no_clip=bool(getattr(args, "no_clip", False)),
        remote_text=remote_text,
        with_remote=False,
    )
    cmd_pack(pack_args)

    rule("下一步")
    if terails:
        print(f'  cd "{worktree}"')
        print(f"  python -m terails --web-only --port {port}")
        print("  # 跑源码验证，别在工作树里打 dist")
        print()
        print(f'  收工：tb finish {agent} --ledger {agent}/R1 --summary "一句话结论"')
    else:
        print(f'  cd "{worktree}"')
        print("  # 把补丁粘回来：tb apply --from-file <补丁文件>")
        print('  提交：tb commit -m "fix: ..."')
        print("  推送：tb finish --summary \"一句话结论\"")
    return 0


def cmd_finish(args: argparse.Namespace) -> int:
    main_root = base_root()
    terails = is_terails_mode(main_root)
    agent = normalize_agent_id(args.agent_id) if terails else (getattr(args, "agent_id", None) or "").strip()
    ledger = (args.ledger or "").strip()
    summary = (args.summary or "").strip()
    if terails:
        if not LEDGER_TRAILER_RE.match(ledger):
            raise BridgeError(f"--ledger 格式应为 {agent}/Rn（例如 {agent}/R1），当前：{ledger!r}")
        if not summary:
            raise BridgeError("--summary 不能为空（写成一句可贴进群聊的结论）")
        if not ledger.startswith(agent + "/"):
            warn(f"--ledger {ledger} 与分区 {agent} 不一致，建议写成 {agent}/Rn")
    else:
        info("通用 Git 模式：不校验台账轮次，直接推送当前分支")

    worktree = require_worktree(agent) if terails else main_root
    use_root(worktree)
    branch = f"agent/{agent}" if terails else current_branch(worktree)

    rule(f"收工：{agent}" if terails else f"收工：{branch}")
    info(f"仓库：{worktree}")
    if terails:
        actual = current_branch(worktree)
        if actual != branch:
            error(f"当前分支是 {actual}，但收工要求 {branch}")
            print("  这棵树可能不是用 tb start 建的，请人工确认后重试")
            return 2

    dirty = tree_dirty(worktree)
    if dirty:
        error(f"工作区不干净（{len(dirty)} 个改动），先提交或还原再收工：")
        for line in dirty[:20]:
            print(f"  {line}")
        print()
        if terails:
            print(f'  tb commit {agent} --agent "<名字>" --scope "<路径>" --ledger {ledger} -m "<说明>"')
        else:
            print('  tb commit -m "<说明>"')
        return 1
    ok("工作区干净")

    # 基线：优先远端 main，其次远端同名分支，再退回本地 main / master
    compare: str | None = None
    for cand in ("origin/main", f"origin/{branch}", "main", "master"):
        if cand in {branch, f"origin/{branch}"}:
            continue
        if git_ok("rev-parse", "--verify", "--quiet", cand, root=worktree):
            compare = cand
            break
    if compare:
        ahead = git("log", f"{compare}..HEAD", "--oneline", root=worktree).stdout.strip()
        stat = git("diff", "--stat", f"{compare}...HEAD", root=worktree).stdout.strip()
    else:
        ahead = git("log", "-6", "--oneline", root=worktree).stdout.strip()
        stat = ""
    ahead_lines = [line for line in ahead.splitlines() if line.strip()]

    print()
    print(f"将推送：{cyan(branch)} → origin/{branch}")
    if compare:
        print(f"领先 {compare}：{len(ahead_lines)} 笔提交")
    else:
        print("无可用对比基线（main / master 不存在或就是当前分支），以下为最近提交：")
    for line in ahead_lines[:10]:
        print(f"  {line}")
    if compare and not ahead_lines:
        warn(f"没有任何领先 {compare} 的提交，push 只会创建/更新空分支；确认这是你要的吗")
    if stat:
        print()
        print(stat)

    if not confirm(f"确认 push 到 origin/{branch}？", assume_yes=args.yes):
        warn("已取消，未推送")
        return 1

    cp = git("push", "-u", "origin", branch, root=worktree, timeout=300)
    if cp.returncode != 0:
        detail = (cp.stderr or cp.stdout).strip()
        error("push 失败：")
        for line in detail.splitlines():
            print(f"  {line}")
        return 1
    ok(f"已推送 origin/{branch}")

    local_sha = git_text("rev-parse", "HEAD", root=worktree)
    ls = git("ls-remote", "origin", f"refs/heads/{branch}", root=worktree, timeout=90)
    if ls.returncode != 0:
        warn(f"无法核对远端（git ls-remote 失败）：{(ls.stderr or ls.stdout).strip()[:200]}")
    else:
        remote_sha = ls.stdout.split()[0] if ls.stdout.strip() else ""
        if remote_sha == local_sha:
            ok(f"远端核对一致：{local_sha[:8]}")
        elif not remote_sha:
            warn("远端没有该分支记录，核对未通过")
        else:
            warn(f"远端与本地不一致：远端 {remote_sha[:8]} / 本地 {local_sha[:8]}（可能有人并行推送）")

    if not terails:
        rule("下一步")
        info("通用 Git 模式：已推送，无工作树需要合并或清理")
        return 0

    base_url, why = desktop_base()
    if base_url:
        alive, _, health_err = _http_json(f"{base_url}/api/health", timeout=1.5)
        if not alive:
            base_url, why = None, f"{base_url} 无响应（{health_err}）"
    if not base_url:
        info(f"桌面端不可用（{why}），跳过回推")
    else:
        content = f"[done] {ledger} {summary}｜分支 {branch} @ {local_sha[:8]}"
        print()
        print(dim("将回推桌面端 /api/agent-bridge/reply："))
        print(f"  {content}")
        if confirm("确认回推结论？", assume_yes=args.yes):
            payload = {
                "content": content,
                "agent_name": (args.agent_name or agent).strip(),
                "reasoning": f"ledger={ledger}; summary={summary}; branch={branch}; head={local_sha}",
                "tools": ["web_bridge.py"],
            }
            good, data, err = _http_post_json(f"{base_url}/api/agent-bridge/reply", payload)
            if good:
                ok("回推成功")
            else:
                warn(f"回推失败（不阻断）：{err}")
        else:
            info("已跳过回推")

    rule("合入与清理（未自动执行，交你终裁）")
    print(f'  cd "{base_root()}"')
    print(f"  git merge --no-ff {branch}")
    print(f'  git worktree remove "{worktree}"')
    print(f"  git branch -d {branch}")
    print()
    warn("未自动合并到 main，也未自动清理工作树")
    return 0


def _profile_candidates() -> list[Path]:
    found: list[Path] = []
    for exe in ("powershell", "pwsh"):
        path = shutil.which(exe)
        if not path:
            continue
        # 必须走临时文件中转：直接读 stdout 会按 OEM 代码页解码，中文/日文路径会乱码
        value = _ps_eval("$PROFILE.CurrentUserAllHosts", exe=path)
        if value:
            found.append(Path(value))

    if not found:
        docs = _ps_eval("[Environment]::GetFolderPath('MyDocuments')")
        base = Path(docs) if docs else Path.home() / "Documents"
        found.append(base / "WindowsPowerShell" / "profile.ps1")

    unique: list[Path] = []
    seen: set[str] = set()
    for path in found:
        key = str(path).lower()
        if key not in seen:
            seen.add(key)
            unique.append(path)
    return unique


def _tb_wrapper_path() -> Path:
    """tb 指向 bridge.ps1（由它挑解释器并统一 UTF-8），而不是直接指向 .py。"""
    wrapper = SCRIPT_PATH.with_name("bridge.ps1")
    if not wrapper.is_file():
        raise BridgeError(f"找不到封装脚本：{wrapper}（tb 需要 bridge.ps1 才能正确设 UTF-8）")
    return wrapper


def _tb_block() -> str:
    wrapper = _tb_wrapper_path()
    script = str(wrapper).replace("`", "``").replace("$", "`$")
    return (
        f"{TB_MARK_BEGIN}\n"
        "# tb —— Terails 网页桥接快捷命令（由 tools/web_bridge.py install-tb 维护，勿手改）\n"
        f'function tb {{ & "{script}" @args }}\n'
        f"{TB_MARK_END}\n"
    )


BLOCK_RE = re.compile(re.escape(TB_MARK_BEGIN) + r".*?" + re.escape(TB_MARK_END) + r"\n?", re.S)


def _read_profile(path: Path) -> str:
    data = path.read_bytes()
    for encoding in ("utf-8-sig", "gbk"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", "replace")


def _apply_tb_block(text: str, block: str) -> tuple[str, bool]:
    if BLOCK_RE.search(text):
        # 用函数式替换：路径里的 \ 不能被当成正则转义
        replaced = BLOCK_RE.sub(lambda _match: block, text, count=1)
        return replaced, replaced != text
    if text and not text.endswith("\n"):
        text += "\n"
    separator = "\n" if text.strip() else ""
    return text + separator + block, True


def cmd_install_tb(args: argparse.Namespace) -> int:
    if getattr(args, "profile", None):
        profiles = [Path(p).expanduser() for p in args.profile]
    else:
        profiles = _profile_candidates()

    block = _tb_block()
    rule("安装全局快捷命令 tb")
    changed = 0
    for path in profiles:
        existed = path.is_file()
        text = _read_profile(path) if existed else ""
        new_text, modified = _apply_tb_block(text, block)
        if not modified:
            info(f"已是最新：{path}")
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"\xef\xbb\xbf" + new_text.encode("utf-8"))
        changed += 1
        ok(f"{'更新' if existed else '创建'}：{path}")

    print()
    print("生效方式：")
    print("  . $PROFILE        # 当前窗口立即生效（重开终端亦可）")
    print()
    print("之后任意目录可直接：")
    print("  tb start A-05")
    print("  tb apply A-05")
    print('  tb commit A-05 --agent "<名字>" --scope "<路径>" --ledger A-05/R1 -m "<说明>"')
    print('  tb finish A-05 --ledger A-05/R1 --summary "一句话结论"')
    if changed == 0:
        info("没有文件需要变更")
    return 0


# ---------------------------------------------------------------- CLI

def _add_common_options(parser: argparse.ArgumentParser) -> None:
    """--repo / --no-color：写在子命令前后都认（子命令里用 SUPPRESS 避免覆盖）。"""
    parser.add_argument(
        "--repo", metavar="PATH", default=argparse.SUPPRESS,
        help="目标仓库路径（默认从当前目录向上查找 .git 根目录）",
    )
    parser.add_argument("--no-color", action="store_true", default=argparse.SUPPRESS, help="禁用彩色输出")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="web_bridge.py",
        description="AI 协作桥接（Terails 协作模式 / 通用 Git 模式）：开工 / 打包 / 决策 / 应用补丁 / 提交 / 收工",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Terails 仓库（存在 AGENTS.md 或 docs/AGENT_CONTRIBUTIONS.md）走完整 0→5：\n"
            "  0) tb start A-05            # fetch + 建/进 ../wt-A05 + 打包现场到剪贴板\n"
            "  1) （网页端）粘现场，让 AI 只回 unified diff，复制回来\n"
            "  2) tb apply A-05            # 预检 + y/N + 落盘到工作树\n"
            "  3) tb commit A-05 --agent \"WorkBuddy\" --scope \"terails/web/app.js\" "
            "--ledger A-05/R1 -m \"fix(web): ...\"\n"
            "  4) tb finish A-05 --ledger A-05/R1 --summary \"一句话结论\"\n"
            "\n"
            "其他本地 Git 项目（通用模式，无台账 / 无桌面端 / 无工作树）：\n"
            "  tb --repo D:\\proj pack-decision        # 全景决策快照（目录树 + 状态 + 近期提交 + README）\n"
            "  tb --repo D:\\proj start                # 对齐远端 + 打包现场\n"
            "  tb --repo D:\\proj apply                # 预检 + y/N + git apply\n"
            "  tb --repo D:\\proj commit -m \"fix: ...\"  # 标准 git commit\n"
            "  tb --repo D:\\proj finish --summary \"...\"  # 清场检查 + push + 远端核对\n"
            "\n"
            "首次使用先装全局命令：\n"
            "  py -3.12 tools/web_bridge.py install-tb\n"
            "  . $PROFILE\n"
        ),
    )
    parser.add_argument("--repo", metavar="PATH", default=None, help="目标仓库路径（默认从当前目录向上查找 .git）")
    parser.add_argument("--no-color", action="store_true", help="禁用彩色输出")
    sub = parser.add_subparsers(dest="command", required=True)

    p_start = sub.add_parser("start", help="开工：远程对齐 +（Terails）建/进独立工作树 + 打包现场")
    p_start.add_argument("agent_id", nargs="?", metavar="A-xx", help="分区编号（Terails 必填，如 A-05）")
    p_start.add_argument("files", nargs="*", help="额外白名单文件（仓库相对路径）")
    p_start.add_argument("--no-clip", action="store_true", help="只打印打包内容，不写剪贴板")
    _add_common_options(p_start)
    p_start.set_defaults(func=cmd_start)

    p_pack = sub.add_parser("pack", help="打包现场到剪贴板（Git 历史 / 说明文档 / 台账或 README / 协作状态）")
    p_pack.add_argument("files", nargs="*", help="额外白名单文件（仓库相对路径，逐个校验红线）")
    p_pack.add_argument("--max-lines", type=int, default=EXTRA_FILE_MAX_LINES, help="单个附带文件的最大行数")
    p_pack.add_argument("--no-clip", action="store_true", help="只打印到终端，不写剪贴板")
    p_pack.add_argument("--with-remote", action="store_true", help="额外执行 git fetch 并附上 HEAD..origin/main 差异")
    _add_common_options(p_pack)
    p_pack.set_defaults(func=cmd_pack)

    p_decision = sub.add_parser(
        "pack-decision",
        aliases=["decision"],
        help="全景决策快照：目录树 + 状态 + 分支/工作树 + 近期提交 +（台账决策摘要或 README）",
    )
    p_decision.add_argument("--depth", type=int, default=DECISION_TREE_DEPTH, help="目录树深度（1–4，默认 3）")
    p_decision.add_argument("--fetch", action="store_true", help="先 git fetch 再算落后/领先")
    p_decision.add_argument("--no-clip", action="store_true", help="只打印到终端，不写剪贴板")
    _add_common_options(p_decision)
    p_decision.set_defaults(func=cmd_pack_decision)

    p_apply = sub.add_parser("apply", help="校验并应用 unified diff（Terails 可定向到分区工作树）")
    p_apply.add_argument("agent", nargs="?", metavar="A-xx", help="位置简写：apply A-05")
    p_apply.add_argument("--agent-id", dest="agent_id", metavar="A-xx", help="在该分区工作树内应用，不污染主树")
    p_apply.add_argument("--from-file", help="从指定 .diff 文件读取补丁（默认读剪贴板）")
    p_apply.add_argument("--yes", action="store_true", help="跳过 y/N 确认（仅供自动化，慎用）")
    _add_common_options(p_apply)
    p_apply.set_defaults(func=cmd_apply)

    p_commit = sub.add_parser("commit", help="拼接 trailer 并做一次本地提交（不 push）")
    p_commit.add_argument("agent_ref", nargs="?", metavar="A-xx", help="位置简写：commit A-05 ...")
    p_commit.add_argument("--agent-id", dest="agent_id", metavar="A-xx", help="在该分区工作树内提交")
    p_commit.add_argument("--agent", default="", help="Agent 名字，写入 `Agent:` trailer（Terails 必填）")
    p_commit.add_argument("--scope", default="", help="主要改动路径，逗号分隔（Terails 必填）")
    p_commit.add_argument("--ledger", default="", help="台账轮次，形如 A-04/R5（Terails 必填）")
    p_commit.add_argument("-m", "--message", required=True, help="提交说明首行（type(scope): 一句话）")
    p_commit.add_argument("--dry-run", action="store_true", help="只预览提交信息，不提交")
    p_commit.add_argument("--yes", action="store_true", help="跳过 y/N 确认")
    _add_common_options(p_commit)
    p_commit.set_defaults(func=cmd_commit)

    p_finish = sub.add_parser("finish", help="收工：清场检查 + push + 远端核对 +（Terails）回推结论")
    p_finish.add_argument("agent_id", nargs="?", metavar="A-xx", help="分区编号（Terails 必填，如 A-05）")
    p_finish.add_argument("--ledger", default="", help="台账轮次，形如 A-05/R1（Terails 必填）")
    p_finish.add_argument("--summary", default="", help="一句话结论（Terails 必填，会回推到桌面端）")
    p_finish.add_argument("--agent-name", default="", help="回推时显示的 Agent 名字（默认用分区编号）")
    p_finish.add_argument("--yes", action="store_true", help="跳过 push 与回推的 y/N 确认")
    _add_common_options(p_finish)
    p_finish.set_defaults(func=cmd_finish)

    p_install = sub.add_parser("install-tb", help="把全局快捷命令 tb 幂等写入 PowerShell $PROFILE")
    p_install.add_argument(
        "--profile",
        action="append",
        metavar="PATH",
        help="指定 profile 文件（可重复，默认自动探测 powershell / pwsh）",
    )
    _add_common_options(p_install)
    p_install.set_defaults(func=cmd_install_tb)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    except Exception:
        pass
    args = build_parser().parse_args(argv)
    if getattr(args, "no_color", False):
        os.environ["NO_COLOR"] = "1"
    _enable_ansi()

    try:
        repo = getattr(args, "repo", None)
        if repo:
            root = set_repo(repo)
            info(f"目标仓库：{root}（{mode_label(root)}）")
        return int(args.func(args) or 0)
    except BridgeError as exc:
        error(str(exc))
        return 2
    except KeyboardInterrupt:
        print()
        warn("已中断")
        return 130
    except Exception as exc:  # noqa: BLE001 - 兜底：不给用户抛裸 traceback
        if os.environ.get("TB_DEBUG"):
            raise
        error(f"未预期的错误：{exc.__class__.__name__}: {exc}")
        print("  设 TB_DEBUG=1 可查看完整堆栈", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
