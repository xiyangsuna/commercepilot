## ADDED Requirements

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
