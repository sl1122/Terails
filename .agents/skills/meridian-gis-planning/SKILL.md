---
name: meridian-gis-planning
description: >-
  Structured GIS execution planning standard for Meridian Desktop GIS Studio,
  combining GitHub superpowers:writing-plans (atomic tasks + deterministic verification gates)
  and planning-with-files (disk-backed brief, findings, and progress tracking) with
  GIS-specific CRS locking, real artifact routing, and human-in-the-loop Agent Bridge intervention.
---

# Meridian GIS 结构化执行规划规范

向 Meridian 桌面端推送执行规划（`meridian_set_plan` 或 `/api/pipeline/plan`）时，禁止只吐出一行笼统标题，必须严格遵循以下语言组织与结构规范：

## 1. 顶层任务概览（Plan Brief & Findings）
每次规划必须包含 `meta` 对象并持久化至 `~/.meridian/active_plan.json`：
- `title`: 一句话总目标（如：「实验十九生态源地识别与廊道提取全流程」）
- `scope`: 方法口径与边界说明（如：「物理科研口径 · 30m 栅格 · AOI 掩膜裁剪」）
- `crs`: 锁定坐标系（如：「WGS 84 / UTM zone 50N (EPSG:32650)」）
- `findings`: 列表，记录数据体检与关键决策（如：「DEM 含合法海岸负高程，严禁 `< 0` 误删」、「`LULC` 需剔除 S8 假 NoData」）

## 2. 原子步骤 5 要素语言组织（每步 `steps[i]`）
每个步骤节点必须写清：
1. `title`: 动词开头的简明阶段名（2–12 字，如「提取地形坡度栅格」）
2. `goal`: 一句大白话说明本步要解决什么空间问题
3. `inputs` / `params`: 真实输入路径与关键算法参数字典
4. `engine` / `alg_id`: 执行引擎（QGIS / ArcPy / Python / MapEngine）与精确算法 ID
5. `verification`: **确定性验收门禁**（怎样才算合格，例如：「值域 `0~65°`、AOI 外 100% NoData、无 `Inf/NaN`」）
6. `status`: 严格枚举 `completed` | `running` | `pending` | `failed`
7. `qa_status`: 机器校验结论 `PASS` | `FAIL` | `PENDING`（遵循 `superpowers:verification-before-completion`，**严禁口头宣称完成，必须先调用 `meridian_run_qa_gate` 通过后才可置为 `PASS`**）
8. `output`: **仅在真实产出文件/目录已生成时填写**；待执行步骤留空字符串 `""`，绝不编造不存在的路径。

## 3. 口径强声明与防幻觉铁律
- 若环境缺少原生专业引擎（如 `InVEST`）而采用简化代理公式，必须在 `meta.proxy_warning` 中显式声明「代理近似口径」及差异说明，绝不伪装为原生模型输出。
- 任何统计数字、图层路径与字段名必须来自工具实测输出或 `qa_report.json` 单源真相，严禁凭记忆估算。

## 4. 人工干预协议
用户在 Meridian 规划卡片点击「复制结构化上下文」或「直发 Agent 干预」时，消息自动包含总目标、锁定 CRS、本步参数、验收门禁与用户修改要求，Agent 收到后应按需更新对应步骤并回推最新规划状态。
