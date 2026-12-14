# Tasks

- [x] 1.1 OpenSpec 变更 deep-platform 撰写并 validate --strict 通过
- [x] 1.2 auth.py：权限矩阵调整（operator 只读放行 GET /api/llm/costs*、/api/llm/ 写操作全 admin、PATCH /api/auth/users/{id} 入矩阵）+ 登录/建号字段约束收紧
- [x] 1.3 platform_router.py：PATCH /api/auth/users/{id}（改角色/停用、最后一个 admin 保护、停用撤销会话、审计 user.update）
- [x] 1.4 platform_router.py：令牌桶限流中间件（IP+用户三档、429+Retry-After、健康豁免、env 可调）+ 请求体大小上限中间件（413、批量路径放宽）+ 字段长度约束清单与全局校验（422）+ GET /api/platform/limits + register_platform 注册辅助
- [x] 1.5 foundation.py 健康分项探针（db/调度/队列/桥接/数据源）+ platform_router GET /api/health/detail
- [x] 1.6 scripts/migrate_sqlite_to_postgres.py：内省/DDL 生成/分批拷贝/行数校验/报告；psycopg 缺失 dry-run；sqlite→sqlite 模拟路径
- [x] 1.7 测试 backend/tests/test_platform_deep.py：PATCH 全分支、成本只读矩阵、限流触发、体大小与字段约束、健康分项形状、迁移单测；既有 test_foundation 不回归
- [x] 1.8 证据 backend/evidence/deep-platform/：接口实测样本、限流触发样本、迁移 dry-run 报告与 PG 实测口径说明
- [x] 1.9 openspec archive -y 并在汇报给出协调者合并行（main 注册/前端接线）
