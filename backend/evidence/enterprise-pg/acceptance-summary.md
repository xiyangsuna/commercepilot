# 企业级升级验收证据（enterprise-pg-demock，2026-12-14）

## PostgreSQL 迁移

- 适配层：`backend/app/db.py` psycopg3 + psycopg_pool，`conn()` 接口不变，
  方言翻译（占位符、AUTOINCREMENT→identity、INSERT OR REPLACE/IGNORE、
  PRAGMA、sqlite_master 视图、json_extract、布尔列、lastrowid RETURNING）。
- 连接池 env：`CP_DB_POOL_MIN/MAX/TIMEOUT_S`（默认 2/20/30）。
- 索引：核心表 30 项端点访问模式索引 + 模块懒建表后补建（schema_once 挂接）。
- pgvector：`knowledge_vectors`（vector(512) + HNSW），检索走
  `1 - (embedding <=> q)`，无扩展诚实降级 numpy 并标注 vector_store。
- 备份/恢复：pg_dump/pg_restore（业务 schema 限定，恢复前自管清理）。
- 试用数据迁移实测：122 表 / 2973 行，逐表行数全一致
  （`trial-migration-report.json`，all_match=true）。
- 迁移脚本：`backend/scripts/migrate_sqlite_to_postgres.py`
  （dry-run 计划、--replace、行数校验、隔离 schema 演练测试覆盖）。

## 端点 P95 预算实测（PG 独立实例 18099，7 采样去预热）

| 端点 | P50 | P95 | 预算 | 判定 |
|---|---|---|---|---|
| 今日运营 bootstrap | 19ms | 47ms | 200ms | OK |
| 热点列表 | 19ms | 35ms | 200ms | OK |
| 选品首屏（缓存路径） | 101ms | 145ms | 1000ms | OK |
| 商品列表 | 32ms | 42ms | 200ms | OK |
| 订单列表 | 21ms | 26ms | 200ms | OK |
| 客服工单 | 27ms | 44ms | 200ms | OK |
| 运行列表 | 15ms | 44ms | 200ms | OK |
| 知识检索（pgvector） | 23ms | 54ms | 200ms | OK |
| 数据源状态 | 25ms | 78ms | 200ms | OK |

原始数据：`p95-pg.json`；复跑：`backend/scripts/measure_pg_p95.py`。
真实 API 拉取：冷拉 6014ms（6s 截止先出部分结果+data_time）→
热拉 19–41ms（落库缓存，见 real-sources 证据）。

## 去 Mock 验收

- `frontend/src/mock/` 整目录删除；生产构建 grep mock 数据特征串 0 命中、
  `localhost:8000` 0 命中；运行时 API 基址（__CP_API_BASE__/localStorage/
  VITE_API_BASE）；未连接真实空状态+连接指引；演示账号移除改真实注册说明。
- 截图：`docs/screenshots/v16-demock-empty.png`、
  `docs/screenshots/v16-demock-connect.png`。
- 后端 seed 生产 profile（CP_PROFILE=production）默认关，
  `test_seed_profile.py` 6 项覆盖。

## 真实数据源

见 `backend/evidence/real-sources-2026-12-14/README.md`：12 源 connected
（真请求）、三联盟网关受理签名（needs_key，填 key 即通）、1688
needs_license（适配就绪）、36氪/知乎 failed 诚实标注、SMZDM unreachable。
探活元数据落 `source_status.last_latency_ms/last_error` 列。

## CI 偶发 setup error 根治

`_ensure_schema` 校验核心表全集（25 张）+ schema 代次机制：部分 schema
自愈重建、缓存按代次失效；回归 `test_schema_recovery.py`。
验收：全量套件连跑两遍零 setup error——SQLite 两遍均全绿
（每遍 1252 passed / 11 skipped / 0 failed / 0 error，1263 收集）；
PG 全量分片全绿（1248 passed / 15 skipped，PG 专项用例含
pgvector/迁移演练，SQLite 文件语义专项在 PG 模式跳过）。

## 测试分片数字（2026-12-14/15 实测）

| 分片 | PG | SQLite 第 1 遍 | SQLite 第 2 遍 |
|---|---|---|---|
| 核心批（pg_adapter/schema_recovery/health/accounts/contract/observability/langfuse/bridge/perf/local/bugsweep） | 154p/14s | — | — |
| 批 2（ab…foundation 26 文件） | 333p/1s | — | — |
| 批 3（gap…qoder 28 文件） | 379p | — | — |
| 批 4（rag…versioning 40 文件） | 382p（197+185） | — | — |
| SQLite c1（文件 1–18） | | 201p | 201p |
| SQLite c2（文件 19–36） | | 319p/2s | 319p/2s |
| SQLite c3（文件 37–53） | | 215p | 215p |
| SQLite half2（文件 54–106） | | 517p/9s（2 项迁移失败修复后复跑 24p/1s） | 517p/9s |
| **合计** | **1248p/15s** | **1252p/11s** | **1252p/11s** |
