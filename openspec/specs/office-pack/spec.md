# office-pack Specification

## Purpose

站内办公能力包：对齐千问办公、豆包工作、WorkBuddy 的六项办公能力（文档/报告生成、表格分析、PPT 生成、会议纪要、办公问答、任务执行），把站内九域真实数据一键变成可交付的办公文件（Markdown/Word/PDF/PPTX），并把外部表格与会议文本经人工确认回流站内。所有数字溯源站内数据服务，空域明示缺项不编造；办公任务复用自主循环引擎执行、产出进入待批准集合；无 LLM 密钥时规则版诚实标注。外部平台有官方 API/MCP 通道的做连接器配置（needs_config 明示），无官方接口的只做能力对齐不爬取。

## Requirements

### Requirement: Traceable office report generation
The system SHALL generate downloadable business reports (经营周报, 选品分析报告, 复盘报告) in Markdown, Word (.docx via python-docx), and PDF (via reportlab) formats, where every figure comes from in-site data services (sales, orders, products, inventory, customers, review) and each report states its data sources and generation time; when a data domain is empty the report SHALL state the missing item instead of fabricating numbers.

#### Scenario: Weekly report numbers match site data
- **WHEN** a weekly report is generated against a database seeded with sales records
- **THEN** the sales totals in the report equal the totals returned by the sales summary service for the same window, and the report names the data source and window

#### Scenario: Empty data is disclosed
- **WHEN** a report is generated with no sales records
- **THEN** the report states that the sales section has no data instead of showing invented figures

### Requirement: Spreadsheet analysis with confirmed backfill
The system SHALL accept uploaded CSV/XLSX spreadsheets (XLSX read via openpyxl), clean them (trim, numeric normalization, duplicate and blank-row marking), produce pivot summaries, anomaly annotations, and chart suggestions, and SHALL backfill cleaned rows into the site only after explicit human confirmation through existing import paths (orders, inventory, or sales imports).

#### Scenario: Analysis without backfill
- **WHEN** a user uploads a spreadsheet and requests analysis only
- **THEN** cleaning notes, pivots, anomalies, and chart suggestions are returned and no site data changes

#### Scenario: Backfill requires confirmation
- **WHEN** a user confirms backfill for an analyzed sheet
- **THEN** rows are imported through the existing import path and the import result (imported count and errors) is returned; without confirmation nothing is imported

### Requirement: PPT generation from confirmed outline
The system SHALL first produce an editable outline from a report and, after the user confirms the outline, generate a downloadable .pptx file via python-pptx containing a title slide, content slides, and a data slide.

#### Scenario: Outline then deck
- **WHEN** a user requests a deck outline from a report and then confirms it
- **THEN** a .pptx file is generated whose slide titles match the confirmed outline

### Requirement: Meeting minutes extraction to action queue
The system SHALL extract decisions, action items, owners, and due dates from pasted or uploaded meeting text using rule-based extraction (honestly labeled as rule mode when no LLM key is configured), and SHALL move action items into the in-site action queue only after human confirmation.

#### Scenario: Minutes extraction
- **WHEN** meeting text containing a decision and an assigned action is submitted
- **THEN** the decision, the action text, its owner, and its due date are returned as structured items

#### Scenario: Actions enter queue on confirmation
- **WHEN** the user confirms extracted actions
- **THEN** they appear in the action queue with pending status and can be marked done

### Requirement: Office Q&A with citations
The system SHALL answer office questions from the in-site knowledge base (multi-route playbook search) and in-site data snapshots, citing sources (playbook title/source or data caliber) for every factual claim, and SHALL state when no supporting source is found instead of fabricating an answer.

#### Scenario: Cited answer
- **WHEN** a question matches knowledge-base entries
- **THEN** the answer includes citations to the matched entries with their titles and sources

#### Scenario: No source found
- **WHEN** a question matches neither the knowledge base nor site data
- **THEN** the answer states that no supporting source was found in-site

### Requirement: Office tasks via autonomous loop with approval gate
The system SHALL run office tasks (整理资料, 生成文案, 数据核对) through the existing LoopEngine custom-loop entry (run_loop_custom) without modifying the engine, and SHALL place task outputs into a pending-approval collection where a human can approve or reject them before they are treated as final.

#### Scenario: Task output pending approval
- **WHEN** an office task finishes
- **THEN** its output appears in the pending-approval collection with the loop run reference, and approving or rejecting it records the decision

### Requirement: External office platform connectors
The system SHALL provide connector configuration for 千问办公, 豆包工作, and WorkBuddy where an official API or MCP channel exists (needs_config shown explicitly until credentials are configured), and SHALL document capability alignment only (no scraping) where no official interface exists.

#### Scenario: Connector status is explicit
- **WHEN** connector status is requested without credentials configured
- **THEN** each platform reports needs_config or alignment-only with the missing configuration named
