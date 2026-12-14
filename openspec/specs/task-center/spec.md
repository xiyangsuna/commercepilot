# task-center Specification

## Purpose

千问办公式任务中心：运营端统一任务入口（一句话→规则路由→专家套件循环执行→待批准），含专家套件、技能市场式管理、统一连接器目录、APScheduler 定时任务与 IM 频道层（绑定/权限门禁/事件总线回推），架在既有 LoopEngine、skills_registry、连接器框架与落库调度器之上。

## Requirements

### Requirement: Unified new-task entry with routed loop execution
The system SHALL provide a unified new-task entry: a one-sentence instruction (with optional attachments/template) is routed to an expert suite by rules first, executed via LoopEngine, and its output enters pending approval. Attachments are stored only in a server-controlled directory and summarized as evidence.

#### Scenario: Task runs end to end to pending approval
- **WHEN** a user submits an instruction with a preset template
- **THEN** the task records its route (suite, matched rule, route_source), a loop run executes, and the finished task appears as pending approval with its conclusion and loop run reference

#### Scenario: Attachment becomes evidence
- **WHEN** a task is submitted with a CSV attachment
- **THEN** the file is stored in the controlled directory with a checksum and a parsed summary (rows, columns), and the summary is available to the execution as evidence

### Requirement: Expert suites with enable/disable and customization
The system SHALL provide preset expert suites （电商选品， 内容运营， 客服， 数据分析， 办公）, each declaring its agent combination, skills, tool permissions, default model route, and loop kind; suites SHALL be enable/disable-able in one click, disabled suites SHALL NOT accept new tasks, and users SHALL be able to create custom suites by adding or removing agents and skills.

#### Scenario: Disabled suite rejects tasks
- **WHEN** a suite is disabled and a task is routed to it explicitly
- **THEN** the submission is rejected with a clear message naming the disabled suite

#### Scenario: Custom suite persists
- **WHEN** a custom suite is created with chosen agents and skills
- **THEN** it appears in the suite list with its combination and can execute tasks

### Requirement: Skill marketplace management over the shared registry
The system SHALL list installed skills from the shared skills registry (same source as the admin skill management) with versions, allow enable/disable via an overlay state without modifying the registry core, run sample trials using each skill's own eval cases deterministically, and support importing a skill manifest from a file through a review flow (validation, pending review, approve/reject) where approved imports join the available skill list labeled by source.

#### Scenario: Sample trial runs real cases
- **WHEN** a sample trial is run for an installed skill
- **THEN** the skill's own eval cases execute and per-case pass/fail results with a pass rate are returned

#### Scenario: Import requires review
- **WHEN** a skill manifest file is imported
- **THEN** it is validated and held as pending review, and only after approval does it appear as an available skill

### Requirement: Unified connector catalog (ops read-only)
The system SHALL present a unified connector catalog covering IM platform connectors and data-source connectors with status, configuration entry, and connection test; the ops frontend SHALL be read-only for configuration and link to the admin console for changes, and connection tests SHALL report the honest result (connected, needs_config, or error) without fabricating success.

#### Scenario: Catalog shows honest status
- **WHEN** the connector catalog is requested without platform credentials configured
- **THEN** IM connectors report needs_config with missing configuration named, and data sources report their registry status

### Requirement: Visual scheduled tasks on APScheduler
The system SHALL let users create scheduled tasks (instruction, period daily/weekly/interval, executing suite, result push channel), list them with last/next run times and success/failure counts, enable/disable them, and execute them through the existing APScheduler job store; each run SHALL be recorded and replayable via the loop trace.

#### Scenario: Short-interval schedule really fires
- **WHEN** an enabled interval schedule with a short period is created while the scheduler is running
- **THEN** it fires at least once, creating a task whose run record shows success or failure and whose loop trace can be replayed

### Requirement: IM channel layer with permission gate and audit
The system SHALL implement an IM channel layer: inbound callbacks become task events on the event bus, tasks run via the bound suite, results push back to the originating conversation. Only the owner or authorized members may issue tasks; unauthorized attempts are rejected and audited. Unready platform adapters use an explicitly labeled mock adapter.

#### Scenario: Mock callback completes the full chain
- **WHEN** an authorized member sends an @-bot message through a bound mock channel
- **THEN** a task is created and executed, the result is pushed back to the same channel via the mock adapter, and an approval action can be completed

#### Scenario: Unauthorized sender is rejected and audited
- **WHEN** a sender who is neither the owner nor an authorized member issues a task in a bound channel
- **THEN** no task is created, a denial notice is recorded, and an audit entry is written
