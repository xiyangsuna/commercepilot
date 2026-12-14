# enterprise-foundation Specification

## Purpose

企业级底座：数据可备份可恢复、任务可持久可恢复、访问需登录且分角色、
关键动作可审计、日志结构化可追溯，使单商家真实运营闭环站得住。

## Requirements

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

### Requirement: 用户角色变更与停用

系统 SHALL 提供 PATCH /api/auth/users/{id} 供 admin 修改用户角色
（role）与启用状态（is_active）：请求至少含一个可改字段，role
仅允许 admin/operator；角色变更 SHALL 同步 is_superuser；停用
SHALL 立即撤销该用户全部服务端会话且后续登录被拒，重新启用后
可再次登录；系统 SHALL 禁止停用或降级最后一个启用中的 admin
（返回 409），保证管理后台永不锁死；非 admin 调用返回 403，
用户不存在返回 404，非法 role 或空变更返回 422；每次成功变更
SHALL 写审计 user.update（含 before/after 与 changed_fields）。

#### Scenario: admin 提升 operator 为 admin

- **WHEN** admin PATCH 某 operator 的 role 为 admin
- **THEN** 返回更新后用户（role=admin、is_superuser 同步为真），
  审计存在 user.update 记录含变更前后值

#### Scenario: 停用用户即时失效

- **WHEN** admin 将某用户 is_active 置 false
- **THEN** 该用户既有会话请求返回 401 且重新登录被拒，重新
  启用后可登录

#### Scenario: 最后一个 admin 不可停用或降级

- **WHEN** 系统仅剩一个启用中的 admin 且 admin 尝试停用或
  降级该账号
- **THEN** 返回 409 且该账号保持启用中的 admin

### Requirement: operator 成本台账只读

权限矩阵 SHALL 对 operator 只读放行成本台账：GET /api/llm/costs
与 GET /api/llm/costs/{run_id} operator 可访问；GET
/api/llm/status 与全部 /api/llm/ 写操作（POST/PUT/PATCH/DELETE）
SHALL 仍仅 admin，operator 调用返回 403；admin 全部可用。

#### Scenario: operator 查看成本台账

- **WHEN** operator 调用 GET /api/llm/costs
- **THEN** 返回 200 成本台账聚合

#### Scenario: operator 仍被拒 LLM 配置面

- **WHEN** operator 调用 GET /api/llm/status 或任一 /api/llm/
  写操作
- **THEN** 返回 403

### Requirement: 限流与输入约束

系统 SHALL 以 IP+用户维度令牌桶限流：通用请求、写操作、登录
三档阈值（登录最严），超限返回 429 并携带 Retry-After 与
X-RateLimit 头；健康检查路径 SHALL 豁免；登录失败锁定（既有
5 次/5 分钟）继续生效。系统 SHALL 对请求体设大小上限（默认
1MB，批量导入路径放宽），超限返回 413。系统 SHALL 维护关键
字符串字段长度约束清单并对 JSON 请求体全局校验，超限返回 422；
约束清单与限流配置 SHALL 可经 GET /api/platform/limits 查询。
全部阈值 SHALL 可由 env 调整。

#### Scenario: 高频请求触发限流

- **WHEN** 同一 IP+用户在窗口内请求超过通用档阈值
- **THEN** 后续请求返回 429 且含 Retry-After，窗口恢复后可
  再次请求

#### Scenario: 超大请求体被拒

- **WHEN** 请求体超过大小上限
- **THEN** 返回 413 且业务处理不执行

#### Scenario: 超长字段被拒

- **WHEN** JSON 请求体中关键字符串字段超过约束清单上限
- **THEN** 返回 422 并指明超限字段

### Requirement: 健康检查分项

系统 SHALL 提供 GET /api/health/detail（需登录），分项报告 db、
调度、队列、桥接、数据源五组件：每项含 status（ok/degraded/
error）、latency_ms 与关键明细（数据库连通与规模、调度心跳年龄
与任务计划、任务状态计数与队列模式、LLM/桥接模式与积压、数据
源状态分布）；顶层 SHALL 给出聚合状态与 checked_at；响应 SHALL
不包含文件系统路径与密钥。

#### Scenario: 分项健康可见

- **WHEN** 已登录用户调用 GET /api/health/detail
- **THEN** 返回五组件分项状态与延迟，db 为 ok，顶层状态与
  分项一致

#### Scenario: 未登录不可查分项

- **WHEN** 未登录调用 GET /api/health/detail
- **THEN** 返回 401（公开 /api/health 不受影响）

### Requirement: Postgres 迁移脚本

系统 SHALL 提供 SQLite→Postgres 迁移脚本：内省源库全部用户表
（列、类型、主键、唯一索引、外键）生成 Postgres DDL（类型映射、
AUTOINCREMENT 转 identity、迁移后重置序列），按外键依赖顺序
分批拷贝数据，迁移后逐表校验行数并输出 JSON 报告；psycopg
缺失或指定 --dry-run 时 SHALL 只输出迁移计划与 DDL 不连目标库；
脚本 SHALL 支持 sqlite→sqlite 模拟目标供无 Postgres 环境验证
同一迁移路径，实测口径（真实 PG 或模拟）SHALL 在报告中明示。

#### Scenario: dry-run 输出计划

- **WHEN** 以 --dry-run 运行迁移脚本
- **THEN** 输出各表行数、生成 DDL 与拷贝计划且不写入任何
  目标库

#### Scenario: 迁移后行数一致

- **WHEN** 对含数据的源库执行迁移（真实 PG 或 sqlite 模拟）
- **THEN** 报告中每表源/目标行数一致且抽查数据相等

### Requirement: 开放注册与注册开关

系统 SHALL 提供公开注册端点 `POST /api/auth/register`：校验用户名格式
（1–64 位字母/数字/下划线/点/连字符）与密码强度（8–128 位、同时含字母
与数字、不得与用户名相同、拒绝常见弱口令），校验失败返回 422 中文提示；
用户名已存在返回 409 中文提示；注册成功创建 operator 角色账号并写审计
`user.register`，MUST NOT 自动登录。注册 SHALL 受现有三档限流中间件
覆盖并另加注册专用 IP 计数限流，超限返回 429 中文提示。注册开关 SHALL
默认开启、可由 admin/owner 经 `PUT /api/accounts/settings/registration`
关闭并持久化；关闭后注册返回 403 中文提示（「注册已关闭，请联系管理员
开通账号」）。`GET /api/auth/register/status` SHALL 公开返回开关状态供
前端显隐注册入口。

#### Scenario: 注册成功后可登录

- **WHEN** 未登录用户以合规用户名与强密码注册
- **THEN** 返回 201 与 operator 角色，随后可用该账号登录运营端

#### Scenario: 弱密码与重复用户名被拒

- **WHEN** 注册密码不足 8 位或缺字母/数字，或用户名已存在
- **THEN** 分别返回 422 强度中文提示或 409「用户名已存在」，不创建账号

#### Scenario: 注册开关关闭

- **WHEN** 管理员关闭注册开关后未登录用户尝试注册
- **THEN** 返回 403 中文提示，注册状态接口返回 enabled=false

### Requirement: 所有者账号与不可停用降权

系统 SHALL 在启动时按 env `OWNER_USERNAME`/`OWNER_PASSWORD` 幂等创建
所有者账号（role=owner、is_superuser=1）；同名既有账号 SHALL 提升为
owner 并保留原密码；env 密码仅首次创建时以哈希写入，MUST NOT 以明文
写入仓库、文档或证据。owner SHALL 拥有 admin 全部权限（管理端接口与
双前端）并可管理 admin/operator 账号。任何账号（含 owner 自身）经管理
接口停用、降权或重置 owner 密码 SHALL 被拒绝（409 中文提示）。Muse
桥接所有者守卫 SHALL 识别 owner 角色与 `OWNER_USERNAME` 为所有者本人，
非所有者拒绝口径不变。

#### Scenario: owner 引导幂等

- **WHEN** 以相同 OWNER env 重复执行引导
- **THEN** 仅存在一个 owner 账号，密码哈希不被覆盖

#### Scenario: owner 不可停用或降权

- **WHEN** owner 或 admin 尝试停用 owner 账号或将其角色改为 admin/operator
- **THEN** 返回 409 中文提示，owner 账号状态不变

#### Scenario: 桥接守卫识别 owner

- **WHEN** owner 角色账号触发 Muse 桥接
- **THEN** 守卫放行；operator/admin 非所有者账号触发时仍被拒绝

### Requirement: 账号自助与登录锁定

系统 SHALL 提供改密码（校验旧密码、新密码强度校验、新旧不得相同，
成功后撤销该账号其他会话并写审计）、会话列表（仅本人会话，标注当前
会话）、踢出单个其他会话与一键撤销其他会话。登录失败锁定 SHALL 按
IP+用户名计数：连续失败达阈值（默认 5）后锁定（默认 300 秒），锁定
期间登录返回 429 中文提示并包含剩余时间（`retry_after_seconds` 与
Retry-After 头）；锁定到期或登录成功后计数清零。被停用账号以正确密码
登录 SHALL 返回 401 中文提示「该账号已被停用，请联系管理员启用」；
密码错误仍返回通用 401 不泄露账号状态。

#### Scenario: 改密码后旧密码失效且其他会话被踢

- **WHEN** 用户改密码成功
- **THEN** 旧密码登录被拒、新密码可登录，改密前的其他会话失效

#### Scenario: 连续失败锁定并提示剩余时间

- **WHEN** 同一 IP+用户名连续失败 5 次后再次尝试登录（即使密码正确）
- **THEN** 返回 429 中文锁定提示，含剩余秒数

#### Scenario: 停用账号登录被拒

- **WHEN** 管理员停用账号后该账号以正确密码登录
- **THEN** 返回 401 中文停用提示，既有会话同时失效

### Requirement: 用户管理权限矩阵

用户管理接口（改角色/停用/启用/重置密码）SHALL 在接口层强制矩阵：
operator 调用一律 403；admin 仅可操作 operator 目标且 MUST NOT 将其
提升为 admin；owner 可操作 admin 与 operator 目标；目标为 owner 时
一律 409 拒绝；任何人 MUST NOT 停用或降级自己；停用/降级最后一个
启用 admin SHALL 被 409 拒绝，除非存在启用中的 owner。重置密码 SHALL
校验强度、撤销目标全部会话并写审计。角色变更对既有会话即时生效，
停用即撤销目标全部会话。

#### Scenario: admin 操作 admin 被拒、owner 可操作

- **WHEN** admin 尝试停用另一 admin，owner 尝试同一操作
- **THEN** admin 得 403，owner 操作成功且目标会话失效

#### Scenario: operator 调管理接口被拒

- **WHEN** operator 调用用户管理或注册开关接口
- **THEN** 返回 403 且错误码为 forbidden

#### Scenario: 重置密码后旧密码失效

- **WHEN** 管理员重置用户密码
- **THEN** 旧密码登录被拒、新密码可登录，目标既有会话失效
