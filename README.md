# GIS Advisor v2

面向 **日常 GIS 分析、科研数据处理与原生科研出图** 的 Local-First 专业工作台。

## 核心特性

1. **版本向上解耦的能力探测层**：自动发现本机 ArcGIS Pro (`arcpy`)、QGIS、GDAL/OGR、WhiteboxTools 与 Python 栈，不硬编码小版本号，缺失高级特性时优雅降级并给出升级建议。
2. **三舱学术工作台（A+B 融合美学）**：融合现代制图图集风（暖纸底色、三字体排印、普鲁士蓝/等高线赭红）与精密地学仪器风（1px 瑞士网格、底部精密读数条、可选暗室模式）。
3. **防幻觉记忆回溯引擎（Provenance-Tracked Memory）**：单一事实源知识库 + 反例拦截护栏 + 训练反思锚点索引 + 历史验证记忆回溯，未证实参数强制标为 `【待人工确认】`。
4. **结果比对校验器（Benchmark Diff）**：支持导入已完成的标准矢量/栅格/表格成果与新产出结果逐项比对，自动沉淀验证记录。
5. **科研原生出图工坊**：内置 SCI 单栏/双栏、地理学报、国土空间规划物理毫米版面与学术色带，程序内秒级预览微调，一键产出 **600 DPI 矢量 PDF + 可二次编辑的 ArcGIS Pro CIM `.aprx` 脚本**。
6. **Git 全局代码纠错与功能防遮盖门禁**：内置 `.agents/skills/gis-code-guard/SKILL.md`、`scripts/functional_audit.py`、`pre-commit` 与 GitHub Actions CI。

## 快速启动

```powershell
cd d:\桌面\AutoGIS工作文档\gis-advisor-v2
python -m gis_advisor doctor
python -m gis_advisor web --host 127.0.0.1 --port 8766
```

启动后在浏览器访问：`http://127.0.0.1:8766/`

## 质量门禁自检

```powershell
python scripts/functional_audit.py
python -m pytest -q
```
