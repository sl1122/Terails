#!/usr/bin/env python3
"""生成工作汇报的「证据附录」——数据全部来自 git / 台账校验 / 运行端，不手写。

用法：
    py -3.12 tools/report_build.py --since e35b588
    py -3.12 tools/report_build.py --since e35b588 --out docs/reports/2026-12-05-阶段汇报.md --append

输出：Markdown 片段（第 7 节 证据附录）。默认打印到标准输出，
      --append 时追加进已有报告文件；--out 且不带 --append 时整份写出。
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import urllib.request
from collections import defaultdict
from datetime import datetime
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parent
ROOT = TOOLS_DIR.parent
DEFAULT_WORKSPACE = Path(r"D:\桌面\AutoGIS工作文档")


# ---------------------------------------------------------------- git


def git(*args: str) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return proc.stdout if proc.returncode == 0 else ""


def trailer(body: str, key: str) -> str:
    for line in body.splitlines():
        s = line.strip()
        if s.startswith(key + ":"):
            return s[len(key) + 1 :].strip()
    return ""


def collect_commits(since: str, until: str) -> list[dict]:
    raw = git(
        "log",
        f"{since}..{until}",
        "--date=format:%m-%d %H:%M",
        "--pretty=format:%x1e%h%x1f%ad%x1f%an%x1f%B%x1f",
        "--numstat",
    )
    commits: list[dict] = []
    for chunk in raw.split("\x1e"):
        if not chunk.strip():
            continue
        parts = chunk.split("\x1f")
        if len(parts) < 5:
            continue
        sha, date, author, body, numstat = parts[0].strip(), parts[1], parts[2], parts[3], parts[4]
        files: list[str] = []
        added = deleted = 0
        for line in numstat.splitlines():
            cols = line.split("\t")
            if len(cols) != 3:
                continue
            a, d, path = cols
            files.append(path)
            added += int(a) if a.isdigit() else 0
            deleted += int(d) if d.isdigit() else 0
        subject = body.strip().splitlines()[0] if body.strip() else ""
        commits.append(
            {
                "sha": sha,
                "date": date,
                "author": author,
                "subject": subject,
                "agent": trailer(body, "Agent"),
                "ledger": trailer(body, "Ledger"),
                "files": files,
                "added": added,
                "deleted": deleted,
            }
        )
    return list(reversed(commits))


def build_traceability() -> tuple[str, bool]:
    """构建产物 vs 最后一次源码提交：判断构建是否可追溯到某个 commit。"""
    exe = ROOT / "dist" / "Terails" / "Terails.exe"
    last = git("log", "-1", "--date=format:%Y-%m-%d %H:%M:%S", "--pretty=%h|%ad|%s", "--", "terails/").strip()
    if not last:
        return "未找到 `terails/` 源码提交", False
    sha, when, subject = (last.split("|", 2) + ["", ""])[:3]
    if not exe.exists():
        return f"源码最后提交 `{sha}`（{when}）；未找到构建产物 `dist/Terails/Terails.exe`", False
    built = datetime.fromtimestamp(exe.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S")
    ok = built > when
    verdict = "构建晚于提交，可追溯" if ok else "构建早于提交，**不可追溯**"
    size = exe.stat().st_size / 1024 / 1024
    return (
        f"源码最后提交 `{sha}`（{when}：{subject}）；产物构建于 {built}（{size:.1f} MB）→ {verdict}",
        ok,
    )


# ---------------------------------------------------------------- 台账


def ledger_check() -> tuple[str, str]:
    proc = subprocess.run(
        [sys.executable, str(TOOLS_DIR / "ledger_sync.py"), "--check"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    out = (proc.stdout or "").strip() or (proc.stderr or "").strip()
    return ("PASS" if proc.returncode == 0 else "FAIL"), out


# ---------------------------------------------------------------- 运行端


def collab_state(workspace: Path) -> str:
    runtime = Path.home() / ".terails" / "runtime.json"
    if not runtime.exists():
        return "未找到 `~/.terails/runtime.json`，运行端未启动"
    try:
        meta = json.loads(runtime.read_text(encoding="utf-8"))
        port = meta.get("port")
        url = f"http://127.0.0.1:{port}/api/collab/state"
        with urllib.request.urlopen(url, timeout=3) as resp:
            state = json.loads(resp.read().decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        return f"运行端不可达（{type(exc).__name__}），runtime.json 可能为过期残留"

    agents = state.get("agents") or []
    leases = state.get("leases") or []
    esca = state.get("escalations") or []
    online = [a for a in agents if (a.get("status") or "") != "offline"]
    running = [a for a in agents if (a.get("status") or "") == "running"]
    pending = [e for e in esca if (e.get("status") or "") == "pending"]
    lines = [
        f"端口 `{port}`；在册 {len(agents)} 个 Agent，在线 {len(online)}，运行中 {len(running)}；"
        f"写租约 {len(leases)} 条，未决升级单 {len(pending)} 条",
    ]
    if running:
        lines.append(
            "- 运行中：" + "、".join(f"`{a.get('agent_id')}`（{a.get('task') or '—'}）" for a in running)
        )
    for lease in leases:
        lines.append(
            f"- 租约：`{lease.get('resource')}` 由 `{lease.get('owner')}` 持有，TTL {lease.get('ttl_s')}s"
        )
    for esc in pending:
        lines.append(f"- 未决升级：`{esc.get('topic')}`（发起 {esc.get('raised_by')}，建议 {esc.get('recommend')}）")
    return "\n".join(lines)


# ---------------------------------------------------------------- 组装


def render(since: str, until: str, workspace: Path) -> str:
    head = git("rev-parse", "--short", "HEAD").strip()
    branch = git("rev-parse", "--abbrev-ref", "HEAD").strip()
    dirty = [l for l in git("status", "--porcelain").splitlines() if l.strip()]
    commits = collect_commits(since, until)

    agents: dict[str, dict] = defaultdict(lambda: {"n": 0, "add": 0, "del": 0, "files": 0})
    dirs: dict[str, dict] = defaultdict(lambda: {"n": 0, "add": 0, "del": 0})
    touched: dict[str, set[str]] = defaultdict(set)
    unsigned: list[dict] = []

    for c in commits:
        name = c["agent"] or "（未署名）"
        a = agents[name]
        a["n"] += 1
        a["add"] += c["added"]
        a["del"] += c["deleted"]
        a["files"] += len(c["files"])
        if not c["agent"]:
            unsigned.append(c)
        for path in c["files"]:
            top = path if "/" not in path else path.split("/")[0] + "/"
            dirs[top]["n"] += 1
            dirs[top]["add"] += 0
            if c["agent"]:
                touched[path].add(c["agent"])

    conflict_files = {p: sorted(v) for p, v in touched.items() if len(v) >= 2}
    total_add = sum(c["added"] for c in commits)
    total_del = sum(c["deleted"] for c in commits)
    total_files = len({p for c in commits for p in c["files"]})

    build_text, build_ok = build_traceability()
    ledger_verdict, ledger_out = ledger_check()

    out: list[str] = []
    out.append("## 7. 证据附录")
    out.append("")
    out.append(f"> 由 `tools/report_build.py --since {since} --until {until}` 自动生成，勿手改。")
    out.append("")
    out.append("### 7.1 范围与状态")
    out.append("")
    out.append(f"- 分支 `{branch}`，HEAD `{head}`，区间 `{since}..{until}`")
    out.append(f"- 提交 {len(commits)} 笔，{total_files} 个文件，+{total_add}/−{total_del}")
    out.append(f"- 工作区：{'干净' if not dirty else f'**{len(dirty)} 处未提交改动**'}")
    out.append(f"- 构建对齐：{build_text}")
    out.append(f"- 台账校验：**{ledger_verdict}**")
    out.append("")
    if ledger_out:
        out.append("```text")
        out.extend(ledger_out.splitlines())
        out.append("```")
        out.append("")

    out.append("### 7.2 提交明细")
    out.append("")
    out.append("| 时间 | 提交 | Agent | Ledger | 文件 | +/− | 说明 |")
    out.append("| :--- | :--- | :--- | :--- | ---: | :--- | :--- |")
    for c in commits:
        out.append(
            f"| {c['date']} | `{c['sha']}` | {c['agent'] or '—'} | {c['ledger'] or '—'} | "
            f"{len(c['files'])} | +{c['added']}/−{c['deleted']} | {c['subject'][:60]} |"
        )
    out.append("")

    out.append("### 7.3 按 Agent 汇总")
    out.append("")
    out.append("| Agent | 提交 | 文件次 | +/− |")
    out.append("| :--- | ---: | ---: | :--- |")
    for name, a in sorted(agents.items(), key=lambda kv: -kv[1]["n"]):
        out.append(f"| {name} | {a['n']} | {a['files']} | +{a['add']}/−{a['del']} |")
    out.append("")

    out.append("### 7.4 按目录汇总")
    out.append("")
    out.append("| 目录 | 文件次 | +/− |")
    out.append("| :--- | ---: | :--- |")
    for name, d in sorted(dirs.items(), key=lambda kv: -kv[1]["n"]):
        out.append(f"| `{name}` | {d['n']} | — |")
    out.append("")

    out.append("### 7.5 跨 Agent 触碰的文件（潜在 C1/C3 冲突）")
    out.append("")
    if conflict_files:
        out.append("| 文件 | 触碰的 Agent |")
        out.append("| :--- | :--- |")
        for path, names in sorted(conflict_files.items(), key=lambda kv: -len(kv[1])):
            out.append(f"| `{path}` | {'、'.join(names)} |")
        out.append("")
        out.append("> 同一文件被两个以上 Agent 改动，不等于冲突，但必须逐条在正文第 5 节判定是 C1（覆盖）还是 C3（契约分歧）。")
    else:
        out.append("区间内没有文件被两个以上 Agent 触碰。")
    out.append("")

    out.append("### 7.6 无署名提交（门禁缺口）")
    out.append("")
    if unsigned:
        for c in unsigned:
            out.append(f"- `{c['sha']}` {c['date']} {c['subject'][:60]}")
        out.append("")
        out.append(f"> 共 {len(unsigned)} 笔缺 `Agent:` trailer，属钩子启用前的历史遗留或绕过提交，报告中不得计入任何 Agent 的业绩。")
    else:
        out.append("区间内所有提交均带 `Agent:` trailer。")
    out.append("")

    out.append("### 7.7 运行端快照")
    out.append("")
    out.append(collab_state(workspace))
    out.append("")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="生成工作汇报证据附录")
    parser.add_argument("--since", required=True, help="基线提交（不含）")
    parser.add_argument("--until", default="HEAD", help="结束提交，默认 HEAD")
    parser.add_argument("--workspace", default=str(DEFAULT_WORKSPACE), help="协作工作区路径")
    parser.add_argument("--out", help="写入文件；配合 --append 追加到已有报告")
    parser.add_argument("--append", action="store_true", help="追加而非覆盖")
    args = parser.parse_args(argv)

    text = render(args.since, args.until, Path(args.workspace))

    if args.out:
        target = Path(args.out)
        if not target.is_absolute():
            target = ROOT / target
        target.parent.mkdir(parents=True, exist_ok=True)
        if args.append and target.exists():
            with target.open("a", encoding="utf-8", newline="\n") as fh:
                fh.write("\n" + text)
        else:
            target.write_text(text, encoding="utf-8", newline="\n")
        print(f"已写入 {target}")
    else:
        sys.stdout.reconfigure(encoding="utf-8")
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())