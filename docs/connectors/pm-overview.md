# 项目平台连接器总览（PM 连接器，deep2-pm）

CommercePilot 行动队列（选品待办、客服跟进、复盘行动项、今日待办）与团队项目平台的双向对接：一键把行动项落成外部任务，外部状态回同步站内，Agent 产出摘要贴回任务评论。覆盖 14 家平台，统一 Connector 框架（与 M 线共用接口定义，协调者集成时统一）。

## 统一接口签名

```python
class PmAdapter:
    def connect_test(self, cfg) -> PmResult
    def send_message(self, cfg, external_id, text) -> PmResult   # 映射为任务评论/应用消息回写
    def create_task(self, cfg, project_id, title, description="", due="", assignee="") -> PmResult
    def sync_status(self, cfg, external_id) -> PmResult
    def handle_callback(self, headers, body) -> PmCallback | None
    # 扩展接口
    def list_projects(self, cfg) -> PmResult
    def list_tasks(self, cfg, project_id="") -> PmResult
    def add_comment(self, cfg, external_id, text) -> PmResult
    def update_status(self, cfg, external_id, station_status) -> PmResult
    def map_status(self, raw) -> str  # todo/doing/done/cancelled
```

- 配置与密钥统一进连接器配置中心：SQLite 表 `pm_configs`（secret 字段 Fernet 加密，页面仅脱敏尾 4 位），同步链接 `pm_links`、同步记录 `pm_sync_logs`（含中文失败原因、恢复动作、尝试次数、target=mock/tenant）。
- 事件驱动：站内行动队列（复用 `collect_approvals`）→ 一键建任务；入站 Webhook → `handle_pm_callback` → 站内状态机；轮询 `poll_platform` 兜底。
- 失败统一进重试：传输层 429/5xx/传输错误退避重试最多 3 次，4xx 分类不重试；每次动作写同步记录。
- 冲突策略：外部与站内自上次同步后都变且映射不一致才算冲突；默认外部为准并留痕（`conflict_external_wins`），可配站内为准（调 `update_status` 回写，平台不支持时留痕 `station_wins_unsupported`）。
- 幂等：`UNIQUE(platform, action_id)`，同一行动项重复点击不重复建任务。

## 平台清单（14 家）

| 平台 | id | 同步方式 | 文档 | 借用决策（摘要） |
|---|---|---|---|---|
| Teambition | `teambition` | both | [pm-teambition.md](pm-teambition.md) | 官方 OpenAPI v3（官方 Go SDK 存在，Python 无官方 SDK，httpx 薄封装）；应用令牌+租户/操作者头按官方文档 |
| 飞书项目 | `feishu_project` | both | [pm-feishu_project.md](pm-feishu_project.md) | 官方飞书开放平台 Task v2 API（官方 Python SDK lark-oapi MIT，薄封装同一端点）；飞书项目 Meego 工作项 API 需插件令牌，登记为扩展通道 |
| 钉钉任务 | `dingtalk_pm` | polling | [pm-dingtalk_pm.md](pm-dingtalk_pm.md) | 官方钉钉开放平台待办 API v1.0（官方 SDK 以 Java/Go 为主，Python 薄封装）；钉钉项目（Teambition 引擎）走 Teambition 适配器 |
| 企业微信任务 | `wecom_pm` | polling | [pm-wecom_pm.md](pm-wecom_pm.md) | 官方企业微信服务端 API；已核实：自建应用无通用待办 CRUD，以日程（oa/schedule）+应用消息承载任务并明示限制 |
| 禅道 | `zentao` | polling | [pm-zentao.md](pm-zentao.md) | 禅道官方 REST API（开源版自托管）；官方 zentao-skills（easysoft）端点表借鉴，httpx 薄封装 |
| ONES | `ones` | both | [pm-ones.md](pm-ones.md) | ONES 官方 OpenAPI（团队令牌鉴权）；无官方 Python SDK，httpx 薄封装；工作项类型/状态需按团队配置 |
| Worktile | `worktile` | polling | [pm-worktile.md](pm-worktile.md) | Worktile 官方开放 API（OAuth2 access_token）；无官方 Python SDK，httpx 薄封装 |
| Tower | `tower` | polling | [pm-tower.md](pm-tower.md) | Tower 官方 API v2（团队 token 鉴权）；无官方 Python SDK，httpx 薄封装 |
| Notion | `notion` | both | [pm-notion.md](pm-notion.md) | 官方 REST（@notionhq/client 为 JS 官方 SDK；Python 用 httpx 薄封装同一 REST）；托管 MCP mcp.notion.com 为 OAuth 交互通道，登记可选 |
| Trello | `trello` | both | [pm-trello.md](pm-trello.md) | 官方 REST（Atlassian 开发者站）；托管 MCP mcp.trello.com 为 OAuth 通道，登记可选；社区 py-trello 未引入（薄封装足够） |
| Asana | `asana` | both | [pm-asana.md](pm-asana.md) | 官方 REST 1.0（官方 Python SDK asana 为 Apache-2.0，薄封装同一 REST 以避免重依赖）；托管 MCP mcp.asana.com/v2 登记可选 |
| Jira | `jira` | both | [pm-jira.md](pm-jira.md) | 官方 REST v3（社区 atlassian-python-api Apache-2.0 / jira BSD 均薄封装同一 REST，未引入）；官方 Rovo MCP 仅 Cloud+OAuth2.1，登记可选 |
| ClickUp | `clickup` | both | [pm-clickup.md](pm-clickup.md) | 官方 REST v2；官方 MCP mcp.clickup.com 仅 OAuth 交互通道，登记可选；无成熟官方 Python SDK，httpx 薄封装 |
| Monday | `monday` | both | [pm-monday.md](pm-monday.md) | 官方 GraphQL API v2；官方 MCP mcp.monday.com（MIT 本地包 @mondaydotcomorg/monday-api-mcp）登记可选；httpx 薄封装 GraphQL |

同步方式：`webhook`=回调、`polling`=轮询、`both`=回调+轮询兜底。逐平台鉴权/端点/状态映射/限流/配置字段见各文档。

## 借用清单（铁律核查，2026-12-14）

| 采用项目/方案 | 许可证 | 集成方式 |
|---|---|---|
| 各平台官方 OpenAPI（平台自身现成实现，逐平台见文档借用表） | 平台官方条款 | 运行时主通道；httpx（已有依赖）薄封装同一端点，零新依赖 |
| 官方托管 MCP（Notion/Jira Rovo/Trello/Asana/ClickUp/Monday，均为 OAuth 交互式） | 平台官方条款 | 登记为可选通道；不适合服务端无头同步，不作主通道 |
| httpx | BSD-3-Clause（已有依赖） | 统一传输层（注入式 MockTransport、退避重试、中文错误分类） |
| cryptography Fernet | Apache-2.0/BSD（已有传递依赖） | 配置密钥加密落库；飞书回调亦用 |
| SQLite | 公有领域（已有栈） | pm_configs/pm_links/pm_sync_logs |
| 现有行动队列 `collect_approvals` 与连接器状态语义 | 本仓库 | 复用，不另建队列 |

自研项（统一底座：配置中心/同步引擎/冲突与重试/状态映射/管理后台组件）候选核查结论：**无成熟项目覆盖**。查过候选：n8n（fair-code 工作流引擎，非可嵌入库，且无 CommercePilot 行动队列语义）、Airbyte（ELT 数据同步，非任务双向同步）、各平台 n8n 社区节点（如 cryozerolabs/n8n-nodes-dingtalk，单点节点不覆盖 14 家统一底座）、各平台 Python SDK（notion-client MIT、atlassian-python-api Apache-2.0、lark-oapi MIT、Asana 官方 SDK Apache-2.0 等，均为同一 REST 的薄包装：传输层不可注入统一 MockTransport/重试/脱敏口径，或传递依赖与 API 面与本线需求不成比例，逐项理由见各平台文档）。故自研仅写薄适配层与统一底座，平台能力全部走官方现成 API。

## 已知平台限制（诚实标注）

- 企业微信：自建应用无通用待办 CRUD，以日程承载；日程无完成态，站内人工确认完成。
- 钉钉待办：无评论 API，评论回写降级为追加任务描述并明示；钉钉项目走 Teambition 适配器。
- 飞书项目 Meego 工作项 API 需插件令牌，登记扩展通道；主通道为飞书 Task v2。
- 部分平台（ONES/Worktile/Tower/禅道）状态回写能力有限，站内为准策略在不支持时留痕说明而非假装成功。

## 路由（pm_router，前缀 /api/pm）

`GET /platforms`、`GET /configs`、`PUT /configs/{platform}`、`POST /configs/{platform}/test`、`GET /{platform}/projects`、`GET /{platform}/tasks`、`GET /action-queue`、`POST /tasks/create-from-action`、`GET /links`、`POST /links/{id}/sync`、`POST /links/{id}/station-status`、`POST /links/{id}/comment`、`POST /{platform}/poll`、`GET /sync-logs`、`POST /webhook/{platform}`（含 Asana 握手/Monday challenge/飞书 url_verification）、`GET /webhook/{platform}`（Trello 可达性）。

## 验证

- 测试：`backend/tests/test_pm_connectors.py`（14 家参数化 mock 全链路 + 冲突/重试/脱敏/路由）。
- 证据：`backend/evidence/deep2-pm/`；截图：`docs/screenshots/v13-pm-connectors.png`、`v13-pm-sync.png`。
- 真实平台写入仅在用户配置真实凭证后发生；本轮全部为 mock 全链路验证。
