# AGENTS.md

本文件是**任何 Agent 在本仓库动手前的第一入口**，优先于其他文档。适用于人类开发者、IDE 内置 Agent（Trae / Claude Code / Cursor / Codex 等）与外部接入 Agent。

## 你必须先做的事

1. **读名册**：`docs/AGENT_CONTRIBUTIONS.md` 第 4.0 节「在册 Agent 名册」，确认自己属于哪个分区（A-01 / A-02 / A-03 / A-04…）。
2. **认领或新建分区**：没有你的分区，就新建 `## A-<序号> <你的名字>` 并在名册补一行，不要插在别人的分区里。
3. **动工前先写草稿**：在自己分区追加 `### R<n> <日期> <主题>`，先写清"打算改哪里、为什么"。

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

## 已知环境问题

- `pre-commit` 钩子直接调用裸 `python`，而本机没有任何解释器同时具备 `fastapi` 与 `pytest`，**纯文档提交也会被误拦**。`scripts/functional_audit.py` 本身可通过。
- 处理方式：确认为纯文档改动时可用 `--no-verify` 提交，但**必须在提交信息里注明原因**，不得默认静默跳过。

## 相关文档

- 贡献台账与写入契约：[docs/AGENT_CONTRIBUTIONS.md](docs/AGENT_CONTRIBUTIONS.md)
- 多 Agent 协同方案与强硬边界：[docs/MULTI_AGENT_COLLABORATION.md](docs/MULTI_AGENT_COLLABORATION.md)
- 外部 Agent 接入与操控指南：[docs/AGENT_INTEGRATION_GUIDE.md](docs/AGENT_INTEGRATION_GUIDE.md)
- 工程交接快照：[docs/HANDOFF.md](docs/HANDOFF.md)