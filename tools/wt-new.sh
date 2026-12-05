#!/usr/bin/env bash
# tools/wt-new.sh —— 为一个 Agent 建独立工作树，消灭"共用工作区互相卡提交"
#
# 用法：
#   tools/wt-new.sh A-04            # 建 ../wt-A04，分支 agent/A-04，端口从 8800 起自动挑
#   tools/wt-new.sh A-04 8810       # 指定端口起点
#
# 它解决什么：git 文件层面的物理冲突。各 Agent 在自己的工作树里 add/commit，
# 索引与 HEAD 互不可见，"把别人的在途改动卷进我的提交"从机制上消失。
#
# 它不解决什么（必须知道，否则会误以为万事大吉）：
#   1) 01_原始数据/ 与 04_成果数据/ 下的 shapefile、tif 是二进制且常被多 Agent 读写，
#      worktree 隔离不了磁盘上的同一份文件——这部分仍要靠 lease + 显式路径约定。
#   2) ~/.terails/runtime.json 是全局单例，多个 worktree 启动会互相覆盖端口记录。
#      本脚本只在工作树内写 .terails/port 作为约定，尚未改服务端读取逻辑（见 TODO）。
#   3) PyInstaller 的 dist 把 terails/web/ 打进 _internal，改一行前端也得重新打包；
#      worktree 里建议用 `python -m terails --web-only` 跑源码，别打 dist。
#
# 退出码：0 成功；1 参数/环境错误；2 端口或目录冲突。

set -euo pipefail

AGENT="${1:-}"
BASE_PORT="${2:-8800}"
if [ -z "$AGENT" ]; then
  echo "用法: tools/wt-new.sh <A-xx> [base-port]" >&2
  exit 1
fi

REPO="$(git rev-parse --show-toplevel)"
ROOT="$(dirname "$REPO")"
DIR="$ROOT/wt-$AGENT"
BRANCH="agent/$AGENT"
BASE_REF="${WT_BASE_REF:-main}"

if [ -e "$DIR" ]; then
  echo "目录已存在：$DIR" >&2
  exit 2
fi

if git -C "$REPO" show-ref --verify --quiet "refs/heads/$BRANCH"; then
  echo "分支已存在：$BRANCH（先合并或删除：git branch -D $BRANCH）" >&2
  exit 2
fi

# 端口探测：/api/health 只要能连上就视为占用，避免撞到别人的实例
port="$BASE_PORT"
while [ "$port" -le $((BASE_PORT + 20)) ]; do
  if ! curl -s -m 1 -o /dev/null "http://127.0.0.1:$port/api/health" 2>/dev/null; then
    break
  fi
  port=$((port + 1))
done
if [ "$port" -gt $((BASE_PORT + 20)) ]; then
  echo "端口 $BASE_PORT-$((BASE_PORT + 20)) 已占满" >&2
  exit 2
fi

git -C "$REPO" worktree add "$DIR" -b "$BRANCH" "$BASE_REF"

# 工作树内记端口与所属分区，供启动脚本与台账引用
mkdir -p "$DIR/.terails"
printf '%s\n' "$port" > "$DIR/.terails/port"
printf '%s\n' "$AGENT" > "$DIR/.terails/agent"

cat <<EOF

已建工作树
  目录：$DIR
  分支：$BRANCH（基于 $BASE_REF）
  端口：$port

在该树里开工：
  cd "$DIR"
  python -m terails --web-only --port $port # 跑源码，别打 dist
  # core.hooksPath 随共享的 .git/config 继承，无需重配（已实测 pre-commit 生效）

收工合入（冲突一律交用户终裁，不自行合并）：
  cd "$REPO" && git merge --no-ff $BRANCH

清理：
  git worktree remove "$DIR" && git branch -d $BRANCH
EOF
