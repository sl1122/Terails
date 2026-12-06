# Terails 外部 AI Agent 全方位接入与操控指南

> 本文档面向任意外部 AI Agent（如 **Claude Code / Cursor / Windsurf / Antigravity / OpenHands / 自定义 Agent**），完整说明如何发现、接入、实时操控 **Terails AI-Native 桌面 GIS 科研工作台**，并实现大局规划同步、实时工具与代码流可视化、600 DPI 科研出图与双向人机协作。

---

## 1. 系统架构与两种接入方式

Terails 桌面端（`Terails.exe` 或 `python -m terails.desktop`）启动后，会在本机监听一个动态 HTTP + WebSocket 控制端口，并将运行态信息实时写入：

```text
~/.terails/runtime.json
```

示例内容：
```json
{
  "url": "http://127.0.0.1:8766",
  "port": 8766,
  "pid": 28088,
  "updated_at": "2026-12-05T18:33:58"
}
```

外部 Agent 可任选以下 **两种方式** 接入（也可混合使用）：

| 接入方式 | 适用场景 | 优势 |
| :--- | :--- | :--- |
| **方式 A：MCP Server（stdio JSON-RPC）** | 支持 MCP 的客户端（Cursor / Claude Desktop / Windsurf / Antigravity 等） | 零代码配置，开箱即得 20 个标准 `terails_*` 工具 |
| **方式 B：HTTP REST 直连** | 具备 Shell / Python 执行能力的 Agent、自定义工作流脚本 | 100% 覆盖全部 50+ 路由，包括最新增量步骤更新与实况代码流 |

---

## 2. 30 秒快速接入配置

### 2.1 MCP 客户端配置（`mcp.json` / `claude_desktop_config.json`）

```json
{
  "mcpServers": {
    "terails": {
      "command": "python",
      "args": ["-m", "terails.mcp_server"],
      "cwd": "d:/桌面/AutoGIS工作文档/gis-advisor-v2"
    }
  }
}
```

> 若使用已安装的 Python 包环境，省略 `cwd` 即可；MCP Server 会自动读取 `~/.terails/runtime.json` 并将操作同步到已打开的 Terails 桌面窗口。

### 2.2 Python 直连最小客户端（推荐复用于任意外部脚本）

```python
import json, urllib.request
from pathlib import Path

def terails_base_url() -> str:
    rt = json.loads((Path.home() / ".terails" / "runtime.json").read_text(encoding="utf-8"))
    return rt["url"].rstrip("/")

def terails_api(method: str, path: str, body: dict | None = None, timeout: int = 120) -> dict:
    url = f"{terails_base_url()}{path}"
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        url, data=data, headers={"Content-Type": "application/json"}, method=method.upper()
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))

# 1) 健康检查 & 能力自省
assert terails_api("GET", "/api/health")["ok"] is True
caps = terails_api("GET", "/api/capabilities")
```

---

## 3. 黄金 6 步人机透明协同作业流

为避免“后台黑箱沉默几分钟后突然甩结果”，外部 Agent 驱动 Terails 必须遵循以下 **6 步透明协议**：

1. **启动自省（Discovery & Introspection）**
   - 读取 `~/.terails/runtime.json` → 调 `GET /api/health` 与 `GET /api/capabilities`，动态确认本机已就绪的 GIS 引擎（`arcgis_pro` / `qgis` / `gdal` / `python`）、期刊风格、学术色板与控制动作。
2. **同步工作区与推送大局规划（Global Plan）**
   - 调 `POST /api/control/dispatch`（`open_folder`）切换桌面工作区；
   - 调 `POST /api/pipeline/plan` 推送包含 3–8 个结构化步骤的大局规划（自动归档至 `~/.terails/plans/*.md`，顶栏「执行规划」Tab 立即亮起进度徽标）。
3. **执行中实时增量更新步骤、工具与代码（Live Telemetry）**
   - 每进入一个步骤、调用一个核心工具或执行一段脚本，实时调用 **`POST /api/pipeline/step/update`**（更新 `status: running → completed/failed`、`tool_event`、`code`、`log_line`、`output`、`elapsed_s`）；
   - 桌面端会自动点亮顶栏 1.5px 精密光轨、刷新底部进度锚点（`步骤 2/5 · ArcPy · FlowDir · 00:08 ▴`），并在「执行规划」双栏视图与底部统一实况抽屉（`Ctrl+J`）中实时渲染工具芯片链与正在运行的代码。
4. **空间产物即时叠加可视化（Visual Sync）**
   - 每产出一个关键矢量/栅格/统计表，调 `POST /api/control/dispatch`（`add_and_focus_layer` 或 `set_active_layers`），让用户在交互地图画布或属性表亲眼看见阶段成果。
5. **版面空间感知 + 600 DPI 科研成图 + 看图自检**
   - 出图前调 `POST /api/map/layout-analysis` 获取数据质心与零碰撞推荐坐标；
   - 调 `POST /api/control/dispatch`（`update_carto_style`）驱动控件聚光灯，再调 `POST /api/map/render` 出图并推 `show_publication`；
   - 立即多模态查看生成的 PNG，按 6 条红线（零压盖、零撞框、重心平衡、图底比合理、度分经纬网规范、语义图例完整）自检。
6. **双向桥接汇报与按需交付（Human-in-the-Loop）**
   - 调 `POST /api/agent-bridge/reply` 向 Terails 右侧「AI 助手」推送结论摘要；
   - 仅当需要人工拍板或二次微调时，调用 `POST /api/decision/request`（或轮询 `/api/decision/latest`）读取用户确认单。

---

## 4. 20 个内置 MCP 工具全量参考

| 分类 | MCP 工具名 | 核心功能 |
| :--- | :--- | :--- |
| **感知与状态** | `terails_get_ui_state` | 读取桌面端当前视图、工作区、勾选图层、属性表与 UI 错误 |
| | `terails_get_capabilities` | 动态自省全部期刊风格、色板、本机引擎与可用控制动作 |
| | `terails_scan_workspace` | 扫描项目目录的矢量/栅格/表格、CRS 冲突与字段结构 |
| | `terails_read_table` | 读取 `.csv / .xlsx / .dbf / .shp` 属性表内容 |
| **空间分析与质检** | `terails_qgis_search` | 检索本机 QGIS 700+ Processing 算法 |
| | `terails_qgis_describe` | 查看指定 QGIS 算法的完整参数 Schema |
| | `terails_qgis_run` | 运行指定 QGIS 算法并自动把结果注册到桌面画布 |
| | `terails_recipe_data_audit` | 数据健康体检与坐标系冲突诊断 |
| | `terails_recipe_buffer_coverage` | 一键执行设施服务缓冲覆盖分析 |
| | `terails_recipe_entropy_weight` | 一键执行熵权法综合评价 |
| | `terails_run_qa_gate` | 对产出图层/表格执行确定性空间 QA 门禁核验 |
| **科研制图与工程** | `terails_analyze_layout` | 16×16 空间占用网格分析，返回零碰撞推荐坐标 |
| | `terails_apply_carto_style` | 同步调校前端制图参数并触发聚光灯与实时重渲 |
| | `terails_render_publication_map` | 渲染 600 DPI 科研专题图（单图 `1x1` / 组图 `1x2`、`2x2`） |
| | `terails_build_aprx` | 调用本机 ArcPy 一键构建原生 `.aprx`（含 Map + Layout） |
| **大局规划与人机协作** | `terails_set_plan` | 推送结构化大局执行规划并归档为 `.md` |
| | `terails_poll_user_messages` | 拉取用户在 Terails AI 助手框发来的消息与完整上下文 |
| | `terails_post_assistant_message` | 向 Terails 右侧 AI 助手框推送结构化回复 |
| | `terails_await_user_decision` | 发起出版交付决策闸门并阻塞等待用户确认 |
| | `terails_get_latest_decision` | 读取最近一次用户提交并编译好的决策指令 |

---

## 5. 核心 HTTP REST API 协议与 Payload 示例

### 5.1 推送大局规划：`POST /api/pipeline/plan`
```json
{
  "meta": {
    "title": "X流域水文分区与地形特征分析",
    "crs": "Xian 1980 / 3-degree GK CM 105E",
    "scope": "15m 水文DEM → 集水区 → ≥2km²分级河网 → <10hm²最大共享边合并",
    "workspace": "D:/work/x_basin"
  },
  "steps": [
    {"id": "s1", "title": "等高线+高程点建 15m DEM", "engine": "ArcPy", "status": "pending"},
    {"id": "s2", "title": "提取集水区与≥2km²分级河网", "engine": "ArcPy/Python", "status": "pending"},
    {"id": "s3", "title": "微子流域(<10hm²)最大共享边合并与专题出图", "engine": "ArcPy/Terails", "status": "pending"}
  ]
}
```

### 5.2 单步实时增量更新（工具链 + 正在运行的代码 + 输出日志）：`POST /api/pipeline/step/update`
```json
{
  "step_id": "s2",
  "status": "running",
  "code_lang": "python",
  "code": "streams = Con(facc_basin >= 8889, 1)\norder = StreamOrder(streams, fdir, 'STRAHLER')",
  "log_line": "[OK] 提取河网总长 68.87 km（1级 37.72 km / 2级 14.69 km / 3级 16.46 km）",
  "tool_event": {
    "id": "tl_stream",
    "name": "StreamOrder",
    "engine": "ArcPy",
    "status": "running",
    "args": "threshold=2.0km² (8889 cells), method=STRAHLER"
  }
}
```
完成后再次调用同一个 `step_id` 与 `tool_event.id`，传入 `"status": "completed"`、`"output": "D:/work/x_basin/river.shp"`、`"qa_status": "PASS"`、`"elapsed_s": 4.2`。

### 5.3 独立发射 AG-UI 实况事件：`POST /api/control/ops`
```json
{
  "op_id": "op_gdal_warp_01",
  "kind": "tool",
  "step_id": "s1",
  "engine": "GDAL",
  "tool_name": "gdal.Warp",
  "title": "重投影 tm01 至 UTM 49N",
  "status": "running",
  "args_summary": "EPSG:32648 -> EPSG:32649, res=30m",
  "code": "gdal.Warp('tm01_49n.tif', 'tm01.img', dstSRS='EPSG:32649', xRes=30, yRes=30)"
}
```
> 再次以相同 `op_id` 发送 `"status": "done"` 和 `"elapsed_ms": 1820` 即可原地更新状态，避免列表刷屏。内置的 `/api/map/render` 与 `/api/script/run` 已自动内置该埋点。

### 5.4 600 DPI 科研出版出图：`POST /api/map/render`
支持单图 `1x1` 与多图 `1x2` / `2x2`、任意 N 类离散语义图例、纯栅格度分经纬网自动反算、面/线分级显式字段：
```json
{
  "title": "2000年与2011年研究区土地利用空间格局对比图",
  "subtitle": "基于相对辐射归一化分类（底部共享离散图例 · 零压盖排版）",
  "layout_mode": "1x2",
  "journal_style": "elsevier_modern",
  "preset_id": "nature_double",
  "graticule_mode": "lonlat_grid",
  "graticule_density": 4,
  "north_style": "classic_swallow",
  "scale_style": "alternating",
  "export_dpi": 600,
  "layers": [
    {
      "path": "D:/work/lulc_2000.tif",
      "label": "2000年土地利用",
      "alpha": 0.94,
      "discrete_labels": ["水体", "林草地", "耕地", "建设用地", "未利用地"],
      "discrete_colors": ["#2563eb", "#16a34a", "#eab308", "#dc2626", "#a8a29e"]
    },
    {
      "path": "D:/work/lulc_2011.tif",
      "label": "2011年土地利用",
      "alpha": 0.94,
      "discrete_labels": ["水体", "林草地", "耕地", "建设用地", "未利用地"],
      "discrete_colors": ["#2563eb", "#16a34a", "#eab308", "#dc2626", "#a8a29e"]
    }
  ]
}
```
- 矢量面五分位 Choropleth 或线分级线宽：在图层项中传入 `"value_field": "ANN_CHG_HA"`（或 `"grid_code"`）即可自动启用。
- 热扩展自定义期刊风格：调用 `POST /api/map/styles/register` 写入 `~/.terails/styles/<id>.json`，立即对全系统生效。

---

### 5.5 互检提案池与零冲突派单：`/api/collab/finding*`

外部 Agent 发现问题时不再"口头提一句就算了"，而是入池，由总线按文件自动排程。

**建条（单数路径）**

```json
POST /api/collab/finding
{
  "workspace": "D:/work/gis-advisor-v2",
  "title": "抽屉在 1280px 下右侧被裁 8px",
  "file": "terails/web/styles.css",
  "severity": "medium",
  "detail": "1280×800 实测，抽屉右边界超出视口，.drawer{right:-8px}",
  "raised_by": "TraeCode",
  "source": "T-02 自检"
}
```

返回 `{"ok": true, "finding": {"finding_id": "F-01", "status": "open", ...}}`。字段名是 `raised_by`，传 `author` 会被丢弃并落成「外部 Agent」。

**查与派单**

```json
GET  /api/collab/findings?workspace=...&status=open&file=terails/web/styles.css
POST /api/collab/findings/dispatch
{ "workspace": "...", "created_by": "协调总线", "finding_ids": ["F-01", "F-02"] }
```

`finding_ids` 省略即处理全部 `open`。派单按 `file` 分组，一组一张 `T-0x`，目标形如 `[互检] styles.css：标题1；标题2`；与 `running` 任务或其本批前序任务 scope 重叠时自动挂 `depends_on`。返回：

```json
{
  "ok": true,
  "dispatched": [{"file": "terails/web/styles.css", "task_id": "T-04",
                  "finding_ids": ["F-01"], "depends_on": ["T-02"]}],
  "skipped": [{"finding_id": "F-09", "reason": "状态为 resolved"}],
  "count": 1
}
```

**关闭**：`POST /api/collab/finding/{finding_id}/resolve`，body 带 `resolution` 与 `resolved_by`。

### 5.6 三级唤醒：`POST /api/collab/wake`

把掉线、挂起或"看不见群聊"的成员拉回来。**字段是 `target_agent_id`**，误传 `agent_id` 会 422。

```json
POST /api/collab/wake
{ "workspace": "D:/work/gis-advisor-v2", "target_agent_id": "antigravity",
  "reason": "T-04 需要你拆解", "task_id": "T-04" }
```

返回：

```json
{
  "ok": true, "target_agent_id": "antigravity", "agent_name": "Antigravity",
  "ws_delivered": 0, "webhook_ok": false, "enqueued_inbox": true,
  "wake_prompt": "【唤醒】Antigravity：T-04 需要你拆解（任务 T-04）\n请立刻执行：...",
  "message": {"id": "msg_xxx", "agent_name": "协调总线", "kind": "wake", "target": "antigravity"}
}
```

三级依次是：WS 下推（`ws_delivered > 0` 即成功）→ `wake_url` webhook（5 秒超时，`webhook_ok`）→ 桌面端收件箱 + `wake_prompt`（前两级都够不着时，人工复制贴给对方）。群聊同时留一条 `[wake] @名字` 存档，署名固定「协调总线」。

**Agent 侧建议**：注册时填 `wake_url`（自己的 webhook），并把 `GET /api/agent-bridge/inbox?only_pending=true&mark_read=true` 放进心跳循环，否则只能靠人贴 `wake_prompt`。

**workspace 注意**：`workspace` 必须是仓库根。传仓库内的子目录不会隔离出一套新台账，仍会写回该仓库的 `.collab/`——想拿独立沙盒做实验，复制一份仓库，别只改路径。

### 5.7 一键授权自动调度：`POST /api/collab/authorize`

把待办任务整批交给总线自动派：拓扑排序 → 按 `scope` 零冲突分波 → 选人（WS 在线优先，其次 `wake_url`，最后有 key 的模型 provider）→ 派发 → 轮询到全部完成。

```json
POST /api/collab/authorize
{ "workspace": "D:/work/gis-advisor-v2", "task_ids": ["T-07", "T-08"], "mode": "auto" }
```

`task_ids` 省略即取全部 `pending`。返回：

```json
{
  "ok": true,
  "order": ["T-07", "T-08"],
  "conflicts": [{"tasks": ["T-07", "T-08"]}],
  "run": {"run_id": "run_1a2b3c4d", "state": "running", "blocked_by": {}, "serialized": [], "dispatched": []}
}
```

- `conflicts` 是**会被串行化**的任务对，属正常排程结果，不是错误
- `state`：`running` / `done` / `blocked`（依赖未完成、scope 冲突或无可用 Worker）/ `timeout`（默认 1800 秒）
- 依赖成环或 `task_ids` 里有不存在的任务 → `{"ok": false, "error": ...}`，不静默跳过
- 同一 workspace 同时只允许一个 run；进度查 `GET /api/collab/authorize/status`

**注意**：调度器状态只在内存。进程重启后 `run` 消失，重新 `authorize` 会从 `tasks.json` 的现状接着排。

### 5.8 双层回报：`user_summary` + `audit_evidence`

给"人要读得懂、机器要核得动"两个读者各写一份。`POST /api/collab/message` 与 `POST /api/collab/task/complete` 都接受这两个字段：

```json
{
  "workspace": "D:/work/gis-advisor-v2",
  "role": "agent",
  "agent_name": "TraeCode",
  "target": "all",
  "kind": "done",
  "content": "[done] T-04 双层回报与自动调度器",
  "user_summary": "做了什么：新增一键授权调度器\n界面变化：调度台出现「授权自动执行」\n下一步：无需操作",
  "audit_evidence": "task=T-04 status=done owner=TraeCode scope=terails/core/dispatcher.py result=90 passed completed_at=2026-12-06T23:20:11+08:00"
}
```

- `user_summary` 固定三行：**做了什么 / 界面变化 / 下一步**，超过三行前端会截断
- `audit_evidence` 一行，放 commit、测试数、文件清单等可复核内容；界面默认折叠
- 不带这两个字段时消息照常显示，属向后兼容；但用于交付汇报的消息**必须带**

### 5.9 Batch 1 接入变更：固定端口、指名建卡、取消调度

**端口从哪来**：读 `~/.terails/runtime.json` 的 `url`。桌面端固定优先 8766，被 Terails 自己占着时**复用**现有实例；被别的程序占用时顺序探 8767–8770，四个都不行才报错。所以别在脚本里写死端口，重启后可能换位。判断某端口是不是 Terails：

```powershell
(Invoke-RestMethod "http://127.0.0.1:8766/api/health").app   # 必须返回 "Terails"
```

**建卡时指名**：

```json
{
  "workspace": "D:\\桌面\\AutoGIS工作文档\\gis-advisor-v2",
  "goal": "复核前端契约",
  "scope": ["terails/web/app.js"],
  "preferred_agent": "doubao",
  "allow_provider_fallback": false
}
```

- `preferred_agent` 匹配 Agent 的 `name` 或 `agent_id`，大小写不敏感；不匹配的候选在 `_pick_assignee` 里直接跳过
- `allow_provider_fallback=false` 表示指名者不可达时**宁可不派**，也不回落内置模型 Worker（默认 `true`，即允许回落）
- 不填这两个字段时行为与之前一致

**取消一轮调度**：

```json
POST /api/collab/authorize/cancel
{"workspace": "...", "reason": "改需求，先停"}
```

返回本轮 `run`。被取消的任务退回 `pending`，调度器持有的认领一并释放；`task/release` 也会自动触发同样的联动，不需要手工结束 run。

**读成员状态的两个字段**：

| 字段 | 含义 | 用法 |
| :--- | :--- | :--- |
| `status` | 事实态，由 `active_tasks` 派生：有在途任务才是 `running` | 判"现在忙不忙" |
| `declared_status` | 意图态，Agent 自己上报的原值 | 判"它以为自己在忙什么" |

**调度台操作（右栏第三 Tab）**：

1. 待授权任务 → 「授权自动执行」，弹出拓扑序 `order` 与冲突数
2. 待调度互检提案 → 「总线无冲突派单」
3. 运行中 → 「取消本轮」，调 `authorize/cancel`
4. 发布诉求 → 可勾选"指名 Agent"与"禁止回落模型"，任务卡显示指名徽标；群聊消息若带双层，顶部显示三行白话、`audit_evidence` 折叠

---

## 6. 前端控制总线 Action 速查（`POST /api/control/dispatch`）

请求格式：`{"action": "<action_name>", "payload": {...}}`

| Action | Payload 关键字段 | 桌面端实时效果 |
| :--- | :--- | :--- |
| `open_folder` | `{"folder": "D:/path"}` | 切换项目工作区并刷新文件目录树 |
| `set_active_layers` | `{"layers": [{"path": "...", "label": "...", "color": "...", "alpha": 0.85}]}` | 原子替换当前工作图层（跨项目切换防串台） |
| `add_and_focus_layer` | `{"path": "...", "label": "..."}` | 注册新产物并自动缩放聚焦至该图层（表格则自动打开属性表） |
| `switch_tab` | `{"tab": "interactive \| publication \| pipeline"}` | 切换中央主视图 |
| `switch_rail` | `{"rail": "explorer \| toolbox \| carto \| settings"}` | 展开并切换左侧工具面板 |
| `agent_spotlight` | `{"rail": "carto", "element_id": "mapJournalStyle", "text": "..."}` | 点亮目标控件左侧 2px 精密标尺指示针 |
| `update_carto_style` | `{"journal_style": "...", "legend_xy": [...], "render": true}` | 依次拨动制图控件、触发聚光灯并实时重渲 |
| `show_publication` | `{"title": "...", "preview_url": "...", "png_path": "...", "pdf": "..."}` | 切至出版布局并加入底部画廊（同标题自动去重更新） |
| `live_status` | `{"text": "正在执行..."}` | 刷新顶栏 1.5px 光轨与底部状态栏读数 |

---

## 7. 双向人机聊天桥接（用户如何在程序里反向指挥 Agent）

Terails 右侧「AI 助手」默认处于**外部 Agent 桥接模式**（免 API Key）：
1. 用户在 Terails 输入指令点击发送，或点击规划步骤的「直发 Agent 干预」→ 后端自动附带当前工作区、勾选图层与属性表上下文，存入 `GET /api/agent-bridge/inbox`（并持久化到 `~/.terails/agent_inbox.jsonl`）；
2. 外部 Agent 通过以下两个接口完成读写闭环：
   - **读取用户指令**：`GET /api/agent-bridge/inbox?only_pending=true&mark_read=true`
   - **回推分析回复**：`POST /api/agent-bridge/reply`（`{"content": "...", "agent_name": "YourAgent", "reply_to": "usr_xxx", "tools": [...]}`），桌面端通过 WebSocket 实时渲染该回复。

> **重要机制说明**：外部 Agent 处于空闲/休眠态时不会被桌面端主动弹窗唤醒。若需持续自动响应，可在外部 Agent 中启动轻量轮询（如每 5–10 秒检查 `only_pending=true`）或由用户在对话窗口提醒“查看 Terails 收件箱”。

---

## 8. 科研制图规范与工程安全红线

1. **自然语义命名**：成图主标题、`.png`、`.pdf`、`.aprx` 均使用可读中文/英文学术语义名，禁止带 `Terails_` 前缀或机械时间戳。
2. **多模态 6 条红线自检**：每次成图后务必查看图片确认：零数据压盖、零撞框、重心平衡、图底比舒展（55%–75%）、经纬度仅精确到分（如 `106°20′E`）、离散图例中文语义完整。
3. **隐私与安全**：
   - 本地作者/单位落款仅允许通过 `POST /api/config/author` 保存在 `~/.terails/config.json`，严禁写入代码库或示例文档；
   - `/api/system/open-file` 已内置可执行文件黑名单（`.exe/.bat/.cmd/.ps1/.vbs/.msi` 等返回 HTTP 403）；
   - 严禁直接修改用户原始数据目录，所有中间与成品文件均输出至独立工作区。

---

## 9. 常见排错（FAQ）

- **连不上端口（ConnectionRefused）**：桌面端未启动或重启后更换了端口，务必每次从 `~/.terails/runtime.json` 动态读取 `url`，不要写死 `8765`。
- **WebSocket 断线后前端看不到最新进度**：前端重连后会自动拉取 `/api/control/ops` 与 `/api/pipeline/steps`，确保后端调用的是标准 API 而非仅推一次性 `live_status`。
- **ArcPy 中文路径 `FlowAccumulation` 卡顿**：对大规模 10m–15m 水文 DEM，建议设 `arcpy.env.parallelProcessingFactor = "0"` 或结合 D8 Kahn 拓扑排序高速流量累计，再用 ArcPy 接续 `Watershed / StreamOrder / Eliminate`。
