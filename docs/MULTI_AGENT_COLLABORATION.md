# 多 Agent 协同优化说明（飞鸟编队版）

> 状态：设计说明（文档-only，不含任何代码改动）
> 适用场景：多个外部 Agent 同时接入 Terails 桌面工作台，共享同一项目工作区与图层
> 目标：用鸟群式的局部协同规则，同时提升**执行效率**与**任务正确率**，且不污染现有代码

---

## 0. 执行 Agent 与修改范围

| 项目 | 内容 |
| :--- | :--- |
| Agent 身份 | **TraeCode**（Trae IDE 内置 Agent），以外部 Agent 身份通过 HTTP REST 直连 Terails |
| 运行模型 | DeepSeek-V4.1-Flash（本次会话环境） |
| 接入自检 | `~/.terails/runtime.json` → `/api/health` → `/api/capabilities` → `/api/agent-bridge/inbox` |
| 行事风格 | 先读规范再动手；只做被明确要求的事；文档-only、零侵入；高风险先出方案；全程中文；中文语义命名 |
| 本轮优化点 | ① 用飞鸟编队替代“中心指挥” ② 用写租约消除并发写冲突 ③ 用统一契约消除口径漂移 ④ 用共享黑板减少重复计算 ⑤ 用双鸟互检与 quorum 提升正确率 ⑥ 用熔断回滚限制错误扩散 ⑦ 设定不可逾越的强硬边界 ⑧ 建立“单一 Agent 上报、用户终裁”的升级通道 ⑨ 给出省 token 与多 Agent 适配的 GitHub Skill 清单 ⑩ 设计程序侧的多 Agent 功能与布局 |
| 修改位置 | R1–R2：文档与新增协作层；R3：`terails/core/collab.py`、`terails/server.py`、`terails/web/*`、`tests/test_collab.py`；`map_engine.py`、`qgis_bridge.py`、`recipes.py` 等分析执行模块零改动 |
| 数据边界 | 原始数据只读；本轮未生成任何中间或成品数据文件 |

---

## 1. 双目标：效率与正确率

多 Agent 不是“越多越快”。没有协同时，并行会同时放大冲突与返工。本文把目标拆成两组可度量指标：

| 类别 | 指标 | 定义 | 建议目标（需先测基线） |
| :--- | :--- | :--- | :--- |
| 效率 | 端到端时长 | 从计划推送到成图/交付 | ≤ 串行基线的 70% |
| 效率 | 冗余计算率 | 重复计算耗时 ÷ 总耗时 | ≤ 10% |
| 效率 | 租约等待占比 | 等待写租约时长 ÷ 总时长 | ≤ 15% |
| 正确率 | 一次通过率（FPY） | 首次 QA 通过产物 ÷ 总产物 | ≥ 90% |
| 正确率 | 返工率 | 返工产物 ÷ 总产物 | ≤ 10% |
| 正确率 | 口径错误拦截率 | 出图前发现并拦截的坐标/字段错误比例 | 100% 在出图前拦截 |
| 正确率 | 独立复算一致率 | 双鸟/三鸟复算结果一致比例 | ≥ 95% |

> 目标是“建议值”，落地前必须先记录一轮真实基线，否则无法判断优化是否成立。

---

## 2. 为什么用飞鸟模型

鸟群没有总指挥，却能整体转向、避障、保持队形。原因只有四条局部规则加一条全局机制：

| 飞鸟机制 | 本质 | 工程含义 |
| :--- | :--- | :--- |
| 分离（Separation） | 不撞邻居 | 不写别人的文件 |
| 对齐（Alignment） | 跟上邻居方向 | 遵守同一份契约 |
| 聚合（Cohesion） | 向群体中心靠拢 | 向同一验收目标收敛 |
| 避险（Predator） | 危险信号优先 | 异常立即熔断 |
| 领航（Leader） | 少数个体带头 | 动态编排与仲裁 |

关键不是“去中心化”，而是：**每只鸟只看局部，全局只保留少量硬约束**。这正好对应 GIS 协作的诉求：局部并行提效，少数硬约束保证正确。

> **术语约定**：飞鸟只作为协同原理的比喻，不进入产品命名。界面、接口与角色统一使用 Agent 语义（协调 Agent / 执行 Agent / 审核 Agent / 数据勘察 Agent / 监控 Agent / 备份 Agent）。

---

## 3. 编队与角色

编队规模 3–5 只为宜，最多 6 只；超过 6 只，协调开销会吞掉并行收益。

| 角色 | 职责 | 写权限 | 关键约束 |
| :--- | :--- | :--- | :--- |
| 协调 Agent | 拆解任务、分配租约、仲裁冲突、汇总进度 | **无** | 只编排不写数据，裁判与运动员分离 |
| 数据勘察 Agent | 只读盘点数据、探测 CRS/字段/范围、评估可行性 | 无 | 只读，可 2–3 只并行 |
| 执行 Agent | 按租约执行空间分析与制图 | 有（租约内） | 只写自己租约覆盖的文件 |
| 审核 Agent | 独立复算关键产物、跑 QA 门禁 | 无 | 不复用执行 Agent的代码路径 |
| 监控 Agent | 监控超时、越界、心跳、异常日志 | 无 | 发现即发“捕食者信号” |
| 备份 Agent | 接管失联执行 Agent的租约与任务 | 继承租约 | 仅在心跳丢失后启用 |

---

## 4. 飞鸟式运行流程

```text
起飞前      ① 契约对齐 ──→ ② 并行侦察 ──→ ③ 编队分片
                                              │
执行中      ④ 持租约执行 ──→ ⑤ 登记黑板 ──→ ⑥ 双鸟互检 / quorum
                │                               │
                └──── ⑦ 捕食者信号 ←── 监控 Agent ──┘
                                              │
收敛        ⑧ 聚合验收 ──→ ⑨ 释放租约 ──→ ⑩ 汇报与出图
```

1. **契约对齐**：所有鸟读取同一份 `项目契约.md`，确认 CRS、字段、命名、目录、精度口径。
2. **并行侦察**：2–3 只数据勘察 Agent同时只读盘点，输出“可做什么、不能做什么、哪里有坑”。
3. **编队分片**：协调 Agent按数据依赖切分任务，保证分片之间**无写交集**。
4. **持租约执行**：执行 Agent写入前申领租约，只写租约范围，每 60 秒续约。
5. **登记黑板**：产物写 `sha256`、版本、QA 状态、依赖关系。
6. **双鸟互检**：关键产物由另一只鸟用不同实现复算；分类/统计类走 2/3 quorum。
7. **捕食者信号**：QA 失败、越界、超时、坐标不符 → 全队暂停扩散。
8. **聚合验收**：协调 Agent核对目标函数与验收标准，不达标不回滚也不继续。
9. **释放租约**：任务结束立即释放，避免占用。
10. **汇报出图**：通过 `/api/agent-bridge/reply` 与 `show_publication` 呈现结果。

---

## 5. 四条规则的工程参数

| 规则 | 参数 | 建议值 | 作用 |
| :--- | :--- | :--- | :--- |
| 分离 | 租约粒度 | 单文件 | 批量产出先申请目录级租约 |
| 分离 | 租约 TTL / 续约 | 900 s / 60 s | 超时自动可回收 |
| 分离 | 冲突退避 | 30 s 起，指数退避至 5 min | 不抢占，避免活锁 |
| 对齐 | 契约校验覆盖率 | 100% | 每步执行前校验 CRS/字段/目录 |
| 对齐 | 允许 CRS 偏差 | 0 | 换投影必须显式声明目标 EPSG |
| 聚合 | 并行上限 | 3–5 只 | 按 CPU/内存/IO 实测调整 |
| 聚合 | 黑板复用 | 已 PASS 产物直接引用 | 跳过重复计算 |
| 避险 | 单步超时 | 15 min | 长任务单独声明 |
| 避险 | 心跳丢失阈值 | 连续 2 个周期 | 回收租约并启用备份 Agent |
| 避险 | 失败重试 | 1 次，且换鸟执行 | 同一只鸟不重复重试 |
| 领航 | 领航者数量 | 1 只 | 只编排、不写业务数据 |
| 校核 | 关键产物复算 | 2 只独立实现 | 数值一致才 PASS |
| 校核 | quorum 阈值 | 2/3 一致 | 分类、统计、面积类结果 |

---

## 6. 提效的 6 个机制

| 机制 | 做法 | 预期效果 | 注意 |
| :--- | :--- | :--- | :--- |
| 侦察先行 | 2–3 只只读鸟并行盘点，先出“数据体检报告” | 把问题挡在计算之前，避免整链返工 | 数据勘察 Agent绝不允许写 |
| 分片 + 局部视野 | 每只鸟只挂载自己需要的目录与图层 | 减少锁竞争与上下文开销 | 分片必须无写交集 |
| 信息素去重 | 以文件 `sha256` 与“已探索”标记去重 | 不重复下载、不重复计算 | 哈希必须在写完后计算 |
| 黑板复用 | 已验收产物登记后直接引用 | 跳过重复步骤，缩短链路 | 复用前校验哈希 |
| 动态编队 | 小任务 2 只，大任务 5 只 | 避免协调成本大于收益 | 按任务图宽度决定 |
| 流水重叠 | 上游登记即触发下游，不等全队 | 缩短端到端时长 | 依赖必须显式声明 |

---

## 7. 提正确率的 6 个机制

| 机制 | 做法 | 防住的问题 |
| :--- | :--- | :--- |
| 双鸟独立复算 | 同一输入用不同实现（如 ArcPy 与 GDAL）各算一遍 | 单一工具的系统性偏差 |
| 三鸟 quorum | 分类/统计结果 2/3 一致才通过 | 个别鸟的参数错误 |
| 裁判独立 | 协调 Agent不写业务数据 | 既当裁判又当运动员 |
| 契约硬校验 | CRS、字段、命名、目录不符合即拒绝 | 口径漂移（如 49N/51N 混用） |
| 熔断回滚 | 失败即停，回到上一个 PASS 快照 | 错误扩散 |
| 证据链 | 每步留 `tool_event`、`code`、`output`、`sha256` | 黑箱与不可复现 |

---

## 8. 冲突消解与失败恢复

| 场景 | 处理 |
| :--- | :--- |
| 两个鸟同时申请同一文件 | 先到先得；后者排队并记录 `waiting_for_lease`，不抢占 |
| 持租约鸟失联 | 心跳丢失 2 个周期后回收租约，备份 Agent接管 |
| 下游读到旧版本 | 哈希不一致即拒读，标记 `stale_input` 并重取 |
| 复算结果不一致 | 暂停该产物，第三方鸟复算，仍不一致交人工裁决 |
| QA 失败 | 熔断 → 回滚 → 报告 → 换鸟重试 1 次 |
| 超出研究区或要素为 0 | 直接判失败，不允许“带病出图” |

---

## 9. 与 Terails 现有 API 的对接（零代码改动）

| 机制 | 复用接口 | 说明 |
| :--- | :--- | :--- |
| 计划与分工 | `POST /api/pipeline/plan` | 每只鸟的分工写成独立步骤 |
| 实时播报 | `POST /api/pipeline/step/update` | 租约申请/等待/完成都写 `log_line` |
| 工具与代码可见 | `step/update` 的 `tool_event` / `code` | 满足“不许黑箱” |
| 产物上屏 | `POST /api/control/dispatch`（`add_and_focus_layer`） | 登记完成后再上屏 |
| 结论回推 | `POST /api/agent-bridge/reply` | 失败、冲突、等待决策都走这里 |
| 人工闸门 | `POST /api/decision/request` | 覆盖已有成果前强制人工确认 |

租约、黑板、契约都是**工作区内的文件约定**，不新增服务端路由，不改现有模块。

---

## 10. 落地路线

| 层级 | 内容 | 改代码 | 优先级 |
| :--- | :--- | :--- | :--- |
| L0 基线测量 | 记录一轮串行耗时、返工、坐标错误 | 否 | P0 |
| L1 契约 + 只读侦察 | 项目契约、并行数据体检 | 否 | P0 |
| L2 编队 + 写租约 | 单写多读、分片无交集 | 否 | P1 |
| L3 互检 + quorum | 双鸟复算、三鸟投票 | 否 | P1 |
| L4 指标看板 | 从 pipeline 日志汇总效率/正确率 | 否 | P2 |

建议顺序：L0 → L1 立刻能提正确率；L2 → L3 才谈并行提效。没有 L0 基线，后面无法证明有效。

---

## 11. 效果推演（以当前 `terails_test_gx_gis2\subject1` 为例）

现状：16 个条目，同时存在 UTM 49N 与 UTM 51N，已勾选 2 个图层。

| 环节 | 串行做法 | 飞鸟编队做法 |
| :--- | :--- | :--- |
| 数据盘点 | 边做边发现坐标系混用 | 2 只数据勘察 Agent并行只读盘点，起飞前给出 CRS 冲突清单 |
| 坐标处理 | 出图叠加时才发现错位，返工 2–3 步 | 契约校验阶段拦截，先声明统一口径或分开出图 |
| 计算 | 单线程顺序执行 | 分片并行，写租约互不干扰 |
| 结果核验 | 人工抽查 | 双鸟复算面积/要素数，2/3 一致才通过 |
| 异常 | 跑完才暴露 | 监控 Agent发信号，立即熔断回滚 |

> 此为情景推演，不是实测数据。落地后应按第 1 节指标记录真实基线。

---

## 12. 验收清单

**效率**

- [ ] 端到端时长相对基线下降 ≥ 30%
- [ ] 冗余计算率 ≤ 10%
- [ ] 租约等待占比 ≤ 15%
- [ ] 上游登记可自动触发下游，无需整队等待

**正确率**

- [ ] 关键产物均有双鸟独立复算记录
- [ ] 分类/统计类结果满足 2/3 quorum
- [ ] 任意时刻同一产物最多一个 `write` 租约
- [ ] 坐标系混用、字段缺失在出图前被拦截
- [ ] QA 失败时后续步骤停止并已回滚
- [ ] 每步都有 `tool_event`、`code`、`output`、`sha256`

**边界**

- [ ] 原始数据目录零写入
- [ ] 成图与工程文件为中文语义命名，无 `Terails_` 前缀与机械时间戳
- [ ] 分析执行模块（`map_engine.py`、`qgis_bridge.py`、`recipes.py`）零改动

---

## 13. 附：可参考的开源实现

- **MCP**：Agent 接工具与数据的标准，Terails 已实现
- **A2A**（Apache-2.0）：Agent 之间的任务派发与结果交换
- **AG-UI**（MIT）：把步骤、工具调用、状态流向前端
- **LangGraph**（MIT）：有状态编排、断点续跑、人工审批
- **Coral Protocol**：去中心化协作基础设施（许可证与安全版本需在采用前核实）

本文只借鉴其协议分层思路，不引入任何依赖。

---

## 14. 术语与边界索引

- **飞鸟**：仅指协同原理（分离 / 对齐 / 聚合 / 避险 / 领航），不是产品角色名
- **Agent 角色**：协调 / 执行 / 审核 / 数据勘察 / 监控 / 备份
- **强硬边界**：见第 15 节
- **升级与用户终裁**：见第 16 节

---

## 15. 强硬边界（Hard Boundaries）

以下边界**不可协商、不可由 Agent 自行放宽**，违反即熔断，不进入“讨论”环节：

| # | 边界 | 具体规则 | 违反处置 |
| :--- | :--- | :--- | :--- |
| B1 | 原始数据零写 | `01_原始数据/` 只读挂载，禁止任何写、改、删、重命名 | 立即熔断 + 回滚 + 上报 |
| B2 | 单文件单写者 | 同一产物同一时刻只允许一个 `write` 租约 | 拒绝写入，进入排队 |
| B3 | 租约唯一分配 | 只有协调 Agent可分配/回收租约，其他 Agent 不得自行扩权 | 忽略并告警 |
| B4 | 不得绕过 QA | 未 `PASS` 的产物不得登记、不得上屏、不得被下游引用 | 拒绝登记与引用 |
| B5 | 契约不可私改 | CRS、字段、命名、目录、精度口径的变更必须用户批准 | 冻结相关任务 |
| B6 | 预算硬上限 | 单任务 token、时长、重试次数不得超预算 | 超限即停，不自动续跑 |
| B7 | 密钥与隐私零写入 | 禁止把密钥、令牌、个人隐私写进代码、文档、上下文 | 拒绝并脱敏 |
| B8 | 禁止私下改文件 | Agent 之间只能通过黑板与租约协作，不得直接改对方产物 | 回滚 + 告警 |
| B9 | 冲突不得自行合并 | 分歧必须升级，禁止“少数服从多数”以外的方式强行合并 | 冻结并升级 |
| B10 | 用户终裁最高 | 用户决策一经给出，所有 Agent 必须执行，不得再议 | 违者停职 |

> 边界的作用不是限制能力，而是把“可讨论空间”压缩到安全范围内。**边界之内自由，边界之外停机。**

---

## 16. 不可调和的矛盾：单一上报与用户终裁

### 16.1 什么算“不可调和”

满足任一条件即升级，不再尝试内部调和：

- **证据冲突**：两只鸟用不同实现得到不同结果，且都能自证
- **目标冲突**：效率优先与正确率优先无法同时满足
- **资源冲突**：两方都需要同一文件的写权限且无法串行
- **口径冲突**：对统一契约的理解出现根本分歧
- **风险冲突**：继续执行的风险高于暂停成本

### 16.2 升级协议

```text
发现分歧 → 指定一名代表 Agent → 冻结相关租约 → 生成升级卡
        → POST /api/decision/request → 用户选择 → 写入决策日志 → 解冻执行
```

规则：

1. **只由一名 Agent 上报**：由协调 Agent指定代表，或由争议发起方担任；其余 Agent 静默，避免多头汇报。
2. **升级卡必须包含**：议题、A/B 方案、各自证据、影响范围、推荐选项、不决策的后果、超时策略。
3. **升级期间冻结**：相关文件租约冻结，其他只读任务可继续，写入任务一律 `pending`。
4. **用户终裁**：通过 `POST /api/decision/request` 推送，`GET /api/decision/latest` 读取结果。
5. **决策留痕**：写入 `.collab/decisions.jsonl`，记录选项、理由、时间、发起人。
6. **超时不自动选**：用户未响应时保持 `pending`，禁止 Agent 自行拍板；只允许执行无风险的只读步骤。
7. **终裁不可覆盖**：任何 Agent 不得以“更优方案”为由推翻用户决定。

### 16.3 升级卡模板

```json
{
  "escalation_id": "esc_001",
  "raised_by": "agent-scout",
  "topic": "2000/2011 两期影像坐标系不一致，是否统一到 49N",
  "options": [
    {"id": "A", "plan": "统一重投影到 49N", "evidence": "...", "impact": "重算 2 个图层"},
    {"id": "B", "plan": "保持各自坐标系，分开出图", "evidence": "...", "impact": "图例需标注两套坐标"}
  ],
  "recommend": "A",
  "deadline": "2026-12-05T21:00:00+08:00",
  "on_timeout": "保持 pending，只读任务可继续"
}
```

---

## 17. 省 Token 的 GitHub Skill 与调用方式

> 下列项目按“活跃度 + 与本场景匹配度”筛选，**不是官方排名**；安装前请核对 LICENSE 与最近提交。

### 17.1 清单

| Skill / 项目 | 仓库 | 许可证 | 省 token 的作用 | 调用方式 |
| :--- | :--- | :--- | :--- | :--- |
| Caveman | `JuliusBrussee/caveman` | Apache-2.0 | 压缩自然语言文件、缩短输出与工具日志，原文可恢复 | 安装其 Skill 与本地代理，按其 README 启用 |
| Strategic Compact | `affaan-m/ECC`（skills/strategic-compact） | MIT | 在逻辑边界手动 compact，避免随意自动压缩 | 安装 ECC Skill 后按里程碑触发 `/compact` |
| Context Compression | `guanyang/open-agent-hub` | MIT | 把长提示、日志、历史压成高密度摘要 | `npx skills add https://github.com/guanyang/open-agent-hub --skill context-compression` |
| LLMLingua | `microsoft/LLMLingua` | MIT | 提示压缩，最高约 20×，适合超长上下文 | `pip install llmlingua`，Python 调用压缩后再送入模型 |
| Repomix | `yamadashy/repomix` | MIT | 仓库打包并统计 token，避免整仓盲目投喂 | `npx repomix` |
| Context7 | `upstash/context7` | MIT | 按需拉取最新文档，替代整篇粘贴 | 作为 MCP Server 配置到客户端 |
| ccusage | `ccusage/ccusage` | MIT | 统计 token 与费用，先度量再优化 | `npx ccusage` |

### 17.2 推荐调用顺序（先度量，再压缩，最后治理）

1. **度量基线**：`npx ccusage` 记录当前 token 与成本，没有基线就无法判断优化是否有效。
2. **静态瘦身**：把项目约定写进 `SKILL.md` / `CLAUDE.md`，只保留规则与路径，禁止粘贴长文档。
3. **运行时压缩**：长日志与历史用 Context Compression 或 Caveman；超大提示用 LLMLingua。
4. **检索替代粘贴**：外部文档走 Context7，代码走 Repomix + 路径引用。
5. **节点治理**：在“侦察结束、进入执行”“里程碑完成”两个边界做 strategic compact。
6. **多 Agent 约定**：只传产物路径 + 哈希 + 摘要，禁止把聊天记录整段转给下一只鸟。

### 17.3 注意事项

- 不要同时启用多个功能重叠的压缩 Skill，二次压缩容易丢决策与约束。
- 压缩后必须保留：目标、约束、产物路径、下一步、owner。
- 压缩不可逆时先备份；可恢复优先于压缩率。
- 压缩率不是越高越好，先看正确率是否下降。

---

## 18. 适配多 Agent 的 Skill 清单

| 项目 | 仓库 | 许可证 | 适配点 | 调用方式 |
| :--- | :--- | :--- | :--- | :--- |
| Anthropic Agent Skills | `anthropics/skills` | 以仓库 LICENSE 为准 | 官方 Skill 组织形式，适合做团队基线 | 克隆到全局或项目 skills 目录 |
| wshobson/agents | `wshobson/agents` | MIT | 含 Agent Teams 插件与 7 套团队预设（review/debug 等） | `/plugin install agent-teams@claude-code-workflows` |
| Awesome Subagents | `VoltAgent/awesome-claude-code-subagents` | MIT | 100+ 专用子 Agent，可按角色裁剪 | 按需复制对应 subagent 定义 |
| Superpowers | `obra/superpowers` | MIT | 技能框架与开发方法论，适合做协作规范 | 按其 README 安装 Skill 框架 |
| Claude Squad | `smtg-ai/claude-squad` | AGPL-3.0 | 多终端 Agent 隔离工作区管理，防互相踩踏 | 按其安装说明使用；商用前评估 AGPL |
| open-agent-hub | `guanyang/open-agent-hub` | MIT | 跨客户端（Claude Code / Cursor / Trae）统一管理能力 | `npx open-agent-hub` |

**通用安装位置**

- 全局：`~/.claude/skills/<skill-name>/SKILL.md`
- 项目级：`<project>/.claude/skills/<skill-name>/SKILL.md`
- 插件：`/plugin install <plugin>@<marketplace>`
- Trae：通过 open-agent-hub 统一激活，避免在多个客户端重复维护

> 选择原则：只装“当前任务真的会用”的 Skill；每多装一个，系统提示与工具 schema 都会变长，反而增加固定 token 开销。

---

## 19. 程序侧多 Agent 适配设计（功能与布局）

> 本节是设计说明，**本轮不改代码**。若后续实现，建议只新增前端视图与只读端点，不触碰核心分析模块。

### 19.1 功能清单

| 优先级 | 功能 | 说明 | 复用的现有能力 |
| :--- | :--- | :--- | :--- |
| P0 | Agent 在线面板 | 显示角色、状态、心跳、当前任务 | `agent-bridge` |
| P0 | 群聊频道 | 结构化消息：提案/质疑/证据/投票/升级 | `agent-bridge/inbox`、`reply` |
| P0 | 租约视图 | 文件 → 持有者 → 剩余 TTL | `.collab/leases.json` |
| P0 | 黑板视图 | 产物版本、哈希、QA、依赖 | `.collab/registry.json` |
| P1 | 决策卡 | A/B 方案对比，用户一键选择 | `decision/request`、`latest` |
| P1 | 成本仪表 | 每 Agent 的 token、费用、缓存命中 | `ccusage` 或本地统计 |
| P1 | 冲突告警 | 写冲突、CRS 冲突、`stale_input` | 契约校验 + 黑板 |
| P2 | 复盘时间线 | 每轮结论与最终方案卡 | `pipeline` 历史 |
| P2 | 编队自动伸缩 | 按任务宽度增减 Agent | 编排器 |

### 19.2 布局方案

```text
┌ 顶栏：Agent 状态条 ──────────────────────────────────────┐
│ ● 领航   ● 侦察   ● 执行   ○ 校核   ● 警戒    token 12.4k │
├──────────┬──────────────────────────┬────────────────────┤
│ 左栏      │        中央画布           │ 右栏                │
│ 编队      │   图层 / 属性表 / 出版     │ 「群聊」 「决策」     │
│ 租约      │                          │  消息流 / 升级卡     │
│ 黑板      │                          │                    │
├──────────┴──────────────────────────┴────────────────────┤
│ 底部抽屉：实况 | 群聊 | 成本 | 时间线                      │
└──────────────────────────────────────────────────────────┘
```

布局原则：

- **不改中央画布**：地图与属性表是主视图，多 Agent 信息放在两侧与底部抽屉。
- **右侧改为双 Tab**：现有“AI 助手”拆成「群聊」与「决策」，决策卡优先展示。
- **左侧 rail 增加「编队」**：成员、租约、黑板三块，点击租约可高亮对应图层。
- **底部抽屉增加「成本」Tab**：与现有 `Ctrl+J` 实况抽屉并列，不新增全局快捷键。
- **状态用图形与文字双重编码**：心跳灯 + 文字状态，避免只靠颜色。

### 19.3 交互约定

| 交互 | 行为 |
| :--- | :--- |
| 点击租约条目 | 画布聚焦对应图层，显示持有者与倒计时 |
| 点击黑板产物 | 定位文件并展示版本、哈希、QA |
| 点击决策卡 | 展开 A/B 方案与证据，用户选择后写决策日志 |
| 群聊发消息 | 默认发给协调 Agent，`@角色` 可定向 |
| 超过轮次上限 | 输入框禁用并提示“请先决策或结束本轮” |

### 19.4 分阶段实现

| 阶段 | 内容 | 改动范围 |
| :--- | :--- | :--- |
| P0 | 只读展示：状态条、租约、黑板 | 新增前端视图，不碰分析模块 |
| P1 | 决策卡、群聊发消息、成本 Tab | 前端 + 复用现有端点 |
| P2 | 自动编队与伸缩 | 新增编排器，独立进程 |

> 任何阶段都必须遵守第 15 节的强硬边界；程序侧新增能力不得绕过租约与 QA。

### 19.5 P0 实现说明（本轮已落地）

| 层 | 文件 | 内容 |
| :--- | :--- | :--- |
| 后端状态层 | `terails/core/collab.py` | 租约、黑板、心跳、消息、升级记录的线程安全存储，状态落在工作区 `.collab/` |
| 后端路由 | `terails/server.py` | `GET /api/collab/state`；`POST /api/collab/heartbeat`、`/lease/acquire`、`/lease/renew`、`/lease/release`、`/artifact`、`/message`、`/escalation` |
| 前端面板 | `terails/web/index.html` | 左侧新增「多 Agent 编队」入口：成员、租约、黑板、升级表单 |
| 前端交互 | `terails/web/app.js` | 6 秒轮询协作状态，渲染成员/租约/产物/升级；底部新增「群聊」「成本」页签 |
| 前端样式 | `terails/web/styles.css` | 编队行、状态点、群聊气泡、成本表 |
| 测试 | `tests/test_collab.py` | 单写多读、租约过期、产物版本、心跳与消息、HTTP 端点 |

**调用示例（外部 Agent）**

```bash
curl -X POST http://127.0.0.1:<port>/api/collab/heartbeat \
  -H "Content-Type: application/json" \
  -d '{"workspace":"D:/work/project","agent_id":"carto","name":"执行 Agent·制图","role":"执行 Agent","tokens":1200}'

curl -X POST http://127.0.0.1:<port>/api/collab/lease/acquire \
  -H "Content-Type: application/json" \
  -d '{"workspace":"D:/work/project","resource":"04_成果数据/a.shp","owner":"carto","ttl_s":900}'
```

**耗时/过程/结果约定**

- 心跳：建议每 10–30 秒一次，超过 30 秒未续约即在界面显示离线。
- 租约：写前申领、每 60 秒续约、写后释放；冲突返回 `conflict: true`，不抢占。
- 黑板：登记时带版本、`sha256`、`qa_status`；下游只引用已登记版本。
- 升级：只由一名 Agent 调用 `/api/collab/escalation`，随后由用户在现有决策面板终裁。
- 成本：通过心跳的 `tokens` 字段累加，底部「成本」页签展示。

**已验证**

- `python -m pytest -q`：27 项通过（含新增 5 项协作测试）
- 浏览器实测：编队面板显示「在线 4 / 租约 1 / 产物 1」，群聊可见数据勘察 Agent证据消息
- 未改动 `map_engine.py`、QGIS 桥接、ArcPy 构建等分析执行模块

### 19.6 R3：实时在线判定与群聊重排

**在线判定（优先级从高到低）**

1. **长连接在线**：`/ws/agent/{agent_id}` 连接即在线，断开即离线
2. **心跳在线**：`presence_ttl_s` 内视为在线（默认 180 秒，建议设为心跳间隔的 3 倍）
3. **离线**：超出 TTL 后判定离线，并给出原因——`quota_status=exhausted` 显示「额度用尽」，否则显示「心跳超时」
4. **未接入过滤**：`integrated=false` 的 Agent 不进入列表（豆包 / Antigravity 等未对接时不占位）

**识别精度**

- `agent_id` 统一规范化：小写、空格转连字符，避免同名重复注册
- 记录 `client`（trae / doubao / antigravity / workbuddy …）与 `model`
- 以 `agent_id` 去重；名称或模型变化只更新展示字段，不新增条目

**群聊布局**

- 左侧「在群 Agent」：头像、名称、角色、在线点
- 右侧消息流：提案 / 质疑 / 证据 / 投票 / 升级 五类左边框
- 发送框：发送目标（全体 / 指定 Agent）+ 消息类型 + 内容
- 6 秒轮询，在线点与最近活跃时间同步刷新

**借鉴的开源项目**

| 项目 | 借鉴点 |
| :--- | :--- |
| Clawd Control | SSE 实时看板、Agent 卡片与健康条 |
| agent-party-dashboard | ACTIVE（2 分钟内）/ IDLE 双态，显示最后活动时间 |
| agent-board | Mailbox 模型：presence 由心跳推导，TTL ≈ 3× 心跳间隔 |
| A2A Agent Card | 用能力卡描述 Agent 身份、模型与端点 |

### 19.7 R4：任务卡、自主认领与右侧三 Tab

**任务卡与认领（运行时）**

- 任务单落 `.collab/tasks.json`；认领锁复用 `leases.json` 的 `task/T-0x` 租约，一个任务同一时刻只有一个持有者。
- 新端点：`POST /api/collab/task`（发布诉求）、`/task/claim`（认领）、`/task/renew`（续约）、`/task/complete`（完成）、`/task/release`（释放）。
- 认领三道闸（服务端强制）：已注册 → `integrated=true` → `quota_status=ok`；前置任务未完成或 `scope` 与其他进行中任务重叠时拒绝。
- 认领成功写入 `[claim]`，完成写入 `[done]`，超时回收写入 `[release]`；`attempted_by` 保留历史持有者，回池后可换人。
- `GET /api/collab/state` 新增 `tasks` 与 `tasks_pending/running/done/open_tasks` 统计。

**右侧 AI 助手三 Tab**

- 「对话」保留外部 Agent 桥接与内置模型；「群聊」合并原底部群聊，含在群 Agent、Token 成本、任务卡、消息流与发送框；「决策」展示升级单并提供发起入口。
- 底部只保留「实况监控 / 属性表」，原「群聊 / 成本」页签移除。
- 6 秒轮询，任务状态、在线点与认领倒计时同步刷新。

**借鉴要点**

| 项目 | 借鉴点 |
| :--- | :--- |
| Muse / 多 Agent 工作台 | Agent 编队条 + 任务收件箱 + 活动流的单列工作区 |
| A2A / Agent Card | 能力与状态同卡展示，认领前先过能力闸 |
| lease-based work queue | 任务与租约一一绑定，超时自动回池 |

### 19.8 R4 T-UI：画布优先、三档 presence 与租约检查

**布局**

- 左侧「多 Agent 编队」面板与人员图标直接删除；左侧默认只保留 48px 图标条，图层/工具/出图/设置按需展开。1440px 下画布从约 53% 提到约 70%。
- 右栏顶部只留一行摘要：`N 人在线 · N 个在写前端`。点击打开浮层抽屉，抽屉里才是 Agent 列表、租约明细、产物与任务看板；常驻像素只留给"正在发生的事"。
- 抽屉只有两个计数：`在办 N`（running 任务的去重持有者）与 `待办 N`（pending 任务）。tokens 不再展示。

**Presence 三档**

| 状态 | 判定 | 前端文案 |
| :--- | :--- | :--- |
| `online` | `last_seen` 年龄 ≤ `presence_ttl_s`，或 WS 在线 | 在线 |
| `stale` | 超过 TTL，但仍有有效租约或 running 任务 | 挂起 |
| `offline` | 超过 TTL 且无租约无任务；额度用尽直接离线 | 离线 |

`acquire_lease` / `renew_lease` / `release_lease` / `register_artifact` / Agent 消息都会 touch `last_seen`；前端只信 `last_seen`，不再用 `created_at` 或消息时间当心跳。`heartbeat_interval_s` 存在时，TTL 至少取其 2 倍；默认 600 秒。

**租约检查与冲突**

- 新增 `POST /api/collab/lease/check`：返回 `held / owner / expires_at / remaining_s`。
- 发布任务时对 `scope` 逐个检查；被他人持有时在操作处显示一行"该文件由 X 持有，剩余 mm:ss"，并阻止发布；平时零展示。
- 导出科研图前对输出资源做同样检查；未接入的写入口后续逐项补。

**消息渲染**

- `[notice]` / `[claim]` / `[done]` / `[release]` / `[task]` 等标签从正文剥离，改为左侧 3px 色块。
- 折叠态 3 行、整体高度 ≤88px，附"展开全文"；内嵌 JSON 用等宽卡片隔离并提供复制。
- 群聊数字改为小徽标，不再用大号统计 pill。

**验收口径**

- 1440px 画布占比 ≥65%；左栏 `[data-panel="collab"]` 数量为 0。
- 三个 Agent 在线时列表只出现 3 个；持租约者显示"挂起"或"在线"，不显示"心跳超时"。
- `last_seen` 落后 < `presence_ttl_s` 时必须是 `online`。
- 折叠消息高度 ≤88px；底栏元素与 attribution 包围盒两两不相交，attribution 右留 24px。

---

### 19.9 R5：互检提案池、零冲突自动排程与三级唤醒

**提案池 `findings`**

存放在 `.collab/findings.json`，结构 `{"findings": {"F-01": {...}}, "next_id": 2}`。一条提案的字段：

| 字段 | 含义 |
| :--- | :--- |
| `finding_id` | `F-01` 起顺序编号 |
| `title` / `detail` | 一句话结论 / 复现与判断依据 |
| `file` | 归属文件，**排程按它分组**，空值单独归一组 |
| `severity` | `low` / `medium` / `high`，只做展示与人读优先级，不参与排程 |
| `raised_by` / `source` | 提出者与来源（哪个任务、哪条消息） |
| `status` | `open` → `dispatched` → `resolved` |
| `task_id` | 派单后回写的任务号 |
| `created_at` / `updated_at` / `dispatched_at` / `resolved_at` | 时间戳 |
| `resolution` / `resolved_by` | 关闭时填的结论与确认人 |

端点四个，**建条是单数、列表是复数**：

| 方法 | 路径 | 用途 |
| :--- | :--- | :--- |
| POST | `/api/collab/finding` | 建条，body 带 `title`、`file`、`severity`、`detail`、`raised_by` |
| GET | `/api/collab/findings?status=&file=` | 列表，按 `open` → `dispatched` → `resolved` 排序 |
| POST | `/api/collab/findings/dispatch` | 零冲突排程，见下一段 |
| POST | `/api/collab/finding/{finding_id}/resolve` | 关闭，带 `resolution`、`resolved_by` |

**零冲突自动排程**

`POST /api/collab/findings/dispatch` 只取 `status = open` 的提案（可用 `finding_ids` 限定范围），按 `file` 归一化后分组，**一组生成一张任务卡**，目标写成 `[互检] <file>：<标题1；标题2>`。

分组后逐组算依赖：与所有 `running` 任务的 `scope` 重叠，或与本批已建任务的 `scope` 重叠，就把对方 `task_id` 写进 `depends_on`。这样同一文件的提案自然串行，不同文件的提案并行——**不靠人工看谁在写什么，靠 scope 重叠自动串起来**。

返回 `{"ok", "dispatched": [...], "skipped": [...], "count"}`。`skipped` 必须给原因：`状态为 resolved`、`提案不存在`、`建任务失败`。派单成功后提案立刻转 `dispatched` 并回写 `task_id`。

**三级唤醒 `POST /api/collab/wake`**

用途：把掉线或挂起的成员拉回来。body **必须用 `target_agent_id`**（传 `agent_id` 会 422），可带 `reason`、`task_id`。

| 级别 | 动作 | 返回字段 |
| :--- | :--- | :--- |
| 一级 | 向该 Agent 的全部 WS 连接推 `{"type":"wake","workspace","target_agent_id","reason","task_id"}` | `ws_delivered` 条数 |
| 二级 | 一级为 0 且该 Agent 注册了 `wake_url` 时 POST 该地址，5 秒超时 | `webhook_ok` |
| 三级 | 无论前两级结果，写入桌面端收件箱并返回可复制文本 | `enqueued_inbox`、`wake_prompt` |

`wake_prompt` 是给"完全够不着"的成员的最后一手：前端复制出来贴给对方，内容包含 state 查询、收件箱拉取、认领回报三步。同时群聊留一条 `[wake] @名字 原因 · T-xx`，署名固定为「协调总线」，不占用发起人的名字。

**抽屉交互（T-02 落地）**

- 成员卡片直显 `active_tasks` 里的 `T-0x`；旧构建没有该字段时前端回落为按任务派生（`app.js:1114`），所以换构建不会出现"卡片空着、人明明在跑任务"
- 每人右侧「⚡ 唤醒」（`.member-wake`），带 `data-agent-id` / `data-task-id` 调 `/api/collab/wake`；对方有在办任务时 `reason` 自动写成"请接手 T-0x"
- 唤醒结果按三级分别提示：WS 送达 N 条 → webhook 已投递 → 复制唤醒口令（复制失败就弹窗展示，不吞掉）
- 抽屉内「待调度提案」区：`#collabFindingList` 列表 + 「总线无冲突派单」按钮。列表**只在抽屉打开时**拉取，避免后台空转；派单后清缓存重拉，提示"无冲突派单 N 组，跳过 M 条"，无派单时给 `skipped[0].reason`
- 提案状态文案固定三档：`open` 待调度 / `dispatched` 已派单 / `resolved` 已复核

**字段踩坑（实测记录，写错就报错）**

- 建条路径单数 `/api/collab/finding`，误用复数 `/findings` → `405 Method Not Allowed`
- 提出者字段是 `raised_by`，传 `author` 会被静默丢弃，落库成 `raised_by: "外部 Agent"`
- 唤醒字段是 `target_agent_id`，传 `agent_id` → `422`
- `state.agents[].active_tasks` 是派生物，任务 `done` 后清空；`status` 是意图态，可能残留 `running`。两者不一致时**以 `active_tasks` 为准**
- `workspace` 传仓库内部子目录（例如 `.collab\_sandbox`）**不会隔离**，仍解析到该仓库的协作目录，实验数据直接写进生产看板。要实验就另开独立仓库副本，别指望换个路径就安全

### 19.10 R6：一键授权自动调度器与双层回报

**定位**：`terails/core/dispatcher.py` 只做编排——拓扑排序、按波次派单、选人、汇报。不执行任务、不写业务代码，状态只存内存，任务真相仍是 `.collab/tasks.json`。

**调度算法**

1. `topo_order`：Kahn 拓扑排序，依赖成环或任务不存在时**显式返回** `cycle` / `missing`，不静默丢单
2. 选任务：不传 `task_ids` 时取全部 `pending`
3. 波次：按排序逐个检查——依赖未完成写进 `blocked_by`；`scope` 与在途任务重叠写进 `serialized` 排队；两者都过才派
4. 选人（`_pick_assignee`）：过滤掉 `integrated=false`、额度非 `ok`、presence 非 `online`、已有 `active_tasks`、本轮已被占用的成员；排序优先 `ws_online` → `wake_url` → 有 key 的模型 provider
5. 监控：5 秒轮询，1800 秒超时；全部完成转 `done`，无路可走转 `blocked`

同一 workspace 同时只允许一个 run，重复调用返回 `已有调度运行中`。

**端点**

| 方法 | 路径 | 说明 |
| :--- | :--- | :--- |
| POST | `/api/collab/authorize` | body `{workspace, task_ids, mode:"auto"}`；返回 `{ok, order, conflicts, run}` |
| GET | `/api/collab/authorize/status` | 返回 `{ok, state, run}`，`run` 为 null 表示从未跑过 |

`run` 字段：`run_id / state / mode / reason / order / conflicts / completed / skipped / serialized / blocked_by / dispatched / created_at / updated_at`。`conflicts` 是会被串行化的任务对，作为"零冲突"的证据而不是缺陷。

**返回值速查**

| 层级 | 字段 | 类型 | 说明 |
| :--- | :--- | :--- | :--- |
| 顶层 | `ok` | bool | 成败只看它，不要用 HTTP 200 判断 |
| 顶层 | `error` | str | 4 类之一，见下表 |
| 顶层 | `order` | list[str] | 拓扑序，含被阻塞、未派出的 |
| 顶层 | `conflicts` | list[list[str]] | 会被串行化的任务对 |
| 顶层 | `run` | obj \| null | 本轮运行态；报 `已有调度运行中` 时给的是**旧 run** |
| `run` | `state` | str | `running` / `done` / `blocked`（无 `pending`） |
| `run` | `dispatched[]` | list[obj] | 每项含 `task_id / channel / assignee / ok / at / state / reported`，`channel` 取值 `ws`、`webhook`、`model` |
| `run` | `blocked_by` | **map** | `{task_id: [未完成的依赖…]}`。**是字典不是数组**，按 list 解析会报错 |
| `run` | `completed` / `skipped` / `serialized` | list[str] | 已完成 / 被跳过（原因在 `reason` 或卡上）/ 因 scope 重叠而排队 |

`ok:false` 的四种形态，各自带的附带字段不同，前端必须分开处理：

| `error` 文本 | 附带字段 | 含义与处置 |
| :--- | :--- | :--- |
| `已有调度运行中` | `run` | 同 workspace 只允许一个 run；先查 `authorize/status`，等它结束或重启进程 |
| `没有可调度的任务` | 无 | 没有 `pending` 卡，什么都不做。这是正确行为，不是故障 |
| `依赖成环：T-01、T-02` | `cycle` | 拓扑排序发现环，列出环上的卡；去改 `depends_on` |
| `任务不存在：T-99` | `missing` | 传了不存在的 `task_id` |

**实操流程（照敲）**

```powershell
$h  = "http://127.0.0.1:56457"                                  # 端口取自 ~/.terails/runtime.json
$ws = "D:\桌面\AutoGIS工作文档\gis-advisor-v2"                   # 必须是仓库根，不能是子目录
$enc = [uri]::EscapeDataString($ws)

# ① 先看清盘面：哪些卡 pending、谁的 active_tasks 为空
$s = Invoke-RestMethod "$h/api/collab/state?workspace=$enc"
$s.tasks | Where-Object status -eq "pending" | Select-Object task_id,depends_on,scope
$s.agents | Select-Object name,presence,ws_online,active_tasks

# ② 授权（省略 task_ids 表示全部 pending；写死 task_ids 只排指定几张）
$b = @{ workspace = $ws; mode = "auto" } | ConvertTo-Json -Compress
$r = Invoke-RestMethod "$h/api/collab/authorize" -Method Post `
       -Body ([Text.Encoding]::UTF8.GetBytes($b)) `
       -ContentType "application/json; charset=utf-8"
$r.ok; $r.order; $r.conflicts            # 冲突数要报给用户，它是"零冲突"而不是"零问题"

# ③ 轮询：state 变 done 或 blocked 即结束
Invoke-RestMethod "$h/api/collab/authorize/status" | Select-Object -ExpandProperty run |
  Select-Object state,completed,skipped,serialized
```

三个必踩的点：`workspace` 走 URL 编码后再拼查询串，否则 `D:\` 里的反斜杠会被吃掉；发中文 JSON 必须 `UTF8.GetBytes` + `charset=utf-8`，否则 PowerShell 按 GBK 编码，服务端解出乱码；写死 `task_ids` 就只排这几张，要排全部**别传这个键**（空数组 `@()` 的语义尚未单独验证，别赌）。

**双层回报 `user_summary` / `audit_evidence`**

设计意图：同一条消息里，一层给人看，一层给机器查。用户不读 JSON，审计不读散文。

| 字段 | 面向 | 形态 | 何时必带 |
| :--- | :--- | :--- | :--- |
| `user_summary` | 人 | 3 行白话，固定顺序「做了什么 / 界面变化 / 下一步」 | `kind=done`、`kind=dispatch_summary`、任务卡 `complete` |
| `audit_evidence` | 机器 / 复核 | 1 行 `key=value`，空格分隔 | 同上；带数字门槛的验收必须带 |

`POST /api/collab/message` 与 `/api/collab/task/complete` 都接受这两个字段，落库时原样保存，服务端不改写、不补默认值。

写作红线：

- **三行就是三行**，用换行分开，不合并成一段。界面只截断显示，合并后第一行会把其余内容吃掉
- 每行控制在 40 字以内，一句话说完一件事。不写"经过仔细分析我们认为……"这类铺垫
- 「界面变化」没有就写 `暂无，纯文档`。空着比编造好，但空着等于没交代
- **禁止把命令输出、表格、堆栈贴进 `user_summary`**。要贴证据就贴进正文 `content`，`user_summary` 只留结论
- `audit_evidence` 是 `k=v` 用空格隔开的一行，值里**不能有空格**：多值用逗号（`pytest=90passed`、`scope=AGENTS.md,docs/*`），不要写成 `scope=AGENTS.md and docs`。中文键名一律不用
- 数字必须带口径：写 `pytest=90passed`，不写 `pytest=ok`；写 `ledger=0error/4warn`，不写 `ledger=通过`（4 个 warn 也是"通过"，但必须让人看见）
- 没有实测证据的项写 `未验证`，不要省掉这一项。省掉等于宣称验过

示例一，单任务完成（`POST /api/collab/message`，`kind=done`）：

```json
{
  "workspace": "D:\\桌面\\AutoGIS工作文档\\gis-advisor-v2",
  "role": "agent",
  "agent_name": "豆包",
  "target": "all",
  "kind": "done",
  "content": "[done] T-07 完成 · 19.10 补 authorize 实操与返回值速查、双层回报示例",
  "user_summary": "做了什么：补完 authorize 实操流程、返回值速查表与双层回报示例\n界面变化：暂无，纯文档\n下一步：等 T-08/T-09 完成后接 T-10 终验",
  "audit_evidence": "task=T-07 status=done owner=豆包 commit=abc1234 scope=docs/MULTI_AGENT_COLLABORATION.md ledger=0error/4warn numbering=0-20+19.1-19.10连续"
}
```

示例二，任务卡收官（`POST /api/collab/task/complete`）：

```json
{
  "workspace": "D:\\桌面\\AutoGIS工作文档\\gis-advisor-v2",
  "task_id": "T-07",
  "owner": "豆包",
  "note": "三项全部落地，编号无断号",
  "user_summary": "做了什么：T-07 三项落地并推送\n界面变化：暂无，纯文档\n下一步：等依赖齐后接 T-10",
  "audit_evidence": "task=T-07 status=done owner=豆包 scope=docs/MULTI_AGENT_COLLABORATION.md result=3/3 completed_at=2026-12-06T23:50:00+08:00"
}
```

反例（三种最常见，见到就退回）：

- `user_summary` 写成一整段 300 字的复盘 —— 群里只显示前两行，等于什么都没说
- `audit_evidence` 写 `任务已完成，测试都过了` —— 没有一个可核的数，无法反查
- 只发 `content` 不带双层 —— 界面上退化成一条普通消息，调度台抓不到进度

调度器自己汇报时署名「调度器」，`kind` 用 `done`（单任务）或 `dispatch_summary`（整轮），并同样带双层：整轮的 `audit_evidence` 写 `run=… state=… completed=… conflicts=N skipped=N`。

**前端调度台（T-05）**

- 右栏三 Tab：助手（1 对 1 问答）/ 群聊 / 调度台
- 群聊消息带双层时，顶部是三行白话简报（CSS 截断），`audit_evidence` 默认折叠成一行，点开才看
- 调度台三段：① 待授权任务 + 「授权自动执行」（调 `/api/collab/authorize`，提示 `order` 与冲突数）② 待调度互检提案 + 「总线无冲突派单」③ 冲突拍板。**原来的"用户发起升级"输入框已删**

**边界与踩坑**

- 调度器是内存态：进程重启后 `run` 丢失，重新 `authorize` 即可从 `tasks.json` 接着排；别把 `run.state` 当唯一真相
- `mode` 只支持 `auto`，传其它值直接报错而不是静默降级
- 构建时 `dirty=true` 的包不算交付物：`build_info.json` 里 `commit` 对得上 HEAD、`dirty` 为 `false`、`built_at` 晚于该提交，三条同时满足才算
- **任务卡上的收件人是自然语言，调度器不认**。`_pick_assignee` 只看 `integrated`、额度、`presence`、`active_tasks`、`ws_online`，不读 `goal` 里那句"请豆包"。2026-12-06 23:24:57 的 T-07 卡面写明「请豆包更新 `docs/MULTI_AGENT_COLLABORATION.md`」，23:25:23 被自动调度派给了当时 WS 在线的 WorkBuddy，最后由人手动释放回 `pending` 才归位。要指定人，必须在卡上加 `assignee_id` 硬绑定，或者干脆不启用 `authorize`、让人自己认领
- **run 会被一次失败的派单锁死**。同一实例里 `run_5ee32b4e` 于 23:25:23 把 T-07 派给 WorkBuddy；T-07 在 23:30:10 被 release 回 `pending`，但 run 不知道，`dispatched[0]` 仍是 `state=running`、`reported=false`，`run.state` 一直停在 `running`。此后任何 `authorize` 调用都只回 `{"ok":false,"error":"已有调度运行中"}`，等于调度器整体瘫痪，直到 1800 秒超时或进程重启。**派单被人工撤销时，必须同时结束对应 run**，否则撤销动作会把总线自己卡住
- `blocked_by` 是 `{task_id: [依赖…]}` 的字典，不是数组。同期 `completed` / `skipped` / `serialized` 都是 `list[str]`，同一个 `run` 里类型不统一，前端与文档都要按字段分开处理

### 19.11 R8/R9：Batch 1 固定端口、指名调度与规划隔离

**定位**：这一批不新增界面，全部是"让跑起来的东西不再漂"——端口不再随机、卡能点名派、run 不再被僵尸占位卡死、规划不再串味。

**固定端口（`terails/desktop.py`）**

`_resolve_port(preferred=8766)` 三态：① 8766 空闲 → 自己起服务；② 8766 上已有 Terails（`_terails_alive` 查 `/api/health`，要求 `ok=true` 且 `app=="Terails"`）→ **复用现有实例**，跳过启动后端；③ 8766 被别的程序占用 → 按 8767–8770 顺序探测；四个都不可用就明确抛错，不再随机挑端口。

启动成功写 `~/.terails/runtime.json`（`url` / `port` / `pid` / `updated_at`），进程退出时清理。外部 Agent 一律从这里取地址，不写死端口。

**D-01 定案：`status` 由 `active_tasks` 派生**

`terails/core/collab.py`：有 `active_tasks` → `running`；没有 → 若原先声明 `running` 则降为 `idle`；其余保持。原值保留在 `declared_status`。

实测（2026-12-07 00:2x）：TraeCode `declared=running` 而 `active` 为空 → `status=idle`；WorkBuddy 同；豆包持有 T-10 → `status=running`。**读意图看 `declared_status`，读事实看 `status`**，前端只显示 `status`。这条把 T-03 起连续两轮判不过的 G1 假红消掉了。

**指名调度：`preferred_agent` 与 `allow_provider_fallback`**

建卡（`POST /api/collab/task`）新增两个字段：

| 字段 | 类型 | 默认 | 行为 |
| :--- | :--- | :--- | :--- |
| `preferred_agent` | str | `""` | 非空时 `_pick_assignee` 只接受 `name` 或 `agent_id` 匹配者，其余候选直接跳过 |
| `allow_provider_fallback` | bool | `true` | 为 `false` 时外部 Worker 不可达**不回落**内置模型 Worker，直接 `return None`；指名任务绝不错派 |

这修的就是 T-07 那次错派：23:24:57 的卡片写着"请豆包"，但当时字段不存在，调度器把卡给了 WorkBuddy。同样的意图写成 `preferred_agent:"doubao"` 就能硬约束。前端发布诉求时带这两个字段（`app.js:1814`），任务卡渲染指名徽标（`app.js:1584-1585`）。

**僵尸占位自检与 release 联动**

- `_prune_dispatched`：每轮检查 `run.dispatched`——任务消失、被 release 回 `pending`、认领人变了，立即解除占位，记进 `run.released[]` 与 `released_ids[]`
- `notify_release`：`task/release` 成功后同步调用；若无其他在途任务，`run.state` 直接转 `done`
- `POST /api/collab/authorize/cancel`：body `{workspace, reason}`（`reason` 默认"用户取消调度"），释放本调度器持有的认领并冻结后续派发

三条合起来解掉了 19.10 记的"run 被撤销派单锁死"：T-07 那次 `run_5ee32b4e` 卡了十分钟只能靠重启，现在 release 那一刻就会自愈。

**规划隔离（`terails/core/recipes.py`）**

- 规划文件按 workspace 隔离：`_workspace_key` = normcase(abspath) 的 SHA1 前 12 位，落在 `_state_dir()/workspaces/<key>/`（`pipeline_steps.json`、`active_plan.json`）；空 workspace 保持旧全局目录，兼容老调用与测试
- `STALE_RUNNING_S = 600`：加载时把超过 10 分钟仍 `running` 的步骤降级，避免底部挂"幽灵进行中"
- `_LAST_PLAN_WORKSPACE` 镜像：内部 recipe 追加步骤时同步一份到最近工作区，避免隔离后工具新产出的步骤在底部看不见

新增端点：`GET /api/pipeline/steps`、`POST /api/pipeline/activate_plan`、`POST /api/pipeline/clear`。

**前端 Batch 1（T-09，`497f9b9`）**

- 唤醒口令浮层整块删除，改静默复制 + 顶部 3 秒自动消失的轻提示（`#appToast` 移到 `body` 层，避开抽屉 `transform` 造成的定位囚笼）
- 剪贴板被拒不再弹窗，口令挂起，下一次用户手势静默重试一次
- `.floating-dock` 上移到画布顶部居中的毛玻璃胶囊，`liveBanner` 随之下移让位，窄窗 1200px 档压薄
- 比例尺改自适应明暗的毛玻璃胶囊 + 黑白交替分划杆；底图/主题切换加 240ms 过渡（`#mapMatScrim` + `html.theme-blend`）
- 群聊四角色磨砂材质：琥珀钛金 / 冰青蓝 / 翡翠绿 / 薰衣草紫；双层人话折叠保留

**边界**

- `_resolve_port` 的第②态是"复用"不是"重启"：复用时不重写 `runtime.json`、不起后端，所以改了代码不重启进程就不会生效——和"代码进仓库 ≠ 运行端有代码"是同一个坑
- `allow_provider_fallback` 只影响"回落到内置模型"这一条路径，不影响 `ws` / `webhook` 派单
- 规划按规范化路径的哈希分目录，同一目录的相对/绝对写法能对上，但符号链接指向同一目录会被当成两个工作区

---

## 20. 变更记录

| 日期 | 变更 | 作者 |
| :--- | :--- | :--- |
| 2026-12-05 | 初稿：多 Agent 协同风险与优化说明 | TraeCode |
| 2026-12-05 | 补充执行 Agent 身份、行事风格、优化点与修改范围 | TraeCode |
| 2026-12-05 | 按飞鸟编队重构：角色编队、四条规则参数、提效与提正确率机制、效果推演、双目标验收 | TraeCode |
| 2026-12-05 | 新增强硬边界、单一上报与用户终裁、省 token Skill 清单、多 Agent Skill 清单、程序侧功能与布局设计 | TraeCode |
| 2026-12-05 | R3：长连接 + TTL 在线判定、未接入过滤、额度用尽离线原因、群聊双栏重排、补充开源借鉴 | TraeCode |
| 2026-12-05 | R4：任务卡与自主认领、右侧 AI 助手三 Tab、底部页签收敛 | TraeCode |
| 2026-12-05 | R4 T-UI：删除左栏编队、右栏摘要 + 抽屉、三档 presence、租约检查、消息折叠与底栏压盖修复 | TraeCode |
| 2026-12-06 | R5：互检提案池 `findings.json`、按 scope 重叠的零冲突自动排程、三级唤醒 `/api/collab/wake`、`active_tasks` 派生字段（19.9 节，豆包校核补记契约与踩坑） | TraeCode / 豆包 |
| 2026-12-06 | R6：一键授权自动调度器 `dispatcher.py` + `/api/collab/authorize`、`user_summary`/`audit_evidence` 双层回报、右侧三 Tab 重塑为助手/群聊/调度台（19.10 节） | TraeCode / WorkBuddy / 豆包 |
| 2026-12-06 | R7：19.10 补 authorize 实操流程（照敲脚本）与返回值速查（`blocked_by` 是 map、`ok:false` 四形态各有附带字段）、双层回报书写红线与三例反例、"任务卡收件人不被调度器识别"与"run 被撤销派单锁死"两条实例（19.10 节） | 豆包 |
| 2026-12-06 | R8：Batch 1 后端——固定桌面端口 8766 与实例复用、`preferred_agent` 指名调度、`allow_provider_fallback` 禁回落、规划按 workspace 隔离（19.11 节） | TraeCode |
| 2026-12-06 | R9：僵尸占位自检 `_prune_dispatched`、`task/release` 联动结束 run、`POST /api/collab/authorize/cancel`，解掉 run 锁死（19.11 节） | TraeCode |
| 2026-12-07 | 终验补记：D-01 定案（`status` 由 `active_tasks` 派生、原值留 `declared_status`）、19.11 增前端 Batch 1 与三条边界；T-10 校核（19.11 节） | 豆包 |
