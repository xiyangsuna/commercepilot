# Muse Bridge 源头服务连接指南

把所有者本人的 Muse 个人 Agent 包装成 OpenAI 兼容的本地模型源头，
CommercePilot 与任何 OpenAI 兼容客户端都可直连。背后仍由 Muse
工作者经文件队列作答（`backend/app/agents/muse_bridge.py`），源头
只是把异步队列同步化成标准 HTTP 接口。

## 架构

```
CommercePilot (LLMClient, provider=muse_bridge)
  │  ① 所有者守卫（本地先行，非 owner 直接拒绝不入队）
  │  ② HTTP POST /v1/chat/completions（Bearer token + X-Bridge-Actor）
  ▼
源头服务 backend/scripts/muse_bridge_source.py（127.0.0.1:8791, systemd 常驻）
  │  ③ token 鉴权 + actor 所有者复核 → 写请求文件入队
  ▼
文件队列 backend/data/muse_bridge/{req,resp,done}
  │  ④ Muse 工作者（1 分钟 cron）读请求、作答、写回响应
  ▼
源头轮询取回 → 返回标准 OpenAI chat.completion 形状
```

源头不可用时的回退按部署形态区分（`config.bridge_queue_fallback_allowed`，
env `MUSE_BRIDGE_QUEUE_FALLBACK=1/0` 可强制）：

- **源头在本机**（127.0.0.1/localhost）：回退文件队列直连
  （`submit_preferred` → `submit`），守卫语义不变；
- **源头在远端**（隧道地址，如 Mac 本地部署经隧道连源头）：本地
  队列没有工作者，直接判「桥接源头不可达，已回退规则模式」——
  分析链路降级规则执行器，运行记录与供应商状态均明示降级原因，
  不长等超时、不伪装 LLM 在跑。

基址 env：`MUSE_BRIDGE_BASE_URL` 与 `MUSE_BRIDGE_SOURCE_URL`
互为别名（BASE_URL 优先），缺 `/v1` 后缀自动补齐。Mac 本地运行
的完整配置示例见 [local-run.md](local-run.md)「模型连接三选一」。

## Endpoint

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/health` | 健康检查：`status`、`pending_requests`、`token_configured`、`last_call{latency_ms,status}` |
| GET | `/v1/models` | 模型列表（`muse-spark-1.3-bridge`），需鉴权 |
| POST | `/v1/chat/completions` | 对话补全，支持 `tools`/`tool_calls`、`max_tokens`；非流式 |

- 本机地址：`http://127.0.0.1:8791/v1`（OpenAI 兼容基址）
- 外网隧道：Pinggy 免费隧道（`muse-bridge-tunnel.service`），当前
  URL 写在 `~/workspace/tools/muse-bridge-source/endpoint-url.txt`，
  **约每小时轮换一次**，使用前先读该文件取最新值。隧道仅供所有者
  本人远程调试/自有部署回调，见下方安全边界。

## Token

- 位置：`~/workspace/tools/muse-bridge-source/.env` 的
  `MUSE_BRIDGE_SOURCE_TOKEN`（本地生成，**不进仓库**，本文不写值）。
- CommercePilot 侧：同一变量注入试用站
  `~/workspace/goals/commercepilot-agent/hidden_files/trial.env`，
  后端重启后生效；自有部署时把该变量设到部署环境即可。
- 源头未配置 token 时所有鉴权接口返回 503（fail-closed）。

## curl 示例

```bash
TOKEN=$(grep '^MUSE_BRIDGE_SOURCE_TOKEN=' ~/workspace/tools/muse-bridge-source/.env | cut -d= -f2-)

# 健康检查（免鉴权）
curl http://127.0.0.1:8791/health

# 模型列表
curl http://127.0.0.1:8791/v1/models -H "Authorization: Bearer $TOKEN"

# 对话（带 tools；X-Bridge-Actor 须为所有者账号）
curl http://127.0.0.1:8791/v1/chat/completions \
  -H "Authorization: Bearer $TOKEN" \
  -H "X-Bridge-Actor: sang" -H "X-Bridge-Role: owner" \
  -H "Content-Type: application/json" \
  -d '{"model":"muse-spark-1.3-bridge",
       "messages":[{"role":"user","content":"宠物自动喂食器值得做吗？先查价格带"}],
       "tools":[{"type":"function","function":{"name":"search_products",
         "parameters":{"type":"object","properties":{"keyword":{"type":"string"}}}}}]}'
```

错误形状（OpenAI 风格 `{"error": {...}}`）：401 token 无效、
403 非所有者 actor、503 源头未配 token、504 工作者超时
（`MUSE_BRIDGE_SOURCE_TIMEOUT_S`，默认 300s）。

## CommercePilot 配置

环境变量（试用站已注入 `trial.env`，重启后端生效）：

| 变量 | 值/说明 |
|---|---|
| `MUSE_BRIDGE` | `1`（启用桥接 provider） |
| `MUSE_BRIDGE_SOURCE_URL` | `http://127.0.0.1:8791/v1` |
| `MUSE_BRIDGE_SOURCE_TOKEN` | 与源头 `.env` 相同的值 |
| `MUSE_BRIDGE_OWNER` / `OWNER_USERNAME` | 所有者账号名（守卫唯一授权） |
| `MUSE_BRIDGE_TIMEOUT_S` | 单次等待上限（默认 240） |

行为：

- 调用前本地守卫：`role=owner` 账号或 `MUSE_BRIDGE_OWNER` 本人
  放行；普通用户/普通 admin 直接拒绝并明示「需配置自己的模型
  密钥」，不入队、不发请求；多租户部署（`COMMERCEPILOT_MULTI_TENANT=1`）
  一律禁用。
- 源头健康（5 秒缓存探活）→ HTTP 直连；不可用 → 文件队列兜底；
  用量台账记录 `bridge_transport`（`source`/`file-queue`）。
- 管理后台「模型供应商 → Muse 桥接」显示源头健康、最近调用
  延迟与待处理数；「连接测试」只打 `/health` 不占用工作者。
- 配上 DeepSeek/百炼等真实 key 后桥接自动让位（provider 优先级
  低于真实 key）。

## 隧道轮换说明

Pinggy 免费隧道约每小时轮换 URL，`muse-bridge-tunnel.service`
自动重连并把新 URL 写入 `endpoint-url.txt`。本机 CommercePilot
走 `127.0.0.1:8791` 不受轮换影响；只有跨机器调用（自有部署
回调本机源头）才需要读最新 URL 并更新部署侧
`MUSE_BRIDGE_SOURCE_URL`（或改用固定域名/付费隧道消除轮换）。

## 将来部署到自有服务器的两种接法

1. **源头留本机、部署侧回调**：CommercePilot 部署在自有服务器，
   `MUSE_BRIDGE_SOURCE_URL` 指向隧道 URL（每小时更新）或自建
   固定入口（域名 + 反向代理 / Tailscale / WireGuard 组网后走
   内网地址，推荐组网方案，避免公网暴露）。token 仍只在两端
   env 中。注意：桥接仅限所有者本人，部署若对外开放注册，
   必须保持守卫（非 owner 拒绝）或直接关桥接改真实 key。
2. **切真实 key（推荐生产）**：部署侧配置 DeepSeek/百炼等
   `*_API_KEY`，桥接自动让位；源头服务可停用
   （`systemctl disable --now muse-bridge-source muse-bridge-tunnel`），
   无需改代码。

## 安全边界

- **仅所有者本人**：源头只服务所有者账号；token 等同于「借用
  所有者 Muse 的钥匙」，勿公开、勿提交仓库、勿发给他人。
- **勿公网裸奔**：源头默认只绑 `127.0.0.1`；隧道 URL 虽有
  token 兜底，仍属公网可达，轮换 URL 不要写进公开文档/帖子；
  长期跨机使用请改组网（Tailscale/WireGuard）或固定域名+IP 白名单。
- token 泄露处置：改 `~/workspace/tools/muse-bridge-source/.env`
  的 token → `systemctl restart muse-bridge-source` → 同步更新
  `trial.env` 并重启后端。
- 工作者作答经文件队列留痕（`backend/data/muse_bridge/done/`），
  含 actor 与请求内容，属本机私有数据，勿随仓库分发。

## 运维

```bash
systemctl status muse-bridge-source muse-bridge-tunnel
journalctl -u muse-bridge-source -f
curl http://127.0.0.1:8791/health   # pending_requests 长期 >0 说明工作者未在处理
```

工作者侧 CLI（cron 与人工调试共用）：
`python backend/scripts/muse_bridge_worker.py pending|respond <id> <file>`。
