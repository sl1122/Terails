# Meridian 项目状态交接快照（Context Handoff）

> 更新时间：2026-12-02 | 仓库路径：`d:\桌面\AutoGIS工作文档\gis-advisor-v2`

## 1. 当前定位与架构
- **项目名称**：**Meridian**（前身 `sl1122/gis-advisor`，演进记录见 `docs/STORY.md`）。
- **核心形态**：Windows 独立桌面 GIS AI 工作台（`pywebview` 秒弹过渡窗口 + FastAPI + MapLibre 本地瓦片缓存 + 600 DPI 栅格/矢量科研出版引擎 + 标准 MCP Server）。
- **精简界面与双引擎协作**：顶栏精简为 `交互地图 | 出版布局 | 执行规划` + `AI 助手` 开关 + `外部打开 ▾ (ArcGIS Pro/QGIS)`；左侧分离「当前工作与出图图层（Contents）」与「项目文件目录（Catalog）」；地图底部集成可折叠专业属性表抽屉；AI 助手默认「外部 Agent 双向桥接（免 API）」并保留内置 API 切换。

## 2. 核心文件索引
| 模块 | 路径 | 职责 |
| :--- | :--- | :--- |
| 桌面入口与深色标题栏 | `meridian/desktop.py` · `run_meridian.py` | 独立窗口、Windows DWM 深色标题栏、原生文件夹弹窗 |
| 后端服务与控制总线 | `meridian/server.py` · `meridian/core/control_bus.py` | FastAPI + SSE 流式对话 + `/ws/control` 双向实时同步 |
| 静默子进程与能力探测 | `meridian/core/proc.py` · `meridian/core/capabilities.py` | 全局 `CREATE_NO_WINDOW` 零黑框；动态探测 ArcPy/QGIS/GDAL |
| 空间扫描与 `.gdb` 展开 | `meridian/core/workspace.py` | 展开 `.gdb` 内部图层、过滤 `.dbf`/`.vat.dbf`、修复 GBK CRS 乱码 |
| QGIS 712 算法动态桥接 | `meridian/core/qgis_bridge.py` | 中英文搜索 712 个算法、动态参数表单、静默执行与产物回流 |
| 高层科研积木与 `.aprx` | `meridian/core/recipes.py` | 融合缓冲覆盖统计、Python 熵权法、一键真机生成 `.aprx`、交互规划 |
| 栅格叠加与确定性工具 | `meridian/core/toolbox.py` | `.tif` 转 WGS84 透明伪彩色叠加、OSM 拉取、多服务商连通测速 |
| 科研出版出图引擎 | `meridian/core/map_engine.py` | 真实多图层 600 DPI PDF/PNG、单图层中文图例/颜色/字段标注、精确比例尺 |
| 流式 AI 与权限审批 | `meridian/core/copilot.py` · `meridian/config.py` | SSE 流式、Markdown、思考折叠、`tok/s` 统计、许可卡片、8 家 API 预设与导入 |
| 外部 Agent MCP 接口 | `meridian/mcp_server.py` | JSON-RPC stdio MCP，支持外部 Agent 无虚拟桌面驱动视窗 |
| 质量门禁与打包 | `scripts/functional_audit.py` · `scripts/self_audit_e2e.py` · `scripts/build_exe.py` | 防功能遮盖/死机/黑框/水印审计 + PyInstaller 打包 |

## 3. 已验证状态
- **门禁与测试**：`functional_audit.py` 0 错、`self_audit_e2e.py` 0 错、`pytest` 7/7 通过；测试已完全隔离至 `tmp_path`。
- **真机实测**：本机 ArcGIS Pro 3.x (`arcpy`) + QGIS 3.44.11 (712 算法) + GDAL 3.13.0 均就绪；已验证 `.gdb` 展开、QGIS 三步链（缓冲融合→裁剪→小区统计 264 个）、`park10m.tif` 栅格实时叠加与 600 DPI 出版成图。

## 4. 下一步待办
1. 现场演示：外部 AI 通过控制总线逐步驱动 Meridian 窗口实时变图并直出 600 DPI 科研图与 `.aprx`。
2. 验收满意后运行 `python scripts/build_exe.py` 打包最终稳定版 `Meridian.exe`。
3. 视需求继续扩充高层中文科研积木（如耦合协调度 UI 入口、双评价、生态廊道）。
