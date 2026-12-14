# Proposal: refactor-framework

## Why
真实产品对照调研（2026-12-13）指出框架层三处病灶：顶栏被技术状态占据（模型名/桥接/连接状态）、面包屑与导航归属矛盾、Agent 无常驻入口且待批准散落各域。按报告 P0-2/P0-3/P2-18/P2-19/P2-21/P3-26 校正框架。

## What Changes
- 顶栏重做：店铺/渠道切换+全局搜索+通知铃铛（待批准+告警未读）+Agent 常驻入口+账号；技术状态移管理后台。
- 面包屑与九域导航归属对齐；删除侧栏账号卡说明文字。
- 常驻 Agent 入口：每页悬浮，带当前页上下文，产出落当前页（深度分析带入/域动作）。
- 待批准集合队列：跨域待批准按类分组、逐类审、批量发布、过期显示（7 天）。
- 通知中心：告警+待批准+运行完成统一未读流，可标已读直达处理页。
- 列表五件套共享组件 list-kit（保存视图/列选择/批量栏/URL 筛选/空状态三态）。

## Impact
- 前端：App.tsx、shells/AppShell.tsx、新增 AgentEntry/NotificationBell/ApprovalsQueue/list-kit。
- 后端：新增 approvals 聚合端点（approvals_router），main.py 注册一行。
