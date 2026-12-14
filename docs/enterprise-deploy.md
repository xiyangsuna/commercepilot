# 企业级部署与安全说明（单商家自用）

CommercePilot 企业级底座（enterprise-foundation）：登录权限、审计、
备份恢复、任务持久化、结构化日志。本文是单商家自用部署的操作手册。

## 1. 启动与绑定

日常启动请用统一入口 `deploy/start.sh`（全栈一起启动、就绪门禁，
见第 9 节）；以下为手动分步启动的参考。后端默认由 uvicorn 监听，
**生产环境只绑定本机回环，由反向代理对外**：

```bash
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
| `ADMIN_USERNAME` / `ADMIN_PASSWORD` | admin / （无） | 初始管理员引导 |
| `AUTH_ENABLED` | 1 | 设 0 关闭鉴权（**仅本地开发，生产禁止**） |
| `SESSION_TTL_HOURS` | 168 | 登录会话有效期（小时） |
| `SESSION_COOKIE_SECURE` | 0 | HTTPS 部署设 1，Cookie 仅经 TLS 发送 |
| `CORS_ALLOW_ORIGINS` | localhost:5173 两源 | 逗号分隔白名单，生产设自有域名 |
| `BACKUP_KEEP` | 7 | 备份保留份数 |
| `BACKUP_INTERVAL_H` | 24 | 定时备份间隔（小时） |
| `BACKUP_ENABLED` | 1 | 设 0 关闭定时备份 |
| `COMMERCEPILOT_BACKUP_DIR` | 数据库同目录/backups | 备份目录 |
| `LOG_DIR` | backend/data/logs | 日志目录（JSON 轮转，5MB×5） |
| `LOG_LEVEL` | INFO | 日志级别 |
| `FOUNDATION_ENABLED` | 1 | 设 0 关闭 APScheduler 调度（心跳/备份/自动化） |
| `JWT_SECRET` | 自动生成持久化 | JWT 签名密钥，生产建议 env 注入（≥32 字节随机） |
| `REDIS_URL` | （无） | 配置后启用 Arq 持久化队列 + Redis 缓存/限流；不配走 DB 兜底队列 |

## 4. 备份与恢复

- 定时备份：守护线程每 24 小时自动快照（`scheduled`），保留最近 7 份；
- 手动备份：`POST /api/admin/backups`（admin），清单 `GET /api/admin/backups`；
- 恢复（接口）：`POST /api/admin/backups/restore {"filename": "..."}`；
- 恢复（脚本，停机时推荐）：

```bash
cd backend
python scripts/restore_backup.py --list
python scripts/restore_backup.py --restore commercepilot-20261213-120000-manual.db
```

恢复前系统自动留存当前库副本（`pre_restore` 备份），恢复后 schema
迁移自动重跑。建议每月做一次恢复演练：备份 → 改一条数据 → 恢复 →
校验数据回到备份时刻（自动化测试 `test_backup_restore_drill` 已覆盖
该流程）。

异地备份：将 `backups/` 目录同步到对象存储/另一台机器（rsync/云盘），
单机备份防不了磁盘损坏。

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
  每日备份、自动化任务），重启后计划不丢；`GET /api/admin/scheduler`
  可查每个 job 的 next_run_time。
- 任务恢复语义：进程重启后运行中任务标记 `interrupted`（明示可
  重跑）；Arq 模式下 Redis 中排队任务重启后仍会被 worker 执行，
  不标记。已完成任务结果落库保留，重启后仍可查询。

## 7. 数据库终态与迁移路径

本期 SQLite+每日备份对单商家够用。DB 层已按可迁移设计：业务 SQL
集中在 `backend/app/db.py`，SQLAlchemy 仅用于 fastapi-users 用户表
与 APScheduler jobstore。终态 **Postgres+pgvector** 迁移排 P1：
届时以 Alembic 管理迁移、db.py 函数逐个切换到 SQLAlchemy Core/
asyncpg，向量检索同步从 TF-IDF 切 pgvector。迁移前请先做一次完整
备份并保留 SQLite 副本可回退。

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
| 数据库连通 | 数据库文件可只读连接并执行查询 |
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
- [ ] 备份目录已异地同步，恢复演练做过一次
- [ ] 连接器 webhook 密钥只走 env，未进代码与日志
