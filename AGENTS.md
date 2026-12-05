# AGENTS.md

本文件是**任何 Agent 在本仓库动手前的第一入口**，优先于其他文档。适用于人类开发者、IDE 内置 Agent（Trae / Claude Code / Cursor / Codex 等）与外部接入 Agent。

## 第 0 步：开工前巡检（不许跳过）

动手之前先搞清"别人刚做了什么、现在谁在动、我该动哪里"。完整检查清单见 `.agents/skills/agent-onboarding/SKILL.md`，最小动作是四查：

1. `git log -8 --pretty="%h|%ad|%an|%s" --date=format:"%m-%d %H:%M"` —— 有陌生提交就 `git show <hash> --stat` 看清改了哪些文件
2. `git log --all --grep="^Agent: "` —— 看哪些提交是可归因的；没有 trailer 的转查台账各分区
3. 读 `docs/AGENT_CONTRIBUTIONS.md` 第 4.0 节名册 + 各分区最近一轮的「后续安排」「未完成与风险」——别重复劳动、别踩已知的坑
4. `GET /api/collab/state` 与 `GET /api/agent-bridge/inbox?only_pending=true&mark_read=true`（端口从 `~/.terails/runtime.json` 读）—— 目标文件若已被 `write` 租约持有，排队，不许抢

**巡检结论必须写成三行贴进台账草稿**：别人做了什么 / 租约状态 / 我能不能开工。答不上来就不许开工。

## 第二步：登记（认领分区）

1. **读名册**：`docs/AGENT_CONTRIBUTIONS.md` 第 4.0 节「在册 Agent 名册」，确认自己属于哪个分区（A-01 / A-02 / A-03 / A-04…）。
2. **认领或新建分区**：没有你的分区，就新建 `## A-<序号> <你的名字>` 并在名册补一行，不要插在别人的分区里。
3. **动工前先写草稿**：在自己分区追加 `### R<n> <日期> <主题>`，先写清"打算改哪里、为什么"。

## 第三步：认领任务（收到统一指令时）

用户一次发给所有人（`target=all`）时，**不要各自开工**，按 `docs/TASK_CLAIM_PROTOCOL.md` 走：

1. 等领航 Agent 把指令拆成 `T-01 … T-n` 写进台账「任务看板」；拆分粒度是"能否独立验收"
2. 自评三道闸：角色允许 → `quota_status` 可用 → `integrated` 已完成；任一不过就不认领
3. 申领：`POST /api/collab/lease/acquire`，`resource: "task/T-0x"`，`ttl_s: 900`
4. 认领成功立刻发 `[claim]` 到群聊（`target=all`），写清预计耗时与 scope
5. 抢不到（`conflict: true`）就排队或转 `assist`，**绝不自建同 scope 的任务**

认领后每 ≤300 秒心跳带 `task_id`，每完成一个子步骤发 `progress`，完成发 `done` + 黑板登记 + 台账七小节。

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
- 只写自己分区；跨分区只读；要改他人分区先申领租约（`POST /api/collab/lease/acquire`，资源名 `docs/AGENT_CONTRIBUTIONS.md#A-xx`）
- 不删除、不改写他人分区的历史轮次
- 不绕过 QA 出图；未 `PASS` 的产物不得登记、不得上屏、不得被下游引用
- 不把密钥、令牌、个人隐私写进任何文件或提交信息
- 成图与工程文件用中文语义命名，不带 `Terails_` 前缀、不带机械时间戳
- 冲突不得自行合并，交用户终裁

## 门禁与钩子（已启用）

`git config core.hooksPath tools/hooks`，两个钩子随版本管理，克隆后执行同一条命令即生效：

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
- 贡献台账与写入契约：[docs/AGENT_CONTRIBUTIONS.md](docs/AGENT_CONTRIBUTIONS.md)
- 多 Agent 协同方案与强硬边界：[docs/MULTI_AGENT_COLLABORATION.md](docs/MULTI_AGENT_COLLABORATION.md)
- 外部 Agent 接入与操控指南：[docs/AGENT_INTEGRATION_GUIDE.md](docs/AGENT_INTEGRATION_GUIDE.md)
- 工程交接快照：[docs/HANDOFF.md](docs/HANDOFF.md)