# Terails

**Terails** 是一个面向日常 GIS 分析、科研建模与 600 DPI 出版级制图的 **Windows 桌面 AI-Native 空间工作台**，连接外部 AI Agent / 大模型与本机专业 GIS 引擎（ArcGIS Pro / QGIS / GDAL / Python 科学栈 / InVEST / WhiteboxTools）。

## 项目重启与背景

本仓库原为早期面向 GIS 学科竞赛的轻量网页表单工具 `gis-advisor`。在多轮真实科研与竞赛项目（生态系统服务与生态廊道、国土空间双评价、城市公园绿地选址优化）的实战检验后，我们彻底推翻了旧版的静态关键词规则与浏览器表单形态，重启并重构为桌面级 AI-Native 空间工作台 **Terails**。详细演进见 [docs/STORY.md](docs/STORY.md)。

## 核心定位与能力

- **零虚拟桌面人机共驾（AI-Operable）**：内置标准 MCP Server（`python -m terails.mcp_server`）与 WebSocket `/ws/control` 双向同步总线；支持 Antigravity / Cursor / Claude Code / Gemini CLI 等外部 Agent 直接操控桌面视窗实时变图，同时支持窗口内双引擎 AI 助手（自动感知本机环境变量 API 秒回 + 外部 IDE Agent 队列）。
- **多引擎统筹与静默调度**：动态探测本机 ArcGIS Pro (`arcpy`)、QGIS（712+ Processing 算法动态参数表单）、GDAL/OGR、InVEST、WhiteboxTools 与科学 GIS Python 环境，向上兼容不硬编码版本号；已彻底隔离 Windows 打包态 `SetDllDirectoryW` / `GDAL_DATA` / `PROJ_LIB` 冲突与黑框弹窗。
- **极简桌面工作台与高速画布**：秒弹原生深色/浅色联动窗口（DWM 标题栏同步）、本地磁盘瓦片缓存与极简底图开关、左侧分离「当前工作与出图图层（Contents）」与「项目文件目录（Catalog）」、底部可折叠专业属性表抽屉（过滤/排序/数值统计/CSV 导出）。
- **防幻觉结构化执行规划与硬性 QA 门禁**：遵循 `terails-gis-planning` Skill（融合 `superpowers` 与 `planning-with-files`），支持目标/口径/CRS/Findings 持久落盘、真实产物按钮直达、单源真相 `qa_report.json` 机器门禁校验与数据体检积木。
- **600 DPI 出版级出图与原生 `.aprx`**：支持 `.tif` 栅格 + Colorbar 色带与 `.shp`/`.gpkg`/`.gdb` 矢量混合出图、防压字比例尺与一键真机生成原生 `.aprx` 工程。

项目演进背景见 [docs/STORY.md](docs/STORY.md)，最新工程交接快照见 [docs/HANDOFF.md](docs/HANDOFF.md)，多 Agent 贡献与改动归属见 [docs/AGENT_CONTRIBUTIONS.md](docs/AGENT_CONTRIBUTIONS.md)。

## 启动方式

双击打包产物 `dist/Terails/Terails.exe` 或根目录 `Terails.bat`，或在终端运行：

```powershell
python -m terails
```

仅启动本地服务（调试模式）：

```powershell
python -m terails --web-only --port 8766
```

## 归属与许可

© 2026 佘磊（GitHub: sl1122）。**保留所有权利**，源码公开可见不构成使用授权。

- 许可全文：[LICENSE](LICENSE)
- 第三方组件与底图条款：[NOTICE](NOTICE)
- 作者与协作方式：[AUTHORS](AUTHORS)
