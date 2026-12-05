#!/usr/bin/env python3
"""台账同步与校验：docs/AGENT_CONTRIBUTIONS.md -> .agents/ledger/contributions.jsonl

做三件事（对应台账第 6.2 节）：

1. 解析 `## A-xx` 分区与 `### R<n>` 轮次，导出机器可读的 JSONL 影子层；
2. 校验轮次编号是否从 R1 连续、每个轮次的六小节是否齐全（身份与接入在分区级），
   缺项即非零退出；
3. 用 `git log` 反查双向对账：台账里的轮次是否有对应 `Ledger:` trailer，
   提交里的 `Ledger:` 引用是否指向真实存在的轮次。

只读台账与 git 历史，只写 JSONL 输出文件，不改台账本身。

用法：
    py -3.12 tools/ledger_sync.py            # 导出 + 打印校验摘要（有 error 即 exit 1）
    py -3.12 tools/ledger_sync.py --check    # 只校验，不写文件
    py -3.12 tools/ledger_sync.py --json     # 以 JSON 输出校验结果（供程序消费）
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Iterable

LEDGER_REL = "docs/AGENT_CONTRIBUTIONS.md"
JSONL_REL = ".agents/ledger/contributions.jsonl"

# 七小节顺序（台账 3.1 节，顺序不可调）
IDENTITY_LABEL = "身份与接入"
ROUND_LABELS = ("本轮改动", "修改位置", "影响面与回归", "后续安排", "未完成与风险", "证据")
ALL_LABELS = (IDENTITY_LABEL,) + ROUND_LABELS

PART_BODY_RE = re.compile(r"^(A-\d{2})\s+(.+?)\s*$")
HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*$")
ROUND_RE = re.compile(
    r"^(R\d+)(?:[-－]修正)?\s*(?:[（(]?(\d{4}-\d{2}-\d{2})[)）]?)?\s*(.*?)\s*$"
)
AMEND_RE = re.compile(r"^(R\d+)[-－]修正")
LABEL_RE = re.compile(r"^\*\*([^*]{1,16})\*\*\s*[：:]?\s*(.*)$")


# ---------------------------------------------------------------- 解析


def _is_fence(line: str) -> bool:
    stripped = line.lstrip()
    return stripped.startswith("```") or stripped.startswith("~~~")


def parse_ledger(text: str) -> dict[str, Any]:
    """把台账 Markdown 解析为分区 / 轮次结构，跳过代码块内的模板片段。

    分区标题兼容 `## A-xx` 与 `### A-xx` 两种写法（本仓库实际用三级），
    轮次标题取比分区标题更深一级，通常为 `#### R<n>`。
    """
    partitions: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    current_round: dict[str, Any] | None = None
    part_level = 2
    fence = False

    for lineno, raw in enumerate(text.splitlines(), start=1):
        if _is_fence(raw):
            fence = not fence
            continue
        if fence:
            continue

        heading = HEADING_RE.match(raw)
        if heading:
            level = len(heading.group(1))
            title = heading.group(2)

            part = PART_BODY_RE.match(title)
            if part:
                current = {
                    "partition": part.group(1),
                    "agent": part.group(2).strip(),
                    "line": lineno,
                    "labels": {},
                    "rounds": [],
                }
                partitions.append(current)
                current_round = None
                part_level = level
                continue

            if current is not None and level <= part_level:
                # 同级或更高级的非分区标题（如「### 模板」「## 5. 后续安排」）退出分区
                current = None
                current_round = None
                continue

            rnd = ROUND_RE.match(title)
            if current is not None and level > part_level and rnd:
                current_round = {
                    "round": rnd.group(1),
                    "date": rnd.group(2) or "",
                    "title": rnd.group(3).strip(),
                    "line": lineno,
                    "labels": {},
                    "amendment": bool(AMEND_RE.match(title)),
                }
                current["rounds"].append(current_round)
            continue

        if current is None:
            continue

        label = LABEL_RE.match(raw)
        if label:
            target = current_round if current_round is not None else current
            if target is not None:
                name = label.group(1).strip()
                if name in ALL_LABELS and name not in target["labels"]:
                    target["labels"][name] = label.group(2).strip()

    for p in partitions:
        p["has_identity"] = IDENTITY_LABEL in p["labels"]
        # 分区级若出现「本轮改动」之类轮次小节（写在首个 ### R 之前），并入其后的第一轮，
        # 避免把"标签位置错放"误报成"轮次缺小节"；标签本身仍保留在分区级备查。
        orphan = [lab for lab in ROUND_LABELS if lab in p["labels"]]
        if orphan and p["rounds"]:
            first = p["rounds"][0]
            for lab in orphan:
                if lab not in first["labels"]:
                    first["labels"][lab] = p["labels"][lab]
            first["inherited"] = orphan
        for r in p["rounds"]:
            r["ref"] = f"{p['partition']}/{r['round']}" + ("-修正" if r.get("amendment") else "")
            r["missing"] = (
                [] if r.get("amendment") else [lab for lab in ROUND_LABELS if lab not in r["labels"]]
            )
    return {"partitions": partitions}


# ---------------------------------------------------------------- git 反查


def read_trailers(root: Path) -> list[dict[str, str]]:
    """读取 git 历史里的 Agent: / Scope: / Ledger: trailer。"""
    try:
        proc = subprocess.run(
            ["git", "log", "--pretty=%H%x1f%an%x1f%s%x1f%B%x1e"],
            cwd=str(root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except OSError:
        return []
    if proc.returncode != 0:
        return []

    out: list[dict[str, str]] = []
    for chunk in proc.stdout.split("\x1e"):
        chunk = chunk.strip("\n")
        if not chunk:
            continue
        parts = chunk.split("\x1f")
        if len(parts) < 4:
            continue
        commit, author, subject, body = parts[0].strip(), parts[1], parts[2], parts[3]
        agent = ledger = scope = ""
        for line in body.splitlines():
            stripped = line.strip()
            if stripped.startswith("Agent:") and not agent:
                agent = stripped[len("Agent:") :].strip()
            elif stripped.startswith("Scope:") and not scope:
                scope = stripped[len("Scope:") :].strip()
            elif stripped.startswith("Ledger:") and not ledger:
                ledger = stripped[len("Ledger:") :].strip()
        out.append(
            {
                "commit": commit[:7],
                "author": author,
                "subject": subject,
                "agent": agent,
                "scope": scope,
                "ledger": ledger,
            }
        )
    return out


LEDGER_REF_RE = re.compile(r"^(A-\d{2})/(R\d+)\b")


# ---------------------------------------------------------------- 校验


def validate(parsed: dict[str, Any], trailers: Iterable[dict[str, str]]) -> dict[str, Any]:
    errors: list[str] = []
    warns: list[str] = []
    partitions = parsed["partitions"]

    seen: set[str] = set()
    for p in partitions:
        pid = p["partition"]
        if pid in seen:
            errors.append(f"{pid} 分区重复出现（第 {p['line']} 行）")
        seen.add(pid)
        if not p["has_identity"]:
            errors.append(f"{pid} 分区缺「{IDENTITY_LABEL}」")
        if not p["rounds"]:
            warns.append(f"{pid} 分区没有任何 R 轮次")

        numbers = []
        for r in p["rounds"]:
            if r.get("amendment"):
                continue  # 「R<n>-修正」是补记，不参与编号连续性
            m = re.match(r"^R(\d+)$", r["round"])
            if not m:
                errors.append(f"{pid}/{r['round']} 轮次编号非法")
                continue
            numbers.append(int(m.group(1)))
            if r["missing"]:
                errors.append(f"{pid}/{r['round']} 缺小节：" + "、".join(r["missing"]))
            if not r["date"]:
                warns.append(f"{pid}/{r['round']} 缺日期")
            if not r["title"]:
                warns.append(f"{pid}/{r['round']} 缺主题")

        if numbers:
            for expected, actual in enumerate(numbers, start=1):
                if expected > len(numbers):
                    break
                if actual != expected:
                    errors.append(
                        f"{pid} 轮次编号不连续：第 {expected} 个是 R{actual}（应为 R{expected}）"
                    )
                    break
            if len(set(numbers)) != len(numbers):
                errors.append(f"{pid} 轮次编号有重复")

    declared = {
        r["ref"]: r for p in partitions for r in p["rounds"] if not r.get("amendment")
    }
    referenced: dict[str, list[str]] = {}
    for t in trailers:
        ref = t.get("ledger", "")
        m = LEDGER_REF_RE.match(ref)
        if not m:
            continue
        key = f"{m.group(1)}/{m.group(2)}"
        referenced.setdefault(key, []).append(t["commit"])

    for key, commits in referenced.items():
        if key not in declared:
            errors.append(f"提交 {'/'.join(commits)} 的 Ledger: {key} 在台账中不存在（悬空引用）")

    for ref in declared:
        if ref not in referenced:
            warns.append(f"{ref} 尚无带 Ledger: trailer 的提交可反查")

    return {
        "errors": errors,
        "warns": warns,
        "rounds": len(declared),
        "partitions": len(partitions),
        "trailered_commits": sum(1 for t in trailers if t.get("ledger")),
        "referenced_rounds": len(referenced),
    }


# ---------------------------------------------------------------- 输出


def export_jsonl(parsed: dict[str, Any], path: Path) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = []
    for p in parsed["partitions"]:
        for r in p["rounds"]:
            lines.append(
                json.dumps(
                    {
                        "partition": p["partition"],
                        "agent": p["agent"],
                        "round": r["round"],
                        "date": r["date"],
                        "title": r["title"],
                        "ref": r["ref"],
                        "amendment": bool(r.get("amendment")),
                        "sections": [lab for lab in ROUND_LABELS if lab in r["labels"]],
                        "missing": r["missing"],
                        "complete": not r["missing"],
                        "ledger_line": r["line"],
                    },
                    ensure_ascii=False,
                )
            )
    path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8", newline="\n")
    return len(lines)


def split_ledger(text: str) -> dict[str, Any]:
    """方案 B：把单文件台账按 `### A-xx` 切成「每 Agent 一文件」。

    返回 {
      "head": 第 1~8 节（契约、方案对比、名册…，保持原文）,
      "partitions": [{"id","agent","body"}...],
      "tail": 模板段与变更记录（不属于任何分区）,
    }
    不写盘；落盘与否由调用方决定，便于先 dry-run 再切换。
    """
    chunks = re.split(r"(?m)^(?=###\s+A-\d{2}\s)", text)
    head = chunks[0]
    items = chunks[1:]

    tail = ""
    if items:
        m = re.search(r"(?m)^---[ \t]*\n+(?=###\s+模板)", items[-1])
        if m:
            tail = items[-1][m.start():]
            items[-1] = items[-1][: m.start()]

    partitions = []
    for chunk in items:
        first = chunk.splitlines()[0] if chunk.strip() else ""
        m = re.match(r"^#{2,4}\s+(A-\d{2})\s+(.+?)\s*$", first)
        if not m:
            continue
        partitions.append({"id": m.group(1), "agent": m.group(2).strip(), "body": chunk})
    return {"head": head, "partitions": partitions, "tail": tail}


def build_overview(split: dict[str, Any]) -> str:
    """由分区文件生成总览：头部契约原文 + 分区索引表 + 尾部模板。"""
    rows = ["| 分区 | Agent | 文件 | 轮次 |", "| :--- | :--- | :--- | :--- |"]
    for p in split["partitions"]:
        rounds = len(re.findall(r"(?m)^#{3,5}\s+R\d+", p["body"]))
        rows.append(f"| {p['id']} | {p['agent']} | [`docs/agents/{p['id']}.md`](agents/{p['id']}.md) | {rounds} |")
    index = (
        "> 本文件由 `tools/ledger_sync.py --split` 生成，**请勿手改**；"
        "各分区的正文在 `docs/agents/A-0x.md`，各自独立提交，不再共用一个文件。\n\n"
        "## 分区索引\n\n" + "\n".join(rows) + "\n"
    )
    head = split["head"].rstrip()
    head = re.sub(
        r"(?m)^> 形态：.*$",
        "> 形态：每 Agent 一文件（`docs/agents/A-0x.md`），本总览由脚本生成",
        head,
    )
    return f"{head}\n\n{index}\n{split['tail']}".rstrip() + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="台账导出与校验")
    ap.add_argument("--check", action="store_true", help="只校验，不写 JSONL")
    ap.add_argument("--json", action="store_true", help="以 JSON 输出校验结果")
    ap.add_argument("--root", default="", help="仓库根目录，默认按脚本位置推断")
    ap.add_argument("--split", action="store_true", help="方案 B：切分为 docs/agents/A-0x.md（默认只预演）")
    ap.add_argument("--write", action="store_true", help="与 --split 连用才真正落盘")
    args = ap.parse_args(argv)

    # 任何模式下一旦出现 error 即非零退出，便于接入 CI 与 pre-commit

    root = Path(args.root).resolve() if args.root else Path(__file__).resolve().parent.parent
    ledger_path = root / LEDGER_REL
    if not ledger_path.exists():
        print(f"[ERR] 找不到台账：{ledger_path}", file=sys.stderr)
        return 2

    text = ledger_path.read_text(encoding="utf-8")

    if args.split:
        split = split_ledger(text)
        targets = root / "docs" / "agents"
        print(f"分区：{len(split['partitions'])}")
        for p in split["partitions"]:
            body = p["body"]
            rounds = len(re.findall(r"(?m)^#{3,5}\s+R\d+", body))
            print(f"  {p['id']} <- {p['agent']}  {len(body.splitlines())} 行 / {rounds} 轮  -> docs/agents/{p['id']}.md")
        print(f"head {len(split['head'].splitlines())} 行 / tail {len(split['tail'].splitlines())} 行")
        if not args.write:
            print("（预演，未落盘；确认后加 --write）")
            return 0
        targets.mkdir(parents=True, exist_ok=True)
        for p in split["partitions"]:
            (targets / f"{p['id']}.md").write_text(p["body"].rstrip() + "\n", encoding="utf-8", newline="\n")
        overview = build_overview(split)
        (root / LEDGER_REL).write_text(overview, encoding="utf-8", newline="\n")
        print(f"已写入 docs/agents/（{len(split['partitions'])} 个分区）与总览 {LEDGER_REL}")
        return 0

    parsed = parse_ledger(text)
    trailers = read_trailers(root)
    result = validate(parsed, trailers)

    written = 0
    if not args.check:
        written = export_jsonl(parsed, root / JSONL_REL)

    if args.json:
        payload = dict(result, exported=written, jsonl=JSONL_REL if written else "")
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 1 if result["errors"] else 0

    print(f"台账：{LEDGER_REL}")
    print(f"分区：{result['partitions']}  轮次：{result['rounds']}  带 Ledger: 的提交：{result['trailered_commits']}")
    if written:
        print(f"导出：{JSONL_REL}（{written} 行）")
    for msg in result["errors"]:
        print(f"[ERR]  {msg}")
    for msg in result["warns"]:
        print(f"[WARN] {msg}")
    verdict = "FAIL" if result["errors"] else "OK"
    print(f"校验：{len(result['errors'])} error / {len(result['warns'])} warn -> {verdict}")
    return 1 if result["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
