# Change: 平台底座深化（用户管理闭环/成本只读/限流与输入约束/健康分项/Postgres 迁移）

## Why

企业级底座 v1 已有登录、两端权限矩阵、审计、备份与调度，但管理闭环
仍有缺口（深度优化方案 §9）：用户只能创建不能改角色/停用（误建账号
或人员变动无处置手段）；operator 完全看不到 LLM 成本台账（经营复盘
需要成本可见、配置不可改）；除登录失败锁定外无通用限流与请求体/
字段长度约束（异常流量与超大输入可直达业务层）；/api/health 只有
聚合状态，故障定位要逐个翻日志；数据库终态 Postgres 只有设计口径，
无可执行迁移路径。本变更补齐这五件，使管理后台闭环、防滥用底线、
可观测分项与数据库迁移都落到可测代码。

## What Changes

- 用户管理闭环：新增 PATCH /api/auth/users/{id}（role/is_active，
  admin-only）：角色变更同步 is_superuser；停用即撤销该用户全部
  会话且登录被拒；禁止停用或降级最后一个启用中的 admin（409）；
  每次变更写审计 user.update（before/after/changed_fields）。
- operator 成本台账只读：权限矩阵新增只读放行表，GET
  /api/llm/costs 与 /api/llm/costs/{run_id} 对 operator 放行；
  GET /api/llm/status 与全部 /api/llm/ 写操作（POST/PUT/PATCH/
  DELETE）仍 admin-only。
- 限流与输入约束：IP+用户维度令牌桶限流中间件（通用/写操作/登录
  三档，登录更严，429 带 Retry-After 与 X-RateLimit 头，健康检查
  豁免）；请求体大小上限中间件（默认 1MB，批量导入路径放宽，
  超限 413）；关键字符串字段长度约束清单（FIELD_LIMITS + 路径
  覆盖）由全局中间件对 JSON 请求体校验（超限 422），平台端点另
  用 Pydantic Field 约束示范；约束清单经 GET /api/platform/limits
  可查。全部阈值 env 可调，RATE_LIMIT_ENABLED=0 可关（仅测试/
  压测口径明示）。
- 健康分项：新增 GET /api/health/detail（需登录），分项报告
  db/调度/队列/桥接/数据源五组件的状态（ok/degraded/error）与
  延迟毫秒及关键明细（心跳年龄、任务状态计数、桥接模式、数据源
  状态分布），顶层聚合 overall 状态；不暴露文件路径与密钥。
- Postgres 迁移：新增 backend/scripts/migrate_sqlite_to_postgres.py，
  内省 SQLite 全表（列/主键/唯一索引/外键）生成 Postgres DDL
  （类型映射、AUTOINCREMENT→identity、序列重置），分批拷贝数据并
  做行数校验出 JSON 报告；psycopg 为可选依赖，缺失或 --dry-run
  时只输出迁移计划与 DDL；--sqlite-target 提供 sqlite→sqlite
  同路径模拟供无 PG 环境单测。本机无 PG 时以脚本单测 + dry-run
  报告为证据并明示口径，有 PG 时实测全量迁移。

## Impact

- Affected specs: enterprise-foundation（新增 5 条 Requirement）。
- Affected code（模块 G 文件边界）：backend/app/auth.py（权限矩阵
  只读放行 + PATCH 入矩阵、登录/建号字段约束收紧）、
  backend/app/foundation.py（健康分项探针函数）、新增
  backend/app/platform_router.py（PATCH 用户、健康分项、约束清单
  端点 + 限流/体大小/字段约束中间件 + register_platform 注册
  辅助）、新增 backend/scripts/migrate_sqlite_to_postgres.py、
  backend/tests/test_platform_deep.py、backend/evidence/deep-platform/。
- 协调者合并（不在本模块边界）：backend/app/main.py 注册
  platform_router 与中间件（合并行见模块汇报）；frontend 管理
  后台用户页接线 PATCH 与健康分项展示（接线点见汇报）。
- 兼容：既有端点与权限行为不变（operator 对 /api/llm/status 仍
  403）；限流默认阈值高于正常单商家使用强度；字段上限按现网
  请求形状留足余量（批量导入与知识导入文本单独放宽）。
