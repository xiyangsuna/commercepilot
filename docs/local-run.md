# CommercePilot 本地运行指南（Mac 一键启动）

在自己 Mac 上跑完整全栈：单端口 8790 托管前端+API，数据全在本机，
没有隧道延迟。桌面启动包（双击 `启动CommercePilot.command` /
`停止CommercePilot.command`）与命令行 `scripts/run-local.sh`
行为一致：同一端口、同一份 `backend/.env`、同样的首次密码生成。

数据面两种口径（8790 单端口不变）：**默认 SQLite 快速路径**
（零前置、二次启动最快，本地开发兜底）；**PostgreSQL 模式**
（企业级主存储，与生产/CI 同口径，`CP_USE_PG=1` 启用，见下
「PostgreSQL 模式」）。日常自用想与企业级部署完全一致时切 PG。

## 快速开始（5 分钟）

前置：macOS（Apple Silicon 优先），需要 Python 3.11+ 与 Node 20+。
没装的话先装 Homebrew（https://brew.sh），然后：

```bash
brew install python@3.12 node@20
```

克隆并启动：

```bash
git clone https://github.com/xiyangsuna/commercepilot.git
cd commercepilot
scripts/run-local.sh
```

首次运行脚本会自动：检查环境 → 创建 `.venv` 装后端依赖 → 构建
前端 → 引导你设置所有者账号密码（写入 `backend/.env`，权限 600，
不进仓库）→ 启动后端 → 等就绪探针全过 → 打开浏览器。

打开后：

- 运营端：http://127.0.0.1:8790/
- 管理后台：http://127.0.0.1:8790/admin.html
- 局域网访问：http://<本机局域网IP>:8790/（服务监听 0.0.0.0，
  手机连同一 Wi-Fi 也可打开；只想本机访问时用
  `CP_LOCAL_HOST=127.0.0.1 scripts/run-local.sh` 启动）

登录：所有者账号是你首次设置时填的用户名/密码（默认用户名
`owner`）；管理员账号 `admin` 的密码在 `backend/.env` 的
`ADMIN_PASSWORD`。日常用所有者账号即可（含用户管理权限）。

停止与状态：

```bash
scripts/run-local.sh stop     # 停止
scripts/run-local.sh status   # 查看状态与就绪探针
scripts/run-local.sh --no-open  # 启动但不自动开浏览器
```

二次启动会跳过依赖安装与前端构建（增量判定），几秒到可打开页面。

## PostgreSQL 模式（企业级主存储，`CP_USE_PG=1`）

与生产/CI 同一数据面：PostgreSQL 16 + pgvector，后端经
`DATABASE_URL` 连接池访问。8790 单端口、账号与启动流程不变，
只是数据落点从 SQLite 文件换成 PG。脚本在 `CP_USE_PG=1` 时会
先校验 `DATABASE_URL` 连通性（端口+实连+pgvector 扩展在场与否），
校验不过会打印备法指引并停下，不会带病启动。PG 二选一备好：

### 方式 A：Docker 容器 PG（推荐，自带 pgvector）

需 Docker Desktop。用仓库 compose 只起 `postgres` 服务
（`pgvector/pgvector:pg16`，数据卷 `commercepilot-postgres-data`）：

```bash
cp .env.example .env   # 填 POSTGRES_PASSWORD=<自设强密码>（根目录 .env，compose 读）
docker compose up -d postgres
docker compose ps      # postgres healthy 后继续
```

或不用 compose、单容器（效果等价）：

```bash
docker run -d --name commercepilot-pg \
  -e POSTGRES_DB=commercepilot -e POSTGRES_USER=commercepilot \
  -e POSTGRES_PASSWORD=<自设强密码> \
  -p 127.0.0.1:5432:5432 \
  -v commercepilot-pgdata:/var/lib/postgresql/data \
  pgvector/pgvector:pg16
```

### 方式 B：本地 brew PostgreSQL 16

不用 Docker 时装 Homebrew 版（pgvector 需另装公式）：

```bash
brew install postgresql@16 pgvector
brew services start postgresql@16
createdb commercepilot
# 可选预启用向量扩展（后端启动时也会幂等尝试启用，无扩展时诚实降级）：
psql commercepilot -c "CREATE EXTENSION IF NOT EXISTS vector;"
```

brew 版默认信任本机用户连接；`DATABASE_URL` 里的用户用你的
macOS 用户名、密码可空（`postgresql://<mac用户名>@127.0.0.1:5432/commercepilot`），
或 `createuser` 建专用用户后设密码，与方式 A 同格式。

### 切到 PG 启动

在 `backend/.env` 写入连接串（密码与上面一致），然后带
`CP_USE_PG=1` 启动（也可在启动命令前临时传 `DATABASE_URL`）：

```bash
# backend/.env 追加一行：
DATABASE_URL=postgresql://commercepilot:<密码>@127.0.0.1:5432/commercepilot

CP_USE_PG=1 scripts/run-local.sh
scripts/run-local.sh status   # 会显示「数据面：PostgreSQL」
```

首次 PG 启动后端自动建表+播种默认配置（商家成本/watchlist 等
「默认·待确认」照常）。已有 SQLite 数据想带过去：停服后跑迁移
脚本（逐表行数校验），步骤见
[enterprise-deploy.md](enterprise-deploy.md) 第 7.3 节；不迁移
则 PG 从空库开始，SQLite 文件原样保留。回 SQLite：注释掉
`backend/.env` 的 `DATABASE_URL` 行后普通启动即可（脚本检测到
`DATABASE_URL` 存在会自动按 PG 模式校验）。

连接池默认 min 2 / max 10（`CP_DB_POOL_MIN/MAX` 可调），本地
单实例无需改。PG 数据备份：`pg_dump "$DATABASE_URL" -Fc`，
见部署文档第 4 节。

## 模型连接三选一

不配任何模型也能完整运行（规则模式，见 ③）；配了模型后分析
质量更高。配置都写在 `backend/.env`，改完重启生效。

### ① Muse 桥接源头（所有者本人可选）

把所有者本人的 Muse 个人 Agent 当模型后端（经桥接源头服务
OpenAI 兼容接口）。在 `backend/.env` 填：

```bash
MUSE_BRIDGE=1
MUSE_BRIDGE_BASE_URL=https://<源头隧道地址>   # 缺 /v1 后缀会自动补齐
MUSE_BRIDGE_SOURCE_TOKEN=<源头 token>        # 源头 .env 生成，勿外传
```

- `MUSE_BRIDGE_BASE_URL` 与 `MUSE_BRIDGE_SOURCE_URL` 互为别名
  （BASE_URL 优先）；本机源头默认 `http://127.0.0.1:8791/v1`。
- 隧道地址约每小时轮换一次：失效时管理后台「模型供应商」与
  `/api/llm/status` 会明示「桥接源头不可达，已回退规则模式」，
  分析自动降级规则执行器并在运行记录里标注降级原因，不会卡死
  或伪装 LLM 在跑。更新地址后重启即恢复。
- 仅限所有者账号触发；其他账号会被守卫拒绝并提示自备密钥。
  详见 [muse-bridge-source.md](muse-bridge-source.md)。

### ② DeepSeek / 百炼 key（推荐本地长期用）

```bash
DEEPSEEK_API_KEY=sk-...        # 或 DASHSCOPE_API_KEY=sk-...
```

填一组即通，实时 LLM 推理，不依赖隧道。两家都填时按优先级
自动 fallback。其他平台（OpenAI/Kimi/GLM/Ollama 等 26 家预设）
见 [model-providers.md](model-providers.md)，也可在管理后台
「模型供应商」页配置。

### ③ 无 key 规则兜底（默认）

什么都不填：确定性规则执行器完整运行五大闭环（选品评分/利润
测算/热点/客服分流/复盘），界面明示「规则模式」。降级范围：
深度分析的 LLM 规划与叙事结论不可用（规则规划照常取证出带
证据链结论）、上架物料 LLM 成稿不可用（明示需配置 LLM，
不模板冒充）。数值结论（利润/评分/置信度）两种模式一致，
永远由确定性代码计算。

真实价格/销量需要三家联盟 API key（淘宝联盟/京东联盟/多多
进宝，个人实名免费注册），填法见 `.env.example`；未填时选品
结论会诚实标注带价样本不足并拒绝出 go 结论。

## 性能预算与实测

预算（本地直连口径）：

| 指标 | 预算 | 实测（模拟本地，2026-12-14） |
|---|---|---|
| 二次启动到可打开页面 | <10s | 4.8s |
| 冷启动（新数据目录，依赖已装） | — | 10s |
| 首次（含前端构建） | — | 37s（另加首次装依赖时间） |
| 今日运营首屏数据 P95 | ≤1s | 108ms |
| 选品首屏候选数据 P95 | ≤1s | 93ms |
| 热点列表 P95 | ≤1s | 36ms |
| 页面外壳（登录态含首屏注入） | — | ~280ms |
| 选品「查竞品」首次真拉源 | 源站决定 | ~18s（同会话复查 0.1s，重启后约 6s） |
| 深度分析单轮取证 | 源站决定 | ~18s（规则模式全程 55s，36 条证据） |

实测环境说明：数字来自模拟本地实测（共享 CPU 的云主机约
1.5 vCPU + 真实公网数据源，证据
`backend/evidence/local-run-2026-12-14/measurements.json`）；
Apple Silicon Mac 本地 CPU 更强，页面与接口延迟预期更低。
「查竞品」首次查询的长尾来自真实源站响应（本地计算占比小），
骨架屏带取消/重试兜底不会无限转圈；关注词在启动预热中预拉
进缓存（`CP_WARMUP=1`），常用词首查直接命中缓存。

本地速度保障机制：默认 SQLite WAL 并发模式（PG 模式下换连接池
+ PG 缓存表+索引，快拉预算核心读 P95 ≤200ms 本机口径）、启动
预热（热点/关注词排名/选品候选池）、首屏 bootstrap 注入
（登录态零额外请求）、构建产物 immutable 强缓存、后端单端口
同源托管（无跨域/代理跳数）。数据默认播种商家成本/关注词/
客服政策并标注「默认·待确认」，在管理后台改成你的真实参数即可。

## Docker 备选路径

不想装 Python/Node 时可用 Docker（需 Docker Desktop）：

```bash
cp .env.example .env   # 至少填 ADMIN_PASSWORD / JWT_SECRET / OWNER_PASSWORD / POSTGRES_PASSWORD
docker compose up -d --build
# 全栈：postgres（pgvector/pgvector:pg16）→ backend → frontend，健康检查门禁启动
# 前端 http://localhost:4173 ，后端健康 http://localhost:8000/api/health
docker compose down    # 停止（postgres-data 与 commercepilot-data 卷保留）
```

| 对比 | scripts/run-local.sh | Docker |
|---|---|---|
| 前置 | Python 3.11+、Node 20+（PG 模式另需 Docker 或 brew PG） | Docker Desktop |
| 端口 | 单端口 8790 | 前端 4173 + 后端 8000 + PG 5432（仅回环） |
| 二次启动 | ~5s（增量跳过） | 容器已构建时秒级，镜像重建较慢 |
| 数据位置 | SQLite：`backend/data/`；PG 模式：本机 PG（容器卷或 brew 数据目录） | Docker 卷 `commercepilot-postgres-data`（业务数据）+ `commercepilot-data`（checkpoint/备份） |
| 数据面口径 | 默认 SQLite 快速路径，`CP_USE_PG=1` 切 PG | 恒 PostgreSQL（`CP_PROFILE=production`，演示种子默认关） |
| 适用 | 自己 Mac 日常使用（推荐） | 干净环境试用/私有化交付 |

## 数据与文件位置

- 配置：`backend/.env`（账号/模型/开关/`DATABASE_URL`；勿提交
  仓库，已被 .gitignore 覆盖）
- 数据库：默认 `backend/data/commercepilot.db`（SQLite WAL）；
  PG 模式下在 PostgreSQL 内（容器卷 `commercepilot-postgres-data`
  或 brew 数据目录），`DATABASE_URL` 指向它
- 分析 checkpoint：`backend/data/checkpoints.db`（两种模式都在此）
- 日志：`backend/data/logs/` 与 `backend/data/local-server.log`
- 自动备份：每日一份保留 7 份（`backend/data/backups/`；PG
  模式为 pg_dump 文件）
- 演示数据开关：本地 `CP_PROFILE=development` 默认播种演示
  工单；`backend/.env` 设 `CP_SEED_DEMO=0` 后重启不再播种
  （已有数据不受影响，删库重来见下）

更新代码：`git pull` 后重新运行 `scripts/run-local.sh`，
依赖/前端构建按增量自动补齐。

## 常见问题

**端口 8790 被占用**：脚本会明示。换端口：
`CP_LOCAL_PORT=8791 scripts/run-local.sh`；或先
`lsof -i :8790` 看占用进程。

**提示找不到 Python / Node**：按脚本打印的 brew 命令安装后
重跑；脚本接受 python3.12/3.11/python3（≥3.11）。

**首次构建慢**：首次装依赖+构建前端约几分钟（网络决定），
之后增量跳过。构建失败先看终端报错，多为 Node 版本或网络问题。

**忘了所有者密码**：停服后编辑 `backend/.env` 改
`OWNER_PASSWORD`，再删掉旧 owner 记录让启动重新创建：

```bash
scripts/run-local.sh stop
# SQLite 快速路径：
sqlite3 backend/data/commercepilot.db "DELETE FROM users WHERE role='owner';"
# PG 模式：
psql "$DATABASE_URL" -c "DELETE FROM users WHERE role='owner';"
scripts/run-local.sh   # 按 .env 的 OWNER_PASSWORD 重新创建（PG 模式加 CP_USE_PG=1）
```

**页面显示「系统启动中」**：后端就绪探针未全过，占位页会
自动探活刷新；持续超过 1 分钟看 `backend/data/local-server.log`
与 `scripts/run-local.sh status`。

**分析提示桥接源头不可达**：隧道地址轮换或源头未运行。
更新 `backend/.env` 的 `MUSE_BRIDGE_BASE_URL` 后重启；或改配
DeepSeek/百炼 key（推荐长期方案）。期间分析以规则模式运行
并明示降级，不影响取证与数值结论。

**PG 模式连不上**：脚本会打印校验结果与备法指引。常见三因：
PG 没起（`docker compose ps` 或 `brew services list` 确认）；
`DATABASE_URL` 密码与 PG 不一致；端口被别的 PG 占（改
`POSTGRES_PORT` 并同步连接串端口）。先手动验证：
`psql "$DATABASE_URL" -c "SELECT 1"`（无 psql 时看脚本输出的
`PG: reachable …` 行）。

**想从零重来**：SQLite 路径：停服后删除
`backend/data/commercepilot.db*` 与 `checkpoints.db*`，下次启动
重新建库播种（`backend/.env` 保留则账号不变）。PG 模式：停服
后重建库（`dropdb commercepilot && createdb commercepilot`，
容器版 `docker compose down -v` 会删卷，慎用），再
`CP_USE_PG=1` 启动重新建表播种。

**局域网打不开**：确认启动监听 0.0.0.0（默认即是），Mac
防火墙允许 Python 入站；用 `ipconfig getifaddr en0` 查局域网
IP。只想本机访问则 `CP_LOCAL_HOST=127.0.0.1` 启动。
