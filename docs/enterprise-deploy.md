# 企业级部署与安全说明（单商家自用）

CommercePilot 企业级底座（enterprise-foundation）：登录权限、审计、
备份恢复、任务持久化、结构化日志。本文是单商家自用部署的操作手册。

企业级数据面（enterprise-pg-demock）：**PostgreSQL 16 + pgvector 为
主存储**（`pgvector/pgvector:pg16` 镜像），后端经 `DATABASE_URL`
连接池访问；SQLite 仅保留为本地快速开发兜底（`DATABASE_URL` 未设
时），生产与 CI 一律走 PostgreSQL。部署口径、备份恢复、迁移与扩容
见第 7 节；本地 Mac 两种 PG 备法见 [local-run.md](local-run.md)。

## 1. 启动与绑定

### 全栈一条命令（Docker Compose，含 PostgreSQL）

```bash
cp .env.example .env   # 至少填 ADMIN_PASSWORD / JWT_SECRET / OWNER_PASSWORD / POSTGRES_PASSWORD
docker compose up -d --build
# 前端 http://localhost:4173 ，后端健康 http://localhost:8000/api/health
docker compose ps      # postgres/backend/frontend 均为 healthy 后再访问
docker compose down    # 停止（postgres-data 与 commercepilot-data 卷保留）
```

启动顺序由健康检查门禁：`postgres`（`pg_isready`）→ `backend`
（`depends_on: service_healthy`，注入 `DATABASE_URL` 指向
`postgres:5432`）→ `frontend`（等 backend 健康）。业务数据全部落
PostgreSQL 命名卷 `commercepilot-postgres-data`；`/data` 卷只承载
LangGraph checkpoint、备份与日志等文件型数据。

```mermaid
flowchart LR
    U["浏览器<br/>运营端 / 管理后台"] --> FE["frontend<br/>Nginx 静态 + /api 反代<br/>:4173"]
    FE --> BE["backend<br/>FastAPI + Agent 运行时<br/>:8000"]
    BE -->|"DATABASE_URL<br/>psycopg_pool 连接池"| PG[("PostgreSQL 16 + pgvector<br/>postgres:5432<br/>卷 postgres-data")]
    BE --> DATA[("/data 卷<br/>checkpoint / 备份 / 日志")]
    BE -.->|"可选"| RD[("Redis<br/>Arq 队列/缓存")]
    BE -.-> EXT["真实数据源<br/>联盟 API / 公开源 / 连接器"]
```

### 手动分步启动（参考）

日常启动也可用统一入口 `deploy/start.sh`（全栈一起启动、就绪门禁，
见第 9 节）；以下为手动分步启动的参考。后端默认由 uvicorn 监听，
**生产环境只绑定本机回环，由反向代理对外**。手动启动前须先备好
PostgreSQL 并导出 `DATABASE_URL`（未设时回退 SQLite 兜底，仅限
本地开发）：

```bash
export DATABASE_URL='postgresql://commercepilot:<强密码>@127.0.0.1:5432/commercepilot'
export CP_PROFILE=production
cd backend
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

反向代理推荐 **Caddy**（自动 HTTPS，配置最简）。Caddyfile 示例：

```caddyfile
ops.example.com {
    encode gzip
    handle /api/* {
        reverse_proxy 127.0.0.1:8000 {
            flush_interval -1   # SSE 不缓冲
        }
    }
    handle {
        root * /srv/commercepilot/frontend/dist
        try_files {path} /index.html
        file_server
    }
}
```

- 对外只开 443（Caddy 自动申请/续期证书），后端 8000 不直接暴露公网；
- 代理转发保留 `X-Request-ID`（后端生成并回写）；
- 前端与 API 同域部署时无需跨域；异域时按第 3 节配 CORS 白名单；
- **可选边缘鉴权 Authelia**：在 Caddy 前加 Authelia 做统一登录门户
  （双因素/SSO），应用内 fastapi-users 登录作为第二层；单商家自用
  可只用应用内登录，公网暴露时建议启用 Authelia。Authelia 与
  Caddy 集成：`forward_auth` 指令指向 Authelia 服务，部署细节见
  Authelia 官方文档的 Caddy 集成页。

## 2. 首次启动：初始管理员

无用户时，后端按 env 引导创建初始管理员（只创建一次）：

```bash
export ADMIN_USERNAME=admin
export ADMIN_PASSWORD='改成强密码（至少 8 位，建议 16 位以上）'
```

登录后可在「用户管理」创建 operator 账号。认证借 fastapi-users：
密码 argon2 哈希、JWT 经 httponly cookie 下发、服务端会话记录支持
登出即失效。登录响应含 `role` 与 `frontends` 字段，前端据此做
路由守卫（operator 仅运营端，admin 双端）。

### 接口权限矩阵（运营端 / 管理后台）

| 接口组 | 路径示例 | operator | admin |
|---|---|---|---|
| 选品 | `/api/selection/*` | ✅ | ✅ |
| 物料/上架 | `/api/listing/*`、`/api/pipeline/*` | ✅ | ✅ |
| 客服 | `/api/support/*`（分诊/审批/导入工单/确认发送） | ✅ | ✅ |
| 热点品牌 | `/api/hotspots`、`/api/brands/*`、`/api/dashboard/*` | ✅ | ✅ |
| 分析 | `/api/analysis/*`、`/api/team/*` | ✅ | ✅ |
| 复盘 | `/api/reports/*`、`/api/review/*`、`/api/sales/*`、`/api/watchlist/*`、`/api/cases/*`、评估报告查看 `/api/eval/report|trends|ab` | ✅ | ✅ |
| 知识库查看 | `/api/knowledge/search`、`/api/knowledge/playbooks` | ✅ | ✅ |
| 数据源配置 | `/api/sources`、`/api/sources/import|refresh` | ❌ 403 | ✅ |
| 连接器配置 | `/api/connectors/*`（回调/签名审批链接除外，自带验签） | ❌ 403 | ✅ |
| 商家成本配置 | `/api/merchant*`（端点预留） | ❌ 403 | ✅ |
| LLM 配置/成本 | `/api/llm/*` | ❌ 403 | ✅ |
| 知识库导入 | `/api/knowledge/import` | ❌ 403 | ✅ |
| 自动化开关/触发 | `/api/automation/run/*`、提案决策 `decide` | ❌ 403 | ✅ |
| 评估门禁 | `/api/eval/run|release-check`、候选审核、`/api/skills/*/eval` | ❌ 403 | ✅ |
| 用户管理 | `/api/auth/users` | ❌ 403 | ✅ |
| 审计查询 | `/api/audit/*` | ❌ 403 | ✅ |
| 备份/调度 | `/api/admin/*` | ❌ 403 | ✅ |
| 健康检查 | `/api/health` | 公开 | 公开 |

## 3. 环境变量清单（底座相关）

| 变量 | 默认 | 说明 |
|---|---|---|
| `DATABASE_URL` | （compose 内自动拼装） | PostgreSQL 连接串（约定口径）：`postgresql://user:pass@host:5432/db`；未设时回退 SQLite 兜底（仅本地开发），生产/CI 必设 |
| `CP_PROFILE` | production（compose）/ development（本地） | 运行口径：`production` 生产（演示种子默认关）/ `development` 本地开发 / `test` CI |
| `CP_DB_POOL_MIN` / `CP_DB_POOL_MAX` / `CP_DB_POOL_TIMEOUT_S` | 2 / 10 / 30 | psycopg_pool 连接池参数（见第 7 节连接池口径） |
| `POSTGRES_DB` / `POSTGRES_USER` / `POSTGRES_PASSWORD` | commercepilot / commercepilot / （生产必设强密码） | compose `postgres` 服务初始化参数；`DATABASE_URL` 按同一组变量拼装 |
| `POSTGRES_PORT` | 5432 | PG 宿主机映射端口（仅绑 127.0.0.1） |
| `POSTGRES_MAX_CONNECTIONS` / `POSTGRES_SHARED_BUFFERS` / `POSTGRES_EFFECTIVE_CACHE_SIZE` | 100 / 256MB / 1GB | PG 服务端调优（见第 7 节扩容口径） |
| `ADMIN_USERNAME` / `ADMIN_PASSWORD` | admin / （无） | 初始管理员引导 |
| `AUTH_ENABLED` | 1 | 设 0 关闭鉴权（**仅本地开发，生产禁止**） |
| `SESSION_TTL_HOURS` | 168 | 登录会话有效期（小时） |
| `SESSION_COOKIE_SECURE` | 0 | HTTPS 部署设 1，Cookie 仅经 TLS 发送 |
| `CORS_ALLOW_ORIGINS` | localhost:5173 两源 | 逗号分隔白名单，生产设自有域名 |
| `BACKUP_KEEP` | 7 | 备份保留份数 |
| `BACKUP_INTERVAL_H` | 24 | 定时备份间隔（小时） |
| `BACKUP_ENABLED` | 1 | 设 0 关闭定时备份 |
| `COMMERCEPILOT_BACKUP_DIR` | backend/data/backups（compose 内 /data/backups） | 备份目录（PG 模式存 pg_dump 文件） |
| `LOG_DIR` | backend/data/logs | 日志目录（JSON 轮转，5MB×5） |
| `LOG_LEVEL` | INFO | 日志级别 |
| `FOUNDATION_ENABLED` | 1 | 设 0 关闭 APScheduler 调度（心跳/备份/自动化） |
| `JWT_SECRET` | 自动生成持久化 | JWT 签名密钥，生产建议 env 注入（≥32 字节随机） |
| `REDIS_URL` | （无） | 配置后启用 Arq 持久化队列 + Redis 缓存/限流；不配走 DB 兜底队列 |

## 4. 备份与恢复

企业级口径：**PostgreSQL 备份用 `pg_dump`（custom 格式 `-Fc`），
恢复用 `pg_restore`**；应用层定时/手动备份接口保留同一入口，PG
模式下产物为 pg_dump 文件。SQLite 时代的在线快照恢复脚本
（`restore_backup.py`）仅用于兜底库与迁移前副本。

- 定时备份：守护线程每 24 小时自动备份（`scheduled`），保留最近 7 份
  （`BACKUP_KEEP`/`BACKUP_INTERVAL_H`/`BACKUP_ENABLED` 见第 3 节）；
- 手动备份：`POST /api/admin/backups`（admin），清单 `GET /api/admin/backups`；
- 恢复（接口）：`POST /api/admin/backups/restore {"filename": "..."}`；
- 备份（命令行，compose 部署推荐）：

```bash
# 在 postgres 容器内 pg_dump（-Fc 自带压缩与并行恢复能力），产物落宿主机
docker compose exec -T postgres pg_dump -U commercepilot -d commercepilot -Fc \
  > backups/commercepilot-$(date +%Y%m%d-%H%M%S).dump
# 宿主机直连（需本机装 postgresql-client 16）：
pg_dump "$DATABASE_URL" -Fc -f backups/commercepilot-$(date +%Y%m%d-%H%M%S).dump
```

- 恢复（命令行，停机窗口内执行）：

```bash
# 1) 先留存当前库（恢复前保险）
docker compose exec -T postgres pg_dump -U commercepilot -d commercepilot -Fc \
  > backups/pre-restore-$(date +%Y%m%d-%H%M%S).dump
# 2) 停后端（保留 postgres 运行），恢复后 schema 迁移在后端启动时幂等重跑
docker compose stop backend
docker compose exec -T postgres pg_restore -U commercepilot -d commercepilot \
  --clean --if-exists < backups/commercepilot-YYYYMMDD-HHMMSS.dump
docker compose start backend   # 等 /api/health/ready 全过再放行流量
```

- SQLite 兜底库恢复（仅本地开发/迁移前副本）：

```bash
cd backend
python scripts/restore_backup.py --list
python scripts/restore_backup.py --restore commercepilot-20261213-120000-manual.db
```

恢复前系统自动留存当前库副本（`pre_restore` 备份），恢复后 schema
迁移自动重跑。建议每月做一次恢复演练：备份 → 改一条数据 → 恢复 →
校验数据回到备份时刻（自动化测试 `test_backup_restore_drill` 已覆盖
该流程；PG 口径演练同流程，产物换 pg_dump 文件）。

异地备份：将备份目录同步到对象存储/另一台机器（rsync/云盘），
单机备份防不了磁盘损坏。需要更细的恢复点（分钟级）时再开启 PG
WAL 归档做 PITR（`archive_mode=on` + 归档目录异地同步），单商家
自用默认每日 pg_dump + 恢复演练已够。

## 5. 审计与日志

- 审计日志（`audit_log` 表）：登录成功/失败、登出、审批、导入、
  自动化触发、备份恢复、用户管理全记录，含 actor/IP/request_id；
  admin 在 `GET /api/audit/logs?action=&actor=` 查询；
- 应用日志：JSON 结构化，`backend/data/logs/app.log` 轮转；
  每请求有 `X-Request-ID` 响应头，可用 request_id 串联日志与审计；
- 调度心跳：`GET /api/admin/scheduler` 看最近心跳与上次备份时间，
  健康检查 `/api/health` 的 `foundation` 段含心跳与备份计数。

## 6. 任务与调度

- 长任务队列：配置 `REDIS_URL` 后走 **Arq+Redis** 持久化队列
  （worker 随应用进程以守护线程运行；Redis 同时做任务结果缓存与
  登录限流计数）。Redis 部署：`docker run -d --name cp-redis
  -p 127.0.0.1:6379:6379 redis:7-alpine redis-server --appendonly yes`，
  并设 `REDIS_URL=redis://127.0.0.1:6379/0`。未配置时自动回落
  DB 持久化的进程内队列，接口不变。
- 定时任务：**APScheduler + SQLAlchemyJobStore** 落库调度（心跳、
  每日备份、自动化任务），jobstore 随主存储走（PG 模式下经
  `DATABASE_URL` 落 PostgreSQL，SQLite 兜底时落本地文件），重启后
  计划不丢；`GET /api/admin/scheduler` 可查每个 job 的 next_run_time。
- 任务恢复语义：进程重启后运行中任务标记 `interrupted`（明示可
  重跑）；Arq 模式下 Redis 中排队任务重启后仍会被 worker 执行，
  不标记。已完成任务结果落库保留，重启后仍可查询。

## 7. 企业级数据面：PostgreSQL 主存储

### 7.1 口径与架构

- **主存储 PostgreSQL 16 + pgvector**：compose 服务 `postgres`
  使用 `pgvector/pgvector:pg16` 镜像（官方 PG16 + pgvector 扩展
  预装），命名卷 `commercepilot-postgres-data` 持久化，健康检查
  `pg_isready`；backend `depends_on: service_healthy` 后才启动。
- **连接约定**：后端读 `DATABASE_URL`
  （`postgresql://user:pass@postgres:5432/commercepilot`）走
  psycopg3 + psycopg_pool 连接池；`db.conn()` 业务接口不变，方言
  差异（`?`→`%s`、AUTOINCREMENT、INSERT OR REPLACE、PRAGMA 等）
  在适配层翻译。schema 初始化幂等（启动时建表+增量迁移+索引）。
- **pgvector**：知识库 embedding 落 pgvector 向量列+索引；扩展
  不可用时诚实降级（文档明示的回退路），不伪装向量检索已生效。
- **SQLite 定位**：仅本地快速开发兜底——`DATABASE_URL` 未设时
  后端回退 `COMMERCEPILOT_DB_PATH` 的 SQLite 文件（本地
  `run-local.sh` 默认路径，见 [local-run.md](local-run.md)）。
  生产、CI、私有化交付一律设 `DATABASE_URL` 走 PG；快拉缓存
  （数据源拉取结果带时间戳落 PG 缓存表）同样在 PG 内。
- **快拉预算**：核心读端点 P95 ≤200ms（本机口径）、选品首屏
  ≤1s；连接池、列表分页+字段瘦身、按端点访问模式建索引、外部
  拉取并行+单源超时降级共同保障（实测入集成汇报）。

### 7.2 连接池参数

| 参数 | 默认 | 口径 |
|---|---|---|
| `CP_DB_POOL_MIN` | 2 | 池最小连接（常驻，避免冷启动建连抖动） |
| `CP_DB_POOL_MAX` | 10 | 池最大连接（单 backend 实例上限） |
| `CP_DB_POOL_TIMEOUT_S` | 30 | 取连接等待超时（秒），超时明示失败不无限等 |
| `POSTGRES_MAX_CONNECTIONS` | 100 | PG 服务端上限；须 ≥ 实例数 × `CP_DB_POOL_MAX` + 运维预留（pg_dump/psql/迁移各占连接） |
| `POSTGRES_SHARED_BUFFERS` | 256MB | PG 共享缓冲；经验值约为可用内存的 25%，按机器内存调 |
| `POSTGRES_EFFECTIVE_CACHE_SIZE` | 1GB | 优化器缓存估算；经验值约为可用内存的 50–75% |

单商家自用单实例：池 2/10 + PG `max_connections=100` 足够，
瓶颈先出现在外部数据源延迟而非连接数。`DATABASE_URL` 可带
libpq 查询参数（如 `?connect_timeout=5&application_name=commercepilot`）
做细粒度控制；密码只走 env，不进代码与日志。

### 7.3 SQLite → PostgreSQL 迁移步骤

存量 SQLite 数据迁到 PG 用仓库脚本
`backend/scripts/migrate_sqlite_to_postgres.py`（内省全部用户表、
生成 PG DDL、按外键顺序分批拷贝、逐表行数校验出 JSON 报告）：

```bash
# 0) 停写源库：停后端（或用备份副本作源），保留 SQLite 原文件可回退
docker compose stop backend        # 或 scripts/run-local.sh stop
# 1) 起 PG（compose 只起 postgres 服务即可）
docker compose up -d postgres      # 等 pg_isready 健康
# 2) 先 dry-run 看迁移计划与 DDL（不连目标库）
cd backend
python scripts/migrate_sqlite_to_postgres.py --dry-run --report plan.json
# 3) 实迁（--pg-dsn 也可经 env PG_DSN / DATABASE_URL 传入）
python scripts/migrate_sqlite_to_postgres.py \
  --sqlite data/commercepilot.db \
  --pg-dsn "postgresql://commercepilot:<强密码>@127.0.0.1:5432/commercepilot" \
  --report migration-report.json
# 报告 all_match=true 才算过：逐表行数一致；目标表已存在时默认拒绝覆盖，
# 确认重迁加 --replace（先 DROP 再重建）
# 4) 切流量：.env 设 DATABASE_URL 指向该 PG、CP_PROFILE=production，启动后端
docker compose up -d backend       # 或 CP_USE_PG=1 scripts/run-local.sh
curl -s http://127.0.0.1:8000/api/health/ready   # 五分项全过再放行
# 5) 回退预案：切回 SQLite 只需摘掉 DATABASE_URL 重启（源文件未动）；
#    确认 PG 稳定后把 SQLite 文件归档留存，不直接删除
```

迁移窗口内源库停写，单商家数据量级分钟内完成；迁移后 LangGraph
checkpoint 文件（`checkpoints.db`）不随业务库迁移，历史运行
checkpoint 保留在 `/data` 卷继续可查。

### 7.4 扩容说明

按单商家自用规模分三档，逐档启用、不要一步到位：

1. **垂直扩容（默认档）**：调 PG `shared_buffers`/
   `effective_cache_size` 与连接池（7.2 表），backend 单实例；
   热点/选品等读路径靠 PG 缓存表+索引满足 P95 预算。
2. **backend 多实例**：后端无状态化（会话与任务状态在 PG/Redis），
   可横向加实例经 Caddy 负载；总连接数 = 实例数 ×
   `CP_DB_POOL_MAX`，同步上调 `POSTGRES_MAX_CONNECTIONS` 并预留
   运维连接；连接数逼近上限时在 PG 前加 PgBouncer（transaction
   模式）收敛连接，池参数改为对 PgBouncer 计数。
3. **PG 高可用**：单机 PG + 每日 pg_dump 异地同步为自用默认；
   需要分钟级 RPO 时开 WAL 归档 PITR；需要故障自动切换时再上
   流复制只读副本（读路径可分流报表/复盘查询），本仓库不预置
   集群编排，避免自用场景过度运维。

存储增长主要来自证据/轨迹/缓存表：靠 TTL 清理（缓存表过期行）、
日志轮转与备份保留份数（`BACKUP_KEEP`）控制；pgvector 索引随
知识库规模线性增长，单商家量级无需分片。

## 8. Muse 临时桥接（无真实 LLM key 时的过渡）

所有者本人可临时把自己的 Muse 个人 Agent 作为模型后端：
后端设 `MUSE_BRIDGE=1`（可选 `MUSE_BRIDGE_OWNER` 指定所有者账号，
缺省 `ADMIN_USERNAME`），LLM 调用经本地文件队列
（`backend/data/muse_bridge/`）异步交给 Muse 侧定时工作者作答
（每分钟巡检，通常 1-3 分钟/次），成本记 0，界面明示
「Muse 临时桥接（异步）」。

**所有者边界（强制）**：桥接仅限所有者本人触发——非所有者账号
（如 operator）调用会被守卫拒绝并提示配置 DeepSeek/百炼等 API key，
请求不入队；共享/多租户部署设 `COMMERCEPILOT_MULTI_TENANT=1` 后
桥接一律禁用。每次请求记录操作者留痕（done/ 归档）。
配置真实 API key（DeepSeek/百炼/OpenAI）后桥接自动让位为 fallback，
生产环境应使用真实 key 获得实时响应。

## 9. 统一启动与就绪门禁

启动时全栈一起启动：后端完全就绪前不给前端页面，不存在「只起了
前端」的半启动状态。

### 就绪语义

`GET /api/health` 是存活探针（进程活着即 ok）；`GET /api/health/ready`
是就绪探针，逐项检查并返回中文状态名与 ok 布尔，全部通过才
`ready=true`（HTTP 200），任一项失败 HTTP 503：

| 分项 | 口径 |
|---|---|
| 数据库连通 | PG 模式：连接池可取连接并执行查询（`SELECT 1`）；SQLite 兜底时：数据库文件可只读连接并执行查询 |
| 数据迁移与默认配置 | 必需表与增量迁移列齐备、种子剧本已播种（只读直查，不触发自动建表，能反映迁移未完成） |
| 后台调度 | APScheduler 运行且心跳新鲜（按配置停用时视为就绪） |
| 任务队列 | 队列可用（Arq 模式另查 Redis） |
| 关键配置 | 启用中的管理员账号、登录密钥可用、前端页面文件齐备（LLM key 不阻塞就绪，规则模式是合法形态） |

迁移与默认播种在后端 startup 内完成、uvicorn 对外服务前执行完毕；
就绪探针实时复查真实状态，运行中 DB 被损坏/播种丢失也会如实翻为
未就绪。失败分项记后端日志（`commercepilot.health`，状态变化时
记录），管理侧经本端点分项与日志排查；响应体不含异常原文、路径
与密钥，未登录探活可达（占位页轮询依赖）。

### 未就绪时用户看到什么

Caddy 门禁双保险：`reverse_proxy` 主动健康检查
（`health_uri=/api/health/ready`，2 秒间隔）+ ready 标记文件
（`deploy/ready-watcher.sh` 每 2 秒探活维护）。未就绪时所有页面
请求只返回 `deploy/placeholder.html`「系统启动中」占位页（友好
文案、每 3 秒探活、就绪后自动进入应用，零异常原文/状态码/技术
细节）；API 请求返回友好中文提示。后端运行中崩溃时站点在探活
周期内回到占位页，不继续 serve 旧应用页面。

### 统一启动

本地形态（开发/自用单机）：

```bash
deploy/start.sh start          # 后端→等就绪→探活守护→Caddy，一条命令起全栈
deploy/start.sh status         # 就绪分项 + 站点状态
deploy/start.sh stop           # 停止全栈
deploy/start.sh start --build  # 先构建前端再启动
```

后端未就绪时 `start` 以非零退出、打印失败分项与后端日志尾部，
且不起前端。端口等可用 `CP_BACKEND_PORT`/`CP_CADDY_PORT`/
`CP_READY_TIMEOUT` 覆盖。未设 `ADMIN_PASSWORD` 时本地形态使用
开发默认管理员并打印警告（仅限本地）。

systemd 形态（试用/常驻）：四单元依赖链
`tunnel → frontend → (backend + ready-watcher)`，frontend 单元
`Requires+After` backend 与探活守护，且 `ExecStartPre` 执行
`deploy/wait-ready.sh` 等就绪探针通过后才启动 Caddy（超时则单元
失败并按 Restart 策略重试）。一条命令统一启动：

```bash
deploy/start.sh start --systemd   # 等价 systemctl start commercepilot-tunnel.service + 等就绪验证
deploy/start.sh status --systemd
deploy/start.sh stop --systemd
```

单元文件在 `deploy/commercepilot-*.service`（backend /
ready-watcher / frontend / tunnel）。不用 `BindsTo` 绑死前端：
后端崩溃时 Caddy 保持运行 serve 占位页，用户看到「系统启动中」
而非连接拒绝；就绪恢复后自动切回应用。

## 10. 安全清单（上线前逐项确认）

- [ ] `ADMIN_PASSWORD` 为强密码，默认 admin 密码已通过改密接口更换
- [ ] `JWT_SECRET` 已 env 注入（不依赖自动生成文件）
- [ ] `SESSION_COOKIE_SECURE=1`（HTTPS）
- [ ] `CORS_ALLOW_ORIGINS` 只含自有域名
- [ ] 后端只绑定 127.0.0.1，公网只走 Caddy 443；公网暴露时考虑 Authelia
- [ ] `AUTH_ENABLED` 未设 0
- [ ] Redis 只绑定 127.0.0.1（或设密码），未裸奔公网
- [ ] `POSTGRES_PASSWORD` 为强密码（非 compose 缺省值），`DATABASE_URL` 只走 env 未进代码/日志
- [ ] PostgreSQL 只绑 127.0.0.1 或内网（compose 默认回环映射），未裸奔公网
- [ ] `CP_PROFILE=production`（演示种子默认关），生产未开 `CP_SEED_DEMO=1`
- [ ] 备份目录已异地同步，pg_dump 恢复演练做过一次
- [ ] 连接器 webhook 密钥只走 env，未进代码与日志

### 备份恢复演练（2026-12-23 实测）

脚本 `scripts/backup_restore_drill.py`：pg_dump 业务 schema →
恢复到独立演练库（先装 vector 扩展，业务表含 public.vector 列）
→ 校验表清单与关键表行数 → 删除演练库；不触碰试用库数据、
不打印连接串。试用 PG（15433）实测：dump 45,092,436 字节、
备份 11.38s、恢复+校验 RTO 45.16s、175 表一致，关键行数
users 3 / real_store_tasks 0 / decision_records 6 /
merchant_memories 203 恢复前后一致，演练库已删除。
