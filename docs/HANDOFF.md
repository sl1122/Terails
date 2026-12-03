# Terails 项目状态交接快照（Context Handoff）

> 更新时间：2026-12-03 | 仓库路径：`d:\桌面\AutoGIS工作文档\gis-advisor-v2` | 最新基准提交：`e35b588`
> **品牌定名决策**：因 GitHub 存在同名桌面 GIS（`meridiangis.app`）及 `google/meridian`，项目正式更名为 **`Terails`**（暂不设中文名）。当前内部 Python 包名与 `.exe` 文件名仍暂为 `meridian` / `Meridian.exe`，待下一阶段统一做无损重构更名与 GitHub 推送。

## 1. 核心定位与产品边界
- **真实定位**：不是“又一个手工 GIS 替代品”，而是 **连接 AI Agent 与本机专业 GIS 引擎（ArcGIS Pro / QGIS / GDAL / Python 科学栈 / InVEST / WhiteboxTools）的实时可视化科研工作台与出版出图平台**。
- **界面形态（已大瘦身）**：
  - 顶栏精简为 `交互地图 | 出版布局 | 执行规划` + `AI 助手` 开关 + `外部打开 ▾ (ArcGIS Pro / QGIS)` + 深浅主题键（同步 Windows 原生 DWM 标题栏与底图）。
  - 左侧分离「当前工作与出图图层（Contents：区分矢量/栅格/产出、显隐、调色、透明度滑块、栅格色带、`↑/↓` 调序）」与「项目文件目录（Catalog：自动折叠 GDB 内部系统表 `N_1_*` / `DirtyAreas`）」。
  - 地图底部为可折叠专业属性表抽屉（图层切换、关键词过滤、列头排序、数值列最小/均值/最大统计、UTF-8 CSV 导出）。
  - 底部悬浮胶囊带 `底图: 开/关` 极简开关与本地磁盘瓦片缓存（高德国内高速 + Esri 学术底图，二次命中 `<20ms`）。

## 2. 核心文件索引
| 模块 | 路径 | 职责与最新特性 |
| :--- | :--- | :--- |
| 秒弹桌面入口 | `meridian/desktop.py` · `run_meridian.py` | 0.3s 秒弹过渡页 + 惰性加载；DWM 深浅标题栏动态桥接；写入 `~/.meridian/runtime.json` |
| 静默子进程与 DLL 隔离 | `meridian/core/proc.py` | `CREATE_NO_WINDOW` 零黑框；打包态临时清 `SetDllDirectoryW(None)` 彻底根治 QGIS `sqlite3_column_table_name` 弹窗；自动注入 `GDAL_DATA` / `PROJ_LIB` |
| 工具链向上兼容探测 | `meridian/core/capabilities.py` | 动态探测 ArcGIS Pro、QGIS、GDAL、InVEST、WhiteboxTools、Python |
| 空间扫描与 `.gdb` 展开 | `meridian/core/workspace.py` | 展开 `.gdb`、过滤 `.dbf`/`.vat.dbf`、沉底 `ND_*_DirtyAreas` 与 `格网/grid` |
| QGIS 712 算法桥接 | `meridian/core/qgis_bridge.py` | 中英文搜索 712 算法、动态参数表单、静默执行与产物回流 |
| 高层科研积木与 `.aprx` | `meridian/core/recipes.py` | 融合缓冲统计、熵权法、全目录栅格体检 `recipe_data_audit`、ArcPy 防卡死三件套 `.aprx`（支持 `.gpkg` 展开）、结构化规划持久化 `~/.meridian/active_plan.json` |
| 防幻觉硬性 QA 门禁 | `meridian/core/qa_gate.py` | 机器断言栅格值域/NoData/阻力下界/道路水域相关性/廊道连通性，落盘单源真相 `~/.meridian/qa_report.json` |
| 600 DPI 出版成图引擎 | `meridian/core/map_engine.py` | 支持 `.tif` 栅格 + Colorbar 色带 + 矢量混合出图、单图层容错跳过、比例尺半透明白底衬框防压字、`Microsoft YaHei` 零警告 |
| 双引擎 AI 与科学沙箱 | `meridian/core/copilot.py` · `meridian/config.py` | 运行时自动感知本机 `DEEPSEEK_API_KEY` 等环境变量；沙箱智能路由至 `arcgispro-py3`（防打包态递归弹窗死机）；全局状态与输出统一至 `~/.meridian/` |
| 控制总线与 MCP Server | `meridian/core/control_bus.py` · `meridian/mcp_server.py` · `meridian/server.py` | `/ws/control` 双向同步（本地回环强制 `trust_env=False` 绕过系统代理）；Agent Bridge 双向对话队列；`meridian_poll_user_messages` / `meridian_post_assistant_message` / `meridian_run_qa_gate` / `meridian_recipe_data_audit` |
| 项目级规划与质量 Skill | `.agents/skills/gis-code-guard/SKILL.md` · `.agents/skills/meridian-gis-planning/SKILL.md` | 代码防遮盖/防死机门禁 + 融合 `superpowers` & `planning-with-files` 的 GIS 结构化规划与防幻觉规范 |

## 3. 已验证里程碑（全部实测通过）
- **自动化门禁**：`functional_audit.py` 0 错、`self_audit_e2e.py` 0 问题、`pytest` **10/10 全部通过**。
- **打包态 `dist/Meridian/Meridian.exe` 实测**：
  - 零缓存加载 QGIS **712 算法** 0 弹窗；
  - 自动感知本机 `DEEPSEEK_API_KEY` 实现窗口内流式秒回；
  - 切换深/浅材质与底图后图层 100% 保留、`ui_errors = []`；
  - 零缓存全流程盲测实验十九（76.2s 跑完 6 阶段）：产出 `HQ/WY/SD`、四因子蝴蝶突变阻力面（均值 `1.2819` vs 参考 `1.2650`，误差 1.3%，`road_corr = -0.8984`）、87 处源地、86 条全连通廊道、200m 缓冲、4 层零跳过 600 DPI 生态安全格局图（带白底衬框比例尺）与零警告 `.aprx`；
  - `meridian_recipe_data_audit` 精准检出实验十九 `DEM.tif` `-23m` 海岸合法负高程与 `Fill_Extract_DE1.tif` 缺 NoData 声明；`meridian_run_qa_gate` **7/7 通过**。

## 4. 关键协作约束与下一步待办
- **用户授权与偏好**：重打 `.exe` 前可主动关闭旧进程；追求极简克制无 AI 营销腔 UI；严禁任何 AI 幻觉与口头宣称完成。
- **下一步待办（按优先级）**：
  1. **品牌全面更名至 `Terails`**：将窗口标题、前端标识、打包产物（`Terails.exe`）与文档统一更名为 `Terails`（保持内部稳定并全量测试）。
  2. **绑定并推送至 GitHub 远端**：当前 `git remote -v` 为空，待用户确认目标仓库地址（新建 `sl1122/Terails` 或推送至现有仓库）后再执行 `git push`。
  3. **按需扩充高阶生态/空间科研积木**：Jenks 5 级自然断点源地、Delaunay+MST 源地边缘起步闭环廊道、1km 格网完整过滤与 GWR 权衡协同。
