# Tasks

- [x] 1.1 db.py 新表（users/sessions/audit_log/tasks/scheduler_state/backups）与存储函数
- [x] 1.2 备份恢复：在线备份、保留清理、恢复函数与恢复脚本
- [x] 1.3 任务队列持久化与重启恢复（interrupted 明示）
- [x] 1.4 auth.py：fastapi-users 登录/JWT（PasswordHelper+CookieTransport+JWTStrategy）、会话撤销表、登录限流、env 引导管理员
- [x] 1.5 审计：audit 表写入、中间件记录变更类动作、查询接口
- [x] 1.6 结构化日志：JSON 格式、轮转、request_id 中间件、清理 print
- [x] 1.7 main.py 接线：CORS 白名单、中间件、路由挂载、审批人绑定
- [x] 1.8 foundation：APScheduler+SQLAlchemyJobStore 落库调度（心跳/每日备份/自动化任务）
- [x] 1.11 Arq+Redis 长任务队列（REDIS_URL 启用、DB 兜底）+ Redis 缓存/限流计数
- [x] 1.9 测试：登录/权限/审计/备份恢复演练/任务恢复/CORS/request_id；conftest 鉴权夹具；全量全绿
- [x] 1.10 docs/enterprise-deploy.md 部署安全文档
