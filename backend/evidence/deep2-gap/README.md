# deep2-gap 证据（J 线，2026-12-14）

## 测试
- `backend/tests/test_gap_platform.py`：22 项全绿（通知物化/未读流转、
  导出下载记录、导入映射预览/错误行/仅合法行入库、店铺设置默认标记
  与 operator 403、令牌哈希存储/脱敏/吊销校验、备份恢复确认守卫、
  操作日志时间线、接入状态 needs_key、未登录 401）。
- 回归：test_gap_platform + test_contract + test_foundation 共 57 项全绿。
- 前端 `npx tsc --noEmit` 通过。

## 冒烟（8001 临时后端 + 临时 DB，试用 8000 未重启）
- 登录 admin → PUT 店铺设置（星辰汽车用品店）→ 导入向导提交商品 3 行、
  订单 2 行（批次 imp-cd82333d9c08 / imp-9a826b75fdad）→ 导出订单
  2 行（exp-2d8cb64d3460）→ 手动备份 512000 B → 创建 API 令牌 →
  未读通知 12 条（备份/导出/种子客服草稿物化）→ 操作日志有审计事件。

## 截图（Playwright 本地，chromium-1248）
- docs/screenshots/v13-gap-notifications.png
- docs/screenshots/v13-gap-exports.png
- docs/screenshots/v13-gap-imports.png（含映射预览与批次记录）
- docs/screenshots/v13-gap-settings.png
- docs/screenshots/v13-gap-backups.png
- docs/screenshots/v13-gap-activity.png

## 差距文档
- docs/gap-vs-big-projects.md（14 项逐项对照、按商家日频排序、
  补/下轮/不补理由、needs_key 一键接入表）

## 待协调者集成
- main.py 注册 gap_router（片段见汇报）；导航落位见差距文档第二节。
- 截图用临时预览入口（gap-preview.html）已删除，不进交付。
