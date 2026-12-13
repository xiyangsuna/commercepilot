# CommercePilot 私有化部署手册（FDE 交付）

适用对象：客户侧运维 / 交付工程师。目标是在客户自有服务器上以
docker-compose 一键拉起 CommercePilot（后端 API + 前端控制台），
数据不出客户网络（除客户主动配置的第三方数据源与模型 API）。

## 1. 前置条件

| 项 | 要求 |
|---|---|
| 操作系统 | Linux x86_64 / arm64（Windows/macOS 可用 Docker Desktop 联调） |
| Docker | Docker Engine ≥ 24，Compose v2（`docker compose version` 可查） |
| 资源 | 最低 2 vCPU / 2 GB 内存 / 5 GB 磁盘；推荐 4 vCPU / 4 GB（见 §7） |
| 网络 | 构建期需拉取基础镜像（python:3.12-slim、node:20-alpine、nginx:1.27-alpine）与依赖；运行期出网可选（见 §2 数据出境说明） |
| 端口 | 宿主机 8000（后端 API）、4173（前端）空闲，可用 env 改映射 |

## 2. 环境变量清单

复制 `.env.example` 为 `.env` 后按需填写；**全部留空也能完整运行**
（规则执行器 + 演示数据，界面明示 demo）。compose 已把下列变量透传
到后端容器。

| 变量 | 必填 | 说明 |
|---|---|---|
| `BACKEND_PORT` / `FRONTEND_PORT` | 否 | 宿主机映射端口，默认 8000 / 4173 |
| `OPENAI_API_KEY` | 否 | 填后启用 OpenAI Agents SDK 执行器（工具循环）；不填用确定性 RuleExecutor，数值结论不变（数值始终由 Python 服务层计算） |
| `DEEPSEEK_API_KEY` / `OLLAMA_BASE_URL` | 否 | 引擎模式标记与可选本地模型端点 |
| `SHOPME_API_KEY` | 否 | 国内商品搜索数据源；未填时该源诚实标注 `needs_key` 并回退演示数据。注意：填后搜索词会发往第三方服务（数据出境），客户合规要求高时请勿填 |
| `SORFTIME_KEY`（兼容 `SORFTIME_ACCOUNT_SK`） | 否 | Sorftime MCP 跨境数据；同上，未填标注 `needs_key` |
| `LANGFUSE_PUBLIC_KEY` / `LANGFUSE_SECRET_KEY` / `LANGFUSE_HOST` | 否 | 三者齐备时运行轨迹上报 Langfuse；否则落本地 SQLite trace 存储（同 schema，前端可回放） |
| `ERP_WEBHOOK_SECRET` | 否 | ERP 入站 webhook 共享密钥；配置后校验请求头 `X-ERP-Secret` |
| `ERP_CONCLUSION_WEBHOOK_URL` | 否 | 分析结论出站推送默认目标（ERP/CRM 接收端） |
| `VITE_API_BASE` | 否（构建期） | 留空 = 前端走相对 `/api` 经 Nginx 反代（推荐）；填 `http://host:8000` 则浏览器直连后端 |

数据库路径在容器内固定为 `/data/commercepilot.db` 与
`/data/checkpoints.db`（compose 已设，落在命名卷 `commercepilot-data`）。

## 3. 启动

```bash
cp .env.example .env        # 按需编辑
docker compose up -d --build
docker compose ps           # 两服务应为 healthy
curl http://localhost:8000/api/health
# 期望：{"status":"ok","engine_mode":"rules"|"llm-assisted",...}
```

浏览器打开 `http://<服务器>:4173` 进入控制台。前端容器依赖后端
healthcheck 通过后才启动（`depends_on: service_healthy`）。

无 Docker 的联调环境可用等价命令验证启动路径（与容器内命令一致）：

```bash
cd backend && pip install -r requirements.txt
uvicorn app.main:app --host 0.0.0.0 --port 8000
cd frontend && npm ci && npm run build && npx vite preview --port 4173
```

> 验证记录（2026-12-13）：交付机无 Docker（`docker: command not found`），
> 已用上列等价命令实测——后端 uvicorn 启动后 `/api/health` 返回 ok、
> `/api/dashboard/summary` 200；前端 `npm run build` 成功且 preview 返回
> 200；compose YAML 经解析校验（双服务、healthcheck、depends_on 正确）。
> 容器真跑需在装有 Docker 的机器上执行 `docker compose up` 复核。

## 4. 升级

```bash
git pull                     # 或替换为新交付包
docker compose up -d --build # 重建镜像并滚动替换容器
docker compose ps && curl http://localhost:8000/api/health
```

数据卷 `commercepilot-data` 不随镜像重建丢失；SQLite schema 升级走
`init_db` 的增量迁移（加列不删列），旧库可直接启动。升级前建议先做
§5 备份。回滚：切回旧镜像 tag 后 `docker compose up -d`（数据卷保留）。

## 5. 备份与恢复

```bash
# 备份（停机一致性备份；或用 sqlite3 .backup 在线备份）
docker compose stop backend
docker run --rm -v commercepilot-data:/data -v "$PWD":/backup alpine \
  tar czf /backup/commercepilot-data-$(date +%F).tar.gz -C /data .
docker compose start backend

# 恢复
docker compose stop backend
docker run --rm -v commercepilot-data:/data -v "$PWD":/backup alpine \
  sh -c "rm -rf /data/* && tar xzf /backup/<备份文件> -C /data"
docker compose start backend
```

备份对象仅两个 SQLite 文件（业务库 + LangGraph checkpoint），体积小，
建议纳入客户既有备份体系每日一份、保留 7 天。

## 6. 排障

| 症状 | 排查 |
|---|---|
| `docker compose ps` 后端 unhealthy | `docker compose logs backend`；多为端口占用或镜像构建失败；容器内手动 `python -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8000/api/health').read())"` |
| 前端打开但数据为空/演示模式 | 前端连不上后端：查 `curl localhost:8000/api/health`；跨机访问时确认防火墙放行 4173（Nginx 已反代 /api，无需对浏览器放行 8000） |
| 页面明示 needs_key / demo | 对应数据源未配置密钥，属预期诚实标注；按 §2 填 `.env` 后 `docker compose up -d` 重启生效 |
| 深度分析超时 | LLM 执行器下单次分析可达数分钟；Nginx `proxy_read_timeout` 已设 300s；查后端日志与 Langfuse/trace 定位慢节点 |
| 数据卷权限错误 | 后端以非 root（uid 10001）运行；宿主机手动改过卷内文件属主时 `docker compose down` 后修正属主再启动 |
| ERP webhook 401 | 已配置 `ERP_WEBHOOK_SECRET` 而请求未带 `X-ERP-Secret` 头或密钥不符 |

常用命令：`docker compose logs -f backend`、`docker compose restart backend`、
`docker compose down`（停服保留数据卷）、`docker compose down -v`（连数据卷
一并删除，慎用）。

## 7. 资源需求与容量说明

- 后端：单进程 uvicorn + SQLite，规则执行器下单次团队运行为秒级；
  启用 LLM 执行器后瓶颈在模型 API 时延而非本机算力。常驻内存约
  300–500 MB（LangGraph + SDK 依赖）。
- 前端：Nginx 静态服务，常驻 < 50 MB；构建期 Node 需要约 1 GB 内存。
- 磁盘：镜像合计约 1 GB；数据卷随运行轨迹增长，单次分析 trace 为
  KB–MB 级，预留 5 GB 足够数万次运行。
- 并发：当前为单机单进程部署，适合小团队内网使用；高并发场景需在
  前置负载均衡后横向扩后端副本，并把 SQLite 换为客户既有数据库
  （schema 为标准表结构，迁移路径见验收模板的性能项说明）。

## 8. 存量系统集成（ERP/CRM webhook）

后端提供模拟 ERP 对接示例（`backend/app/integrations/erp_webhook.py`，
路由由主应用挂载）：

- 入站：`POST /api/integrations/erp/order-event`，事件类型白名单
  （`order.created` / `order.shipped` / `order.return_requested` /
  `order.cancelled` / `inventory.low`），事件映射为客服工单进入
  `pending_approval`，人工批准后才发送；`event_id` 幂等去重
  （演示级进程内表，生产对接请落库唯一键）。
- 出站：`push_conclusion(url, payload)` 将分析结论推送回 ERP/CRM，
  5xx/传输错误指数退避重试（默认 3 次），4xx 不重试；HTTP 触发口
  `POST /api/integrations/erp/push-conclusion`。
- 探活：`GET /api/integrations/erp/health`。

契约测试：`backend/tests/test_integrations.py`（12 项，含事件校验、
工单生成、幂等、密钥校验、推送重试 mock）。

## 推理服务部署（Ollama / vLLM 口径）

微调模型与本地推理的部署口径（与 docs/eval/finetune-report.md 对齐）：

- **Ollama（默认本地路线）**：`ollama serve` 后以 Modelfile 注册微调
  模型（adapter 合并或 GGUF 转换后），后端设 `SUPPORT_EXECUTOR=ollama`（可选 `OLLAMA_MODEL=<模型名>`）
  即切换客服执行器（主链路已接入，mock 实测；真实推理需 Ollama 环境）；不可达时自动降级规则引擎并标注。适合单机/CPU
  与小流量私有化。
- **vLLM（GPU 生产路线）**：`vllm serve <模型> --port 8001` 提供
  OpenAI 兼容接口，后端以 `OPENAI_BASE_URL=http://<host>:8001/v1`
  + `OPENAI_API_KEY=local` 经 OpenAI 兼容端点接入 SDK 执行器；适合并发与延迟敏感场景。**该路线未在本机实测（无 GPU），属部署口径建议，交付时需在目标机器实测连通与延迟后填验收表。**
  本项目压测口径（docs/eval/perf-report.md）以规则执行器为基线，GPU 路线
  需在目标机器复测 P50/P95 后填验收表。
- **选型判据**：无 GPU 或试点 → Ollama；有 GPU 且并发 >10 或延迟
  SLA <2s → vLLM；无模型服务 → 规则引擎完整可用（成本 $0）。
