---
name: terails-shared-guardrails
description: Terails 多 Agent 协作共享防遗忘护栏技能（Magpie 单源投影 + Muse Code 硬约束与诚实在场）。凡在本机任意 Agent（Antigravity / TraeCode / CodeBuddy / 大尾巴鱼 / Codex / Claude Code）中参与 Terails 开发或调用 Terails 完成 GIS 任务，均必须遵守本共享护栏。
---

# Terails 多 Agent 共享防遗忘护栏（单源真源）

> **设计原则**：一次编写、多端投影（运行 `py -3.12 tools/sync_shared_skills.py` 同步至本机各 Agent 客户端技能目录）。凡能写成代码校验、Git Hook 或 `pytest` 契约测试的规矩，一律升格为硬门禁，不依赖口头记忆。

## 1. GIS 出图与预览硬契约
- 推送出版画廊（`show_publication`）**只传本地 `png_path`（或 `/api/map/render` 原生返回的 `preview_url`）**，严禁手拼 `/api/files/raw` 等不存在的内部路由。
- 修改 `terails/web/app.js` 后必须同步更新 `terails/web/index.html` 的 `<script src="/app.js?v=...">` 版本号，防止桌面 WebView 复用旧缓存。
- 凡涉及出图或前端预览的改动，必须验证 **真实渲染无裂图** 且通过 `tests/test_terails.py::test_preview_file_route_and_1x2_vector_faceting`。

## 2. 跨平台 CI 与提交门禁
- 本机为 Windows，GitHub Actions `Quality Gate` 为 Linux（`ubuntu-latest`）。
- 凡测试 Windows 专属逻辑（`os.name == "nt"`、`os.startfile`、`tasklist`、Win32 API），**必须显式 `monkeypatch.setattr(..., "name", "nt")`**，杜绝本机绿、CI 红。
- 动手前必跑 `git pull --ff-only`；提交必带标准三行 trailer（`Agent:` / `Scope:` / `Ledger:`）；严禁无故 `--no-verify`。

## 3. 多 Agent 诚实在场与汇报纪律
- **诚实在场**：不为未运行的软件伪造在线心跳，系统/唤醒桥消息统一署名 `唤醒桥`，严禁冒名顶替。
- **派单探活**：唤醒前先确认 `127.0.0.1:8788/health` 与 `GET /api/collab/state`；若目标成员离线，立即在群聊标注 `[fallback]` 并由协调者兜底。
- **作业工作区必汇报**：在任意 GIS 实验项目目录作业时，必须在该项目工作区注册心跳并在「群聊」发三行双层回报（`user_summary` + `audit_evidence`）。

## 4. 协作报告防遗忘触发线
- 每当 `docs/reports/*.md` 距今超过 **24 小时** 或累计推进 **≥5 轮** 里程碑时，必须产出阶段性协作验收报告。
- 每次收工运行 `py -3.12 tools/ledger_sync.py --overview` 与 `--check`，出现 `[WARN] 协作验收报告已超期` 时须在当轮或下轮补齐。
