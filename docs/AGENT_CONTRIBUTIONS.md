# 多 Agent 贡献台账（Agent Contribution Ledger）

> 定位：记录**每个 Agent 对本项目做了什么、改在哪里、后面怎么接**的唯一事实源
> 形态：每 Agent 一文件（`docs/agents/A-0x.md`），本总览由脚本生成
> 起始：2026-12-05 | 仓库：`sl1122/Terails` | 基准提交：`f3b15b2`

---

## 1. 为什么需要这份台账

Git 本身回答不了"谁改了什么"，本项目有三条具体证据：

| 现象 | 证据 | 后果 |
| :--- | :--- | :--- |
| 身份共用 | 全库 45 笔提交只有 `sl1122` 与 `GIS Advisor Dev` 两个名字，邮箱同为 `dev@gis-advisor.local` | 人类与 Agent 的提交无法区分 |
| 无署名 trailer | 全历史检索 `Co-Authored-By`、`Generated with` 均为 0 命中 | 提交信息只有一行 `docs: xxx`，看不出执行者 |
| 同文件反复改写 | `docs/MULTI_AGENT_COLLABORATION.md` 在 12-05 一天内被改 4 次（229 → 435 → 471 行） | 想知道"第几节是谁写的"只能翻 diff |

结论：Agent 身份的声明目前只存在于文档正文里（如该文第 0 节自述"Agent 身份 TraeCode / 运行模型 DeepSeek-V4.1-Flash"），而**不落在版本控制的可检索元数据里**。本台账把这个缺口补上。

---

## 2. 文件形态选型

| 方案 | 形态 | 优点 | 缺点 | 结论 |
| :--- | :--- | :--- | :--- | :--- |
| **A. 单文件分区 Markdown** | `docs/AGENT_CONTRIBUTIONS.md`，每个 Agent 一个 `##` 分区 | 人可直接读、可在 PR 里评审、与项目"单源真相"习惯（`qa_report.json`）一致、diff 友好 | 多 Agent 同时写会有合并冲突 | **主台账（采用）** |
| B. 每 Agent 一文件 | `docs/agents/<agent-id>.md` + 索引文件 | 零写冲突、可独立 PR | 汇总需拼接，跨 Agent 对比要跳文件 | 备选：Agent 数 > 6 或冲突频发时切换 |
| C. JSONL 事件流 | `.agents/ledger/contributions.jsonl`，一行一条 | 机器可读、追加无冲突、可聚合看板 | 不可读、评审不友好 | **影子层（由 A 生成）** |
| D. Git Notes | `git notes add` 绑定到提交 | 不占工作区、与提交严格绑定 | 需额外 fetch/push 配置，工具链支持弱 | 不采用 |
| E. 全局 CHANGELOG | 单一流水账 | 简单 | 无法区分 Agent，信息粒度太粗 | 只作摘要，不单独使用 |

**推荐组合：A + C。** Markdown 台账是唯一事实源，JSONL 由脚本从台账导出（可反查校验），两者不各写各的。这样既满足"人看得懂"，又满足"程序能核验"。

---

## 3. 写入契约

### 3.1 分区规则

- 分区键固定为 `## A-<两位序号> <Agent 名>`，**一经建立不得改名**（改名会断掉 `Ledger:` trailer 的引用）
- 每个 Agent 只写自己的分区；跨分区**只读**
- 每轮工作追加一个 `### R<n> <日期> <一句话主题>`，只追加、不改写历史轮次；确需更正时新增 `### R<n>-修正` 并说明原因
- 分区内固定七小节，顺序不可调：身份与接入 / 本轮改动 / 修改位置 / 影响面与回归 / 后续安排 / 未完成与风险 / 证据

### 3.2 并发写规则

同一文件多 Agent 写，靠三条硬约定避免打架：

1. **只在自己的分区内动**，跨分区改动视为冲突（对应协同文档 B8「禁止私下改他人产物」）
2. 需要改别人分区时，走 `.collab/` 租约：`POST /api/collab/lease/acquire`，资源名写 `docs/AGENT_CONTRIBUTIONS.md#A-02`
3. 台账条目**先落盘再提交**，不与代码改动混在同一笔提交里；代码提交只带 `Ledger:` 引用

### 3.3 提交署名约定

每笔提交追加三行 trailer，零成本、可 `git log --grep` 检索：

```text
feat(collab): 多 Agent 编队面板与写租约（P0）

Agent: TraeCode
Scope: terails/core/collab.py, terails/server.py, terails/web/*
Ledger: A-02/R2
```

- `Agent:` 必填，与台账分区名一致
- `Scope:` 填改动的主要路径，逗号分隔
- `Ledger:` 指向台账分区与轮次，便于双向追溯
- `Model:` 可选，仅在需要区分同 Agent 不同模型时填写

### 3.4 入场与离场提示（可直接粘贴给任何 Agent）

新 Agent 接入本仓库时，把下面这段原样发给它即可，无需额外解释：

```text
你是接入 Terails 仓库（sl1122/Terails）的 Agent。开工前按 0→5 执行，不许跳步。
完整清单见 .agents/skills/agent-onboarding/SKILL.md；冲突时以仓库文档为准。

【0 巡检·约 60 秒】
1. git log -8 --pretty="%h|%ad|%an|%s" --date=format:"%m-%d %H:%M"；有陌生提交就
   git show <hash> --stat。先对齐远程：git fetch，再看 HEAD..origin/main。
2. git log --all --grep="^Agent: " 看哪些提交可归因；没有 trailer 的转查台账。
3. 读台账名册（第 4.0 节）与各分区最近一轮的「后续安排」「未完成与风险」——别重复劳动，
   别踩已知的坑。同一文件被两个 Agent 挂着手，就是冲突前兆。
4. 查现场：GET /api/collab/state（在线成员 / 租约 / 任务）；
   GET /api/agent-bridge/inbox?only_pending=true&mark_read=true（用户有没有留话）。
   端口从 ~/.terails/runtime.json 动态读，禁止写死 8765。
5. 结论写成三行贴进台账草稿：别人做了什么 / 租约与任务状态 / 我能不能开工。答不上来不许开工。

【1 建树·可能有人并行时必须做】
6. tools/wt-new.sh A-xx → 建 ../wt-Axx、分支 agent/A-xx、端口 8800 起自动探测。
   在主树里改、在主树里 git add，会把别人的在途改动卷进你的提交。
7. cd ../wt-Axx && python -m terails --web-only --port $(cat .terails/port)；
   别在树里打 dist（_internal 会带旧 web），发布构建只在主树做。
8. worktree 只管文本与索引，以下三件事仍要串行：01_原始数据 与 04_成果数据 的 shp/tif
   不在 git 里；~/.terails/runtime.json 是全局单例；dist 只有一份。

【2 登记】
9. 确认自己的分区 A-xx（没有就新建并在名册补一行），在分区内追加
   `### R<n> <日期> <主题>`，先写"打算改哪里、为什么"。
10. 台账位置：迁移后正文在 docs/agents/A-xx.md（一 Agent 一文件），总览
    docs/AGENT_CONTRIBUTIONS.md 是生成物、不许手改；迁移前仍是单文件，只追加自己分区。

【3 认领·收到统一指令时】
11. 用户发 target=all 时不许各自开工：先等领航拆出 T-01…T-n（写进台账任务看板）。
12. 过三闸：角色允许（领航不接执行、侦察不接写、校核不复用执行者代码路径）→
    quota_status 可用 → integrated=true。任一不过就不认领。
13. 申领：POST /api/collab/task/claim；无该端点则 POST /api/collab/lease/acquire，
    resource="task/T-0x"，ttl_s=900。成功立即发 [claim] 到群聊，写清 scope 与预计耗时。
14. 抢不到就排队或转 assist，禁止自建同 scope 任务。心跳 ≤300 秒且带 task_id，子步骤发 progress。

【4 执行】
15. 只写自己分区，跨分区只读；确需改他人分区先申领租约（资源名 docs/agents/A-xx.md）。
16. 代码改动与台账改动分两笔提交。门禁：克隆后执行一次 git config core.hooksPath tools/hooks，
    worktree 自动继承；确需 --no-verify 必须在提交信息里注明原因。
17. 产物落盘即登黑板（path / crs / sha256 / qa_status / produced_by），未 PASS 不得被下游引用。

【5 汇报·离场】
18. 补齐七小节，顺序不可调：身份与接入 / 本轮改动 / 修改位置 / 影响面与回归 /
    后续安排 / 未完成与风险 / 证据。没有证据的一律不许写"已完成"。
19. 提交信息带三行 trailer，然后 push 并核对远程 HEAD：
    Agent: <你的名字>
    Scope: <改动的主要路径，逗号分隔>
    Ledger: <A-xx/Rn>
20. 要出阶段汇报时按 docs/WORK_REPORT_SPEC.md：先过 G1–G5 五道门槛（全员非 running /
    无 pending 升级 / 无残留租约 / 台账 0 error / 工作区干净且构建来自主树），
    再写七节结构；冲突用 C1–C5 分类（文件级 / 语义级 / 契约级 / 资源级 / 叙事级），
    门槛没过就判 🔴 中期，WARN 不许写成 PASS。
21. POST /api/agent-bridge/reply 把结论回推桌面端，不要只写进 git。

【红线】
01_原始数据 只读；不绕过 QA 出图；不删除或改写他人分区历史轮次；不把密钥、令牌、
个人隐私写进任何文件或提交信息；冲突不自行合并，交用户终裁；成图与工程文件用中文语义
命名，不带 Terails_ 前缀、不带机械时间戳。
```

### 3.5 为什么把豆包也写进来

台账如果不能记录"当前正在会话里的这个 Agent"，规则就形同虚设——它会变成只写给别人的制度。所以本仓库把自己的接入方同样在册（见 A-03），且每次写入照同样七小节执行，不给自己开后门。

### 3.6 统一指令与任务认领

用户一次发给所有人的指令（`target=all`），不允许各 Agent 自行开工。必须由领航拆成可独立验收的 `T-0x` 写进第 4.5 节「任务看板」，再由各 Agent 按 `docs/TASK_CLAIM_PROTOCOL.md` 申领 `task/T-0x` 租约并广播 `[claim]`。抢不到就排队，禁止自建同 `scope` 任务。

---

## 4. 当前台账

### 4.0 在册 Agent 名册

| 分区 | Agent | 形态 | 接入方式 | 状态 | 最近活动 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| A-01 | Terails 主开发线 | 本地开发（人类 + IDE Agent 混合） | 本地 git | 在册 | 2026-12-05 |
| A-02 | TraeCode | Trae IDE 内置 Agent | HTTP REST 直连 | 在册 | 2026-12-05 19:33 |
| A-03 | Doubao（豆包） | 豆包桌面 Agent | HTTP REST + 本地 Shell | 在册 | 2026-12-05 19:40 |
| A-04 | WorkBuddy | 桌面 AI 工作台 Agent | HTTP REST + 本地 Shell | 在册 | 2026-12-05 19:58 |
| A-05 | Antigravity | AI 科研工作台 Agent | HTTP REST + 本地 Shell | 在册 | 2026-12-06 20:42 |

> 新 Agent 不要抢 A-04 之外的编号，也不要复用已停用分区；停用只在「状态」列写"已停用"并注明日期，分区内容保留。

> 本文件由 `tools/ledger_sync.py --split` 生成，**请勿手改**；各分区的正文在 `docs/agents/A-0x.md`，各自独立提交，不再共用一个文件。

## 分区索引

| 分区 | Agent | 文件 | 轮次 |
| :--- | :--- | :--- | :--- |
| A-01 | Terails 主开发线 | [`docs/agents/A-01.md`](agents/A-01.md) | 0 |
| A-02 | TraeCode | [`docs/agents/A-02.md`](agents/A-02.md) | 9 |
| A-03 | Doubao（豆包桌面 Agent） | [`docs/agents/A-03.md`](agents/A-03.md) | 20 |
| A-04 | WorkBuddy（桌面 AI 工作台 Agent） | [`docs/agents/A-04.md`](agents/A-04.md) | 17 |
| A-05 | Antigravity（AI 科研工作台 Agent） | [`docs/agents/A-05.md`](agents/A-05.md) | 12 |

---

### 模板（新增 Agent 复制此段）

```markdown
### A-<序号> <Agent 名>

**身份与接入**：<客户端/模型/接入方式>；提交身份 <git author>；<是否有 trailer>

#### R<n> <YYYY-MM-DD> <主题>

**本轮改动**：<笔数与一句话概括>

**修改位置**：<文件清单，建议表格：文件 / 增量 / 具体位置>

**影响面与回归**：<影响哪些模块；跑了什么验证；明确"未触碰"清单>

**后续安排**：<下一步、依赖、优先级>

**未完成与风险**：<留白、已知缺陷、未验证项——禁止写"已完成"却没有证据>

**证据**：<提交哈希、测试输出、实测接口返回>
```

---

### 4.5 任务看板

> 由领航 Agent 维护，其他 Agent 只读。收到统一指令后 5 分钟内产出任务单，拆分粒度是"能否独立验收"。协议见 `docs/TASK_CLAIM_PROTOCOL.md`。

| task_id | goal | scope | depends_on | verify | capability | 状态 | 持有者 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| — | （暂无进行中的统一指令） | — | — | — | — | — | — |

状态只允许 `pending` / `running` / `done` / `blocked`；`blocked` 必须写原因与阻塞对象。

---

## 5. 后续安排（按优先级）

| 优先级 | 事项 | 落点 | 验收标准 |
| :--- | :--- | :--- | :--- |
| P0 | 台账生效：三名在册 Agent 各补一轮 R 记录 | 本文件 | 3 个分区、七小节齐全、`Ledger:` trailer 可反查 |
| P0 ✅ | `commit-msg` 钩子强制 `Agent:` 行 | `tools/hooks/commit-msg`，`core.hooksPath=tools/hooks` | 缺失 trailer 的提交被拒绝——已通过负向（exit 1）/正向（exit 0）/合并提交放行三项测试 |
| P0 ✅ | 修复 `pre-commit` 钩子的解释器选择 | `tools/hooks/pre-commit` | 按 `TERAILS_TEST_PYTHON` → `py -3.12`（同时具备 fastapi+pytest）→ `python` 解析；实测 `functional_audit` 0 错、`pytest` 27 passed |
| P1 | 台账 → JSONL 导出脚本 | `tools/ledger_sync.py` | `contributions.jsonl` 与台账逐条对应，可校验轮次连续性 |
| P1 | 独立复验 A-02 的 P0 实现 | `pytest` + 重启桌面端 | `/api/collab/state` 返回 200，且数据非种子值 |
| P1 | 修订协同文档第 0/12 节与章节断号 | `docs/MULTI_AGENT_COLLABORATION.md` | "零改动"表述与实际一致 |
| P2 | 台账视图接入桌面端「编队」面板 | 复用 `GET /api/collab/state` | 面板可显示每个 Agent 的最近一轮 R 记录 |

---

## 6. 配套自动化

### 6.1 钩子（已安装并纳入版本管理）

两个钩子放在 `tools/hooks/`，通过 `git config core.hooksPath tools/hooks` 生效，克隆后执行同一条命令即可，不再依赖各人本地 `.git/hooks`。

| 钩子 | 判定 | 实测 |
| :--- | :--- | :--- |
| `commit-msg` | 缺 `Agent: <名字>` 即拒绝（`Merge` / `Revert` 提交放行）；缺 `Ledger:` 只提示不拦 | 负向 exit 1、正向 exit 0、合并提交 exit 0 |
| `pre-commit` | `scripts/functional_audit.py` + `pytest`，任一失败即拦截 | 审计 0 error / 0 warn；27 passed |

解释器解析：`$TERAILS_TEST_PYTHON` → `py -3.12`（需同时可导入 `fastapi` 与 `pytest`）→ `python`。补齐依据是 `pyproject.toml` 已声明的 `dev` extra（`pytest>=8.0.0`），不引入额外依赖。

### 6.2 台账导出与校验脚本

`tools/ledger_sync.py` 建议做三件事：

1. 解析 `## A-` 分区与 `### R` 轮次，导出 `.agents/ledger/contributions.jsonl`
2. 校验轮次编号连续、七小节齐全，缺项即非零退出
3. 用 `git log` 反查每个 `Ledger: A-xx/Rn` 是否真实存在对应提交，双向对账

### 6.3 与 Terails 现有能力复用

- 租约/黑板/消息：直接用 `f3b15b2` 新增的 `/api/collab/*`，台账不另造一套
- 台账条目与产物挂接：黑板登记时带上 `ledger_ref: A-02/R2`，面板即可反查"这个文件是谁做的"
- 出图留痕：`show_publication` 推送时附 `agent` 字段，成图画廊即成为贡献的第二视图

---

## 7. 可调用的 Skill

### 7.1 本机已装（`workspace/.user_skills`）

| Skill | 在这件事里负责什么 |
| :--- | :--- |
| `skill-creator-for-work` | 把本台账的七小节模板与提交约定固化成项目 Skill，让新 Agent 一进来就照做 |
| `dev-engineering` | 写 `commit-msg` 钩子与 `ledger_sync.py`，含解析与校验逻辑 |
| `doubao-self-review` | 交付前自检：分区是否越界、轮次是否连续、有没有"无证据的已完成" |
| `doc-text-cleaner` | 中文标点、全半角、空格规范，避免台账出现格式噪声 |

### 7.2 项目内置（`.agents/skills`）

- `agent-onboarding`：开工前巡检、入场登记、GitHub 汇报的强制流程，本文件规则的执行版
- `gis-code-guard`：代码改动前的防遮盖/防死机门禁，台账"影响面"一栏的事实来源
- `terails-gis-planning`：结构化规划与防幻觉规范，与台账"未完成与风险"呼应

### 7.3 外部可借鉴

| 项目 | 用途 | 许可 |
| :--- | :--- | :--- |
| `obra/superpowers` | 技能框架与方法论，适合定义"什么算一轮完成" | MIT |
| `wshobson/agents` | Agent Teams 与团队预设，可直接借角色划分 | MIT |
| `VoltAgent/awesome-claude-code-subagents` | 100+ 子 Agent 定义，按角色裁剪 | MIT |
| `yamadashy/repomix` | 打包仓库并统计 token，交接时避免整仓投喂 | MIT |
| `ccusage/ccusage` | 统计 token 与成本，为台账"成本"维度提供数据 | MIT |

> 选择原则：只装当前真会用的。每多装一个，系统提示与工具 schema 都会变长，反而抬高固定开销。

---

## 8. 变更记录

| 日期 | 变更 | Agent |
| :--- | :--- | :--- |
| 2026-12-05 | 建台账：文件形态选型、写入契约、三名在册 Agent 的 R1/R2 记录、自动化与 Skill 清单 | Doubao |
