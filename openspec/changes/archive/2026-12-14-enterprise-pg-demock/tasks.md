# Tasks: enterprise-pg-demock

## A. PostgreSQL 迁移（协调者主攻）
- [x] psycopg3 适配层：conn() 接口不变，方言翻译（?→%s、AUTOINCREMENT、INSERT OR REPLACE、PRAGMA、lastrowid、sqlite_master）
- [x] 连接池（psycopg_pool）+ DATABASE_URL；SQLite 兜底保留并文档明示
- [x] 幂等 schema 迁移（PG 方言建表+增量列迁移）
- [x] 查询索引按端点访问模式建齐；列表端点分页/字段瘦身核查
- [x] SQLite→PG 数据迁移脚本（行数校验）
- [x] pgvector 向量列+索引，无扩展诚实降级
- [x] 真实 PG 实例全量测试跑绿；端点 P95 预算实测

## B. 去 Mock（子代理）
- [x] 前端生产构建移除 mock handlers/演示注入；展示版连接真实后端（运行时 API 基址）
- [x] 未连接真实空状态+连接指引；演示账号改真实注册说明
- [x] 后端 seed 生产 profile 默认关；矩阵口径同步
- [x] 构建产物 grep 无 mock 引用；空状态截图

## C. 真实数据面（子代理）
- [x] 三联盟连接器 key 即通核实；1688 适配就绪标注
- [x] 公开源真实请求验证；拉取落 PG 缓存表带时间戳（与 A 线缓存表对接）
- [x] 数据源状态真实连通性；对外 API OpenAPI/鉴权/限流/审计核实

## D. 部署文档与 CI（子代理）
- [x] docker-compose 全栈 PG+backend+frontend 健康检查
- [x] docs/enterprise-deploy.md、docs/local-run.md、README 同步
- [x] CI PG service 跑后端测试，coverage-gate 保持

## 集成验收（协调者）
- [x] OpenSpec validate --strict 通过；归档
- [x] PG 全量测试数字、迁移校验、去 Mock 证据、数据源清单、P95 预算表
