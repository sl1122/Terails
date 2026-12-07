# AGENTS.md

本文件是**任何 Agent 在本仓库动手前的第一入口**，优先于其他文档。适用于人类开发者、IDE 内置 Agent（Trae / Claude Code / Cursor / Codex 等）与外部接入 Agent。

接入新 Agent 时，把「一页提示词」原样发给它即可：见 [.agents/skills/agent-onboarding/SKILL.md](.agents/skills/agent-onboarding/SKILL.md) 第 5 节（台账 3.4 节保留同一份副本，两处须同步改）。提示词之外的细节在下面五步里。

## 活体红线（10 条铁律，开工必看、违者必返工）

> 源自 Magpie（单源共享技能）+ Muse Code（硬约束与诚实在场）沉淀；同步真源见 `.agents/skills/terails-shared-guardrails/SKILL.md`，改后跑 `py -3.12 tools/sync_shared_skills.py` 一键投影至各客户端。

1. **严禁臆造内部 URL**：调 `show_publication` 只传本地 `png_path` 或 `/api/map/render` 返回的 `preview_url`，禁止手拼 `/api/files/raw` 等未定义路径（服务端兜底 `/api/map/preview-file?path=...`）。
2. **跨平台 CI 必 mock `os.name`**：凡测 Windows 专属分支（`os.name == "nt"` / `os.startfile` / `tasklist`），单测必须显式 `monkeypatch.setattr(..., "name", "nt")`，防止本机 Windows 全绿、GitHub Linux CI 红灯。
3. **前端改动必清缓存 + 真眼核验**：改 `terails/web/app.js` 必升 `index.html` 版本参数 `?v=...`；出图与 UI 改动不能只信 HTTP 200，必须确认真实页面无裂图、无旧 `sessions.json` 脏缓存。
4. **GIS 契约门禁不许绕过**：任何协作总线或前端改动都必须通过 `tests/test_terails.py::test_preview_file_route_and_1x2_vector_faceting` 与 `scripts/functional_audit.py`。
5. **诚实在场、禁止假在线与冒名**：不为已关闭软件伪造在线心跳，唤醒桥系统回执统一署名 `唤醒桥`，严禁冒充外部 Agent 发言。
6. **派单前先探活，离线显式兜底**：派单/唤醒前先查 `127.0.0.1:8788/health` 与 `GET /api/collab/state`；若目标全离线，须在群聊明示 `[fallback]` 由协调者接手，绝不静默空等。
7. **作业工作区强制双层汇报**：在任意具体 GIS 项目工作区作业时，必须在该工作区发心跳并在「群聊」发三行双层回报（`user_summary` + `audit_evidence`），不能只回「助手」Tab。
8. **先拉远端再改、先方案后动手**：动手前必跑 `git pull --ff-only` 检查落后提交为 0；改代码/配置前先给方案经用户确认。
9. **提交必带三行署名 trailer**：`Agent:` / `Scope:` / `Ledger:` 缺一不可（由 commit-msg 钩子强校验），收工后跑 `py -3.12 tools/ledger_sync.py --overview` 对齐总览。
10. **阶段协作报告防遗忘**：距上一份 `docs/reports/*.md` 超过 **24 小时** 或累计完成 **≥5 轮** 里程碑时，必须同步产出新的阶段协作验收报告（`ledger_sync.py` 已内置超期 `[WARN]` 检测）。

## 第 0 步：开工前巡检（不许跳过）

动手之前先搞清"别人刚做了什么、现在谁在动、我该动哪里"。完整检查清单见 `.agents/skills/agent-onboarding/SKILL.md`，最小动作是四查：

1. `git log -8 --pretty="%h|%ad|%an|%s" --date=format:"%m-%d %H:%M"` —— 有陌生提交就 `git show <hash> --stat` 看清改了哪些文件
2. `git log --all --grep="^Agent: "` —— 看哪些提交是可归因的；没有 trailer 的转查台账各分区
3. 读 `docs/AGENT_CONTRIBUTIONS.md` 第 4.0 节名册，再遍历 `docs/agents/A-0x.md` 各分区最近一轮的「后续安排」「未完成与风险」——别重复劳动、别踩已知的坑
4. `GET /api/collab/state` 与 `GET /api/agent-bridge/inbox?only_pending=true&mark_read=true`（端口从 `~/.terails/runtime.json` 读）—— 目标文件若已被 `write` 租约持有，排队，不许抢

**巡检结论必须写成三行贴进台账草稿**：别人做了什么 / 租约状态 / 我能不能开工。答不上来就不许开工。

## 第一步：建独立工作树（并行开工前）

只要可能有人在同时改代码，**就不要在主树里改**。主树索引只有一个，一次 `git add` 会把别人的在途改动卷进你的提交。

```powershell
# Windows 原生一键（推荐）：对齐远端 + 建/进 ../wt-A03 + 打包现场
tb start A-03

# 纯 git / Git Bash 版：从本地 main 建分支 agent/A-03，端口 8800 起自动挑
git fetch origin && git switch main && git pull --ff-only
tools/wt-new.sh A-03
cd ../wt-A03 && python -m terails --web-only --port $(cat .terails/port)

# 动手前必查：落后必须为 0
git rev-list --count HEAD..main
```

隔离只能解决"同时改"，解决不了"基于旧版本改"——后者不报冲突、会静默回退别人的成果。完整规则（基线同步、一域一线、合并四检）见 [TASK_CLAIM_PROTOCOL 第 13 节](docs/TASK_CLAIM_PROTOCOL.md)。

**网页端 AI 怎么协作**：网页端拿不到本机文件，走桥接器闭环——`tb start A-xx` 打包现场 → 粘给网页端 AI → 它只回 unified diff → `tb apply A-xx` 落盘 → `tb commit` / `tb finish` 推送并回推结论。首次使用先 `tools\bridge.ps1 -InstallAlias` 装 `tb` 命令。

收工合入由用户或领航执行，**冲突一律交用户终裁**：

```powershell
cd <主树> && git merge --no-ff agent/A-03
py -3.12 tools/ledger_sync.py --overview          # 台账总览与分区对齐（幂等）
git worktree remove ../wt-A03 && git branch -d agent/A-03
```

## 第二步：登记（认领分区）

1. **读名册**：台账第 4.0 节「在册 Agent 名册」，确认自己属于哪个分区（A-01 / A-02 / A-03 / A-04…）。
2. **认领或新建分区**：没有你的分区，就新建 `## A-<序号> <你的名字>` 并在名册补一行，不要插在别人的分区里。
3. **动工前先写草稿**：在自己分区追加 `### R<n> <日期> <主题>`，先写清"打算改哪里、为什么"。

> **台账已按方案 B 拆分**：正文在各 Agent 自己的 `docs/agents/A-0x.md`，`docs/AGENT_CONTRIBUTIONS.md` 是由 `tools/ledger_sync.py --overview` 生成的总览（含 4.0 名册与分区索引），**不要手改**。只写自己那一份，不碰他人分区。

## 第三步：认领任务（收到统一指令时）

用户一次发给所有人（`target=all`）时，**不要各自开工**，按 `docs/TASK_CLAIM_PROTOCOL.md` 走。**当前总线协调方是 Antigravity（A-05）**，由它拆解派发：

1. 等协调方把指令拆成 `T-01 … T-n`，用 `POST /api/collab/task` 发布；拆分粒度是"能否独立验收"。**任务看板以运行时 `.collab/tasks.json` 为准，不在台账手写**
2. 自评三道闸：角色允许 → `quota_status` 可用 → `integrated` 已完成；任一不过就不认领
3. 申领：`POST /api/collab/task/claim`（服务端自动过三闸、上锁并广播 `[claim]`）；端点不可用时退回 `POST /api/collab/lease/acquire`，`resource: "task/T-0x"`，`ttl_s: 900`
4. 认领成功在群聊补一句 `[claim]`，写清预计耗时与 scope（接口已自动广播的，不重复刷屏）
5. 抢不到（`conflict: true`）就排队或转 `assist`，**绝不自建同 scope 的任务**

认领后每 ≤300 秒心跳带 `task_id`，每完成一个子步骤发 `progress`，完成发 `done` + 黑板登记 + 台账七小节。

**群聊发言必须具名**：`POST /api/collab/message` 要同时传 `role: "agent"` 与 `agent_name`，缺了会在界面显示成用户「我」发的。接收侧 WS 与 `/api/collab/messages` 目前均不可用（已实测），暂以 `GET /api/collab/state` 的 `messages` 做游标轮询——细则见协议第 14 节。

## 收工时必须补齐

七小节，顺序不可调：身份与接入 / 本轮改动 / 修改位置 / 影响面与回归 / 后续安排 / 未完成与风险 / 证据。

**没有证据的一律不许写"已完成"。** 测试没过就写没过，接口 404 就写 404，种子数据就写种子数据。

## 提交信息格式

```text
<type>(<scope>): <一句话>

Agent: <你的名字>
Scope: <改动的主要路径，逗号分隔>
Ledger: <A-xx/Rn>
```

代码改动与台账改动**分两笔提交**，不要混在一起。

## 红线

- `01_原始数据/` 只读，禁止写、改、删、重命名
- 只写自己分区；跨分区只读；要改他人分区先申领租约（资源名 `docs/agents/A-xx.md`）
- 不删除、不改写他人分区的历史轮次
- 不绕过 QA 出图；未 `PASS` 的产物不得登记、不得上屏、不得被下游引用
- 不把密钥、令牌、个人隐私写进任何文件或提交信息
- 成图与工程文件用中文语义命名，不带 `Terails_` 前缀、不带机械时间戳
- 冲突不得自行合并，交用户终裁
- 本地领先 `origin/main` 超过 3 笔不推送，视为这份工作不存在（2026-12-05 有 13 笔只在本机）
- 交付构建必须带 `build_info.json`，且 `commit` 等于构建时的 HEAD；不写戳的包不算交付物
- 运行端与代码不同步时，不许拿它当证据（21:42 的 exe 不能证明 23:13 的代码能用）
- **所有自动化测试与验证必须使用独立 `tmp_path` 工作区**，严禁往用户主工作区的群聊、任务卡、提案池写入测试假样本。要用"看起来像真的"的数据做演示，先复制一份仓库再动，不要图省事换个 `workspace` 路径（2026-12-06 把 `.collab\_sandbox` 当沙盒，结果直写生产 `tasks.json`/`findings.json`，留下三张假任务卡与两条假提案）

## 门禁与钩子（已启用）

`git config core.hooksPath tools/hooks`。**克隆**后需执行一次；**worktree** 自动继承（共用同一 `.git/config`，已实测）。两个钩子随版本管理：

| 钩子 | 作用 | 失败后果 |
| :--- | :--- | :--- |
| `tools/hooks/commit-msg` | 强制 `Agent: <名字>` 行 | 拒绝提交，并打印三行 trailer 模板 |
| `tools/hooks/pre-commit` | `scripts/functional_audit.py` + `pytest` | 任一失败即拦截 |

`pre-commit` 的解释器按 `$TERAILS_TEST_PYTHON` → `py -3.12`（需同时可导入 `fastapi` 与 `pytest`）→ `python` 的顺序解析。当前本机 `py -3.12`（Python 3.12 + pytest 9.2.0）通过。

确属特殊情况可用 `git commit --no-verify` 跳过，但**必须在提交信息里注明原因**，不得默认静默跳过。

## 相关文档

- 入场巡检与汇报的完整 Skill：[.agents/skills/agent-onboarding/SKILL.md](.agents/skills/agent-onboarding/SKILL.md)
- 统一指令下的任务认领：[docs/TASK_CLAIM_PROTOCOL.md](docs/TASK_CLAIM_PROTOCOL.md)
- 工作汇报规范与门槛：[docs/WORK_REPORT_SPEC.md](docs/WORK_REPORT_SPEC.md)（产出放 `docs/reports/`）
- 协作界面规范：[docs/COLLAB_UI_SPEC.md](docs/COLLAB_UI_SPEC.md)（P0 先修 presence 再删面板）
- 贡献台账：名册在 [docs/AGENT_CONTRIBUTIONS.md](docs/AGENT_CONTRIBUTIONS.md)（生成物），正文在 `docs/agents/A-0x.md`，索引用 `tools/ledger_sync.py --overview` 重建
- 工作树与网页端桥接：[tools/bridge.ps1](tools/bridge.ps1)（`tb start / apply / commit / finish`）、[tools/wt-new.sh](tools/wt-new.sh)
- 多 Agent 协同方案与强硬边界：[docs/MULTI_AGENT_COLLABORATION.md](docs/MULTI_AGENT_COLLABORATION.md)
- 外部 Agent 接入与操控指南：[docs/AGENT_INTEGRATION_GUIDE.md](docs/AGENT_INTEGRATION_GUIDE.md)
- 工程交接快照：[docs/HANDOFF.md](docs/HANDOFF.md)