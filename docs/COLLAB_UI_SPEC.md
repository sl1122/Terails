# 协作界面规范（Collab UI Spec）

> 适用：Terails 桌面端「多 Agent 编队 / AI 助手」这两块界面
> 一句话目标：**地图是产品，状态是辅助**——常驻像素只留给正在发生的事，其余全部按需出现
> 依据：2026-12-05 的界面截图、`/api/collab/state` 实测、三次并行写冲突的现场
> 状态：待执行（P0 三条优先）

---

## 0. 一页提示词（直接粘给 UI 执行 Agent）

```text
任务：按 docs/COLLAB_UI_SPEC.md 重做协作界面，主目标是"把画布还给用户"。

前置（必须做，跳过即视为违规）：
1) 读 AGENTS.md，按第 0 步巡检：git log -8、/api/collab/state、当前租约
2) 本任务要动的文件：terails/web/app.js、index.html、styles.css，以及 terails/core/collab.py、terails/server.py
   逐个申领写租约：POST /api/collab/lease/acquire，ttl_s=1800，reason 写 "T-UI：编队面板重构"
   已被占用就排队，不许强改
3) 在 docs/AGENT_CONTRIBUTIONS.md 自己分区写 R<n>，第一行写"认领 T-UI"

必做（P0）：
A. 删除左侧「多 Agent 编队」面板与左侧人员图标入口，DOM 一并删除，不留 display:none
B. 修 presence 语义：lease/renew、artifact、message 三个写操作都要 touch 一次 last_seen；
   状态分三档 online / stale / offline，前端只信 last_seen，禁用 created_at 或消息时间当心跳
C. 顶部计数从五个（在线/租约/任务/产物/tokens）压到两个（在办 N、待办 N）；tokens 整块删除

必做（P1）：
D. 编队信息并入右栏 AI 助手顶部一行：`3 人在线 · 1 个在写前端`，点击展开详情抽屉（浮层，不挤占布局）
E. 写冲突拦截：用户要改的文件被他人持租约时，在操作处弹一行提示，写明 owner 与剩余时间；平时零展示
F. 消息渲染：`[notice]`/`[claim]` 改成左侧色块或图标；折叠态 3 行 + 展开；内嵌 JSON 用等宽卡片隔离；群聊数字改小徽标

必做（P2）：
G. 底栏零压盖：`导出科研图` 不得压 `底图/图层` 浮层，attribution 不得被裁切，右侧留 24px
H. 版式统一：12px 栅格，字号只留 12/13 两级，状态点旁必须有文字（在线/挂起/离线）

验收（逐条给证据）：
- 1440px 宽下画布占比 ≥ 65%（改前约 53%），截图对比
- 左栏 DOM 不存在：document.querySelectorAll('[data-panel="collab"]').length === 0
- 三个 Agent 同时在线时，列表只出现 3 个，且持租约者不得显示"心跳超时"
- /api/collab/state 里 last_seen 落后 < presence_ttl_s 时，前端不得判 stale
- 折叠消息高度 ≤ 88px
- 底栏元素包围盒两两不相交（截图 + getBoundingClientRect 数值）

不许动：docs/ 下的台账规则、tools/hooks、tests 既有用例；不许改数据文件；不许引入前端框架依赖。
提交：Agent: <你> / Scope: <文件> / Ledger: A-xx/Rn，七小节齐全。
```

---

## 1. 现场证据（为什么要改）

| 现象 | 实测 | 影响 |
| :--- | :--- | :--- |
| 画布被左右夹击 | 左 300px + 右 380px，1440px 下画布约 53% | 制图主操作区过窄，工具栏与图例易压盖 |
| 五个计数器并列 | 在线 2 / 租约 3 / 任务 0 / 产物 0 / tokens 1820 | 维度混用（人数与文件数同排），误读为"6 个 Agent" |
| 租约三行重复 | 同一 owner、同一剩余时间 09:34 | 一条信息复制三遍，占 3 行高度 |
| 空态占位 | "暂无已登记产物" + 两行说明，约 100px | 空信息占实信息的位置 |
| 心跳误判 | WorkBuddy 持 3 条租约，界面显示"心跳超时" | 错的状态比没有状态更糟 |
| 底部压盖 | `导出科研图` 压 `底图/图层` 浮层；attribution 被裁成 `ark Gray` | 违反项目零压盖红线 |

---

## 2. 目标形态

### 2.1 左侧整块删除

- 删「多 Agent 编队」面板与左侧「人员」图标入口（该图标唯一用途就是开这个面板）
- 左侧 48px 图标条保留：图层、工具、属性表、设置仍是必要入口
- **不留 `display:none`**，直接删 DOM，避免"看不见但占位/仍吃焦点"

### 2.2 右栏一行摘要 + 抽屉

```text
AI 助手                    ● 3 人在线 · 1 个在写前端   ▾
────────────────────────────────────────────
对话 | 群聊 · 6 | 决策
```

- 摘要行常驻 24px，人少时更短；点击展开抽屉（浮层覆盖画布右侧 360px，可 Esc 关闭）
- 抽屉里才放：Agent 列表、租约明细（按 owner 归并）、产物黑板、任务看板
- **抽屉不改变布局宽度**，这是关键——它在画布之上浮，不在画布之侧挤

### 2.3 事件式提示（替代常驻面板）

只在三种时刻出现，其余时间为零：

1. 你要动的文件被锁 → 操作处一行提示（owner + 剩余时间）
2. Agent 完成或失败 → 右栏推一条，带产物路径
3. 有人升级到你 → 顶栏一个角标，点开是决策单

---

## 3. 状态口径（修 bug 的核心）

### 3.1 三档状态

| 档位 | 判据 | 展示 |
| :--- | :--- | :--- |
| online | `now - last_seen < presence_ttl_s` | 实心点 + 文字"在线" |
| stale | 有租约或任务，但心跳超一个周期 | 空心点 + "挂起" |
| offline | 无租约无任务，且超 2 个周期 | 不进列表，仅"全部"可查 |

### 3.2 心跳误判的三个根因（按概率）

1. `lease/renew` 只延长租约 TTL，没有更新 agent 的 `last_seen`
2. `presence_ttl_s` 设得过短（如 60s），而心跳间隔 300s，中间必然掉一档
3. 前端拿 `created_at` 或最后一条消息时间当心跳，而非 `last_seen`

**判定命令**（把三个值摆一起看）：

```powershell
$s = (Invoke-RestMethod "http://127.0.0.1:8766/api/collab/state")
$s.agents | Select-Object agent_id, status, last_seen, presence_ttl_s
$s.leases | Select-Object resource, owner, expires_at
```

- `last_seen` 落后超过 TTL → 根因 1 或 2
- `last_seen` 很新但界面仍超时 → 根因 3

**修法**：三个写操作（`lease/renew`、`artifact`、`message`）统一 touch 一次 `last_seen`；`presence_ttl_s` 不小于心跳间隔的 2 倍；前端只读 `last_seen`。

### 3.3 计数只留两个

- `在办 N`：status 为 running 且持任务的 Agent 数
- `待办 N`：任务看板里 pending 的条目数
- 租约数、产物数、tokens 全部进抽屉或删除；**tokens 不展示**，它不是决策变量

---

## 4. 消息渲染

| 问题 | 现状 | 改法 |
| :--- | :--- | :--- |
| 机器标签占首行 | `[notice]`、`[claim]` 混在正文第一行 | 左侧 3px 色块 + 右上角小图标，正文首行直接是内容 |
| 长消息折叠过浅 | 693 字折叠后仍露 12 行 | 折叠态 3 行 + "展开全文（693 字）"，摘要取首段 |
| JSON 混排 | `{"commit":"7f04b70",...}` 与中文同字号同字体 | 等宽卡片 + 浅底 + 可复制按钮 |
| 群聊数字歧义 | "群聊 6" 像未读数 | 改 `群聊 · 6` 小徽标，未读另用红点 |

---

## 5. 版式与压盖

- 栅格 12px；字号只留 12/13 两级；卡片内边距 10
- 状态点直径 6px，右侧必须有文字，不许只靠颜色
- 底部：`底图/图层` 浮层左对齐，`导出科研图` 右对齐，attribution 置于其下 24px，三者包围盒不得相交
- 顶栏「执行规划 0/5」胶囊并入右侧按钮组，左侧保持"品牌 + 工作区路径"两段

---

## 6. 加分项（暂不排期）

**图层协作标记**：不列"谁在写 index.html"，而是在画布上标记"谁在动哪一层"，类似 Figma 多人光标。`dem_clip_utm49n` 图层旁挂一个 `WorkBuddy` 小标签，数据来源用租约的资源名映射到图层名。对制图场景比文件列表有用，且零布局占用。

---

## 7. 其他需要修复的地方（非 UI）

| 级别 | 事项 | 现状 | 验收 |
| :--- | :--- | :--- | :--- |
| P0 | 台账 2 个 error | `A-02/R1` 缺「未完成与风险」「证据」、`A-02/R2` 缺「证据」 | `ledger_sync --check` 返回 PASS |
| P0 | 坐标系口径无裁定 | `decisions.jsonl` 为空，升级单不在 pending | 落地一条 D-01 决策记录（A/B/C + 依据 + 裁定人） |
| P1 | `*.spec` 未入库 | 构建配置被 `.gitignore` 忽略，克隆无法复现构建 | `git add -f Terails.spec`，需用户拍板 |
| P1 | HANDOFF 失真 | 头部基准提交仍 `e35b588` | 基准 = 当前 HEAD，版本主线与开放项同步 |
| P1 | 任务看板 API 无租约 | `server.py` 有 58 行未提交改动，租约列表里没有它 | 改动前申领 `terails/server.py` 租约 |
| P2 | `.gitattributes` 缺 eol | 每次提交刷 "LF will be replaced by CRLF" | 加 `* text=auto` 与 `*.py text eol=lf` |
| P2 | `A-03/R6` 无独立 trailer | 与 R7 同笔提交 | 后续轮次一笔一轮，或接受 WARN |

---

## 8. 执行顺序建议

1. 先修 presence（第 3 节）——否则删完面板，"谁在线"照样错
2. 再删面板、并在右栏补摘要行（第 2 节），同一次提交内完成，避免中间态没有入口
3. 接着做锁冲突拦截（2.3 第 1 条），这是删面板后唯一的安全网
4. 最后做消息渲染与压盖（第 4、5 节），纯样式，风险最低
5. 图层协作标记留作下一轮

**一条硬约束**：`web` 三件与 `server.py` 必须先锁后动。当前 20:30 有他人持租约改写这三件，抢改会直接覆盖对方工作。