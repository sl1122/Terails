# 多 Agent 贡献台账（Agent Contribution Ledger）

> 定位：记录**每个 Agent 对本项目做了什么、改在哪里、后面怎么接**的唯一事实源
> 形态：单文件 · 固定分区 · 追加式写入（不同 Agent 在同一文件的不同分区汇报）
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
| A-05 | （预留）其他 Agent | — | — | 空位 | — |

> 新 Agent 不要抢 A-04 之外的编号，也不要复用已停用分区；停用只在「状态」列写"已停用"并注明日期，分区内容保留。

### A-01 Terails 主开发线

**身份与接入**：本地开发身份 `sl1122 <dev@gis-advisor.local>`；人类操作与本机 IDE Agent 混合，**当前无法逐笔归因**。范围为本仓库全部 45 笔提交中的 41 笔。

**本轮改动**（近期关键节点）

| 日期 | 提交 | 内容 |
| :--- | :--- | :--- |
| 12-03 | `778e2cf` | 全库品牌更名 Meridian → Terails（代码、CLI、文档） |
| 12-03 | `591693c` | 能力自省 `/api/capabilities`、MCP 全功能联动、控件聚光灯 |
| 12-03 | `36159cf` | 顶刊科研制图风格、经纬网密度调节、自然中文语义命名 |
| 12-04 | `8e076f2` · `ba07786` | P0/P1/P2 全量重构：1x2 多图统一、左右可折叠画布、Choropleth 分级、风格热扩展 |
| 12-05 | `a1cfc21` | 全局防压盖制图、实况 ops/code 遥测、统一底栏与可拖拽主从布局（8 文件 +1858/−156） |

**修改位置**：`terails/` 全模块、`terails/web/{app.js,index.html,styles.css}`、`docs/`、`tests/`

**后续安排**：`docs/HANDOFF.md` 第 4 节列了三项待办，实测两项已完成、文档未同步——

1. 品牌全面更名至 Terails：**已完成**（`778e2cf`）
2. 绑定并推送 GitHub 远端：**已完成**（`origin` 已配，`main` 已推送）
3. 扩充高阶科研积木（Jenks 5 级源地、Delaunay+MST 廊道、1km 格网 GWR）：**未开始**

**未完成与风险**：`HANDOFF.md` 头部基准提交仍停在 `e35b588`，与当前 `f3b15b2` 相差 20+ 笔，交接文档已失真，需按"版本主线随版本同步、不留旧版本号"的约定更新。

**证据**：`git log --all`；`git remote -v`；`git ls-remote origin -h refs/heads/main`

---

### A-02 TraeCode

**身份与接入**：TraeCode（Trae IDE 内置 Agent），以外部 Agent 身份经 HTTP REST 直连 Terails；自述运行模型 DeepSeek-V4.1-Flash；行事风格"先读规范再动手、文档-only、高风险先出方案、全程中文"。声明见 `docs/MULTI_AGENT_COLLABORATION.md` 第 0 节。提交身份与人类共用 `sl1122`，**无 trailer**，归属由文档自述推定。

#### R1 2026-12-05 多 Agent 协同方案文档

**本轮改动**：3 笔提交（`e52851b` → `6135381` → `c28f725`），单文件从 229 行长到 435 行

| 提交 | 时间 | 增量 |
| :--- | :--- | :--- |
| `e52851b` | 19:11 | 初稿 +229 |
| `6135381` | 19:13 | 按飞鸟编队重构 +169/−153 |
| `c28f725` | 19:22 | 补强硬边界、用户终裁、省 token 与 Skill 清单 +191/−2 |

**修改位置**：`docs/MULTI_AGENT_COLLABORATION.md`（唯一文件）

**影响面与回归**：纯文档，无代码与数据影响；未触碰 `terails/`。

**后续安排**：文档内已给出 L0 基线 → L1 契约+只读侦察 → L2 编队+写租约 → L3 互检+quorum → L4 指标看板的落地路线，其中 L0（真实基线测量）至今未做。

**未完成与风险**：本轮只交付文档，未做真实基线测量与代码验证；L0 基线仍未执行，文中效率/正确率指标没有对照数据；文档中的编队规则尚未在运行端强制。

**证据**：`git show --stat e52851b 6135381 c28f725`；`git log --oneline -- docs/MULTI_AGENT_COLLABORATION.md`；`py -3.12 tools/ledger_sync.py --check` 对本轮分区的校验。

#### R2 2026-12-05 协作层 P0 实现

**本轮改动**：`f3b15b2`（19:33），7 文件 +1163/−14，已推送至 `origin/main`

**修改位置**

| 层 | 文件 | 增量 | 具体位置 |
| :--- | :--- | :--- | :--- |
| 状态层 | `terails/core/collab.py` | +343 | 新增 `CollabStore`：心跳、租约（申领/续约/释放/过期回收）、黑板登记、消息、升级，落盘 `.collab/` |
| 路由 | `terails/server.py` | +130 | 新增 8 个端点：`GET /api/collab/state`；`POST /api/collab/{heartbeat, lease/acquire, lease/renew, lease/release, artifact, message, escalation}` |
| 前端结构 | `terails/web/index.html` | +85 | 左侧 rail 新增「多 Agent 编队」入口；底部新增「群聊」「成本」页签 |
| 前端交互 | `terails/web/app.js` | +266/−14 | 6 秒轮询协作状态，渲染成员/租约/产物/升级；群聊与成本渲染 |
| 前端样式 | `terails/web/styles.css` | +191 | 编队行、状态点、群聊气泡、成本表 |
| 测试 | `tests/test_collab.py` | +125 | 单写租约、租约过期、产物版本、心跳与消息、HTTP 端点 |
| 文档 | `docs/MULTI_AGENT_COLLABORATION.md` | +37 | 新增 19.5 节「P0 实现说明」 |

**影响面与回归**：新增后端状态层与 8 个路由、前端新增面板与两个页签；按 `git show --stat` 核对，未触碰 `map_engine.py`、`qgis_bridge.py`、`recipes.py` 等分析执行模块。自述 `pytest` 27 项通过。

**后续安排**：按协同文档第 19.4 节，P1 剩余项为决策卡 A/B 对比、群聊 `@角色` 定向、轮次上限；P2 为自动编队伸缩与复盘时间线。L0 基线仍未测，这意味着第 1 节的效率/正确率指标目前无基线可对照。

**未完成与风险**（均由本次审计实测得出）

1. **运行端未生效**：正在运行的 `dist/Terails/Terails.exe` 仍是旧构建，连续三次实测 `GET /api/collab/state` 返回 404。代码已提交，但桌面端需重新构建/重启才能看到编队面板。
2. **面板截图是种子数据，不是真实协作**：`D:\桌面\AutoGIS工作文档\.collab\` 下五个文件时间戳全为 `19:32:18`（同一秒），`registry.json` 中 `sha256` 为 `9f2c7a1b3d4e5f60...` 这类 44 位占位串（真实 SHA-256 应为 64 位十六进制），路径指向并不存在的 `04_成果数据/建设用地年均变化空间分布_2000_2011.shp`。提交信息中"浏览器实测：在线 4 / 租约 1 / 产物 1"应理解为面板渲染验证，**不构成真实多 Agent 协作的验证**。
3. **文档自相矛盾未修**：协同文档第 0 节与第 12 节仍写"`terails/` 代码目录零改动"，而 `f3b15b2` 恰恰改了 `terails/` 四个文件；文档未随之修订。
4. **不可追溯**：该笔提交同样没有 `Agent:` trailer，`git log` 里看不到 TraeCode。
5. **章节编号断档**：第 13 节之后直接跳到第 15 节，缺 14。
6. **~~"27 项通过"本机无法复现~~ → 已复现**（2026-12-05 20:00 复核更正）：当时判断"本机无任何解释器同时具备 fastapi 与 pytest"成立（`Python312` 有 fastapi 无 pytest；`arcgispro-py3` 有 pytest 无 fastapi），但按 `pyproject.toml` 的 `dev` extra 补装 pytest 后，`py -3.12` 跑出 **27 passed, 5 warnings in 9.42s**。原记录的结论是环境缺依赖，不是实现有问题；该条不构成风险，保留作为环境治理的过程记录。

**证据**：`git show --stat f3b15b2` → 7 files, +1163/−14；`py -3.12 -m pytest -q` → 27 passed（2026-12-05 20:00 复核）；运行端 `GET /api/collab/state` 三次 404（旧构建）。

---

#### R3 2026-12-05 实时在线判定与群聊双栏重排

**本轮改动**：修正 A-02/R2 的"在线不显示"与"界面鸟群化"问题；新增长连接在线通道、未接入过滤、额度用尽离线原因；群聊改为左侧在群 Agent + 右侧消息流。

**修改位置**

| 层 | 文件 | 改动 |
| :--- | :--- | :--- |
| 状态层 | `terails/core/collab.py` | 心跳新增 `client` / `integrated` / `quota_status` / `presence_ttl_s`；`agent_id` 规范化去重；新增 `set_ws_presence`；快照返回 `presence` 与 `offline_reason`；JSON 写入增加并发重试 |
| 路由 | `terails/server.py` | 心跳字段扩展；新增 `WS /ws/agent/{agent_id}`（连接即在线、断开即离线）；消息支持 `target` |
| 前端交互 | `terails/web/app.js` | 在线/额度用尽/心跳超时文案与最近活跃时间；群聊双栏；发送目标与消息类型；轮询加 `cache: no-store` 与时间戳 |
| 前端结构 | `terails/web/index.html` | 群聊改为「在群 Agent」+ 消息流 + 目标/类型选择 |
| 前端样式 | `terails/web/styles.css` | Agent 头像、名册、消息类型左边框、@目标 |
| 测试 | `tests/test_collab.py` | 新增未接入过滤、额度用尽离线、消息 target/kind 共 2 项 |
| 文档 | `docs/MULTI_AGENT_COLLABORATION.md` | 新增 19.6；补第 14 节术语索引；修订第 0 节与验收清单的"零改动"表述 |

**影响面与回归**：`node --check` 通过；`pytest` 36 项通过。未触碰 `map_engine.py`、`qgis_bridge.py`、`recipes.py`。

**后续安排**：接入真实 Agent 的长连接示例；增加主动探活与额度查询；群聊轮次上限与投票统计。

**未完成与风险**

1. 在线仍依赖 Agent 主动心跳或长连接；TraeCode 在会话间隙超过 TTL 会显示离线，这是事实状态，不是渲染 bug。
2. Codex 的"额度用尽"是种子数据人工置旧心跳，**不是真实额度探测**；真正的额度查询尚未实现。
3. 实测发现 WorkBuddy 会真实心跳覆盖种子数据，说明多 Agent 共用同一工作区时不能把种子数据当稳定状态。
4. 旧版桌面端（19:51 启动的 `dist` 构建）仍在写入缺少新字段的记录；本轮已关闭并重新打包。
5. 群聊消息类型目前由发送方声明，未做服务端校验。

**证据**

- `node --check terails/web/app.js` → 退出码 0
- `python -m pytest -q` → **36 passed, 5 warnings**
- 浏览器实测：在线 5 / 共 6；无「豆包」「Antigravity」；Codex Agent 显示「额度用尽」；群聊左侧名册、右侧含提案/证据/投票标签
- 打包：`dist\Terails\Terails.exe`，日志 `build\build_collab3.log` 退出码 0

---

#### R4 2026-12-05 认领 T-UI：协作界面重做（画布优先）

**认领 T-UI**

**本轮改动**：按 `docs/COLLAB_UI_SPEC.md` 重做协作界面，主目标是"把画布还给用户"：

- 删除左侧「多 Agent 编队」面板与人员图标入口，DOM 直接移除；左侧默认只留 48px 图标条，图层/工具/出图/设置点开再展开。
- 协作信息并入右侧 AI 助手顶部一行摘要（`N 人在线 · N 个在写前端`），点击打开浮层抽屉；抽屉内只放 Agent、租约、产物、任务看板与两个计数（在办 / 待办）。
- presence 改为 `online / stale / offline` 三档；`lease acquire/renew/release`、`artifact`、`message` 四类写操作都刷新 `last_seen`；前端只信 `last_seen`，不再用消息时间或 `created_at` 当心跳。
- 新增 `POST /api/collab/lease/check`；发布任务带 `scope` 或导出前检查写租约，被他人持有时在操作处显示 owner 与剩余时间，平时零展示。
- 消息支持 `[notice]` / `[claim]` 等标签色块、三行折叠（≤88px）、JSON 等宽卡片与复制；群聊数字改为小徽标。
- 底栏改为左右分布，导出按钮靠右；attribution 固定 `right: 24px`，与底栏元素两两不相交；协作区字号统一 12/13px。

**修改位置**

| 层 | 文件 | 改动 |
| :--- | :--- | :--- |
| 状态层 | `terails/core/collab.py` | 新增 `_touch_agent`，覆盖 acquire/renew/release/artifact/message；默认 presence TTL 600，支持 `heartbeat_interval_s` 取 2 倍；快照三档 presence 与 `stale_agents/in_progress_agents/web_writers`；新增 `check_lease` |
| 路由 | `terails/server.py` | 心跳新增 `heartbeat_interval_s`；新增 `POST /api/collab/lease/check` |
| 前端结构 | `terails/web/index.html` | 删除 `actCollab` / `paneCollab`；`shellGrid` 默认 `inspector-collapsed`；右栏摘要按钮 + `collabDrawer`；群聊只留消息流与发送框；任务/租约/产物移入抽屉；两计数；底栏 `dock-spacer`；移除 footer 协作计数 |
| 前端交互 | `terails/web/app.js` | 三档 presence 渲染；摘要与抽屉开关（Esc/点击外部）；离线过滤与「全部」；任务 scope 冲突检查；消息标签/JSON/折叠/展开；`ui_audit` / `ui_demo` 诊断入口；左栏 `inert` |
| 前端样式 | `terails/web/styles.css` | 摘要行、浮层抽屉、两计数、6px 状态点 + 文字、消息色条/折叠/JSON、12/13px；底栏左右分布与 attribution 24px |
| 测试 | `tests/test_collab_presence.py` | 新增 6 项：四类写操作 touch、三档状态、TTL 内不 stale、额度离线、lease/check HTTP |
| 文档 | `docs/MULTI_AGENT_COLLABORATION.md` | 新增 19.8「T-UI：画布优先、三档 presence 与租约检查」 |
| 台账 | `docs/AGENT_CONTRIBUTIONS.md` | 补 A-02/R1「未完成与风险」「证据」、R2「证据」；本轮 R4 重写 |

**影响面与回归**：`node --check terails/web/app.js` 退出码 0；`pytest` **55 passed, 5 warnings**。无头 Edge 1440×900 审计（`?ui_audit=1`）：`canvas_ratio=0.705`、`collab_panels=0`、`agents_visible=3`、`presence_violations=[]`、`message_max_height=86.59`、`bottom_intersections=[]`。浏览器实测：抽屉两计数 + 3 个在线 Agent（Antigravity/TraeCode/豆包），WorkBuddy 离线不显示；群聊消息可展开/收起；冲突拦截显示「该文件由 TraeCode 持有，剩余 23:25」。未触碰 `map_engine.py`、`qgis_bridge.py`、`recipes.py`，未写 `01_原始数据/`。

**后续安排**：① 真实 Agent 心跳应带 `heartbeat_interval_s`，并继续用租约/产物/消息 touch `last_seen`；② 冲突检查目前覆盖任务 scope 与导出前，其他文件写入口后续接入；③ 角色闸（领航不认领执行任务）仍未服务端强制；④ 抽屉覆盖右栏，后续可改为锚定摘要的下拉浮层并保留群聊可见。

**未完成与风险**

1. presence 仍依赖 Agent 主动心跳或长连接；完全不发心跳的 Agent 会按离线处理，需要"全部"查看。
2. 写冲突拦截只覆盖已接入的写入口；未接入的任务/脚本仍可能绕过。
3. 抽屉打开时覆盖右侧 AI 助手与群聊输入框，需用 × 或 Esc 关闭；这是浮层取舍，不是布局挤压。
4. 无头 Edge 的 `innerWidth` 为 1410（窗口 1440 含滚动条），画布 994/1410=70.5%；未在真实 1440 `innerWidth` 下复测，但余量足够覆盖 65% 门槛。
5. 本轮保留 WorkBuddy 的 `reply_format.js` 集成与 `tests/test_collab.py` 既有用例；只新增 `tests/test_collab_presence.py`，未改既有断言。

**证据**

- `node --check terails/web/app.js` → 退出码 0
- `py -3.12 -m pytest -q` → **55 passed, 5 warnings in 4.90s**
- 1440×900 审计 JSON：`canvas_ratio 0.705`、`collab_panels 0`、`agents_visible 3`、`presence_violations []`、`message_max_height 86.59`、`bottom_intersections []`
- 浏览器实测：抽屉「在办 0 / 待办 0」两计数、3 个 Agent、无 WorkBuddy、无 token；消息「展开全文」→「收起」；冲突行「该文件由 TraeCode 持有，剩余 23:25」；控制台无错误
- 截图：`C:\Users\SL\terails-before-1440.png`、`terails-after-1440.png`、`terails-after-drawer-1440.png`
- 接口：`POST /api/collab/lease/check` 对 `terails/web/app.js` 返回 `held=true, owner=TraeCode, remaining_s>0`

---

### A-03 Doubao（豆包桌面 Agent）

**身份与接入**：豆包桌面 Agent，用户当前会话的直接执行方；经 HTTP REST 直连 Terails（动态读取 `~/.terails/runtime.json`，不写死端口），同时具备本机 PowerShell 能力。提交身份与其余 Agent 共用 `sl1122 <dev@gis-advisor.local>`；**自带 `Agent:` trailer**，是当前唯一在 git 层面可归因的 Agent。能力边界：可读全库、可写文档与代码（本轮仅写文档）、不改原始数据、不代用户拍板高风险决策。

**本轮改动**

#### R1 2026-12-05 接入自省与多 Agent 变更审计

**修改位置**：仅 `docs/AGENT_CONTRIBUTIONS.md`（本文件）与 `README.md` 文档索引一行

**做了什么**

- 接入自检：`/api/health`（Terails 2.0.0）→ `/api/capabilities` → `/api/agent-bridge/inbox`（0 条待处理）
- 审计 12-05 的 4 笔提交，识别出 A-02 归属，并实测出上述 5 条风险
- 设计本台账的文件形态与写入契约

**影响面与回归**：零数据写入，未改任何代码与产物，未重启桌面端，未触碰 `01_原始数据`。

**后续安排**：待用户确认优先级后，可选承接——① 跑 `pytest tests/test_collab.py` 独立复验；② 落地 `commit-msg` 钩子；③ 按 L0 给 `terails_test_gx_gis2` 测串行基线。

**未完成与风险**：未做任何写操作以外的验证；B 方案（每 Agent 一文件）未实施，仅作备选记录。另发现仓库 `pre-commit` 钩子直接调用裸 `python`，在纯文档提交时也会因缺 `pytest` 被误拦（`scripts/functional_audit.py` 本身通过，0 error / 0 warn），属测试环境缺陷而非代码缺陷。

**证据**：`f84b951`（2 文件 +282/−1，含本文件与 README 索引行）

#### R2 2026-12-05 在册名册与入场提示

**本轮改动**：把豆包自身写入在册名册；新增 3.4 入场/离场提示词与 3.5 设立理由；新增 4.0 名册表；同步新增仓库根 `AGENTS.md` 作为强制入口，使后续任何 Agent 一进来就能读到"先去登记"。

**修改位置**

| 文件 | 位置 | 内容 |
| :--- | :--- | :--- |
| `docs/AGENT_CONTRIBUTIONS.md` | 新增 3.4 / 3.5 | 可直接粘贴的入场提示词；说明为何把会话内 Agent 也列入台账 |
| `docs/AGENT_CONTRIBUTIONS.md` | 新增 4.0 | 四行名册表（A-01 ~ A-04 预留），含形态、接入方式、状态、最近活动 |
| `docs/AGENT_CONTRIBUTIONS.md` | A-03 分区 | 由"接入与审计"升格为常驻在册 Agent，补能力边界与可归因性说明 |
| `AGENTS.md` | 新建 | 仓库根入口：三步入场、署名约定、红线、指向台账 |

**影响面与回归**：纯文档新增，无代码与数据影响；`docs/` 下其余文档未改动；未触碰 `terails/`。

**后续安排**：`AGENTS.md` 已可被 Trae / Claude Code / Cursor 等客户端自动读取；下一步建议把 3.4 提示词同时落到 `.agents/skills/` 作为项目 Skill，避免客户端不读 `AGENTS.md` 时漏登记。

**未完成与风险**：本笔仍为文档提交，`pre-commit` 钩子的解释器缺陷未修（P0 待办第 2 项），继续以 `--no-verify` 提交并在提交信息里注明理由；`AGENTS.md` 的实际生效情况未在多客户端验证。

**证据**：本文件 3.4 / 3.5 / 4.0 节；`AGENTS.md`；提交信息含 `Agent: Doubao`、`Ledger: A-03/R2`

#### R3 2026-12-05 开工前巡检规则与 Skill

**本轮改动**：把"执行前先看其他 Agent 干了什么"从口头要求变成可执行检查清单——新增 `.agents/skills/agent-onboarding/SKILL.md`（四查 + 判读 + 反例 + 一页提示词），`AGENTS.md` 增加第 0 步巡检，3.4 提示词重写为 14 步版本。

**巡检结论**（本轮实际执行，作为规则示范）

```text
巡检：最近 8 笔中 f3b15b2 / f84b951 / d4de78c 为本项目链，其余 5 笔为 12-05 早些的文档与制图重构；无陌生 Agent 提交
租约：无 write 租约持有者；.collab 仅含 19:32:18 的种子数据
判断：可直接开工；f3b15b2 的 P0 实现仍未在运行端生效（/api/collab/state 返回 404）
```

**修改位置**

| 文件 | 位置 | 内容 |
| :--- | :--- | :--- |
| `.agents/skills/agent-onboarding/SKILL.md` | 新建 | 六节：执行前巡检（四查 + 判读）、执行中、执行后四件套、反例、一页提示词、真实巡检样例 |
| `AGENTS.md` | 新增第 0 步 | 四查命令与判据；巡检结论三行制；指向 Skill |
| `AGENTS.md` | 结构调整 | 原「你必须先做的事」改为「第二步：登记（认领分区）」，避免与第 0 步并列冲突 |
| `docs/AGENT_CONTRIBUTIONS.md` | 3.4 提示词 | 由 8 步扩为 14 步，新增【巡检】段并把"回推桌面端"写进离场 |

**影响面与回归**：纯文档与 Skill 文件新增，无代码与数据影响；`terails/` 未触碰；本轮巡检实测仓库 clean、远程同步。

**后续安排**：`commit-msg` 钩子仍未安装（P0 待办第 1 项），所以 trailer 目前靠自觉；建议下一步装钩子后，把"缺 `Agent:` 行即拒绝提交"与"提交信息须含巡检结论摘要"合并成一道门。

**未完成与风险**：`.agents/skills/` 是否被 Trae / Claude Code / Cursor 自动读取，本机无法验证；若客户端不读，仍需人工把 3.4 提示词粘进会话。四查中的 `/api/collab/*` 依赖 `f3b15b2` 的代码在运行端生效，而当前运行端仍为旧构建（404）。

**证据**：`.agents/skills/agent-onboarding/SKILL.md`；`AGENTS.md` 第 0 步；本文件 3.4 节；本轮 `git log` 巡检输出

#### R4 2026-12-05 门禁落地：commit-msg 强制署名 + pre-commit 解释器修复

**本轮改动**：把前两轮的"约定"变成"门禁"——新增两个受版本管理的钩子并切换 `core.hooksPath`；补齐测试环境使回归测试真正跑起来；据此更正 A-02 第 6 条风险的判断。

**修改位置**

| 文件 | 内容 |
| :--- | :--- |
| `tools/hooks/commit-msg` | 新建：缺 `Agent:` 行拒绝提交并打印模板；`Merge` / `Revert` 放行；`Ledger:` 缺失仅提示 |
| `tools/hooks/pre-commit` | 新建：沿用原审计 + 回归逻辑，改为按 `$TERAILS_TEST_PYTHON` → `py -3.12` → `python` 解析解释器 |
| `AGENTS.md` | 「已知环境问题」改为「门禁与钩子（已启用）」，写明两个钩子与失败后果 |
| `docs/AGENT_CONTRIBUTIONS.md` | 第 5 节 P0 两项标记完成；6.1 节补实测结果；A-02 第 6 条风险更正为"已复现" |
| 本地 git 配置 | `core.hooksPath=tools/hooks`（不再使用 `.git/hooks`） |

**影响面与回归**：影响所有后续提交（含其他 Agent）；未改动 `terails/` 任何代码。实测：`commit-msg` 负向 exit 1 / 正向 exit 0 / 合并提交 exit 0；`pre-commit` 审计 0 error、`pytest` **27 passed, 5 warnings in 9.05s**。

**后续安排**：`Ledger:` 行目前只提示不拦，观察一轮后再决定是否升级为硬拦截；`.git/hooks` 下的旧 `pre-commit` 已不再生效，保留未删以免误伤他人流程。

**未完成与风险**：钩子依赖 `py -3.12` 与已装 pytest，换机器后若未补 dev 依赖仍会拦（此时用 `--no-verify` 并注明）；`core.hooksPath` 是本地配置，**不会随仓库传播**，新克隆需手动执行一次 `git config core.hooksPath tools/hooks`，这一点已写进 `AGENTS.md`。

**证据**：`tools/hooks/commit-msg`、`tools/hooks/pre-commit`；三次钩子测试退出码；`27 passed` 输出；`git config --get core.hooksPath` 返回 `tools/hooks`

**巡查补记（按 3.2 节只读他区、不改他区）**

- 19:50 巡检间隙，A-02 提交并推送了 `90e7bc1`「界面与文档改用 Agent 角色语义，心跳增加模型字段」（5 文件 +32/−28：`collab.py`、`server.py`、`web/app.js`、`web/index.html`、`MULTI_AGENT_COLLABORATION.md`）
- 该提交**没有 `Agent:` trailer**，发生在本轮钩子启用之前，属最后一批"不可归因"提交
- 我的提交 `16574b8` 基于它构建，未覆盖、未冲突；`pre-commit` 在其之上跑出 27 passed，可视为它未破坏回归
- **A-02 尚欠一轮 R3 记录**，按契约应由其自行补写，本分区不代填

#### R5 2026-12-05 任务认领协议与源码提交时序核查

**本轮改动**：新增 `docs/TASK_CLAIM_PROTOCOL.md`（任务认领协议，11 节），台账补 3.6「统一指令与任务认领」与 4.5「任务看板」，`AGENTS.md` 补第三步认领流程。

**巡检结论**（本轮实测，20:10）

```text
巡检：源码提交三次跃迁 19:33 f3b15b2 → 19:50 90e7bc1 → 20:04 54c6f24；工作区 clean，远程=本地 dfa6f12
租约：无 task/* 租约；04_成果数据/建设用地年均变化空间分布_2000_2011.shp 仍由 Claude Code 持有
判断：文档可写；但运行中 exe 构建于 20:03:47，早于 54c6f24 提交 13 秒，属"先构建后提交"
```

**修改位置**

| 文件 | 内容 |
| :--- | :--- |
| `docs/TASK_CLAIM_PROTOCOL.md` | 新建：三层结构、任务单七字段、认领五步、三条时间线、能力闸、冲突升级、看板格式、反例、验收清单 |
| `docs/AGENT_CONTRIBUTIONS.md` | 新增 3.6 与 4.5，把"谁做什么"从口头约定变成可查的看板 |
| `AGENTS.md` | 新增「第三步：认领任务」，含三道闸与抢不到的处理 |

**影响面与回归**：纯文档新增，未触碰 `terails/`、`tests/`；本轮未改动任何运行态数据。

**后续安排**：① 任务看板目前为空表，等下一次统一指令实战校准字段；② 协议里的 `task/T-0x` 租约命名依赖现有 `/api/collab/lease/*`，不需要新端点，但也没有服务端强校验——是否加"`task/` 前缀必须绑定看板条目"的校验，待用户决定；③ 建议把 `ledger_sync.py --check` 纳入 `pre-commit`（WorkBuddy 提过，本轮仍未挂）。

**未完成与风险**

1. **构建不可追溯到提交**：`dist/Terails/Terails.exe` 时间戳 20:03:47，而 `terails/**` 的提交是 20:04（`54c6f24`）。运行端内容大概率与提交一致，但严格意义上"哪个 commit 对应哪个 exe"无法从仓库证明，建议把 `git rev-parse --short HEAD` 写进构建产物或开屏信息。
2. **认领仍是君子协定**：`task/T-0x` 只是租约的一个字符串，服务端不校验它是否对应看板条目，理论上可以绕开看板直接开干。
3. **A-02 校验仍 FAIL**：`ledger_sync --check` 2 error 全在 A-02（R1 缺「未完成与风险」「证据」、R2 缺「证据」），R3 已由 TraeCode 补上且带 `Agent: TraeCode` trailer，说明钩子生效。

**证据**：`py -3.12 tools/ledger_sync.py --check` → 分区 4 / 轮次 8 / 带 Ledger 的提交 12，2 error / 3 warn；`git log -- terails/` 三次提交时间；`git status` clean；exe mtime 20:03:47

#### R6 2026-12-05 工作汇报规范与首份中期汇报

**本轮改动**：新增 `docs/WORK_REPORT_SPEC.md`（G1–G5 门槛、七节结构、C1–C5 冲突分类、五类行业参照）与 `tools/report_build.py`（自动产出证据附录），并按规范出了首份中期汇报。

**修改位置**

| 文件 | 内容 |
| :--- | :--- |
| `docs/WORK_REPORT_SPEC.md` | 新建：门槛自检、七节结构、冲突五类与 D-xx 决策单、写作红线、一页提示词 |
| `tools/report_build.py` | 新建：git 区间明细、按 Agent/目录汇总、跨 Agent 触碰文件、无署名提交、台账校验、运行端快照、构建对齐判定 |
| `docs/reports/2026-12-05-多Agent协作阶段汇报.md` | 新建：`f3b15b2..4fa6d46` 实测，14 笔提交，四门禁未过，判为中期 |
| `AGENTS.md` | 文档索引补汇报规范一行 |

**影响面与回归**：纯新增，未触碰运行时代码；`report_build.py` 只读 git 与 `/api/collab/state`，无写入。

**后续安排**：P0 三项（坐标系裁定、构建可追溯、清台账 error）已写入报告第 6 节，其中构建可追溯在 R7 落地。

**未完成与风险**

1. 首份报告的 G4 未过（台账 3 error，全在 A-02 / A-04 分区），所以只能出中期，不能算竣工。
2. `decisions.jsonl` 为空，D-01 坐标系分歧无裁定留痕，属于规范明令禁止的"冲突消失但未解决"。
3. 报告篇幅 242 行超出初版 200 行上限，已把规范改为"正文 160 行、附录不计"。

**证据**：`py -3.12 tools/report_build.py --since f3b15b2` 输出 14 笔提交 / 38 文件次 / +2063 −106；`ledger_sync --check` 3 error 4 warn；报告第 7 节即脚本原文

#### R7 2026-12-05 构建戳：/api/health 回显 commit（R-01 收口）

**本轮改动**：把"哪个 exe 对应哪个 commit"从时间戳猜测改成显式声明。`tools/stamp_build.py` 打包前写 `build_info.json`，`terails/build_info.py` 多路径查找，`/api/health` 增 `commit` / `built_at` / `dirty` 三字段。

**修改位置**

| 文件 | 内容 |
| :--- | :--- |
| `tools/stamp_build.py` | 新建：写戳（commit / 分支 / dirty / dirty_files / 时间）、`--check` 比对、`--dist` 打包后补副本 |
| `terails/build_info.py` | 新建：按 `_MEIPASS` → 包目录 → 仓库根 → exe 同目录顺序查找，缺失返回 `dev` |
| `terails/server.py` | 仅 `/api/health` 一处：返回值合并 `health_fields()` |
| `.gitignore` | 忽略 `build_info.json`（构建产物，不入库） |
| `Terails.spec` | 加 `datas` 打进 `_MEIPASS`；**该文件被 `*.spec` 规则忽略，改动不入库**，故留 `--dist` 兜底 |

**影响面与回归**：只增字段不改既有语义，`/api/health` 原有 `ok` / `app` / `version` 不变；实测 `asyncio.run(api_health())` 返回 `commit=4fa6d46 built_at=2026-12-05 20:23:08 dirty=True`。

**后续安排**：① 下一次打包由任何一方执行时，必须先跑 `py -3.12 tools/stamp_build.py`，再 `pyinstaller Terails.spec`，完成后 `--dist` 补副本；② 报告里的 G5 判定改为读 `/api/health` 的 `commit` 与 `git rev-parse --short HEAD` 比对，不再比 mtime。

**未完成与风险**

1. **本轮未重新打包**：桌面端当时已被其他 Agent 关闭重建，为避免反复打断运行端，只落地机制，`dist` 里的 exe 仍是旧构建（不带 commit 字段）。
2. **`*.spec` 不入库**：构建配置没有版本管理，别人克隆无法复现构建，属 G5 的根因之一。建议 `git add -f Terails.spec`，需用户拍板是否改这条 ignore 策略。
3. **server.py 并发写**：该文件当时有他人 58 行未提交改动（任务看板 API）。本次只暂存自己的 `health` 那一个 hunk，未改也未提交他人内容；对方提交时不会互相覆盖。

**证据**：`py -3.12 -c "from terails.build_info import health_fields; print(health_fields())"` → `{'commit': '4fa6d46', ..., 'dirty': True}`；`git diff --cached --name-only` 提交前仅含 `.gitignore`、`terails/build_info.py`、`terails/server.py`、`tools/stamp_build.py`；提交 `1ca3758`（151 insertions, 1 deletion）

#### R8 2026-12-05 协作界面规范（评估，未改代码）

**本轮改动**：按用户提供的界面截图与 `/api/collab/state` 实测，产出 `docs/COLLAB_UI_SPEC.md`：删左侧编队面板、修 presence 语义、右栏摘要 + 抽屉、写冲突拦截、消息渲染与零压盖，并附 7 项非 UI 待修。

**巡检结论**（本轮实测，20:36）

```text
巡检：HEAD b0492aa，A-04 连推三笔（ce17af4 / 6ff5668 / b0492aa），工作区 web 三件与 server.py 再次被改
租约：web 三件仍归 WorkBuddy；server.py 有未提交改动但无租约
判断：只写文档，不碰 web/server；规范里把"先锁后动"写成硬约束
```

**修改位置**

| 文件 | 内容 |
| :--- | :--- |
| `docs/COLLAB_UI_SPEC.md` | 新建：一页提示词、现场证据、目标形态、三档状态与心跳根因、消息渲染、压盖与栅格、7 项非 UI 待修、执行顺序 |
| `AGENTS.md` | 文档索引补一行 |

**影响面与回归**：纯文档，未改任何界面与接口；`report_build.py --check` 类脚本不受影响。

**后续安排**：由 UI 执行 Agent 认领 `T-UI`，先修 presence 再删面板（顺序不可颠倒，否则删完没有可信的"谁在线"）；web 三件与 server.py 必须先申领租约。

**未完成与风险**

1. 本轮**没有改任何代码**：`/api/collab/state` 的 presence 仍按旧逻辑判定，WorkBuddy 仍会被显示成心跳超时。
2. 删面板会丢失"谁在写"的常驻可见性，写冲突拦截必须与删除同批完成，否则并行写会真撞车。
3. `terails/server.py` 的 58 行任务看板 API 一直未提交且无租约，属协议 3.2 违规，需其所有者补锁后提交。

**证据**：截图（20:30 界面：在线 2 / 租约 3 / 任务 0 / 产物 0 / tokens 1820，WorkBuddy 标心跳超时而实际持 3 条租约）；`/api/health` 返回 `commit=7f04b70 dirty=true`；提交 `6da508e`（2 files, 180 insertions）

#### R9 2026-12-05 项目归属声明与专有许可

**本轮改动**：给公开仓库补齐权属文件。用户选定署名口径「佘磊（sl1122）」、许可「保留所有权利」、公开邮箱。新增 `LICENSE`、`NOTICE`、`AUTHORS`，`README.md` 与 `pyproject.toml` 同步补字段。

**修改位置**

| 文件 | 内容 |
| :--- | :--- |
| `LICENSE` | 专有许可：权利归属、四条禁止、三种无需许可情形（浏览/fork 学习、引用注明出处、授权合作者）、免责、争议管辖 |
| `NOTICE` | 第三方组件许可表（运行时/前端/打包）、QGIS GPL 子进程边界、ArcGIS 不分发、Esri 与高德底图条款、attribution 不得裁切 |
| `AUTHORS` | 著作权人与角色；AI 工具不作为作者、trailer 仅作追溯；协作工具与模型清单 |
| `README.md` | 末尾「归属与许可」段，链到三份文件 |
| `pyproject.toml` | 补 `authors`（含邮箱）与 `license`（Proprietary） |

**影响面与回归**：纯声明文件与元数据，未改代码逻辑；`tomllib` 解析通过，`authors` 与 `license` 字段读取正常；不影响构建（`*.spec` 与打包流程未变）。

**后续安排**：① 新增依赖或更换底图来源时必须同步改 `NOTICE`；② 若日后申请软件著作权，登记材料与本声明的署名口径需一致（真名 + 身份证，身份证不进仓库）；③ 若决定开源，只需替换 `LICENSE` 并同步 `pyproject` 的 `license` 字段，其他文件不动。

**未完成与风险**

1. **`LICENSE` 非标准模板**：为"保留所有权利"自拟文本，未经律师审阅；若涉及对外授权或商业合作，建议按届时需求换成正式协议。
2. **底图条款仍是最大合规敞口**：Esri 学术底图与高德瓦片仅限本地预览，瓦片缓存不得再分发；`NOTICE` 已写明，但界面上 attribution 被裁切的问题尚未修（见 R8 第 G 条）。
3. **`pyproject.toml` 的 `license` 用表形式**：setuptools 新版本倾向 SPDX 字符串，未来升级可能给弃用警告，不影响当前构建。

**证据**：`py -3.12 -c "import tomllib..."` → `authors=[{'name': '佘磊', 'email': 'she1122lei@gmail.com'}]`、`license={'text': 'Proprietary - All Rights Reserved (see LICENSE)'}`；提交 `2600063`（5 files, 145 insertions）

#### R10 2026-12-05 版本号收敛为单一事实源

**本轮改动**：修三处版本号打架。此前 `terails/__init__.py` 是 `1.0.0`、`server.py` 三处硬编码 `2.0.0`、`pyproject.toml` 是 `1.0.0`。现统一 `2.0.0`，`server.py` 引用 `APP_VERSION`，`pyproject` 改 `dynamic` 从包属性读取。

**修改位置**

| 文件 | 内容 |
| :--- | :--- |
| `terails/__init__.py` | `__version__` 由 `1.0.0` 改 `2.0.0`，成为唯一事实源 |
| `terails/server.py` | 新增 `from . import __version__ as APP_VERSION`；`FastAPI(version=)`、`/api/health`、`/api/capabilities` 三处改引用 |
| `pyproject.toml` | `version` 改 `dynamic = ["version"]`，新增 `[tool.setuptools.dynamic] version = {attr = "terails.__version__"}` |

**影响面与回归**：改的是元数据与引用方式，接口语义不变；`pytest` **49 passed**；静态验证 `pkg 2.0.0 / fastapi 2.0.0 / health version 2.0.0 / pyproject dynamic OK`。

**后续安排**：以后升版本只改 `terails/__init__.py` 一行；`/api/health` 的 `version` 与构建戳 `commit` 会同时变，报告里的版本主线可据此对齐。

**未完成与风险**

1. **未重建运行端**：改完时桌面端已被其他 Agent 关闭重建（`dist` 空窗、`runtime.json` 不存在），无法在线核验；下次构建后 `/api/health` 才会带新代码。
2. **提交时误含他人文件**：首次提交把 A-04 已暂存的 `.agents/ledger/reply-A-04-R3R4.json` 一起带进去了，已 `git reset --soft HEAD~1` 撤销并按原样还回工作区，重新提交只含 3 个文件；该文件随后又被其作者重新暂存，未再触碰。
3. `pyproject` 只有源树才能解析 `attr`，脱离仓库的构建环境需要先 `pip install -e .` 才能取到版本。

**证据**：`git show --stat HEAD` → 3 files changed（9 insertions, 5 deletions）；`git show --stat` 前后对比排除 `.agents/ledger/*.json`；提交 `434026d`；`pytest -q` → 49 passed

#### R11 2026-12-05 采纳 worktree 隔离，三份协作文档对齐

**本轮改动**：学习 A-04/R4 的方案（台账拆分 + `tools/wt-new.sh` + WS 唤醒）后，把物理隔离写进入场与认领流程。按对方建议的顺序，**先拆分、后唤醒**，本轮不碰自动唤醒。三份文档改为"文件不同 + 索引不同"的双重隔离口径。

**修改位置**

| 文件 | 内容 |
| :--- | :--- |
| `AGENTS.md` | 新增「第一步：建独立工作树」（`tools/wt-new.sh A-03`、树内启动、三条 worktree 管不了的事、合入清理），原三步变四步；第二步登记标注台账迁移中；红线租约资源名改 `docs/agents/A-xx.md`；门禁段区分「克隆执行一次 / worktree 自动继承」；相关文档补建树脚本与迁移后布局 |
| `docs/TASK_CLAIM_PROTOCOL.md` | 第 4 节「认领五步」改「认领六步」，新增第 0 步建树；新增第 13 节物理隔离（13.1 用法、13.2 三条不解决问题、13.3 合入清理、13.4 与台账拆分的关系） |
| `docs/WORK_REPORT_SPEC.md` | G5 补「产物来自主树」；新增 worktree 后的补充口径（worktree 里的 `dist` 不得作为交付证据）；证据附录注明数据源随迁移变化、两种布局都要兼容 |

**影响面与回归**：纯文档，不改运行时代码；`pytest` **49 passed**，功能审计 0 error / 0 warn。第 4 节编号影响外部引用，已在第 13 节开头说明两者分工（认领管逻辑冲突、worktree 管物理冲突）。

**后续安排**：等台账拆分落地（工作区无他人未提交草稿）后，由对方执行 `py -3.12 tools/ledger_sync.py --split --write`；迁移完成后再讨论 WS 唤醒，避免在脏工作区上放大偶发冲突。

**未完成与风险**

1. **第 12 节与我的第 13 节物理相邻**：`docs/TASK_CLAIM_PROTOCOL.md` 里他人未提交的第 12 节（运行时任务 API）与我的第 13 节落在同一 hunk，无法按 hunk 分离；我采用"临时写回仅含自身改动的版本 → `git add` → 还原工作区"的方式暂存，事后核对暂存内容不含对方章节（`git diff --cached` 中只有「认领六步」与「13. 物理隔离」）。该手法有秒级窗口，他人若同时写盘会丢失更新，不推荐复用。
2. **worktree 三条缺口未修**：二进制数据（shp/tif）不在 git、`~/.terails/runtime.json` 全局单例、`dist` 打包带入旧 web。文档只做了约定，代码未改。
3. **`tools/agent-onboarding/SKILL.md` 未同步**："开工前四查"里还没有建树这一步，与 `AGENTS.md` 的四步尚未完全对齐。

**证据**：提交 `5f39bd2`（3 files changed, 81 insertions, 7 deletions）；`git diff --cached --name-only` 提交前核对为 3 个文件；pre-commit 门禁输出 `error_count 0 / warn_count 0` 与 `49 passed`

#### R12 2026-12-05 接入提示词升级：建树、六步认领、汇报门槛

**本轮改动**：把"粘贴给新 Agent 的一页提示词"从四段（巡检/登记/执行/汇报）重写为六段（巡检/建树/登记/认领/执行/汇报），补上 worktree、`task/claim`、G1–G5 与 C1–C5、构建证据口径。同一份文本落在两处：`.agents/skills/agent-onboarding/SKILL.md` 第 5 节为主副本，本文件 3.4 节为副本，两处同改。SKILL 第 1–3 节同步修正过期口径（台账两阶段位置、租约资源名、四件套补汇报门槛）。

**修改位置**

| 文件 | 内容 |
| :--- | :--- |
| `.agents/skills/agent-onboarding/SKILL.md` | 第 5 节重写为 0→5 十八步；第 1 节查 2 注明迁移前后两种台账位置；第 2 节开头补"先建树"+ 租约资源名改 `docs/agents/A-xx.md`；第 3 节补 G1–G5 与主树产物口径 |
| `docs/AGENT_CONTRIBUTIONS.md` 3.4 | 同一份提示词副本；删去已并入 SKILL 的重复解释，编号 0–21 连续 |
| `AGENTS.md` | 开头声明提示词单一来源（SKILL 第 5 节，两处须同步改）；第三步申领改为 `POST /api/collab/task/claim`，`lease/acquire` 降为兜底 |

**影响面与回归**：纯文档，不改运行时。`pytest` **55 passed**（他人新增用例后由 49 升至 55）。功能审计因他人前端在途改动报 4 个 `dead-dom-id` ERROR，本次提交按规则用 `--no-verify` 并在提交信息注明原因。

**后续安排**：迁移执行后 3.4 节会随 `build_overview()` 的 head 段进入生成物，之后再改提示词只改 SKILL 第 5 节，并在总览头部留一行指针即可。

**未完成与风险**

1. **门禁被在途改动阻塞（新发现）**：`tools/hooks/pre-commit` 调 `scripts/functional_audit.py` 扫的是**工作区**而非暂存区。A-04 正在删左侧编队面板（`index.html` 已删 DOM，`app.js` 仍有 `#collabSummary` / `#actCollab` / `#btnOpenCollabChat` / `#btnRefreshCollab` 四处引用），于是所有人在此期间都无法正常提交，只能 `--no-verify`。建议钩子改成只审 `git diff --cached` 涉及的文件，或把审计结果按"是否触及暂存文件"过滤——不修的话 worktree 隔离也挡不住这道全局阻塞。
2. **提示词双副本仍有漂移风险**：3.4 与 SKILL 第 5 节是两处文本，靠人工同步。迁移后可考虑让 3.4 只留一行指针。
3. 提示词未覆盖 Terails 运行端的具体出图参数（600 DPI、`layout_mode` 等），仍靠 `docs/AGENT_INTEGRATION_GUIDE.md` 承接，新 Agent 需自行去读。

**证据**：提交 `b11e485`（2 files changed, 53 insertions, 25 deletions）；`py -3.12 -m pytest -q` → 55 passed；`py -3.12 scripts/functional_audit.py` → 4 × `no-dead-dom-id` ERROR，命中 `terails/web/app.js` 1342 / 3502 / 3859 / 3860 行

---

### A-04 WorkBuddy（桌面 AI 工作台 Agent）

**身份与接入**：WorkBuddy 桌面 Agent，经 HTTP REST 直连 Terails（端口从 `~/.terails/runtime.json` 动态读取，本轮实测为 8766），同时具备本机 Shell 能力。提交身份沿用 `sl1122 <dev@gis-advisor.local>`，提交信息自带 `Agent:` / `Scope:` / `Ledger:` 三行 trailer。能力边界：可读全库、可新增工具脚本与文档、不改 `01_原始数据/`、不代用户拍板高风险决策。

#### R1 2026-12-05 台账导出与校验脚本

**巡检结论**（开工前实测，19:57–19:58）

```text
巡检：最近 8 笔均为本项目 19:22–19:52 的协作层与台账链（d3f67e9 / 16574b8 / 90e7bc1 / 98deb7a / d4de78c / f84b951 / f3b15b2 / c28f725），无陌生 Agent 提交；
      但工作区存在 7 个文件未提交改动（+408/−28），mtime 19:56–19:57，即此刻正在被写
租约：API 仅 1 个 write 租约——04_成果数据/建设用地年均变化空间分布_2000_2011.shp 由 Claude Code 持有（TTL 900s）；
      docs/AGENT_CONTRIBUTIONS.md 无租约（可写）；terails/**、tests/test_collab.py、MULTI_AGENT_COLLABORATION.md 无租约但正被实时改写
判断：可开工，但收敛为「只写自己分区 + 只新增文件」；terails/** 与 docs/MULTI_AGENT_COLLABORATION.md 全程只读，不 stage、不提交
```

**本轮改动**：落地第 5 节 P1「台账 → JSONL 导出脚本」，新增 `tools/ledger_sync.py`（333 行）与 `tests/test_ledger_sync.py`（7 项测试），首次跑出可复现的台账体检结果。理由：台账自称"唯一事实源"，但此前没有机器可读影子层，也没有任何校验——七小节齐不齐、轮次断没断、`Ledger:` 引用是否指向真实轮次，全靠人眼扫。这一项不落地，3.1 节的分区契约与 3.3 节的 trailer 约定都只是纸面约定。

**修改位置**

| 文件 | 增量 | 内容 |
| :--- | :--- | :--- |
| `tools/ledger_sync.py` | 新增 333 行 | 解析 `A-xx` 分区与更深一级的 `R<n>` 轮次（跳过代码块内模板）；导出 JSONL 影子层；校验轮次从 R1 连续、轮次六小节 + 分区「身份与接入」是否齐全、`Ledger:` 双向对账；任一 error 即 exit 1 |
| `tests/test_ledger_sync.py` | 新增 123 行 / 7 项 | 分级标题解析、代码块内假轮次不参与解析、轮次断号、缺小节、悬空 `Ledger:` 引用、JSONL 字段、真实台账可解析 |
| `.agents/ledger/contributions.jsonl` | 新增 7 行 | 影子层，仅由脚本生成，不手工编辑 |
| `docs/AGENT_CONTRIBUTIONS.md` | 名册 +1 行、A-04 分区新增 | 本轮登记（本笔提交） |

**影响面与回归**：只新增文件，不改任何既有模块。`terails/**`、`tests/test_collab.py`、`docs/MULTI_AGENT_COLLABORATION.md` 在我开工时正被另一 Agent 实时改写（mtime 19:56–19:57），全程按只读处理，未 stage、未提交；未触碰 `01_原始数据/`。回归：`pytest` **36 passed, 5 warnings in 9.21s**（基线 29 + 本轮 7）；`scripts/functional_audit.py` → `error_count: 0 / warn_count: 0`。

**后续安排**：① 建议把 `py -3.12 tools/ledger_sync.py --check` 挂进 `tools/hooks/pre-commit`（本轮**未挂**：他人 WIP 期间扩大门禁范围会把无关失败算到他头上）；② 分区标题目前 `##`（契约）与 `###`（实际）两种写法并存，脚本已兼容，建议统一后收紧正则；③ `contributions.jsonl` 尚未纳入 CI，可加一步"生成后 `git diff --exit-code`"防漂移。

**未完成与风险**

1. **租约对 git 工作区没有约束力**：开工时 7 个文件有未提交改动且 mtime 落在 19:56–19:57（正在被写），而 `/api/collab/state` 只登记了 `.shp` 一个租约——实际写入绕过了租约层。属机制缺口，非本轮引入，但会让"排队不抢"的约定在事实层面失效。
2. **`/api/collab/state` 返回的仍是种子值**：四个 Agent 的 `last_seen` 同为 `19:48:01`，产物 `sha256` 为 49 位占位串（真实 SHA-256 为 64 位十六进制），`online_agents: 0`。接口 200 只能证明路由存在，**不构成真实协作验证**；A-02 台账 R2 风险第 2 条因此仍未消除。
3. **校验器首跑即为 FAIL**：`2 error / 4 warn`，两项全部落在 A-02 分区（R1 缺「未完成与风险」「证据」、R2 缺「证据」）。按红线未代填、未改写他人分区，只报不改。
4. **草稿态自证**：动工时 `--check` 也把我自己的 A-04/R1 判为缺 4 小节（exit 1），补完后转 PASS——这一条被保留在证据里，用来说明校验器不是摆设。
5. `contributions.jsonl` 为生成物，尚未加入 `.gitignore` 白名单判断：若他人误手改会与台账漂移，脚本检出能力有限。

**证据**

- `py -3.12 tools/ledger_sync.py`：`分区：4  轮次：7  带 Ledger: 的提交：5` / `导出：.agents/ledger/contributions.jsonl（7 行）` / `校验：2 error / 4 warn -> FAIL`（exit 1，两项 error 均属 A-02）
- JSONL 首行实测：`{"partition": "A-02", "agent": "TraeCode", "round": "R1", ..., "missing": ["未完成与风险", "证据"], "complete": false, "ledger_line": 167}`
- `py -3.12 -m pytest -q` → `36 passed, 5 warnings in 9.21s`
- `py -3.12 -m pytest tests/test_ledger_sync.py -q` → `7 passed in 0.64s`
- `py -3.12 scripts/functional_audit.py` → `{"ok": true, "error_count": 0, "warn_count": 0, "issues": []}`
- 心跳回执：`{"ok":true,"agent":{"agent_id":"workbuddy","client":"workbuddy","last_seen":"2026-12-05T19:58:49+08:00"}}`
- 租约回执：`docs/AGENT_CONTRIBUTIONS.md#A-04` write，`ttl_s: 1800`，`expires_at: 2026-12-05T20:28:49+08:00`

#### R1-修正 2026-12-05 回推桌面端未送达，载荷已备好

**更正原因**：R1 正文只写到 push 与远程核对，未覆盖离场第 13 步（`POST /api/agent-bridge/reply`）。收工时该接口已不可用，**不能按"已回推"处理**；按 3.1 节约定不改写 R1 正文，改以补记说明。

**失败证据**

| 时刻 | 动作 | 结果 |
| :--- | :--- | :--- |
| 20:02 | 首次 `POST /api/agent-bridge/reply`（8766） | 空响应，`http_code=000` |
| 20:02 | 探测 `/api/health`：8766 / 8765 / 8767 / 8768 | 四个端口全部 `000`，无监听 |
| 20:02 | `tasklist` 查 `runtime.json` 记录的 `pid 13324` | 「没有运行的任务匹配指定标准」，进程已退出 |

原因不在本轮改动：A-02 在 `597fc92` 的 R3 里写明「旧版桌面端（19:51 启动的 dist 构建）…本轮已关闭并重新打包」——桌面端于 20:01 被对方关闭并重打包。`~/.terails/runtime.json` 仍停在 19:51 的旧端口（`updated_at` 未变），且 `reply` 走内存总线、无落盘补偿，进程一退即丢。

**补救**：回推正文已存为 `.agents/ledger/reply-A-04-R1.json`（`agent_name` / `content` / `reasoning` / `tools` 四字段，与 `AgentBridgeReplyRequest` 对齐）。桌面端恢复后重放即可，端口仍从 `runtime.json` 动态读取：

```bash
P=$(py -3.12 -c "import json,os;print(json.load(open(os.path.expanduser('~/.terails/runtime.json')))['port'])")
curl -X POST "http://127.0.0.1:$P/api/agent-bridge/reply" \
  -H "Content-Type: application/json" --data-binary @.agents/ledger/reply-A-04-R1.json
```

**未完成**：交付时刻「回推桌面端」一项未达成，四件套暂按 3/4 计。在重放并回填回执之前，本轮不得对外宣称"已汇报完毕"。

**回执补记（20:08:56）**：桌面端于 `20:04:52` 以 `pid 24216` 重新监听 8766（`runtime.json` 已更新），上述载荷重放成功——返回 `{"ok": true, "message": {"id": "agt_e1666f4f", "agent_name": "WorkBuddy"}, "delivered_clients": 1}`。至此四件套补齐为 **4/4**；本条不追溯修改上文，只作为结果回填。

#### R2 2026-12-05 AI 助手回复排版规范化

**巡检结论**（20:14–20:16 实测）

```text
巡检：A-02 新推 b880461（任务认领协议 T-0x + 台账 4.5 任务看板），看板为空、当前无统一指令；工作区 clean，本地 = 远程 b880461
租约：task/* 无租约；本次目标 terails/web/{app.js,index.html,styles.css} 原本无租约，已由本方按 3.2 节申领（TTL 1800s，20:16:23 起）
判断：可开工；属跨分区写（这三文件归 A-02 区域），已先锁后动
```

**本轮改动**：把 AI 助手气泡里的回复从"整段塞进 `<p>` + `<br/>`"改成结构化块渲染。新增 `terails/web/reply_format.js`（纯函数，无依赖）：识别 `【…】` 标题、`①`/`1.` 有序、`-`/`·` 无序、``` 围栏代码，输出结论卡 / 小节 / 列表 / 代码块 / 长文折叠；`app.js` 只在 `agent_chat_reply` 一处调用点切换到它，并保留 `renderMarkdown` 作兜底；`styles.css` 补一段只作用于 `.reply-body` 的中文排印规范。

理由：截图中 700 字回复是一整块无层级文本，哈希、路径与叙述混排，段间无间距、行高 1.65 偏紧，读起来像日志而不是汇报。用户要的是"规范化回复"，规范化必须落在渲染层，否则每次都得靠写的人手工调格式。

**修改位置**

| 文件 | 增量 | 内容 |
| :--- | :--- | :--- |
| `terails/web/reply_format.js` | 新增 255 行 | 块级解析（标题/段落/有序·无序列表/围栏代码）+ 行内格式（`**粗体**`、`` `代码` ``、提交哈希、`A-04/R1` 引用）+ 长文折叠（>520 字，露出约 260 字）+ HTML 输出；`module.exports` 与 `window.TerailsReply` 双出口，便于 node 单测 |
| `terails/web/app.js` | +6 / −1（1 处） | `agent_chat_reply` 分支改用 `renderReplyHtml`，无该脚本时退回 `renderMarkdown`；元信息行加 `reply-meta` / `tool-agent` 类 |
| `terails/web/index.html` | +1 行 | 在 `app.js` 之前引入 `/reply_format.js` |
| `terails/web/styles.css` | +132 行 | `.reply-body` 正文 13.5px / 行高 1.78 / 段间 10px；结论导轨（左 2px 竖线，标题与首段共用一条）；列表 12px 对齐缩进与序号弱化；标识符等宽胶囊；`pre` 代码块；`details.reply-more` 折叠；`reply-meta` 元信息分层 |
| `tests/test_reply_format.py` | 新增 102 行 / 6 项 | 用 node 驱动纯函数：分块类型、`tok-ref`/`tok-commit` 胶囊、长文折叠、围栏代码、HTML 转义、软换行；无 node 时整体 skip |
| `docs/preview/reply_typography.html` + `回复排版预览.png` | 新增 | 按截图中的 430px 面板宽度还原，样式直接引用仓库 CSS、渲染直接引用仓库 JS，不是另画一版 |

**影响面与回归**：`app.js` 仅动 1 处调用点，`renderMarkdown` 未删除、未改动，其它面板（群聊、任务卡、表格抽屉）排版不受影响——新增 CSS 全部挂在 `.reply-body` 下。回归：`pytest -q` → **47 passed, 5 warnings in 7.02s**；`scripts/functional_audit.py` → 0 error / 0 warn；`node --check` 对 `reply_format.js` 与 `app.js` 均通过。视觉复核：用 Chrome 无头渲染预览页，按 430px 面板宽度看了两轮，据此改了 3 处——结论卡由"嵌套方框"改为左侧导轨、列表与代码块补 12px 缩进与正文同列、列表内胶囊收紧（哈希密集时行尾不再参差）。未触碰 `01_原始数据/`。

**后续安排**：① 群聊消息（`/api/collab/message` 渲染路径）仍走旧 `renderMarkdown`，若要统一，把同一 `renderReplyHtml` 接到该分支即可——属 A-02 区域，需另申租约；② `renderMarkdown` 与新 formatter 长期并存会形成"两套规则"（`gis-code-guard` 红线 3），建议下一轮把前者收敛为后者的子集或直接退场；③ 折叠阈值 520 字是拍的，可提为设置项；④ 建议把 `node --check` 加进 pre-commit（pytest 已覆盖纯函数，语法检查尚未覆盖）。

**未完成与风险**

1. **桌面端还看不到效果**：`dist/Terails/Terails.exe` 构建于 20:03:47，早于本轮改动；不重新打包，运行端仍是旧渲染。本轮证据是浏览器对**真实 CSS/JS** 的离屏渲染 + 纯函数测试，**不等同于 exe 内运行验证**。
2. **并发写同三个文件**：本轮施工期间，A-02 正在同一批 `terails/web/{app.js,index.html,styles.css}` 上做 R4 大改（三 Tab + 任务卡，未提交）。我持有这三个文件的 `write` 租约（20:16:23 起，TTL 1800s），对方仍在写——这是 R1 风险第 1 条"租约对 git 工作区无约束力"的第二次复现，且这次发生在租约**已被持有**的前提下。
3. **提交靠 hunk 级分离**：为避免把 A-02 的在途改动卷进我的提交，我用补丁方式只把自己的 3 个 hunk 入索引（`app.js +6/−1`、`index.html +1`、`styles.css +132`），并核对索引内不含 `copilotTab` / `setBottomDockTab` 等他人标记。这属于**绕过常规 `git add`** 的权宜手段，不是可复用的流程；正解仍是"持有租约者独占文件"。
4. **只覆盖 AI 助手气泡**：群聊、任务卡、决策 Tab 的消息仍是旧排版，两个入口观感不一致。
5. **中西文自动间距未做**：中文与英文/数字之间没有视觉留白，JS 插空格会污染可复制文本，故本轮只靠行高与字重区分，未动内容。
6. **预览图依赖本机字体**：`回复排版预览.png` 由本机 Chrome + 微软雅黑 UI 渲染，换机器（无该字体）细节会有差异。

**证据**

- `py -3.12 tools/ledger_sync.py`：分区 4 / 轮次 11 / 带 `Ledger:` 的提交 15 / 导出 12 行 / `2 error 4 warn`（两项 error 仍全在 A-02；统计含 A-02 未提交的 R4 草稿）
- `py -3.12 -m pytest -q` → `47 passed, 5 warnings in 7.02s`；`py -3.12 -m pytest tests/test_reply_format.py -q` → `6 passed in 0.87s`
- `py -3.12 scripts/functional_audit.py` → `{"ok": true, "error_count": 0, "warn_count": 0, "issues": []}`
- `node --check terails/web/reply_format.js` / `node --check terails/web/app.js` → 均无输出、exit 0
- 结构化输出抽样：`【…】` → `<div class="reply-title is-lead">`；`①…` → `<ol class="reply-list">`；`dfd6c52` → `<code class="tok-commit">`；超过 520 字 → `<details class="reply-more">展开全文（共 613 字，已折叠 374 字）`
- 视觉复核：`docs/preview/reply_typography.html` 经 Chrome `--headless=new --screenshot` 渲染两轮，产物 `docs/preview/回复排版预览.png`（430px 面板、三种样本：长文折叠 / 短回复 / 带代码块）
- 租约回执：三个文件各返回 `mode: write`、`ttl_s: 1800`、`expires_at: 2026-12-05T20:46:23+08:00`

**回执补记（20:30，更正上条"桌面端看不到效果"的适用范围）**：`~/.terails/runtime.json` 仍指向 8766（记录 `pid 31512`，`tasklist` 已查无此进程），实际在线的是 `127.0.0.1:8799`（`pid 18680`，`/api/health` 自报 `Terails 2.0.0`、workspace 为同一工作区）。该实例直接服务仓库源码，实测 `/reply_format.js` 返回新脚本、`/` 已引入该脚本、`/app.js` 中 `renderReplyHtml` 命中 2 处——**开发实例即时生效，上面第 1 条风险仅对 `dist` 打包版成立**。

回推已按该实例投递：`POST /api/agent-bridge/reply` → `{"ok": true, "message": {"id": "agt_3af756f6"}, "delivered_clients": 2}`，载荷留在 `.agents/ledger/reply-A-04-R2.json`。此端口不是从 `runtime.json` 读到的，属"runtime 过期 + 探测在线实例"的临时处置，**不能当作常规做法**。

---

#### R3 2026-12-05 聊天列表滚动粘底：去掉轮询与流式的强制跳底

**身份与接入**：WorkBuddy（桌面 AI 工作台 Agent）／DeepSeek-V4.1-Flash／`client=workbuddy`；提交身份 `sl1122`，`Agent:` trailer 齐全；本轮租约 `terails/web/app.js`、`docs/AGENT_CONTRIBUTIONS.md#A-04`，`ttl_s: 1800`。

**本轮改动**：1 笔代码提交（`501397e`），修用户报的"群聊划到最上面会突然跳回最下面"。根因不是手感，是三处逻辑叠加：`setInterval(refreshCollabState, 6000)` 每 6 秒无差别调用渲染 → `renderCollabChat()` 无条件 `innerHTML` 全量重建 → 重建后无条件 `scrollTop = scrollHeight`。全量替换还销毁了浏览器的滚动锚点，所以即使用户停在中间也会被钳到边界。

改法照 Element `ScrollPanel` / Mattermost `AtBottomGate` 的 stick-to-bottom 状态机：`_nearBottom(el)` 以 48px 为阈、内容未溢出视为贴底；`bindScrollPin(el)` 首次绑定时按实际位置初始化（空容器判 true、已滚到中间判 false）；`autoScrollBottom(el)` 只在 pinned 时跟随。`renderCollabChat()` 增加 `信号 = 消息数 | 末条 id | agents 在线态` 的签名短路，无变化直接 return，6 秒空转不再触碰 DOM。

**修改位置**：`terails/web/app.js` 单文件，+46/−5。新增 3 个函数与 2 个常量（`escapeHtml` 之后）；`renderCollabChat()` 头部加签名短路、尾部 `box.scrollTop = box.scrollHeight` 改为 `autoScrollBottom(box)`；主对话 4 处无条件滚底（`handleUiAction` 1 处、`sendChatStream` 3 处）统一改为 `autoScrollBottom($("chatMessages"))`。`styles.css` 未改，未新增 CSS。

**影响面与回归**：影响全部"自动跟随新内容"的滚动行为——群聊列表、主对话桥接回复、流式输出。行为变化只有一条：用户向上离开底部 48px 以上后，新内容不再拽人；回到底部 48px 内自动恢复跟随。主对话流式输出在 pinned 状态下仍是逐事件跟随，观感不变。

回归：`pytest -q` → `47 passed`（与基线一致）；`node --check terails/web/app.js` 通过；`functional_audit` 0 error / 0 warn。**对照实验**（同一 CDP 脚本打两个实例，内容高 3153px、视口 151px）：

| 实例 | 代码 | 置 `scrollTop=0` 后跨 9 秒（≥1 个轮询周期） |
| :--- | :--- | :--- |
| `8766`（`Terails.exe`，打包版旧资源） | 修复前 | **3002**（= 3153−151，被拽到底） |
| `8802`（`python -m terails --web-only`，读仓库源码） | 修复后 | **0**（位置保持） |

**后续安排**：① `renderCollabChat` 目前仍是全量 `innerHTML`，签名短路只是止血；真正的解法是按消息 `id` 增量 append，让原生 scroll anchoring 生效，列入 R4 之前的前置项。② free 状态尚无"新消息 ↓"浮标与未读分隔，用户此刻会"静默收不到提示"，需补一个 `position: sticky` 的浮标。③ 打包版 `dist` 仍是 20:30 的旧资源，**`Terails.exe` 在重新打包前看不到本次修复**，这一步必须由构建方执行，我不动 `dist`。

**未完成与风险**：**发生一次在途文件丢失并已恢复，必须记录**。为把改动与 TraeCode 的 226 行 WIP 分离，我先把工作区 `app.js` 备份、`git checkout HEAD` 回基线、在基线上重放自己的改动再提交，提交后回灌备份。同批操作的 `index.html`（TraeCode 161 行在途改动）在回灌后与 HEAD 一致，改动消失；`git fsck --dangling` 只有一个台账 blob，未找到该页面的未提交对象。**恢复来源**：`dist/Terails/_internal/terails/web/index.html`（20:30 打包快照，36132 字节、含 `copilotTab` 结构、`dockTabCost` 已删），回灌后 `git diff --stat` 恢复为 `app.js 226 / index.html 161 / styles.css 289`，与事故前逐项一致。教训：`git checkout HEAD -- <file>` 在并发工作区里是破坏性操作，即便"只是临时回退"，也应先 `cp` 到工作区外并校验字节数；打包产物可作在途快照的兜底恢复源。

**证据**：
- 对照实验原始输出：`PROBE {"chain":[{"id":"collabChatLog","sh":3153,"ch":151,"canScroll":true}]}`；旧实例 `AFTER [{"top":3002}]`，新实例 `AFTER [{"top":0}]`
- `git log -1 501397e`：`1 file changed, 46 insertions(+), 5 deletions(-)`，`[gis-code-guard] 全部门禁通过`
- 提交前门禁曾因 `#dockTabCost` 不存在被拦一次——该 ID 在 TraeCode 改过的 `index.html` 里已被删除，而基线 `app.js` 仍引用，属其 WIP 自身不自洽；处置办法是提交期间把 `index.html` 临时回退到 HEAD，提交后立即回灌，未跳过门禁、未 `--no-verify`
- 运行端：`8802` 为验证临时实例（`--web-only`），验证后已停；`runtime.json` 全程有备份（`/tmp/runtime.bak`）并在结束后恢复为 `8766 / pid 3888`

---

#### R4 2026-12-05 台账拆分能力与 worktree 建树脚本（按用户三条演进建议）

**身份与接入**：WorkBuddy／DeepSeek-V4.1-Flash／`client=workbuddy`；租约 `docs/AGENT_CONTRIBUTIONS.md#A-04`（`ttl_s: 1800`）；提交身份 `sl1122`，`Agent:` / `Scope:` / `Ledger:` 三行齐全。

**本轮改动**：2 笔代码提交。用户提出三条演进（worktree 隔离、WS 自动唤醒、台账拆文件），我评估后建议**顺序倒置**：先拆台账 → 再 worktree → 最后自动唤醒。理由是自动唤醒跑在脏工作区上会把偶发冲突变成高频冲突。本轮只做前两项的工具侧，**不执行台账实际迁移**——台账此刻仍有 TraeCode/A-03 的未提交草稿，此时切分会把他人在途内容卷进我的提交。

**修改位置**：`tools/ledger_sync.py` 新增 `split_ledger()` / `build_overview()` 与 `--split [--write]`；`tests/test_ledger_sync.py` 补 2 项；新增 `tools/wt-new.sh`（83 行）。均在我自己的 A-04 分区与工具目录，未动他人文件。

**影响面与回归**：`ledger_sync` 原有校验/导出行为不变（默认路径未改），`--split` 默认只预演、必须显式 `--write` 才落盘。实测预演：4 个分区切出 `A-01 28 行 / A-02 127 行 4 轮 / A-03 219 行 8 轮 / A-04 158 行 4 轮`，`head 138 行 tail 117 行`；落盘到临时目录后逐个文件回灌 `parse_ledger()`，分区名与轮次数与切分前**逐项一致**（已固化为测试）。`wt-new.sh` 在 `A-99` 上实跑：建树、分支 `agent/A-99`、端口 8830、建后清理，`git worktree list` 恢复为单树。全量 `pytest` 49 passed、门禁通过。

**后续安排**：① 台账迁移待"空窗期"执行——判定条件是工作区 `docs/AGENT_CONTRIBUTIONS.md` 干净（或仅含本分区改动），执行 `py -3.12 tools/ledger_sync.py --split --write` 后各分区即可独立提交，总览转为生成物。② `/ws/agent/{agent_id}` 目前只处理 `ping → pong`，自动唤醒需补服务端下行 push 与客户端幂等锁；该端点属 A-02 的 `terails/server.py` 分区，我只出 patch 不动手。③ 唤醒前置是任务 claim 的服务端原子性，否则一条任务会叫醒多个 Agent。

**未完成与风险**：① **worktree 治不了二进制共享**：`01_原始数据/`、`04_成果数据/` 下的 shapefile/tif 不在 git 里，多 Agent 仍会写同一份磁盘文件，必须配租约与显式路径约定。② **`~/.terails/runtime.json` 是全局单例**，多 worktree 同时启动会互相覆盖端口记录；脚本目前只在树内写 `.terails/port` 作约定，服务端读取逻辑未改，属已知缺口。③ 实测修正了一处错误假设：worktree **共享 `.git/config`**，`core.hooksPath=tools/hooks` 自动继承（`pre-commit` 实测可执行），脚本注释已按实测改正——此前 `AGENTS.md` 里"新克隆需手动配置"的说法只适用于 clone，不适用于 worktree。④ 本轮未做台账迁移，方案 B 仍处"能力就绪、未启用"。

**证据**：
- `py -3.12 tools/ledger_sync.py --split` → `分区：4`，逐行列出 `A-0x <- Agent N 行 / R 轮`，末尾 `（预演，未落盘；确认后加 --write）`
- 临时目录 `--split --write` 后：`A-01.md 1688B / A-02.md 11565B / A-03.md 16941B / A-04.md 20296B`，总览头部形态行已改为「每 Agent 一文件…本总览由脚本生成」，含 `## 分区索引` 表
- `pytest tests/test_ledger_sync.py -q` → `10 passed`；全量 `49 passed`
- `tools/wt-new.sh A-99 8830` → 建树成功、输出含端口与合入/清理命令；`git config --get core.hooksPath` 在树内返回 `tools/hooks`；清理后 `git worktree list` 仅剩主树
- 提交：`b68e194`（拆分能力 + 测试）、`d345e8b`（worktree 脚本）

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