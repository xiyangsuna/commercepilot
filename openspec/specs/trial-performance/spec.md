# trial-performance Specification

## Purpose

保证 CommercePilot 在慢连接（隧道/弱网）下首屏可用：静态资源压缩与强缓存、API 响应压缩、首屏请求分级，避免传输层延迟把真实后端性能掩盖成「页面卡」。

## Requirements

### Requirement: Static asset caching and compression
The trial frontend server SHALL serve hashed build assets with long-lived immutable
cache headers and SHALL compress text responses (brotli or gzip), while HTML entry
documents SHALL NOT be cached.

#### Scenario: Repeat visit loads assets from cache
- **WHEN** a returning browser requests a hashed asset under /assets/
- **THEN** the response carries `Cache-Control: public, max-age=31536000, immutable`
  and a compressed body when the client accepts compression

#### Scenario: HTML entry stays fresh
- **WHEN** a browser requests / or /admin.html
- **THEN** the response is not served from a long-lived cache

### Requirement: Compressed API responses
The backend SHALL gzip JSON responses larger than 1 KB when the client accepts gzip.

#### Scenario: Large JSON payload compressed
- **WHEN** a client requests a JSON endpoint with `Accept-Encoding: gzip`
- **THEN** the response carries `Content-Encoding: gzip`

### Requirement: First-paint request tiering
The ops frontend SHALL load core overview data (summary, tickets, runs, hotspots)
immediately and SHALL defer status-only data (data sources, connectors, automation
proposals) until after first paint, without blocking KPI rendering.

#### Scenario: Status data does not block KPIs
- **WHEN** the overview page mounts on a slow connection
- **THEN** KPI cards render from core data while status cards populate afterwards

### Requirement: Aggregated overview bootstrap
The backend SHALL provide GET /api/overview/bootstrap returning summary, tickets,
runs and hotspots in one response, and GET /api/overview/status returning automation
proposals plus connector and source status (null for operator role).

#### Scenario: Bootstrap returns all core sections
- **WHEN** an authenticated user requests /api/overview/bootstrap
- **THEN** the response contains summary, tickets, runs and hotspots sections

#### Scenario: Status hides admin sections from operator
- **WHEN** an operator requests /api/overview/status
- **THEN** connectors and sources are null while proposals are present

### Requirement: Frontend GET caching
The frontend API layer SHALL cache GET responses for 30 seconds and revalidate in
the background, so route switches render from cache without a network round trip.

#### Scenario: Route switch uses cache
- **WHEN** a user revisits a page within 30 seconds
- **THEN** data renders from cache immediately and refreshes silently

### Requirement: HTML-embedded bootstrap for signed-in users
The backend SHALL serve GET /app-shell returning index.html with the overview
bootstrap payload embedded as window.__CP_BOOTSTRAP__ when the request carries a
valid session cookie, and plain index.html otherwise. Embedded JSON MUST be
escaped so payload content cannot break out of the script element.

#### Scenario: Signed-in request gets embedded data
- **WHEN** a request with a valid session cookie hits /app-shell
- **THEN** the HTML contains window.__CP_BOOTSTRAP__ with summary/tickets/runs/hotspots

#### Scenario: Anonymous request gets plain shell
- **WHEN** a request without a session cookie hits /app-shell
- **THEN** the HTML contains no embedded bootstrap payload

#### Scenario: Frontend consumes embedded data without a bootstrap request
- **WHEN** the frontend starts with window.__CP_BOOTSTRAP__ present
- **THEN** the first overview bootstrap call resolves from cache with no network request

### Requirement: Nine-domain endpoint latency budget
The backend SHALL keep hot (repeat) GET responses for the nine-domain page data endpoints under 50ms median on a warm local instance, measured on an isolated port with a temporary database, so repeat page opens are millisecond-level and first-open latency is bounded only by transport.

#### Scenario: Hot repeat request is fast
- **WHEN** the same nine-domain GET endpoint is requested repeatedly on a warm instance
- **THEN** the median latency is under 50ms

#### Scenario: Slow endpoint root-caused and optimized
- **WHEN** an endpoint median exceeds 200ms in baseline measurement
- **THEN** its root cause is identified, an optimization is applied within the service layer, and before/after medians are recorded

### Requirement: Concurrency re-run
Core endpoints SHALL sustain concurrency 5 and 10 load runs with success rate and p95 reported, compared against the previous round (concurrency 5 at 100% success).

#### Scenario: Concurrency 5 and 10 reported
- **WHEN** the load re-run executes at concurrency 5 and 10
- **THEN** success rate and p95 are recorded for each tier
