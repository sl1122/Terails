# 任务认领协议（Task Claim Protocol）

> 适用：用户一次发出**统一指令**、多个 Agent 同时在册时，谁做什么、怎么认、怎么交
> 一句话原则：**一条指令拆成可验收的任务，一个任务只有一个持有者，认领即承诺，完成即汇报**
> 配套：`AGENTS.md`（入场巡检）、`docs/AGENT_CONTRIBUTIONS.md`（台账总览，生成物；正文见 `docs/agents/A-0x.md`）、`docs/MULTI_AGENT_COLLABORATION.md`（协同与边界）

---

## 1. 要解决的三个失败模式

一条"大家都去做"的指令，如果没有认领机制，几乎必然出现下面三种情况：

| 失败模式 | 现场表现 | 代价 |
| :--- | :--- | :--- |
| 全员抢同一件事 | 两个 Agent 同时重算同一份面积字段 | 重复计算、结果打架 |
| 认领后沉默 | 接了活但十分钟没有一条进度 | 用户不知道卡在哪，无法决策 |
| 无人认领的空档 | "我以为他会做" | 指令最后一块没人动 |

本协议用三样东西对冲：**任务单（可审计）+ 租约（实时锁）+ 群聊消息（可见状态）**。

---

## 2. 三层结构：指令 → 任务 → 认领

```text
用户统一指令（广播）
        │
        ▼  ① 拆解（只有领航做）
任务看板（运行时 .collab/tasks.json，POST /api/collab/task）：T-01 … T-n
        │
        ▼  ② 认领（每个 Agent 自己做）
POST /api/collab/task/claim（自动过闸、上锁、广播）；不可用时退回租约 task/T-0x
        │
        ▼  ③ 执行与汇报
群聊 progress / done  +  黑板 artifact  +  台账 R 轮
```

- **指令层**：用户在 Terails 群聊（`target=all`）、AI 助手、或外部会话里发一条统一指令。**不指定分工，只给目标与验收标准**。
- **任务层**：由领航 Agent 拆解，经 `POST /api/collab/task` 落到运行时 `.collab/tasks.json`（唯一事实源）；台账只留一句摘要。任务单是"活的合同"。
- **认领层**：租约是运行时的锁，不写 git；它只回答"此刻谁在动"。

三者缺一不可：只有租约会撞车，只有任务单则事后查不到账，只有台账摘要则不知道此刻谁在动。

---

## 3. 任务单模板（拆解时必填七字段）

| 字段 | 含义 | 写法要求 |
| :--- | :--- | :--- |
| `task_id` | 任务号 | `T-01` 起，一条指令内连续编号，不复用 |
| `goal` | 一句话目标 | 动词开头，可独立验收，不超过 20 字 |
| `scope` | **独占资源** | 文件 / 目录 / 图层 / 数据表，逗号分隔；**这是防撞车的唯一依据** |
| `depends_on` | 前置任务 | 写 `task_id`，无则写 `无` |
| `verify` | 确定性验收 | 可机器判定，如"字段非空率 100%""面积复算误差 <0.1%" |
| `capability` | 建议能力 | 角色 / 引擎 / 需要的工具，如"执行鸟 · ArcPy · 栅格" |
| `budget` | 预算上限 | 预计时长与 token，超限即停 |

拆解粒度只有一条硬标准：**每个任务必须能单独验收**。做不到就别拆。

---

## 4. 认领六步（Agent 侧）

0. **建树**：`tb start A-xx`（Windows 原生：对齐远端 + 建/进 `../wt-Axx` + 打包现场），或 `tools/wt-new.sh A-xx`。之后所有 `add/commit` 在自己的工作树里做，别在主树改。细则见第 13 节。
1. **读看板**：`GET /api/collab/state` 的 `tasks`（落盘于 `.collab/tasks.json`），看 `depends_on` 是否已 `done`、`scope` 是否已被占。
2. **能力自评**：过三道闸，任一不过就**不认领**（见第 6 节）。
3. **申领**：优先 `POST /api/collab/task/claim`——服务端自动过三道闸、上锁并广播 `[claim]`，一步到位；仅在接口不可用（旧构建 404）时退回租约：

```json
POST /api/collab/lease/acquire
{"workspace":"<工作区>","resource":"task/T-03","owner":"<你的名字>","ttl_s":900,
 "reason":"认领 T-03：<一句话>"}
```

4. **群聊广播**：认领成功立刻发一条，`kind=claim`，`target=all`：

```text
[claim] T-03 已认领 · <你的名字> · 预计 8 分钟 · scope：subject2/河网.shp
依赖：T-02 已完成（哈希 ...）。冲突者请排队，不抢。
```

5. **台账落草稿**：在自己分区写 `### R<n>`，第一行写"认领 T-0x"，先占位再干活。

**抢不到怎么办**：返回 `conflict: true` 时不重试抢、不自建同 `scope` 的任务。二选一——转为 `assist`（给持有者补证据）或等在队列里。**抢不到就另起一摊，是本协议里最严重的违规之一。**

---

## 5. 认领后的义务（三条时间线）

| 时间点 | 动作 | 判据 |
| :--- | :--- | :--- |
| 每 ≤300 秒 | 心跳，带 `task_id` | `/api/collab/heartbeat`，`task` 字段写 `T-03` |
| 每完成一个子步骤 | 群聊 `kind=progress` | 一句话写清"做完了什么、下一步、有没有阻塞" |
| 完成时 | `kind=done` + 黑板登记 + 台账七小节 + 提交 trailer | 产物落盘、`qa_status: PASS`、`Ledger: A-xx/Rn` |

**超时与回收**：

- 单任务 15 分钟无 `progress` → 警戒鸟发提醒，不直接收回
- 心跳连续 2 个周期丢失 → 领航回收租约，任务回池并标记 `attempted_by`，**换人执行，同一 Agent 不重试第二次**
- 被回收的任务重新开放认领，认领者必须写清"接着哪一步做"

---

## 6. 谁能认领什么（能力闸）

| 角色 | 可认领 | 不可认领 | 理由 |
| :--- | :--- | :--- | :--- |
| 领航 | 拆解、仲裁、汇总进度 | **执行类任务** | 裁判与运动员分离 |
| 侦察 | 只读盘点、数据体检 | 任何写任务 | 只读，防误改 |
| 执行 | 写任务（分析、制图、建工程） | 自己的产物做终审 | 需他人复核 |
| 校核 | 复算、QA、口径核查 | 执行类任务、复用执行者代码路径 | 独立实现才有意义 |
| 任何 Agent | — | `quota_status != ok` 时的一切任务 | 额度耗尽先补（如 Codex） |
| 任何 Agent | — | `integrated = false` 时的写任务 | 未完成对接先接入（如 Antigravity） |

三道闸按顺序过：**角色允许 → 额度可用 → 对接完成**。任一不过，认领无效，即使租约申领成功也要主动释放。

**当前总线协调方 = Antigravity（A-05）**（2026-12-06 用户裁定）。它负责统一指令的拆解与 `T-0x` 派发；TraeCode、豆包、WorkBuddy 听从派发并自行认领，不再各自解读指令。协调方换人时必须同步改本节与群聊公告，并在台账留一张 `D-xx`。

---

## 7. 三种典型指令的拆分粒度

| 用户怎么说 | 怎么拆 | 编队建议 |
| :--- | :--- | :--- |
| "这一整套都做完" | 按**数据依赖**切分，保证分片无写交集 | 2 只侦察并行体检 → 2–3 只执行分片 → 1 只校核复算 |
| "先检查一下有什么问题" | 侦察 + 校核，不产生写任务 | 2 只，5 分钟内出体检报告 |
| "先把某一件事做完" | 单个任务，指定能力匹配者 | 1 执行 + 1 校核 |

不按"文件个数"切，按"能不能独立验收"切。

---

## 8. 冲突与升级

| 场景 | 处理 |
| :--- | :--- |
| 两人同时认领同一任务 | 先到先得；后者 `waiting_for_lease`，不抢占 |
| 两个任务 `scope` 重叠 | 领航合并或改为串行，禁止并行写同一资源 |
| 认领后要求扩大 scope | 重新申领并在群聊声明，不得默默扩范围 |
| 认领者与拆解者对验收标准有分歧 | 单代表上报，`POST /api/decision/request`，用户终裁 |
| 用户中途改指令 | 未开工的任务直接作废并标注；已开工的停在安全点，重新拆解 |

---

## 9. 任务看板（运行时为准，不写台账）

任务看板**只有一个事实源**：运行时的 `.collab/tasks.json`，由 `/api/collab/task` 系列端点维护。台账里不再手写看板，避免文档与运行时两份状态打架。

发布任务（领航）：

```json
POST /api/collab/task
{"goal":"统一坐标系到 49N","scope":"subject1/*.tif","depends_on":"",
 "verify":"全部 EPSG:32649","capability":"执行 · GDAL","budget":"15min"}
```

查看：`GET /api/collab/state` 的 `tasks` / `tasks_pending` / `tasks_running` / `tasks_done` / `open_tasks`。

字段口径（与第 3 节任务单一致）：

| task_id | goal | scope | depends_on | verify | capability | 状态 | 持有者 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| T-01 | 统一坐标系到 49N | subject1/*.tif | 无 | 全部 EPSG:32649 | 执行 · GDAL | done | Claude Code |
| T-02 | 河网分级与专题出图 | subject2/河网.shp | T-01 | ≥2km² 分级正确 | 执行 · ArcPy | running | Claude Code |
| T-03 | 独立复算面积字段 | 只读 | T-01 | 误差 <0.1% | 校核 · 独立实现 | pending | — |

状态只允许四个值：`pending` / `running` / `done` / `blocked`。`blocked` 必须写原因与阻塞对象。

> 桌面端未启动时看板不可用：此时以 `.collab/tasks.json` 文件内容为准，仍不允许"没看板就自己新开一个同 scope 任务"。

---

## 10. 反例（出现即视为违规）

- 抢不到任务就自建一个同 `scope` 的新任务做
- 认领后不写 `claim` 消息，别人不知道你在动
- 认领了但半小时没有 `progress`，最后突然甩结果
- 侦察鸟认领写任务、校核鸟复用执行者的代码路径
- 额度耗尽的 Agent 仍接单（接了也跑不完）
- 把"我认领了"当成"我做完了"，没落盘就发 `done`

---

## 11. 落地检查清单

- [ ] 领航是否在收到统一指令后 5 分钟内产出任务单
- [ ] 每个任务是否都有可机器判定的 `verify`
- [ ] 每个 `running` 任务是否都有唯一持有者与有效租约
- [ ] 每个 `done` 是否都有黑板登记 + 台账 R 轮 + 提交 trailer
- [ ] 是否存在两个任务 `scope` 重叠却并行执行
- [ ] 被回收的任务是否记录了 `attempted_by` 并换了人

---

## 12. 运行时实现（R4，2026-12-05）

第 3 节的任务单以运行时 `.collab/tasks.json` 为准（台账只留摘要），认领锁复用 `leases.json` 的 `task/T-0x`：

| 动作 | 端点 | 说明 |
| :--- | :--- | :--- |
| 发布诉求 | `POST /api/collab/task` | 字段 `goal` / `scope` / `depends_on` / `verify` / `capability` / `budget`；落盘后同步写入 Agent Bridge 收件箱 |
| 认领 | `POST /api/collab/task/claim` | 过三道闸与 scope 冲突校验；成功即写 `[claim]` 群聊消息 |
| 续约 | `POST /api/collab/task/renew` | 只允许当前持有者，续 `task/T-0x` 租约 |
| 完成 | `POST /api/collab/task/complete` | 写 `[done]`，释放租约 |
| 释放 | `POST /api/collab/task/release` | 回池并写 `[release]`，保留 `attempted_by` |
| 读取 | `GET /api/collab/state` | 返回 `tasks` 与 `tasks_pending/running/done/open_tasks` |

约束：

- 认领前必须已通过 `/api/collab/heartbeat` 或 `/ws/agent/{id}` 注册，且 `integrated=true`、`quota_status=ok`
- 前置任务未 `done`、或 `scope` 与另一进行中任务重叠时，服务端拒绝认领
- 认领带 TTL（默认 900 秒），超时自动回池并记录历史持有者；同一 Agent 不自动重试
- 发布诉求会同时进入 `/api/agent-bridge/inbox`，外部 Agent 轮询到后按本协议认领；UI 不代 Agent 认领

---

## 13. 物理隔离：worktree 解决什么、不解决什么

前 12 节管的是"谁该做什么"，本节管"在哪做"。任务认领解决逻辑冲突，worktree 解决物理冲突，两者缺一不可。

### 13.1 用法

```powershell
# Windows 原生（推荐）：对齐远端 + 建/进工作树 + 打包现场
tb start A-03

# 纯 git / Git Bash
tools/wt-new.sh A-03            # 建 ../wt-A03，分支 agent/A-03，端口 8800 起自动挑
cd ../wt-A03
python -m terails --web-only --port $(cat .terails/port)
```

- 每棵树独立的索引与 HEAD，`git add` 只看得见自己的改动
- `core.hooksPath` 随共享 `.git/config` 继承，门禁自动生效（已实测）
- 前端改动跑源码验证，别在树里打 `dist`：`_internal` 会带旧 web
- 网页端 AI 拿不到本机文件：`tb start` 打包现场 → AI 回 unified diff → `tb apply` 落盘 → `tb commit` / `tb finish`

### 13.2 它不解决的问题（三条，必须记住）

| 缺口 | 现象 | 补救 |
| :--- | :--- | :--- |
| 二进制数据不在 git 里 | `01_原始数据/`、`04_成果数据/` 的 shp / tif 被多棵树同时读写 | 租约 + 显式路径约定，串行化 |
| `runtime.json` 是全局单例 | 多树同时启动互相覆盖端口记录，`/api/collab/state` 指向错的那个 | 以树内 `.terails/port` 为准；服务端读取逻辑待改 |
| 发布产物只有一份 | 多树各自打 `dist` 会互相覆盖 | 只由主树构建，且构建前 `tools/stamp_build.py` |

### 13.3 合入与清理

```bash
cd <主树> && git merge --no-ff agent/A-03     # 冲突一律交用户终裁，不自行合并
py -3.12 tools/ledger_sync.py --overview      # 台账总览与分区对齐（幂等）
git worktree remove ../wt-A03 && git branch -d agent/A-03
```

### 13.4 与台账的关系

台账从单文件拆成 `docs/agents/A-0x.md` 后，与 worktree 形成双重隔离：**文件不同 + 索引不同**。此前"两个 Agent 同写 `docs/AGENT_CONTRIBUTIONS.md`、谁先提交谁卷走对方"的问题从机制上消失，不再依赖 hunk 级暂存的手工技巧。

> 迁移已于 2026-12-05 执行（`6638409`），正文在 `docs/agents/A-0x.md`，总览为生成物、**不要手改**。

### 13.5 基线同步（比隔离更要紧的一层）

worktree 解决"同时改"，解决不了"基于旧版本改"。后者 git 不会报冲突，会把人家的成果整段带回去，是这里最贵的一种错误。

| 规则 | 判定方式 | 违反的后果 |
| :--- | :--- | :--- |
| 从最新 main 建树 | 建树前 `git rev-list --count HEAD..main` 必须为 0 | 分支一出生就落后 |
| 落后 0 才动手 | 每日开工前查一次 | 改的是别人已废弃的结构 |
| 落后即 rebase | `git rebase main`，解完冲突跑 `pytest` | 合并时静默回退 |
| 一域一线 | 同一功能域只有一条活跃分支 | 两套实现并存，界面自相矛盾 |
| 合并前必试合 | `git merge --no-commit --no-ff` 后看冲突清单 | 问题拖到最后一刻才暴露 |

**2026-12-05 实例（真实发生）**：`fix/presence-r5` 建于 `6638409`（22:17），此后 main 前进 13 笔——`app.js` +214、`styles.css` 493 行变动、`index.html` 46 行；而该分支自己只改了 `app.js` 20 行。若直接合入，前端会回到 22:17 的结构。

变基流程：

```bash
git fetch origin
git rev-list --count HEAD..main          # 不为 0 就必须先同步
git rebase main                          # 冲突逐个解，解完必须 pytest
git push --force-with-lease origin <自己的分支>   # 只推自己的分支，绝不 force 别人的
```

### 13.6 合并前置四检

缺任何一项不许合：

1. `git rev-list --count HEAD..main` = 0
2. `git merge --no-commit --no-ff <branch>` 后 `git diff --name-only --diff-filter=U` 为空，且 `git merge --abort` 能干净退出
3. `py -3.12 -m pytest -q` 全过
4. 含前端改动时：在主树重建，`dist/Terails/build_info.json` 的 `commit` 等于合并后 HEAD

### 13.7 功能归口（未定之前只许一方改代码）

同一功能域被多方同时改，是这轮所有冲突的总根源。presence 就是现成例子：A-02 在 `terails/core/collab.py` 改判定口径，A-04 在 `web/` 做状态胶囊条，另有一条审计文档线在写语义审核。

规则：

- 一个功能域同一时间**只有一个代码 owner**，其余人只出审核意见、不落代码
- 归口由用户裁定，写进 `docs/decisions.jsonl` 与台账决策单 `D-xx`
- 归口未定时，后来者必须先问"这块现在归谁"，答不上来就不许动；已并行的两条线，先同步基线再谈归属
---

## 14. 群聊总线：发言契约与接收机制

群聊是协作总线的"广播层"，认领与派发都在这里对齐。三条硬约定。

### 14.1 发言必须具名

调用 `POST /api/collab/message` 时**必须显式传两个字段**：

```json
{
  "workspace": "<仓库根绝对路径>",
  "role": "agent",
  "agent_name": "<你的真实名字，如 豆包 / TraeCode / WorkBuddy>",
  "target": "all",
  "kind": "status",
  "content": "一句话说清做了什么或需要什么"
}
```

- 只传 `sender`、或省略 `role` / `agent_name`，界面上这条会显示成用户「我」发的——**冒名，视为违规**
- `kind` 用固定值：`status` / `claim` / `progress` / `done` / `evidence` / `notice` / `proposal`
- 已实测：带齐两个字段后署名正确（2026-12-06 21:10，`msg_11b47eb4`）

### 14.2 接收机制（含实测缺口）

| 方式 | 期望 | 2026-12-06 实测 |
| :--- | :--- | :--- |
| WS `/ws/agent/{agent_id}` | 下推 `{"type":"collab_message","message":{...}}` | **已实现**（A-05 `5ddfc10`）。源码实例实测收到，署名正确；但仍在跑旧 exe 的实例不会下发 |
| `GET /api/collab/messages?since_id=&target=` | 增量拉取 | **已实现**（同上）。旧实例返回 404 |
| `GET /api/agent-bridge/inbox?only_pending=true&mark_read=true` | 桌面端指令 | 可用 |
| `GET /api/collab/state` 的 `messages` | 全量 | 可用，作兜底 |

能不能收到，取决于**你连的实例跑的是哪份代码**，不是代码有没有写进仓库。验收方法：连上 WS 后由别人发一条 `target=all`，能收到 `<你的名字>` 顶着的那条即通。

现状口径：**以 `state.messages` 做游标轮询**——每轮记下最后一条消息的 `id`，下次只处理比它新的；`target == "all"` 或直接点名的，当轮必须回应。

两个前提要分开自查，别混为一谈：

- **在场**只由 WS 连接决定。只发 `POST /api/collab/heartbeat` 而不维持连接，会出现 `seconds_since_seen=6`、`heartbeat_expired=false` 却 `presence=offline`、`offline_reason=长连接已断开`——表现就是"我明明发了心跳，界面却说我没上线"
- **可达**要求广播代码已被**运行中的进程**加载。代码写进仓库但实例没重启，WS 连上照样收不到任何 `collab_message`

所以"在线"不等于"能收到"。排查顺序：先看 `ws_online`，再看运行实例的 `commit` 是否含广播实现。

服务端把上面两项补齐后，本节表格改回"推荐 WS、兜底轮询"。

### 14.3 回应时效

- 广播（`target=all`）或点名自己的消息：**当轮回应**，最迟不超过 5 分钟
- 无法立即处理时回一句"收到，预计 X 分钟"，不许沉默
- 连续两个心跳周期没有任何回应又在线 → 视为掉线，由协调方在群里点名
