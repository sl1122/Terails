# Terails Agentic Studio Skill（仓库留档版）

本文件与全局激活技能 `C:\Users\SL\.gemini\config\skills\terails-agentic-studio\SKILL.md` 保持同步，指导任何外部 AI Agent 以“全功能直驱 + 精密动态可见 + 缺口自进化”的方式操作 Terails 桌面工作台。

## 核心闭环
1. **能力自省与版面感知**：连接运行中的 Terails（`~/.terails/runtime.json`），先调 `GET /api/capabilities` 自省，再调 `POST /api/map/layout-analysis`（16×16 占用网格 + 数据质心平衡）计算零碰撞 `legend_xy / north_xy / scale_xy`。
2. **原子换层 & 从容动效同步**：使用 `set_active_layers` 原子切换工作图层防跨项目串台；通过 `update_carto_style` 以从容节拍（420ms 步进、2.4s 呼吸聚光灯、6.5s 流光胶囊）同步拨动控件与画布自由拖拽锚点。
3. **多模态视效自检 & 缺口自进化**：出图后调用 `read_file` 复核 6 条红线（零遮挡、零撞框、重心平衡、图底比、字号审图、中文语义图例）；遇能力缺口先联网检索官方规范 → 经用户确认后直接扩充 Terails → 过门禁再回调用。
