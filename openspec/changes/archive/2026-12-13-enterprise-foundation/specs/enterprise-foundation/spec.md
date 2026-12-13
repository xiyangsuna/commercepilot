# enterprise-foundation Specification

## Purpose

企业级底座：数据可备份可恢复、任务可持久可恢复、访问需登录且分角色、
关键动作可审计、日志结构化可追溯，使单商家真实运营闭环站得住。

## ADDED Requirements

### Requirement: 数据库备份与恢复

系统 SHALL 提供 SQLite 在线备份（不中断服务）：每日定时快照一份、
保留最近 7 份（BACKUP_KEEP 可调，超限自动清理最旧）；SHALL 提供
手动备份接口与备份清单接口（admin）；SHALL 提供恢复脚本将指定备份
恢复为当前库（恢复前自动留存当前库副本）；恢复 SHALL 使数据回到
备份时刻状态并可校验。

#### Scenario: 手动备份与清单
- **WHEN** admin 调用手动备份接口
- **THEN** 生成带时间戳的备份文件并记录元数据，清单接口可见

#### Scenario: 恢复演练
- **WHEN** 备份后修改数据再执行恢复
- **THEN** 数据回到备份时刻状态，恢复前副本存在

#### Scenario: 保留策略
- **WHEN** 备份数量超过保留上限
- **THEN** 最旧备份被清理，数量不超过上限

### Requirement: 任务持久化与重启恢复

异步任务队列 SHALL 将任务状态（queued/running/completed/failed、
meta、结果摘要、错误、时间戳）持久化到数据库；配置 REDIS_URL 时
SHALL 以 Arq+Redis 为长任务持久化队列（Redis 同时做结果缓存与
限流计数），未配置或 Redis 不可达时 SHALL 回落 DB 持久化的进程内
队列且接口不变；进程重启后 SHALL 将未完成任务标记为 interrupted
并明示可重跑（不静默丢失、不假装完成）；任务状态查询 SHALL 在
内存无记录时回落数据库。定时任务 SHALL 由 APScheduler +
SQLAlchemyJobStore 落库调度（心跳、每日备份、自动化任务），重启后
调度计划不丢；调度心跳 SHALL 落库，可查最近心跳时间与调度状态。

#### Scenario: 重启后未完成任务可见
- **WHEN** 任务运行中进程重启
- **THEN** 该任务状态为 interrupted，错误信息明示重启中断可重跑

#### Scenario: 任务结果可查
- **WHEN** 任务完成后查询状态
- **THEN** 返回 completed 与结果摘要，重启后仍可查

### Requirement: 登录与角色权限

系统 SHALL 借用 fastapi-users 提供账号登录：密码哈希走其
PasswordHelper（不得明文或可逆存储），登录成功以 JWT 经 cookie
下发（httponly，带过期时间）；服务端 SHALL 另存 token 哈希会话
记录，登出即失效（撤销后 JWT 即使未过期也拒绝）；初始管理员 SHALL
由 env 引导创建（无用户时）。权限按前端两端划分：运营端接口
（选品/物料/客服/热点/复盘/分析，含工单审批）operator 与 admin
均可用；管理端接口（数据源与连接器配置、商家成本配置、用户管理、
审计查询、自动化开关、评估门禁、备份、LLM 配置）SHALL 仅 admin，
operator 调用返回 403。登录与 /me 响应 SHALL 返回 role 与
frontends 字段供前端路由守卫。未登录访问 API SHALL 返回 401，
健康检查与自带签名校验的外部回调/webhook 入口除外。登录失败
SHALL 限流（同 IP+用户名连续失败超限返回 429，计数走 Redis、
无 Redis 时内存兜底）。

#### Scenario: 未登录访问被拒
- **WHEN** 未带 session 调用业务 API
- **THEN** 返回 401，健康检查仍可访问

#### Scenario: operator 越权被拒
- **WHEN** operator 调用管理端接口（数据源配置、备份、审计、评估门禁）
- **THEN** 返回 403，运营端接口（工单分诊与审批、选品、报表查看）正常可用

#### Scenario: 登录失败不泄露
- **WHEN** 用错误密码登录
- **THEN** 返回 401 通用错误，不区分用户不存在与密码错误，且失败
  被审计记录

### Requirement: 审批人身份绑定

审批类动作的决策人 SHALL 取自登录会话身份，不得采信客户端自报
字符串：工单批准/驳回的 approved_by、进化提案的 decided_by SHALL
为会话用户名；流水线与团队运行的审批 SHALL 在审计日志中以会话
身份记录。

#### Scenario: 工单批准人绑定
- **WHEN** admin 登录后批准工单（请求体自报 approver 为他人）
- **THEN** 工单 approved_by 为会话用户名

### Requirement: 审计日志

系统 SHALL 记录审计日志：登录成功/失败、登出、审批决策、数据导入、
配置与自动化开关类变更、备份与恢复、用户管理；每条含 actor、role、
action、target、来源 IP、request_id 与时间。admin SHALL 可按
action/actor 过滤查询；operator 不可查询审计。

#### Scenario: 审批可追溯
- **WHEN** admin 批准一张工单后查询审计
- **THEN** 存在该审批记录，actor 为该 admin 用户名

#### Scenario: 登录失败入审计
- **WHEN** 发生一次失败登录
- **THEN** 审计中存在 login_failed 记录（含尝试用户名与 IP）

### Requirement: 结构化日志与请求追踪

系统日志 SHALL 为 JSON 结构化格式（时间、级别、logger、消息、
request_id 等字段），写入轮转文件并输出控制台；每个 HTTP 请求
SHALL 分配 request_id 并在响应头 X-Request-ID 返回，请求内日志
SHALL 携带同一 request_id；请求路径代码 SHALL 不使用 print。

#### Scenario: 请求可追踪
- **WHEN** 调用任意 API
- **THEN** 响应头含 X-Request-ID，日志文件存在对应 JSON 记录

### Requirement: 暴露面收紧

CORS SHALL 由 env 配置域名白名单（默认仅本地开发源），不得全开；
允许凭据以支持 session cookie。部署文档 SHALL 明示默认绑定、
Caddy 反向代理（自动 HTTPS）与可选 Authelia 边缘鉴权、Cookie
Secure 开启方式、备份恢复流程与 env 清单。数据库本期 SHALL 保持
SQLite+备份，DB 层 SHALL 按可迁移 Postgres+pgvector 设计（SQL
集中封装、迁移工具 Alembic 排 P1）。

#### Scenario: 非白名单源被拒
- **WHEN** 非白名单 Origin 发起跨域请求
- **THEN** 响应不含允许该源的 CORS 头

#### Scenario: 白名单源可用
- **WHEN** 白名单 Origin 发起跨域请求
- **THEN** 响应含对应 Access-Control-Allow-Origin 且允许凭据
