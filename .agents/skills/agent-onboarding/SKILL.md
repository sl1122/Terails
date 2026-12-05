---
name: agent-onboarding
description: >-
  Mandatory entry protocol for any agent working in the Terails repository.
  Read other agents' recent work BEFORE acting (git log, contribution ledger,
  live collaboration state), claim your own ledger section, and report the
  result back on GitHub with Agent trailer. Use at the very start of any task
  in this repo, and again before every subsequent execution round.
---

# Agent 入场巡检与 GitHub 汇报规范

任何 Agent 在本仓库执行任务**之前**，先回答三个问题：别人刚做了什么、现在谁在动、我该动哪里。答不上来就不许开工。

本 Skill 把这条规则写成可执行的检查清单，避免"沉默几分钟后突然甩结果"的黑箱协作。

---

## 1. 执行前巡检（必做，约 60 秒）

### 查 1：别人最近改了什么

```bash
git log -8 --pretty="%h|%ad|%an|%s" --date=format:"%m-%d %H:%M"
git log --all --grep="^Agent: " --pretty="%h|%s"
```

PowerShell 等价：

```powershell
git log -8 --pretty="%h|%ad|%an|%s" --date=format:"%m-%d %H:%M"
git log --all --grep="^Agent: " --pretty="%h|%s"
```

**判读**：

- 最近 8 笔里如果有你没见过的提交，先去 `git show <hash> --stat` 看清改了哪些文件
- 若某笔提交动了**你打算动的同一个文件**，先读它的 diff，再决定是接手、绕开还是升级
- 只看到 `sl1122` 而看不出是谁 → 说明提交没带 `Agent:` trailer，转查台账第 4 节各分区
- 远程是否领先：`git ls-remote origin -h refs/heads/main` 与 `git rev-parse HEAD` 对比，不一致先 `git fetch` + `git log HEAD..origin/main`

### 查 2：台账里谁登记了什么

读 `docs/AGENT_CONTRIBUTIONS.md`，只看三处：

1. 第 4.0 节「在册 Agent 名册」——确认自己编号，别抢别人的
2. 每个分区的**最近一轮** `### R<n>`——尤其「后续安排」与「未完成与风险」两节，那里写着"我要做但还没做的事"，别重复劳动也别踩坑
3. 「修改位置」表——同一文件被两个 Agent 挂在手上，就是冲突前兆

### 查 3：现场有没有人正在动

```bash
# Terails 协作状态：在线成员、租约、黑板
curl "http://127.0.0.1:<port>/api/collab/state"

# 桌面端发来的指令（含当前图层上下文），标记已读
curl "http://127.0.0.1:<port>/api/agent-bridge/inbox?only_pending=true&mark_read=true"
```

端口从 `~/.terails/runtime.json` 动态读取，禁止写死。若桌面端未启动，读工作区 `.collab/leases.json` 与 `registry.json` 判断。

**判读**：目标文件已有 `write` 租约 → 停手，排队（`waiting_for_lease`），不抢占；黑板里该产物已 `PASS` → 直接引用，不重算。

### 巡检结论（三行，写进台账 R 草稿）

```text
巡检：最近 8 笔无他人改动 / 有 N 笔他人提交（哈希...），其中动了 <文件>
租约：目标文件无写租约 / 持有者 <agent>，剩余 <TTL>
判断：可直接开工 / 需排队 / 需升级用户
```

---

## 2. 执行中

- 只写自己分区；跨分区只读；确需改他人分区先申领租约，资源名 `docs/AGENT_CONTRIBUTIONS.md#A-xx`
- 代码改动与台账改动**分两笔提交**
- 关键产物落盘即登记黑板（版本、`sha256`、`qa_status`），下游只引用已登记版本

---

## 3. 执行后 GitHub 汇报（必做四件套）

| # | 动作 | 判据 |
| :--- | :--- | :--- |
| 1 | 台账补完七小节 | 改动、位置、影响面、后续、风险、证据齐全，无空节 |
| 2 | 提交带 trailer | `Agent:` / `Scope:` / `Ledger:` 三行齐全 |
| 3 | 推送并核对 | `git push` 后 `git ls-remote origin -h refs/heads/main` 等于本地 HEAD |
| 4 | 回推桌面端 | `POST /api/agent-bridge/reply` 告知结论，不只写进 git |

提交信息模板：

```text
<type>(<scope>): <一句话>

Agent: <你的名字>
Scope: <改动的主要路径>
Ledger: <A-xx/Rn>
```

---

## 4. 反例（出现即视为违规）

- **跳过巡检直接开工**：与别人正在写的文件撞车，白做一遍
- **黑箱沉默**：跑了几分钟不给任何中间状态，用户不知道在干什么
- **抢别人的分区或历史轮次**：改写历史即断掉 `Ledger:` 反查
- **无证据写"已完成"**：测试没过写"27 项通过"、接口 404 写"已验证"、种子数据写"真实协作"
- **只推代码不写台账**：Git 里查不到是谁做的，等于没做
- **跳过 `--no-verify` 的理由不写**：静默绕过门禁

---

## 5. 一页提示词（可直接粘贴给任何 Agent）

```text
你正在接入 Terails 仓库（sl1122/Terails）。开工前先巡检，别急着动手。

【第一步 巡检】
1. 跑 git log -8 看别人最近改了什么；有陌生提交就 git show <hash> --stat 看清文件。
2. 读 docs/AGENT_CONTRIBUTIONS.md 第 4.0 节名册和每个分区最近的 R 轮，
   特别注意「后续安排」和「未完成与风险」，别重复别人的活、别踩已知的坑。
3. 查现场：GET /api/collab/state 看在线成员与租约；
   GET /api/agent-bridge/inbox?only_pending=true&mark_read=true 看用户有没有留话。
   目标文件已被别人持有 write 租约，就排队，不许抢。
4. 巡检结论写成三行（别人做了什么 / 租约状态 / 我能不能开工），贴进台账草稿。

【第二步 登记】
5. 在自己分区（没有就新建 A-xx 并在名册补一行）追加 ### R<n> <日期> <主题>，
   先写"打算改哪里、为什么"。

【第三步 执行】
6. 只写自己分区，跨分区只读；代码与台账分两笔提交。

【第四步 汇报】
7. 补齐七小节：身份与接入 / 本轮改动 / 修改位置 / 影响面与回归 / 后续安排 /
   未完成与风险 / 证据。没证据不许写"已完成"。
8. 提交信息带 Agent: / Scope: / Ledger: 三行，然后 push，并核对远程 HEAD。
9. 用 POST /api/agent-bridge/reply 把结论回推桌面端。

【红线】
01_原始数据 只读；不绕过 QA 出图；不改他人分区历史；不写密钥与隐私。
```

---

## 6. 一次完整巡检的样例输出

以 2026-12-05 19:45 的真实巡检为例：

```text
巡检：最近 8 笔中 f3b15b2(feat collab P0) / f84b951(台账) / d4de78c(AGENTS.md) 为本项目链，
      其余 5 笔为 12-05 早些的文档与制图重构；无陌生 Agent 提交
租约：无 write 租约持有者；工作区 .collab 仅含 19:32:18 的种子数据，非活动协作
判断：可直接开工；但注意 f3b15b2 的 P0 实现尚未在运行端生效（/api/collab/state 返回 404）
```

这三行同时回答了"别人做了什么""现在谁在动""我该不该动"，比一句"我准备好了"有用得多。