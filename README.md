# Meridian

面向日常 GIS 分析与科研出版级制图的本地桌面工作台。

## 核心能力

- **原生桌面工作台**：独立窗口运行，支持系统原生文件夹选择、多图层空间树、坐标系与字段即时检视、属性表透视。
- **真实多图层科研出图**：直接加载本地 `.shp` / `.geojson` / `.tif` / 点位表，实时调节配色、图例、期刊物理尺寸（SCI 单栏/双栏、地理学报、国土规划）、整数比例尺与投影坐标网，一键导出 300/600 DPI 矢量 PDF/PNG 及可二次编辑的原生 ArcGIS Pro `.aprx` 脚本。
- **实时大模型协作（Copilot）**：接入任意 OpenAI 兼容 API（DeepSeek / OpenAI / Gemini / Ollama），流式对话、自动感知当前项目图层、支持联网检索公开 GIS 资源、直接生成并沙箱运行 Python/ArcPy 脚本或对话调整地图样式。
- **底层工具链自动适配**：动态发现本机 ArcGIS Pro (`arcpy`)、QGIS、GDAL/OGR 与 WhiteboxTools，向上兼容不绑定死版本号。

项目演进背景见 [docs/STORY.md](docs/STORY.md)。

## 启动方式

双击根目录 `Meridian.bat` 启动独立桌面程序，或在终端运行：

```powershell
python -m meridian
```

仅启动本地服务（调试模式）：

```powershell
python -m meridian --web-only --port 8766
```
