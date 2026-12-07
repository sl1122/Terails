# -*- coding: utf-8 -*-
"""Magpie 风格共享技能单源投影工具（Write Once, Project Everywhere）。

将仓库 `.agents/skills/` 下的共享技能同步到本机已存在的各 Agent 客户端全局技能目录，
确保 Antigravity / Codex / Claude Code / Trae / Cursor 始终读取同一份最新规矩，消除上下文漂移。

用法：
    py -3.12 tools/sync_shared_skills.py           # 执行同步
    py -3.12 tools/sync_shared_skills.py --dry-run # 仅预览同步目标
"""
from __future__ import annotations

import argparse
import shutil
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_SKILLS_DIR = REPO_ROOT / ".agents" / "skills"

# 常见本机 Agent 客户端全局技能目录（仅向父目录已存在的客户端投影，不凭空创建陌生目录）
CLIENT_SKILL_ROOTS = [
    ("Antigravity", Path.home() / ".gemini" / "config" / "skills"),
    ("Codex", Path.home() / ".codex" / "skills"),
    ("ClaudeCode", Path.home() / ".claude" / "skills"),
    ("Trae", Path.home() / ".trae" / "skills"),
    ("Cursor", Path.home() / ".cursor" / "skills"),
]


def sync_skills(dry_run: bool = False) -> list[tuple[str, str, str]]:
    if not SRC_SKILLS_DIR.is_dir():
        raise FileNotFoundError(f"未找到源技能目录: {SRC_SKILLS_DIR}")

    skills = [p for p in sorted(SRC_SKILLS_DIR.iterdir()) if p.is_dir() and (p / "SKILL.md").is_file()]
    actions: list[tuple[str, str, str]] = []

    for client_name, target_root in CLIENT_SKILL_ROOTS:
        # 仅当客户端根配置目录已存在时才同步
        if not target_root.parent.exists():
            continue
        for sk in skills:
            dst_dir = target_root / sk.name
            actions.append((client_name, sk.name, str(dst_dir)))
            if not dry_run:
                dst_dir.mkdir(parents=True, exist_ok=True)
                shutil.copy2(sk / "SKILL.md", dst_dir / "SKILL.md")
    return actions


def main() -> int:
    ap = argparse.ArgumentParser(description="将仓库共享技能一键投影至本机多 Agent 客户端")
    ap.add_argument("--dry-run", action="store_true", help="仅预览将同步的技能与目标路径")
    args = ap.parse_args()

    actions = sync_skills(dry_run=args.dry_run)
    tag = "[DRY-RUN]" if args.dry_run else "[SYNCED]"
    for client_name, skill_name, dst in actions:
        print(f"{tag} {client_name:12s} <- {skill_name} -> {dst}")
    print(f"共处理 {len(actions)} 条共享技能投影。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
