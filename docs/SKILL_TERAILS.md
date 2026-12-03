# Terails Agentic Studio Skill（仓库留档版）

本文件与全局激活技能 `C:\Users\SL\.gemini\config\skills\terails-agentic-studio\SKILL.md` 保持同步，指导任何外部 AI Agent 以“全功能直驱 + 精密动态可见 + 缺口自进化”的方式操作 Terails 桌面工作台。

## 核心闭环
1. **能力自省**：连接运行中的 Terails（`~/.terails/runtime.json`），优先调用 `GET /api/capabilities` 获取全部内置风格、经纬网/图例/指北针/比例尺枚举、引擎与 UI 动作清单。
2. **内置优先 & 双向同步**：通过 `update_carto_style` 同步拨动左侧「版面与要素」控件并点亮 `.agent-spotlight` 呼吸框，触发顶部 `#agentTelemetryPill` 流光胶囊与画布扫描动效。
3. **缺口自进化**：遇到软件暂未内置的期刊风格、制图要素或分析工具时，联网检索官方规范 → 经用户确认后直接扩充 Terails 源码并通过审计/单测门禁 → 回调用新能力完成出图，使软件越用越强。
