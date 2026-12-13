# data-ingestion Specification

## Purpose

分层数据接入：A 层公开免登录真请求、B 层用户授权适配器（默认关）、
MCP 数据源（默认关）、C 层手动导入；演示数据与真实数据严格区分。
不内置第三方爬虫代码，不绕过任何访问控制。

## ADDED Requirements

### Requirement: 数据源覆盖矩阵
系统 SHALL 提供 `GET /api/sources` 返回覆盖矩阵：每源含平台、层级
（A/B/MCP/C）、接入方式、状态（已接入/未配置/失败）、最近验证时间。
状态 SHALL 以真实探测结果为准，MUST NOT 把未验证源标为已接入。

#### Scenario: 未配置 MCP 源如实标注
- **WHEN** 未配置 Sorftime MCP 环境变量
- **THEN** 矩阵中该源状态为 `not_configured`

### Requirement: A 层公开源真请求
A 层适配器（B站热门公开接口、Hacker News、公开 RSS）SHALL 以真实 HTTP
请求拉取并标准化为证据条目（来源、时间、链接、标题、热度字段）；请求
失败时 SHALL 记录失败原因并更新矩阵状态，MUST NOT 用演示数据冒充。

#### Scenario: 公开源请求失败
- **WHEN** A 层接口超时或返回非 200
- **THEN** 矩阵状态记为 `failed` 并附错误摘要，证据列表不新增条目

### Requirement: B 层授权适配器导入兼容
系统 SHALL 接受 MediaCrawler 等工具导出的 JSON/CSV 文件导入（经
`POST /api/sources/import`），校验字段后转为证据条目；系统 MUST NOT
内置抓取代码、验证码破解或假账号逻辑。

#### Scenario: 导入 MediaCrawler 导出
- **WHEN** 用户导入含 platform/title/url/likes 字段的 JSON
- **THEN** 条目入库且 `is_demo=false`，来源标注为导入源名

### Requirement: 导入校验
导入 SHALL 校验必填字段与类型，非法条目逐条返回错误原因，合法条目
正常入库；单次导入条数 SHALL 有上限并在超限时返回明确错误。

#### Scenario: 导入含非法条目
- **WHEN** 导入 JSON 中一条缺 title
- **THEN** 响应列出该条错误，其余合法条目成功入库

### Requirement: 演示数据标记
内置演示数据集的每条记录 SHALL 带 `is_demo=true`，API 响应与前端 UI
SHALL 明示演示水印；导入或真请求数据 SHALL 为 `is_demo=false`。

#### Scenario: 演示热点带标记
- **WHEN** 请求 `GET /api/hotspots` 且无真实数据
- **THEN** 每条热点 `is_demo=true`
