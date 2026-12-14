# Change: 第二轮深度优化 O 线 — 项目管理/协作平台对接

## Why

站内行动队列（今日待办/提案/待批准集合）产出的选品待办、客服跟进、复盘行动项只能在 CommercePilot 内流转，商家团队日常在 Teambition/飞书项目/钉钉/Notion/Jira 等项目平台协作，行动项无法一键落到团队看板、状态无法回同步、Agent 产出摘要无法贴回任务评论。本变更把 14 个主流项目平台做成统一 PM 连接器：管理后台逐平台配置（token 脱敏）、连接测试、项目/任务读取、行动队列一键建任务、外部状态回同步（Webhook 或轮询）、评论回写，同步失败重试且中文原因可见，冲突默认外部为准并留痕。

## What Changes

- 调研：逐平台核实官方 OpenAPI（鉴权/任务 CRUD/项目看板/评论/Webhook/限流）与官方 MCP/SDK、GitHub 成熟连接器，评估许可证/活跃/star/契合度，借用决策落 docs/connectors/ 逐平台文档（含借用决策表）；能借的直接集成，自研只写薄适配层。
- 后端：backend/app/connectors/pm_base.py（统一 PM 接口、配置存储脱敏、状态映射、同步引擎、重试与冲突策略）、pm_domestic.py（Teambition/飞书项目/钉钉/企业微信/禅道/ONES/Worktile/Tower）、pm_global.py（Notion/Trello/Asana/Jira/ClickUp/Monday）、pm_router.py（配置/测试/项目任务/一键建任务/回同步/Webhook/评论/同步记录）。
- 前端：frontend/src/components/PmConnectorsAdmin.tsx（管理后台逐平台配置页 + 同步记录页，导航接入由协调者合并）。
- 验收：每家 mock 全链路测试（鉴权→建任务→状态回同步→评论）；docs 与能力矩阵同步（矩阵条目在汇报给出）；截图 v13-pm-connectors.png、v13-pm-sync.png（8001 临时实例）。

## Impact

- Affected specs: pm-connectors（新）
- Affected code: backend/app/connectors/pm_base.py（新）、pm_domestic.py（新）、pm_global.py（新）、pm_router.py（新）、backend/tests/test_pm_connectors.py（新）、frontend/src/components/PmConnectorsAdmin.tsx（新）、docs/connectors/pm-*.md（新）、docs/screenshots/v13-pm-*.png（新）
- 约束：试用 8000 不重启；真实平台写入只在有用户配置时（本轮 mock 全链路为主）；token 只存服务端脱敏展示、日志不落 token；同步冲突默认外部为准并留痕；数字只写实测；不推送 GitHub。main.py 注册与后台导航由协调者合并。
