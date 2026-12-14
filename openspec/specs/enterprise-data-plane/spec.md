# enterprise-data-plane Specification

## Purpose

企业级数据面：PostgreSQL（+pgvector）为生产数据层，产品路径零模拟数据，
真实 API/开放平台数据面与接口快拉预算（核心读 P95 ≤200ms、选品首屏 ≤1s）。

## Requirements

### Requirement: PostgreSQL is the primary store
The system SHALL store all application data in PostgreSQL when DATABASE_URL is configured, using a connection pool. The existing `db.conn()` call interface SHALL remain compatible for business code. SQLite SHALL remain only as a local quick-development fallback and SHALL be documented as such.

#### Scenario: Backend starts with DATABASE_URL
- **WHEN** the backend starts with a valid DATABASE_URL pointing at PostgreSQL
- **THEN** schema initialization is idempotent and all business endpoints read and write PostgreSQL

#### Scenario: SQLite to PostgreSQL data migration
- **WHEN** the migration script runs against an existing SQLite database
- **THEN** every table is copied with row-count verification reported per table

### Requirement: Vector retrieval uses pgvector when available
The knowledge base SHALL store embeddings in a pgvector column with a vector index when the pgvector extension is available, and SHALL degrade honestly (documented fallback) when it is not.

#### Scenario: pgvector present
- **WHEN** knowledge search runs on a database with pgvector
- **THEN** retrieval uses the vector index and returns ranked results

### Requirement: Product paths contain no mock data
Production builds SHALL NOT include mock data handlers or seeded demo content. When no backend is connected, the UI SHALL show real empty states with connection guidance instead of fabricated data.

#### Scenario: Showcase without backend
- **WHEN** the static showcase loads without a reachable backend
- **THEN** pages show empty states and connection guidance, and no demo accounts or fabricated metrics appear

#### Scenario: Production profile seeding
- **WHEN** the backend runs with the production profile
- **THEN** demo seed data is not inserted by default

### Requirement: Real data sources with honest status
Data source status SHALL reflect real connectivity checks with last-success timestamps. Key-gated official platform connectors (Taobao/JD/Pinduoduo alliance, 1688) SHALL activate when credentials are configured and SHALL be labeled needs_key otherwise.

#### Scenario: Source status page
- **WHEN** an operator opens the data source status page
- **THEN** each source shows its real last check result and last success time, never a fabricated connected state

### Requirement: Fast-pull API budgets
Core read endpoints SHALL meet a P95 budget of 200ms measured locally, and the selection first screen SHALL render within 1s. External fetches SHALL run in parallel with per-source timeouts, and fetch results SHALL be cached in PostgreSQL with timestamps so repeat pulls return from cache.

#### Scenario: Repeat selection pull
- **WHEN** the same selection query is pulled a second time within cache TTL
- **THEN** the response is served from the PostgreSQL cache with its data timestamp shown

#### Scenario: Slow external source
- **WHEN** one external source exceeds its timeout during a pull
- **THEN** the response returns partial results with per-source status instead of blocking
