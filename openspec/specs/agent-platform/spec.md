# agent-platform Specification

## Purpose

管理后台「Agent 平台」的统一管理面：MCP、Skill、Agent 团队配置、工具目录、Prompt 模板与工作流六模块以「列表-详情-试运行」三段式呈现（统一搜索/状态筛选、详情抽屉看完整 schema/配置/日志、抽屉内试运行真跑并与正式运行同策略）；能力管理遵循新能力默认关逐项开、授权与启用分离、保存建新版本且运行固定版本；用量页按 Agent 与工具归集 token/费用/调用量，配置状态中心集中暴露未配置项与影响。全部数据来自真实接口与审计台账，未配置诚实标注 needs_config，不编造结果。

## Requirements

### Requirement: Admin-only platform surface
All `/api/platform/` endpoints SHALL require the admin role. The coordinator adds `/api/platform/` to the auth ADMIN_ONLY matrix; each endpoint additionally checks `request.state.user.role == "admin"` and returns 403 otherwise (defense in depth). When auth is disabled for local dev, the dev admin user passes.

#### Scenario: Operator is rejected inside the endpoint
- **WHEN** an operator-role session calls any `/api/platform/` endpoint
- **THEN** the response is 403 with a friendly Chinese message and no platform data is returned

### Requirement: MCP server registry with honest connection status
`GET /api/platform/mcp/servers` SHALL list built-in tool service, connector tool service, Sorftime, the domestic MCP registry entries, e-commerce MCP sources, and custom servers, each with connection status derived from real configuration checks (env presence / registry verification), never fabricated as connected.

#### Scenario: Unconfigured external server is honest
- **WHEN** AMAP_MAPS_API_KEY is not configured
- **THEN** the amap server reports status needs_key and names the env var to set

### Requirement: MCP tool inventory matches backend registries
`GET /api/platform/mcp/servers/{id}/tools` SHALL return each tool's input schema, permission scope, idempotency flag, and audit flag, sourced from the same registries the runtime executes (LOCAL_TOOLS/TOOL_PARAM_SCHEMAS, MCP_TOOL_DESCRIPTORS, DOMESTIC_MCP), so the inventory cannot drift from executable tools.

#### Scenario: Builtin inventory equals registry
- **WHEN** the builtin server tools are listed
- **THEN** the tool names equal LOCAL_TOOLS keys and each carries its TOOL_PARAM_SCHEMAS schema

### Requirement: MCP toggle persists and tool try really executes
`POST /api/platform/mcp/servers/{id}/toggle` SHALL persist enabled state. `POST /api/platform/mcp/servers/{id}/tools/{tool}/try` SHALL execute built-in/connector tools through the robust wrapper (permission/timeout/retry/audit) and return the real result; external tools without configuration SHALL return needs_config/needs_key honestly instead of a fabricated result. A disabled server's try SHALL be refused with a clear message.

#### Scenario: Builtin tool try returns real computation
- **WHEN** calc_profit is tried with price 100 and cost 40
- **THEN** the response contains the real margin computed by the selection service and a tool_audit trace is written

#### Scenario: Disabled server refuses try
- **WHEN** a server is toggled off and a tool try is attempted
- **THEN** the response is 409 stating the server is disabled

### Requirement: Custom MCP server config stores env names only for secrets
`POST /api/platform/mcp/servers` SHALL accept stdio or HTTP custom server config and persist it. Secret fields SHALL store only the env var name (e.g. `MY_MCP_KEY`), never a secret value, and the response SHALL state this explicitly.

#### Scenario: Secret value is rejected
- **WHEN** a custom server payload contains a raw secret value field
- **THEN** the request is rejected 422 directing the user to provide the env var name instead

### Requirement: Skill registry with toggle and real try-run
`GET /api/platform/skills` SHALL list registry skills with version, input/output schema, and enabled state; toggle persists. `POST /api/platform/skills/{id}/try` SHALL really execute the skill's eval cases (or a supplied sample input) and return per-case results.

#### Scenario: Skill try-run produces real results
- **WHEN** support-returns is tried
- **THEN** its eval cases run against the real support classifier and the response reports passed/total with per-case detail

### Requirement: Skill import review and execution logs
Import preview SHALL parse and validate a manifest and report risks (unknown tools, missing fields, too few eval cases, risky prompt phrases, name conflicts) without persisting; import persists only after preview passes. `GET /api/platform/skills/{id}/logs` SHALL return execution records from trace_events (skill_loaded / skill_run / tool_audit for the skill's tools).

#### Scenario: Logs come from trace records
- **WHEN** a skill has been loaded during an analysis run
- **THEN** its logs include the skill_loaded trace event with run id and timestamp

#### Scenario: Risky import is flagged at preview
- **WHEN** an imported manifest references an unregistered tool
- **THEN** preview reports the unknown-tool risk and import is refused until fixed

### Requirement: Agent team roster, config, and runs
`GET /api/platform/agents` SHALL list Supervisor, Scout, Trend, Brand, Selector, Support, Reporter, Listing, Launch, Critic, and Knowledge with role, responsibilities, available tools (from permission scopes), and model routing (from llm_status). `PUT /api/platform/agents/{id}/config` SHALL persist tool allowlist override and model preference. `GET /api/platform/agents/{id}/runs` SHALL return run records aggregated from trace_events and runs.

#### Scenario: Config override is reflected in roster
- **WHEN** an agent's tool allowlist is narrowed via config
- **THEN** the roster shows the overridden allowlist marked as configured, with the default scope still visible

### Requirement: Tool catalog with real call statistics
`GET /api/platform/tools` SHALL list all tools (built-in API tools, connector/MCP tools, domestic MCP tools) with call count, error rate, and average latency computed from trace_events tool_audit records; tools without records SHALL show 0 and a note that no calls are recorded yet. `GET /api/platform/tools/{id}/calls` SHALL return recent audit entries for that tool.

#### Scenario: Statistics reflect real calls
- **WHEN** calc_profit has been executed twice through the robust wrapper
- **THEN** the catalog reports call_count >= 2 for calc_profit with latency from the audit records

### Requirement: Prompt template library with versioned CRUD and preview
`GET/POST/PUT /api/platform/prompts` SHALL manage scene templates with declared variables and a version that increments on update; seeded defaults are labeled as defaults. `POST /api/platform/prompts/{id}/preview` SHALL render variable substitution; when an LLM is configured it may also run the prompt, otherwise it returns render-only with an explicit note.

#### Scenario: Preview renders variables without LLM
- **WHEN** no LLM is configured and a preview is requested with variables
- **THEN** the response contains the rendered text, lists any missing variables, and states LLM run was skipped

### Requirement: Workflow list and trigger
`GET /api/platform/workflows` SHALL list automation tasks and business pipelines (selection→listing→launch, support loop, hotspot daily) with trigger mode and last run status from automation_logs/pipeline_runs/reports. `POST /api/platform/workflows/{id}/trigger` SHALL invoke the existing run_once/start_pipeline entry points and return the real run result.

#### Scenario: Hotspot daily trigger runs for real
- **WHEN** the hotspot daily workflow is triggered
- **THEN** automation run_once executes and the response carries the automation log id and status

### Requirement: Six-module three-stage surface

The admin Agent Platform SHALL present all six modules (MCP,
Skill, Agent team config, tool catalog, Prompt templates,
workflows) in a uniform three-stage shape: list (table with
keyword search and status filter), detail drawer (full schema,
configuration, logs), and an in-detail trial that really executes
and shows the real result. Metrics SHALL state their statistical
basis. Errors SHALL be friendly copy only; raw exceptions and
`[object Object]` MUST NOT render.

#### Scenario: Operator drills from list to a real trial

- **WHEN** an admin filters the tool catalog by health status,
  opens a tool's detail drawer, and runs a trial call
- **THEN** the drawer shows schema, permission scope, recent call
  audit, and the trial's real execution result

### Requirement: Detail endpoints for MCP, Skill, tools, prompts, workflows

The system SHALL provide detail GET endpoints under
/api/platform/ for MCP servers, Skills, tools, prompts, and
workflows, each returning the full detail its drawer needs
(schemas, configuration, logs or run history). Unknown ids SHALL
return 404. The six list endpoints SHALL accept q and status
filter params.

#### Scenario: MCP detail shows audit markers and stats

- **WHEN** an admin requests the built-in tools server detail
- **THEN** every tool carries schema, permission scope, idempotent
  and audit markers, plus call counts from tool_audit records

#### Scenario: Prompt version history accumulates

- **WHEN** a prompt template is updated
- **THEN** its detail shows the incremented version and the
  superseded version in history

### Requirement: Agent config versions with pinned runs

Saving an agent's configuration SHALL create a new version
snapshot (version number, timestamp, change summary, actor)
listable via GET /api/platform/agents/{id}/versions. Trial and
formal executions SHALL pin the agent config version active at
run start and record it, so later saves never change a running
task's effective configuration. The agent edit view SHALL offer
a grouped tool-allowlist checklist whose save takes effect
immediately for new runs.

#### Scenario: Save creates a version

- **WHEN** an admin saves a changed tool allowlist for an agent
- **THEN** a new version appears with an incremented number and a
  summary naming added/removed tools

#### Scenario: Run pins its version

- **WHEN** an agent trial executes and the config is saved again
  afterwards
- **THEN** the trial record still shows the version pinned at its
  start

### Requirement: MCP tool-level enable switches, authorization separate

Each MCP tool SHALL have its own enable switch independent of
server authorization (key/endpoint configured). Tools of newly
added servers SHALL default to disabled and be enabled item by
item; pre-existing built-in servers keep their tools enabled by
default, stated as such. A trial of a disabled executable tool
SHALL be refused; the detail view SHALL show authorization state
and enable state as two distinct badges.

#### Scenario: New custom server tools start disabled

- **WHEN** an admin adds a custom MCP server with declared tools
- **THEN** its tools list as disabled until each is enabled

#### Scenario: Disabled tool trial refused

- **WHEN** an admin disables a built-in tool and trials it
- **THEN** the trial is refused with a conflict and nothing runs

### Requirement: Single-agent trial under production policy

POST /api/platform/agents/{id}/try SHALL really execute one
read-only executable tool from the agent's effective tools within
its permission scope, through the same permission checks and
tool_audit path as formal runs, and the UI SHALL state this
same-policy guarantee. A requested tool outside the agent's
effective tools SHALL be rejected; when nothing is triable the
response SHALL state needs_config with executed=false.

#### Scenario: Agent trial executes a real read tool

- **WHEN** an admin trials the Scout agent with no explicit tool
- **THEN** a read-only tool in Scout's scope really executes and
  the response carries its result, run id, and pinned version

#### Scenario: Out-of-scope trial tool rejected

- **WHEN** an admin trials the Support agent with a tool outside
  its effective tools
- **THEN** the request is rejected and nothing executes

### Requirement: Usage aggregation page

GET /api/platform/usage SHALL aggregate tokens, cost, and call
volume by agent and by tool from the llm_usage ledger and
tool_audit traces, listing status, models used, and last-used
time per agent. Agents or tools with no records SHALL appear
with zero counts and a no-data status, never fabricated numbers.

#### Scenario: Usage reflects real ledger rows

- **WHEN** llm_usage rows exist for an agent
- **THEN** its usage row shows summed tokens/cost and the latest
  usage timestamp

### Requirement: Configuration status center

GET /api/platform/config-status SHALL list configuration items
(LLM, data-source keys, channel webhooks, MCP endpoints) with
configured/needs-config status, the concrete impact of each gap
(e.g. no priced samples for selection), env names only (never
secret values), and a jump entry to the owning config surface.

#### Scenario: Missing key shows impact and entry

- **WHEN** SORFTIME_KEY is not configured
- **THEN** the center lists Sorftime as needs-config with its
  selection impact and a jump entry to data-source settings
