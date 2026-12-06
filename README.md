# Terails

[![Quality Gate](https://github.com/sl1122/Terails/actions/workflows/ci.yml/badge.svg)](https://github.com/sl1122/Terails/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/Python-3.12+-3776AB?logo=python&logoColor=white)
![Platform](https://img.shields.io/badge/Platform-Windows%20Desktop-0078D6?logo=windows&logoColor=white)
![MCP](https://img.shields.io/badge/Protocol-MCP%20%2B%20WebSocket-10B981)

**Terails** 是一个面向科研建模、空间分析与 600 DPI 顶刊出版制图的 **Windows 桌面 AI-Native GIS 工作台**，以统一控制总线连接外部 AI Agent（Antigravity / Cursor / Claude Code / Trae / 豆包 / WorkBuddy 等）与本机专业 GIS 引擎（ArcGIS Pro / QGIS / GDAL / Python 科学栈）。

---

## 核心能力四大支柱

| 支柱 | 核心特性 |
| :--- | :--- |
| **顶刊级 600 DPI 科研制图** | 内置 Nature / Elsevier /《地理学报》双线图框等出版风格，支持 `~/.terails/styles/*.json` 声明式热扩展；16×16 空间占用防压盖、`1×2` / `2×2` 多图共享离散图例、任意 N 类离散语义分类、纯栅格 `pyproj` 度分经纬网自动反算、面/线属性分级与一键生成原生 `.aprx` 工程。 |
| **多引擎静默统筹调度** | 动态探测本机 ArcGIS Pro (`arcpy`)、QGIS（700+ Processing 算法动态参数表单）、GDAL/OGR 与科学 GIS Python 环境，向上兼容不硬编码版本；彻底隔离 Windows 打包态 `GDAL_DATA` / `PROJ_LIB` / DLL 冲突与黑框弹窗。 |
| **AG-UI 实时透明工作台** | 顶栏 `1.5px` 精密仪器光轨、统一底部多标签面板（实况监控 + 属性表，`Ctrl+J` 自由拖拽调高）、Master-Detail 双栏执行规划（总进度条 + 工具调用芯片链 + 实时运行代码与输出日志）、左右侧栏拖拽记忆与出版底部画廊防堆积管理。 |
| **多 Agent 编队协同治理** | 基于 `AGENTS.md` 开工巡检、`tools/hooks` 强制署名门禁与分人台账（`docs/agents/A-xx.md`）；支持主树与 `git worktree` 共享 `.collab/` 状态、任务即写意图零冲突派单、互检提案池（`findings`）、长连接/收件箱双向群聊与三级一键唤醒。 |

---

## 系统架构全景

```mermaid
flowchart LR
    A["外部 AI Agent\nAntigravity / Trae / WorkBuddy / 豆包 / Cursor"] -->|MCP stdio / HTTP REST / WS| B["Terails FastAPI 控制总线\n/api/control · /api/collab · /api/pipeline · /api/map"]
    B -->|WebSocket 实时同步| C["Windows 原生桌面工作台\npywebview + MapLibre GL JS + 实况抽屉 + 协作编队"]
    B -->|静默调度| D["本机专业 GIS 引擎\nArcGIS Pro (ArcPy) · QGIS · GDAL/OGR · Matplotlib 600DPI"]
    B -->|状态落盘| E["单源真相与归档\n.collab/ · ~/.terails/plans/ · ~/.terails/styles/"]
```

---

## 快速开始

### 1. 启动桌面工作台

双击打包产物 `dist/Terails/Terails.exe` 或根目录 `Terails.bat`，或在终端运行：

```powershell
python -m terails
```

仅启动本地后端服务（调试模式）：

```powershell
python -m terails --web-only --port 8766
```

### 2. 接入外部 AI Agent（MCP 方式，30 秒即用）

在支持 MCP 的客户端（Cursor / Claude Desktop / Windsurf / Antigravity 等）中加入配置：

```json
{
  "mcpServers": {
    "terails": {
      "command": "python",
      "args": ["-m", "terails.mcp_server"],
      "cwd": "path/to/gis-advisor-v2"
    }
  }
}
```

> 桌面端启动后会将动态端口写入 `~/.terails/runtime.json`，MCP Server 与 HTTP 客户端均自动发现端口，无需硬编码。详细接入协议与 20 个内置 MCP 工具见 [docs/AGENT_INTEGRATION_GUIDE.md](docs/AGENT_INTEGRATION_GUIDE.md)。

### 3. 开发者本地门禁与测试

克隆后建议立即启用仓库钩子（强制提交署名 `Agent:` trailer + 自动审计与单测）：

```powershell
git config core.hooksPath tools/hooks
py -3.12 scripts/functional_audit.py
py -3.12 -m pytest -q
```

---

## 文档导航

| 文档 | 说明 |
| :--- | :--- |
| [AGENTS.md](AGENTS.md) | 任何 Agent 在本仓库动手前的第一入口（巡检、登记、认领、红线与钩子） |
| [docs/AGENT_INTEGRATION_GUIDE.md](docs/AGENT_INTEGRATION_GUIDE.md) | 外部 AI Agent 全方位接入与操控指南（MCP / HTTP / WS / 制图规范） |
| [docs/MULTI_AGENT_COLLABORATION.md](docs/MULTI_AGENT_COLLABORATION.md) | 多 Agent 编队协同架构、写意图边界与演进路线 |
| [docs/TASK_CLAIM_PROTOCOL.md](docs/TASK_CLAIM_PROTOCOL.md) | 统一指令拆单与 `T-0x` 自主认领协议 |
| [docs/AGENT_CONTRIBUTIONS.md](docs/AGENT_CONTRIBUTIONS.md) | 多 Agent 贡献台账总览与分区索引（`docs/agents/A-xx.md`） |
| [docs/STORY.md](docs/STORY.md) | 从早期竞赛网页表单 `gis-advisor` 重构为桌面 AI-Native 工作台的演进背景 |
| [docs/HANDOFF.md](docs/HANDOFF.md) | 工程交接快照 |

---

## 归属与许可

© 2026 佘磊（GitHub: sl1122）。**保留所有权利**，源码公开可见不构成使用授权。

- 许可全文：[LICENSE](LICENSE)
- 第三方组件与底图条款：[NOTICE](NOTICE)
- 作者与协作方式：[AUTHORS](AUTHORS)
