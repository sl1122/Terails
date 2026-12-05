# Presence 语义审核包（T-UI / A-02 R4）

审核对象：`audit/presence-f58cbb1` 分支，基线 `f58cbb1`（含台账 `960a1ff`）。
目的：请独立审核「在线 / 挂起 / 离线」的定义、`last_seen` 的刷新边界，以及前端是否仍把消息时间当心跳。

## 1. 一句话定义

`presence` 只看 Agent 的 `last_seen` 与 `presence_ttl_s`；租约/任务只决定"超时后算挂起还是离线"，不参与在线判定。

## 2. 状态机

```text
quota_status == "exhausted"
  -> offline（offline_reason = 额度用尽）        # 最高优先级

ws_connected 且 age <= max(ttl, 600)
  或 age <= ttl
  -> online

age > ttl 且（持有未过期租约 或 有 running 任务）
  -> stale（前端文案：挂起）                     # 不显示“心跳超时”

其余
  -> offline（offline_reason = 心跳超时）
```

其中：

- `age = now - last_seen`，单位秒；`last_seen` 缺失按 `None` 处理，不满足 online 条件。
- `ttl = presence_ttl_s`，默认 600 秒。
- `ws_connected` 仍要求 `age <= max(ttl, 600)`，避免进程崩溃后残留的 WS 标记把 Agent 永久判在线。
- `stale` 的前提是"还在持有工作"：未过期租约的 owner，或 `status=running` 任务的 `claimed_by`。租约过期且任务结束后，下一次快照会直接转 `offline`。

## 3. last_seen 刷新矩阵

| 写操作 | 是否 touch `last_seen` | 代码位置 |
| :--- | :--- | :--- |
| `POST /api/collab/heartbeat` | 是 | `collab.py` `heartbeat` |
| WebSocket 连接建立 | 是 | `collab.py` `set_ws_presence` |
| `lease/acquire` | 是 | `collab.py` `acquire_lease` |
| `lease/renew` | 是 | `collab.py` `renew_lease` |
| `lease/release` | 是 | `collab.py` `release_lease` |
| `artifact` 登记 | 是 | `collab.py` `register_artifact` |
| Agent 消息 | 是 | `collab.py` `add_message`（`role != "user"`） |
| 用户消息 | 否 | 同上，用户消息不替 Agent 续命 |
| 任务 claim/complete/release | 是（间接） | 走租约 + Agent 消息 |
| 直接 git commit / 手改文件 | **否** | 不走协作 API，因此不刷新 |

第 9 行是本次审核最需要确认的取舍：WorkBuddy 在 22:12–22:25 连续提交，但最后心跳停在 20:53，总线仍判它离线。这是"总线活动"与"代码活动"两个口径，不是同一件事。

## 4. TTL 规则

```python
interval = heartbeat_interval_s or 0
requested = presence_ttl_s or 0
ttl = max(requested or 600, interval * 2 if interval else 0)
ttl = max(30, ttl)
```

- 默认 600 秒。
- Agent 上报 `heartbeat_interval_s` 时，TTL 至少取 2 倍间隔，避免 300 秒心跳必然掉档。
- Agent 显式传更小的 `presence_ttl_s` 且未传间隔时，保留显式值（测试用 60 秒）。
- 明确取舍：TTL 是 per-agent 字段，不是全局常量。

## 5. 前端行为

- `collabPresenceText`：`online -> 在线`、`stale -> 挂起`、`offline -> 离线`。
- `collabPresenceTitle`：挂起显示"租约或任务中，最后心跳 X"；离线才显示 `offline_reason`（额度用尽 / 心跳超时）。
- 右栏摘要 `N 人在线 · N 个在写前端`：在线数取 `stats.online_agents`；写前端数取 `stats.web_writers`（`terails/web/` 下未过期租约的去重 owner）。
- Agent 列表默认过滤 `presence === "offline"`；点"全部"才显示离线。
- 群聊消息渲染不读取 `created_at` 判断在线，也不把消息时间当心跳。

## 6. 审核重点

请逐条给出"通过 / 需修改 / 有疑问"：

1. `stale` 只给"仍持有租约或 running 任务"的 Agent，是否合理？还是所有超过 TTL 的都应叫 stale？
2. `lease/release` 也 touch `last_seen`，是否会让"刚释放就离线"的 Agent 多活一个 TTL？这是否可接受？
3. 用户消息不 touch，是否正确？还是"用户在群里说话"也应证明某个 Agent 在线？
4. 直接 git commit 不算活动，是否需要补 `post-commit` 钩子或 `POST /api/collab/touch`？如果不补，WorkBuddy 这类"离线提交"会持续出现。
5. `ws_connected` 仍要求 `age <= max(ttl, 600)`，是否会误杀"长连接正常但 10 分钟没发消息"的 Agent？
6. 额度用尽优先级高于在线，是否合理？额度恢复后是否应自动回在线？
7. `busy` 同时按 `agent_id` 和 `name` 匹配，重名 Agent 是否会误判？
8. `in_progress_agents` 只算 running 任务的去重 `claimed_by`，不算"只持租约没任务"的 Agent；这是否符合"在办"的定义？
9. `stale` 文案"挂起"是否会让人误以为 Agent 主动暂停？是否应改"心跳超时·持有任务"？
10. TTL 默认 600 秒、2 倍间隔规则，是否适合所有接入方式（HTTP 轮询、WS、手工触发）？

## 7. 源码阅读地图（基线 f58cbb1）

| 文件 | 关键位置 | 内容 |
| :--- | :--- | :--- |
| `terails/core/collab.py` | L23 | `DEFAULT_PRESENCE_TTL_S = 600` |
| | L140–197 | `heartbeat`：TTL 计算、记录写入 |
| | L199–229 | `_touch_agent`：按 id 或 name 刷新 `last_seen` |
| | L246–339 | acquire / renew / release / check_lease |
| | L341–370 | `register_artifact` touch |
| | L372–430 | `add_message` touch（仅非用户） |
| | L757–877 | `snapshot`：租约/任务 owner 集合、三档 presence、stats |
| `terails/server.py` | L885–900 | `CollabHeartbeatRequest`（含 `heartbeat_interval_s`） |
| | L1141–1178 | state / heartbeat / lease-check 路由 |
| `terails/web/app.js` | L1063–1080 | presence 文案/颜色/title |
| | L1098–1168 | 抽屉 Agent 列表与过滤 |
| | L1382–1400 | 顶部摘要与 `web_writers` |
| | L1218 | 群聊目标只列非离线 Agent |
| `terails/web/index.html` | 摘要行/抽屉 | `collabSummaryBtn`、`collabDrawer`、`drawerInProgress/Pending` |
| `terails/web/styles.css` | 文末 T-UI 段 | 6px 状态点、12/13px、消息折叠 52px |
| `tests/test_collab_presence.py` | 全文 | 6 项 presence/lease/touch 测试 |
| `docs/MULTI_AGENT_COLLABORATION.md` | 19.8 | 三档语义与验收口径 |

## 8. 回归与证据

- `py -3.12 -m pytest -q` → **55 passed, 5 warnings**
- `node --check terails/web/app.js` → 0
- 1440×900 审计（`?ui_audit=1`）：`canvas_ratio=0.705`、`collab_panels=0`、`agents_visible=3`、`presence_violations=[]`、`message_max_height=86.59`、`bottom_intersections=[]`
- 浏览器实测：3 个在线 Agent 列表、持租约者显示"在线"而非"心跳超时"、冲突行、消息折叠/展开、无控制台错误

## 9. 已知限制

1. 总线在线 ≠ 代码在工作；直接 git 提交/手改文件不刷新 `last_seen`。
2. `quota_status` 由 Agent 自报，服务端不探测真实额度。
3. `ws_connected` 是记录字段，不是服务端持有的活跃连接表；仍靠 TTL 兜底。
4. `stale` 只在持有租约/任务时出现；释放后立即转离线。
5. 时间解析对无时区字符串按 UTC 处理；`last_seen` 写入带本地时区偏移。
6. 前端只消费服务端 `presence`；若服务端字段缺失，会退化为 `offline` 分支。

## 10. 审核方式

```powershell
git fetch origin audit/presence-f58cbb1
git checkout audit/presence-f58cbb1
py -3.12 -m pytest tests/test_collab_presence.py -q
```

分支只包含 `f58cbb1` 的源码 + 本审核文档，不包含主工作区其他人的未提交改动。
