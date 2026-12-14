# Tasks: deep2-gap

## 1. OpenSpec 与盘点
- [x] 1.1 proposal + spec delta（gap-platform）+ tasks
- [x] 1.2 openspec validate deep2-gap --strict 通过
- [x] 1.3 docs/gap-vs-big-projects.md 差距盘点（排序+补/不补理由）

## 2. 后端 gap 服务与路由
- [x] 2.1 services/gap_notifications.py（真实来源物化+未读）
- [x] 2.2 services/gap_exports.py（CSV 任务+下载记录）
- [x] 2.3 services/gap_imports.py（映射预览+错误报告+提交）
- [x] 2.4 services/gap_settings.py（店铺设置+时区货币+API 令牌）
- [x] 2.5 services/gap_activity.py（操作日志合并时间线）+ 备份入口
- [x] 2.6 gap_router.py 聚合路由（注册片段交协调者）

## 3. 前端 gap 组件
- [x] 3.1 gapApi.ts + NotificationsCenter / ExportCenter
- [x] 3.2 ImportWizard / ShopSettings（含 API 令牌）
- [x] 3.3 BackupCenter / ActivityTimeline / GapWorkbench 聚合页

## 4. 验收
- [x] 4.1 backend/tests/test_gap_*.py 全绿（记录通过数）
- [x] 4.2 前端 tsc 通过；8001 临时后端冒烟
- [x] 4.3 v13 截图 docs/screenshots/v13-gap-*.png
- [x] 4.4 openspec archive deep2-gap -y
