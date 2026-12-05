#!/usr/bin/env python3
"""打包前写入构建戳 build_info.json。

为什么要它：`dist/Terails/Terails.exe` 的文件时间戳只能说明"什么时候写出来的"，
不能说明"由哪个 commit 写出来的"。2026-12-05 那只看似正常的构建，实际比源码提交早了
54 秒，靠时间戳比对是会判错的。改用显式戳，`/api/health` 直接回 sha，可机器校验。

用法：
    py -3.12 tools/stamp_build.py            # 写到仓库根 build_info.json
    py -3.12 tools/stamp_build.py --dist     # 同时写一份到 dist/Terails/（打包后补戳）
    py -3.12 tools/stamp_build.py --check    # 只比对：当前 HEAD 与已打的戳是否一致

打包流程：stamp_build.py -> pyinstaller Terails.spec（spec 已把 build_info.json 打进去）
注意：`*.spec` 在 .gitignore 里，spec 的改动不入库；所以另留一条兜底——
打包完成后跑 `--dist`，让 build_info.json 与 exe 同目录，运行时同样能读到。
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "build_info.json"


def git(*args: str) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return proc.stdout.strip() if proc.returncode == 0 else ""


def current_stamp() -> dict:
    dirty_lines = [l for l in git("status", "--porcelain").splitlines() if l.strip()]
    return {
        "commit": git("rev-parse", "--short", "HEAD") or "unknown",
        "branch": git("rev-parse", "--abbrev-ref", "HEAD") or "unknown",
        "dirty": bool(dirty_lines),
        "dirty_files": len(dirty_lines),
        "built_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "stamped_by": "tools/stamp_build.py",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="写入或校验构建戳")
    parser.add_argument("--check", action="store_true", help="只比对现有戳与 HEAD")
    parser.add_argument("--dist", action="store_true", help="额外写一份到 dist/Terails/")
    parser.add_argument("--out", default=str(OUT), help="输出路径，默认仓库根 build_info.json")
    args = parser.parse_args(argv)

    if args.check:
        target = Path(args.out)
        if not target.exists():
            print(f"没有构建戳：{target}")
            return 2
        stamp = json.loads(target.read_text(encoding="utf-8"))
        head = git("rev-parse", "--short", "HEAD")
        same = stamp.get("commit") == head
        print(
            f"戳 commit={stamp.get('commit')} / HEAD={head} -> "
            f"{'一致' if same else '不一致，需重新构建'}"
            f"；构建于 {stamp.get('built_at')}，dirty={stamp.get('dirty')}"
        )
        return 0 if same else 1

    stamp = current_stamp()
    target = Path(args.out)
    target.write_text(json.dumps(stamp, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"已写入 {target}：commit={stamp['commit']} dirty={stamp['dirty']} ({stamp['dirty_files']} 个改动)")
    if args.dist:
        dist_dir = ROOT / "dist" / "Terails"
        if not dist_dir.is_dir():
            print(f"跳过 dist 副本：{dist_dir} 不存在（尚未打包）")
            return 1
        copy = dist_dir / "build_info.json"
        copy.write_text(json.dumps(stamp, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"已写入 {copy}")
    return 0


if __name__ == "__main__":
    sys.exit(main())