# agent-platform Specification (delta)

## ADDED Requirements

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
