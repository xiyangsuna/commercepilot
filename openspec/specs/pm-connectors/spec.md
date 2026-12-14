# pm-connectors Specification

## Purpose

PM 项目平台连接器：把站内行动队列（选品待办/客服跟进/复盘行动项/今日待办）与 14 个主流项目管理平台（Teambition、飞书项目、钉钉任务、企业微信任务、禅道、ONES、Worktile、Tower、Notion、Trello、Asana、Jira、ClickUp、Monday）双向对接——管理后台逐平台配置（token 服务端加密、页面脱敏）、连接测试、项目/任务读取、行动队列一键建外部任务、外部状态经 Webhook 或轮询回同步站内（显式状态映射、冲突默认外部为准并留痕、失败退避重试且中文原因可见）、Agent 产出摘要评论回写。统一接口（connect_test/send_message/create_task/sync_status/handle_callback）与 M 线共用口径；未配置平台明示 needs_config，不假装已接入。

## Requirements

### Requirement: PM platform registry and borrow decisions
The system SHALL provide a PM connector registry covering Teambition, Feishu Project, DingTalk tasks, WeCom tasks, Notion, Trello, Asana, Jira, ClickUp, Monday, Zentao, ONES, Worktile, and Tower, each declaring official API base, auth method, sync mode (webhook or polling), and a documented borrow decision (adopted SDK/MCP/REST thin layer with license) verified against official documentation.

#### Scenario: Platforms listed without secrets
- **WHEN** an admin requests the PM platform list
- **THEN** all 14 platforms are returned with auth/sync metadata and no token material is present (only a masked tail when configured)

#### Scenario: Unconfigured platform is honest
- **WHEN** a platform has no token configured
- **THEN** its status is needs_config and task creation returns an explicit not-configured result without sending any request

### Requirement: Connection test and project/task reads
The system SHALL run a connection test per platform (minimal authenticated read) and list projects/boards and tasks through the platform adapter, classifying failures into Chinese reasons with recovery actions and never logging tokens.

#### Scenario: Connection test succeeds on mock
- **WHEN** the mock transport returns a valid project list
- **THEN** the test reports ok with latency and project count, and the sync log records target=mock

#### Scenario: Connection test fails with invalid token
- **WHEN** the platform returns 401
- **THEN** the result category is 密钥无效 with a Chinese recovery action, and the token does not appear in logs or the response

### Requirement: Action queue to external task creation
The system SHALL create an external task from a station action item (选品待办/客服跟进/复盘行动项/今日待办/提案/待批准) in the configured default project/board/list, storing the external task id and URL as a sync link, idempotently by action item id.

#### Scenario: One-click create from action item
- **WHEN** an operator clicks create-task on an action item for a configured platform
- **THEN** an external task is created, a sync link is stored, and a second click returns the existing link instead of duplicating

### Requirement: Status back-sync with conflict policy
The system SHALL sync external task status back to the station link via webhook where the platform supports it and polling otherwise, using an explicit status mapping; on conflict the default policy is external-wins with an audit trace, configurable to station-wins per platform.

#### Scenario: External completion syncs back
- **WHEN** a webhook or poll reports the external task completed
- **THEN** the station link status becomes done and the sync log records the mapping and conflict decision

#### Scenario: Sync failure retries visibly
- **WHEN** a sync attempt fails with a transient error
- **THEN** it is retried with backoff up to the configured limit and the final failure is visible with a Chinese reason in the sync records

### Requirement: Comment write-back
The system SHALL post an Agent output summary as a comment on the linked external task through the platform adapter, recording success or a Chinese failure reason.

#### Scenario: Summary posted as comment
- **WHEN** an operator posts an Agent summary to a linked task
- **THEN** the platform comment API is called and the sync log records the comment id or failure reason

### Requirement: Admin configuration with masked tokens
The system SHALL provide an admin page to configure each platform (token stored server-side only, masked display, default project/board, sync toggles, conflict policy), show needs_config state explicitly, and list sync records with retry state and Chinese failure reasons.

#### Scenario: Token never echoed
- **WHEN** an admin saves a token and reloads the configuration page
- **THEN** only a masked tail is shown and the full token appears nowhere in API responses or logs
