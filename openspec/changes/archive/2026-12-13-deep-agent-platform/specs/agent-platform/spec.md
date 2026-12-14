# agent-platform Specification

## ADDED Requirements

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
