---
name: gis-code-guard
description: GIS Advisor v2 全局代码纠错、防功能遮盖与防死机质量门禁规范。在任何功能开发、重构、提交或代码评审前强制执行。
---

# GIS Advisor v2 全局代码纠错与功能筛查规范

本 Skill 用于在全生命周期内防止以下高发工程事故：
1. **功能遮盖（Feature Shadowing）**：新增路由、函数、前端按钮或规则覆盖/屏蔽已有功能。
2. **阻塞死机（Blocking Freeze）**：在异步 HTTP 服务中直接同步调用耗时 GIS 进程，或未设置 `timeout` 的 `subprocess`。
3. **规则分裂（Rule Drift）**：重新出现多套平行的关键词匹配规则，导致维护失控。
4. **AI 幻觉（Ungrounded Hallucination）**：输出无证据来源的参数、字段名或操作步骤。
5. **硬编码污染（Hardcoded Host Paths）**：在源码中写死个人本机盘符路径或特定软件小版本号。

## 强制开发红线

1. **单一事实源**：所有题型、工具双路线、反例护栏与训练反思必须通过 `gis_advisor/core/memory/` 统一检索与输出，禁止在其他模块私建平行规则字典。
2. **证据链强绑定（Provenance）**：任何分析结论、推荐步骤或参数提示必须附带 `evidence_refs`；无法证实的参数必须标注 `【待人工确认】`。
3. **版本向上解耦**：禁止写死 ArcGIS Pro / QGIS 小版本号或安装路径；必须通过 `gis_advisor/core/capabilities.py` 动态探测能力，缺失能力时优雅降级并输出升级建议。
4. **防死机执行约束**：
   - 所有 `subprocess.run` / `Popen` 必须显式设置 `timeout`。
   - 所有耗时任务（数据深度扫描、GIS 脚本执行、原生布局渲染）必须通过 `asyncio.to_thread` 或独立任务队列异步执行，禁止阻塞事件循环。
5. **路径与安全边界**：严禁在业务源码中硬编码 `C:\Users\...`、`D:\桌面\...`、`D:\文档\...` 等个人绝对路径；所有外部路径必须通过配置、环境变量或 API 参数传入。

## 每次提交前必跑筛查流程

```powershell
python scripts/functional_audit.py
python -m pytest -q
```

若 `functional_audit.py` 报告任何 `ERROR`（重复路由、函数遮盖、无超时子进程、硬编码路径、前端死链），**必须修复后方可提交或发布**。
