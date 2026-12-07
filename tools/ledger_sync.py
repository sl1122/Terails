#!/usr/bin/env python3
"""台账同步与校验：docs/AGENT_CONTRIBUTIONS.md -> .agents/ledger/contributions.jsonl

做三件事（对应台账第 6.2 节）：

1. 解析 `## A-xx` 分区与 `### R<n>` 轮次，导出机器可读的 JSONL 影子层；
2. 校验轮次编号是否从 R1 连续、每个轮次的六小节是否齐全（身份与接入在分区级），
   缺项即非零退出；
3. 用 `git log` 反查双向对账：台账里的轮次是否有对应 `Ledger:` trailer，
   提交里的 `Ledger:` 引用是否指向真实存在的轮次。

只读台账与 git 历史，只写 JSONL 输出文件，不改台账本身（`--split --write` 与
`--overview` 例外：这两个动作用来切换/维护方案 B 的「每 Agent 一文件」布局）。

布局自适应：`docs/agents/A-0x.md` 存在时按分区文件解析（`line` 为分区文件内行号），
否则按单文件总览解析。方案 B 迁移后总览 `docs/AGENT_CONTRIBUTIONS.md` 只剩契约
头部 + 分区索引 + 模板尾部，由 `--overview` 依据分区文件重建，请勿手改。

用法：
    py -3.12 tools/ledger_sync.py            # 导出 + 打印校验摘要（有 error 即 exit 1）
    py -3.12 tools/ledger_sync.py --check    # 只校验，不写文件
    py -3.12 tools/ledger_sync.py --json     # 以 JSON 输出校验结果（供程序消费）
    py -3.12 tools/ledger_sync.py --split    # 方案 B 预演：打印切分结果，不落盘
    py -3.12 tools/ledger_sync.py --split --write   # 首次迁移：写分区文件 + 生成总览
    py -3.12 tools/ledger_sync.py --overview # 已迁移后改过分区文件：重建总览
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
AGENTS_DIR_REL = "docs/agents"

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


# ---------------------------------------------------------------- 方案 B：分区文件布局


PART_FILE_RE = re.compile(r"^(A-\d{2})\.md$")


def partition_files(root: Path) -> list[Path]:
    """已迁移的分区文件 `docs/agents/A-0x.md`，按分区号升序。"""
    directory = root / AGENTS_DIR_REL
    if not directory.is_dir():
        return []
    found = [p for p in directory.iterdir() if p.is_file() and PART_FILE_RE.match(p.name)]
    return sorted(found, key=lambda p: p.name)


def is_split(root: Path) -> bool:
    """台账是否已按方案 B 迁移（存在任一 `docs/agents/A-0x.md`）。"""
    return bool(partition_files(root))


def parse_partitions_dir(root: Path) -> dict[str, Any]:
    """按分区文件逐个解析，返回与 `parse_ledger` 同构的结构。

    与单文件解析的差别只有两处：`line` 是**分区文件内**的行号（不再是总览行号），
    并额外带 `file` 标明来源文件，便于校验信息定位到具体文件。
    """
    partitions: list[dict[str, Any]] = []
    for path in partition_files(root):
        parsed = parse_ledger(path.read_text(encoding="utf-8"))
        for part in parsed["partitions"]:
            part["file"] = f"{AGENTS_DIR_REL}/{path.name}"
            partitions.append(part)
    return {"partitions": partitions}


def load_parsed(root: Path) -> dict[str, Any]:
    """按当前布局自动选择解析来源：已迁移读分区文件，未迁移读单文件总览。"""
    if is_split(root):
        return parse_partitions_dir(root)
    return parse_ledger((root / LEDGER_REL).read_text(encoding="utf-8"))


INDEX_ROW_RE = re.compile(
    r"^\|\s*(A-\d{2})\s*\|[^|]*\|\s*\[`docs/agents/(A-\d{2})\.md`\]\(agents/A-\d{2}\.md\)\s*\|\s*(\d+)\s*\|"
)


def overview_index_rounds(root: Path) -> dict[str, int]:
    """读总览索引表：分区 -> 索引里声明的轮次数。"""
    path = root / LEDGER_REL
    if not path.exists():
        return {}
    out: dict[str, int] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        m = INDEX_ROW_RE.match(line.strip())
        if m:
            out[m.group(1)] = int(m.group(3))
    return out


def check_overview_sync(root: Path, parsed: dict[str, Any]) -> list[str]:
    """总览是生成物：索引表的轮次数必须与分区文件实际轮次一致，否则视为漂移。

    典型场景：在 `docs/agents/A-04.md` 里补了一轮却忘记跑 `--overview`。
    """
    if not is_split(root):
        return []
    indexed = overview_index_rounds(root)
    if not indexed:
        return [f"{LEDGER_REL} 缺少分区索引表（应由 --overview 生成，勿手改）"]
    actual = {p["partition"]: len(p["rounds"]) for p in parsed["partitions"]}
    errors: list[str] = []
    for pid in sorted(set(indexed) | set(actual)):
        want = actual.get(pid)
        got = indexed.get(pid)
        if want is None:
            errors.append(f"总览索引含 {pid}，但 {AGENTS_DIR_REL}/ 下无对应文件")
        elif got is None:
            errors.append(f"{AGENTS_DIR_REL}/{pid}.md 未出现在总览索引表中（跑 --overview）")
        elif want != got:
            errors.append(
                f"{pid} 实际 {want} 轮，总览索引写 {got} 轮（跑 --overview 重建）"
            )
    return errors


def build_overview_from_parts(root: Path) -> str:
    """以分区文件为准重建总览：保留契约头部与模板尾部，重算索引表（幂等）。"""
    overview_path = root / LEDGER_REL
    text = overview_path.read_text(encoding="utf-8") if overview_path.exists() else ""

    head = text.split("## 分区索引")[0]
    # 去掉上一轮生成注记，否则每重建一次就多叠一行
    head = re.sub(r"(?m)^> 本文件由 .*$\n?", "", head)
    head = re.sub(r"\n{3,}", "\n\n", head).rstrip()

    tail = ""
    match = re.search(r"(?m)^---[ \t]*\n+(?=###\s+模板)", text)
    if match:
        tail = text[match.start() :]

    parts: list[dict[str, Any]] = []
    for path in partition_files(root):
        body = path.read_text(encoding="utf-8")
        parsed = parse_ledger(body)
        agent = parsed["partitions"][0]["agent"] if parsed["partitions"] else path.stem
        parts.append({"id": path.stem, "agent": agent, "body": body})

    return build_overview({"head": head, "partitions": parts, "tail": tail})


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
            where = f"{p['file']}:{p['line']}" if p.get("file") else f"第 {p['line']} 行"
            errors.append(f"{pid} 分区重复出现（{where}）")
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
    ap.add_argument("--overview", action="store_true", help="以分区文件为准重建总览（幂等）")
    ap.add_argument("--force", action="store_true", help="已迁移仍强制重新切分")
    args = ap.parse_args(argv)

    # 任何模式下一旦出现 error 即非零退出，便于接入 CI 与 pre-commit

    root = Path(args.root).resolve() if args.root else Path(__file__).resolve().parent.parent
    ledger_path = root / LEDGER_REL
    if not ledger_path.exists():
        print(f"[ERR] 找不到台账：{ledger_path}", file=sys.stderr)
        return 2

    text = ledger_path.read_text(encoding="utf-8")

    if args.overview:
        if not is_split(root):
            print(
                f"[ERR] {AGENTS_DIR_REL}/ 下没有 A-0x.md，无法重建总览；请先执行 --split --write",
                file=sys.stderr,
            )
            return 2
        parts = parse_partitions_dir(root)["partitions"]
        for p in parts:
            print(f"  {p['partition']} <- {p['agent']}  {len(p['rounds'])} 轮  -> {p['file']}")
        ledger_path.write_text(build_overview_from_parts(root), encoding="utf-8", newline="\n")
        print(f"已重建总览 {LEDGER_REL}（{len(parts)} 个分区）")
        return 0

    if args.split:
        if is_split(root) and not args.force:
            print(
                f"[ERR] 已存在 {len(partition_files(root))} 个分区文件，拒绝重复切分（会丢内容）。",
                file=sys.stderr,
            )
            print("      重建总览请用 --overview；确需从总览重切请加 --force。", file=sys.stderr)
            return 2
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

    parsed = load_parsed(root)
    trailers = read_trailers(root)
    result = validate(parsed, trailers)
    result["errors"].extend(check_overview_sync(root, parsed))

    # 阶段协作报告防遗忘检测：距最新 docs/reports/*.md 超过 24 小时发出 WARN
    reports_dir = root / "docs" / "reports"
    if reports_dir.is_dir():
        rep_files = sorted(reports_dir.glob("*.md"), key=lambda p: p.stat().st_mtime, reverse=True)
        if not rep_files:
            result["warns"].append("docs/reports/ 下尚无阶段协作验收报告，建议及时归档。")
        else:
            import time as _time
            age_h = (_time.time() - rep_files[0].stat().st_mtime) / 3600.0
            if age_h > 24.0:
                result["warns"].append(
                    f"阶段协作报告已 {age_h:.1f} 小时未更新（最新：{rep_files[0].name}），建议补写阶段验收报告。"
                )

    written = 0
    if not args.check:
        written = export_jsonl(parsed, root / JSONL_REL)

    if args.json:
        payload = dict(result, exported=written, jsonl=JSONL_REL if written else "")
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 1 if result["errors"] else 0

    layout = f"方案 B（{len(partition_files(root))} 个分区文件，{AGENTS_DIR_REL}/）" if is_split(root) else "单文件"
    print(f"台账：{LEDGER_REL}  [{layout}]")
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
