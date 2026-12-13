# Change: 企业级底座收尾（备份恢复/任务持久化/登录权限/审计/结构化日志）

## Why

v0.3 审计结论：系统仍是演示级底座——无备份恢复代码（SQLite 单文件
损坏即全损）、异步任务队列为进程内内存 dict（重启即丢且无痕）、全端点
无鉴权且 CORS 全开、审批人是客户端自报字符串（不可追责）、无结构化
日志（19 处 print 散落）。用户已拍板转企业级真实可用（单商家自用
闭环），底座不补齐，真实数据与真实 LLM 接进来也站不住。本变更对应
企业级 P0-10（备份）、P0-11（任务持久化）、P1-1（登录）、P1-5（审计）、
P1-3（结构化日志）。

## What Changes

- 备份恢复：SQLite 在线备份 API 每日定时快照（保留最近 7 份，
  BACKUP_KEEP 可调）+ 手动备份接口 + 恢复脚本 + 恢复演练测试
  （备份→改数据→恢复→校验）。
- 任务持久化：长任务借 Arq+Redis（MIT，asyncio 原生）做持久化队列
  （REDIS_URL 配置时启用，Redis 同时做结果缓存与限流计数）；无 Redis
  时回落 DB 持久化的进程内队列（状态全程落库，接口不变）；进程重启
  后未完成任务恢复为 interrupted 并明示可重跑；分析占位行同步标注。
- 定时任务：借 APScheduler（MIT）+ SQLAlchemyJobStore 落库持久化，
  替换自研调度循环（心跳、每日备份、自动化任务统一注册，重启后
  next_run_time 不丢）；调度心跳落库（scheduler_state）。
- 登录与权限：借用 fastapi-users（MIT）做应用内登录/JWT，不自研
  密码与 token 细节：密码哈希走其 PasswordHelper（argon2），JWT 经
  CookieTransport 下发（httponly）；服务端另存 token 哈希会话记录
  实现登出即失效（JWT 无状态的撤销补位）；单账号体系两角色
  admin/operator（role 列 + is_superuser 映射）；初始管理员由 env
  ADMIN_USERNAME/ADMIN_PASSWORD 引导创建；未登录访问 API 返回 401
  （健康检查与自带签名校验的回调/ webhook 入口除外）；审批人身份
  绑定登录态（工单 approved_by 与提案 decided_by 取会话用户，客户端
  自报字段仅兼容保留）；登录失败限流（Redis 计数，无 Redis 时内存
  兜底）。
- 暴露面收紧：CORS 改为 env 配置域名白名单 + 允许凭据；部署安全文档
  docs/enterprise-deploy.md（默认绑定、Caddy 反向代理自动 HTTPS +
  可选 Authelia 边缘鉴权、Cookie Secure、备份与恢复流程、env 清单）。
- 数据库终态设计：本期保持 SQLite+备份（单商家够用），DB 层按可迁移
  Postgres+pgvector 设计（SQL 集中在 db.py、SQLAlchemy 仅用于
  fastapi-users 用户表与 APScheduler jobstore），迁移排 P1（届时
  Alembic 管理迁移）。
- 审计日志：audit_log 表记录登录成功/失败、登出、审批、导入、配置与
  开关类变更、备份恢复、用户管理（actor/role/action/target/ip/
  request_id）；admin 查询接口。
- 结构化日志：logging JSON 格式 + 文件轮转 + 请求 ID 贯穿（响应头
  X-Request-ID、日志上下文）；清理请求路径 print（CLI 入口的终端输出
  保留并在终报说明）。

## Impact

- Affected specs: 新增 enterprise-foundation。
- Affected code: backend/app/db.py（新表与备份/任务/审计/用户/会话
  存储）、backend/app/task_queue.py（持久化与恢复）、新增
  backend/app/auth.py、backend/app/audit.py、
  backend/app/logging_config.py、backend/app/foundation.py（心跳与
  定时备份线程）、backend/app/main.py（CORS 与中间件接线、审批人
  绑定最小改动）、backend/app/automation_router.py（提案决策人绑定
  最小改动）、backend/scripts/restore_backup.py、
  backend/tests（新测试 + conftest 鉴权夹具）、docs/enterprise-deploy.md。
- 兼容：健康检查与既有契约不破；测试 client 夹具默认以 admin 登录，
  既有测试无需逐个改；AUTH_ENABLED=0 可关闭鉴权（仅限本地开发，
  文档明示生产禁止）。
