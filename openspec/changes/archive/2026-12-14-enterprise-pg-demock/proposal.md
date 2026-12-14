# Change: 企业级架构升级 — PostgreSQL 迁移 + 去 Mock + 真实数据面 + 快拉接口

## Why

用户 2026-12-14 18:00 指令：「架构要用真实的企业级了，sqlite 这些换成 pg 等等，数据用真实的 api，开放平台接口等等，不要 mock 了」，并补充「并行去开发，而且接口数据要可以快速拉出来」。当前数据层为 SQLite（db.conn() 原生 SQL，约 475 处调用），Pages 展示版注入前端 Mock 数据，接口快拉仅靠进程内缓存。企业级口径要求：PostgreSQL 为主存储、产品路径零模拟数据、真实 API/开放平台数据面、端点级 P95 预算达标。

## What Changes

- A. PostgreSQL 迁移：psycopg3 适配层（conn() 接口不变，`?`→`%s`、AUTOINCREMENT→BIGSERIAL、PRAGMA/INSERT OR REPLACE 等方言在适配层翻译）；DATABASE_URL 连接池（psycopg_pool）；幂等 schema 迁移脚本；SQLite→PG 数据迁移脚本（行数校验）；pgvector 知识库向量列+索引（无扩展诚实降级）；查询索引按端点访问模式建齐；SQLite 保留为本地快速开发兜底（文档明示），CI 以 PG service 跑后端测试。
- B. 去 Mock：前端生产构建移除 mock handlers 与演示数据注入；展示版改为连接真实后端（API 基址运行时可配），未连接显示真实空状态+连接指引；后端 seed 演示数据生产 profile 默认关；能力/完整度矩阵口径同步（mock 清零，needs_key 保留）。
- C. 真实数据面：淘宝联盟/京东联盟/多多进宝 key 即通核实；1688 官方 API 适配就绪（needs_key 标注）；公开真实源（热点/价格/天气）真实请求验证+单源超时降级；拉取结果落 PG 缓存表带时间戳，二次拉取走缓存；数据源状态页真实连通性与最近成功时间；对外 API OpenAPI/鉴权/限流/审计核实补齐。
- D. 部署文档：docker-compose 全栈（PG+backend+frontend，健康检查）；docs/enterprise-deploy.md PG 口径（备份/恢复/迁移/扩容）；README 架构图与快速开始同步；docs/local-run.md 同步（PG 容器/本地 PG 两种方式）；CI PG service，coverage-gate 保持。
- 快拉硬指标：核心读端点 P95 ≤200ms（本机口径）、选品首屏 ≤1s；连接池、列表分页+字段瘦身、避免 N+1；端点级 P95 预算表实测入汇报。

## Impact

- Affected specs: enterprise-data-plane（新）
- Affected code: backend/app/db.py（适配层重构）、backend/app/config.py（DATABASE_URL）、backend/scripts/（迁移脚本）、backend/tests/（PG 适配）、frontend/src/mock/*（移除生产引用）、frontend 构建配置、docker-compose.yml、.github/workflows/ci.yml、docs/*、README.md。
- 约束：借用铁律（psycopg3/psycopg_pool/pgvector 官方）；不回退性能线语义（缓存/并行/超时降级在 PG 下保持）；试用栈不动（独立端口+独立 PG 实例验证）；Qoder 线并行，避免改 model_providers 同一区域冲突；不推送 GitHub（主代理统一推送）。
