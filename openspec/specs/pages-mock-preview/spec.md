# pages-mock-preview Specification

## Purpose

GitHub Pages 静态展示模式下 contract-mock 会话的本地 Mock 数据层：双入口（运营端 / 与管理后台 /admin.html）无后端可达、Mock 数据自洽且全程明示、写操作本地内存模拟、SSE 降级为静态，真实模式（后端会话）完全不受影响、后端不可达时仍显示未连接卡而不回退 Mock。

## Requirements

### Requirement: Mock data layer for static preview
The frontend SHALL serve a local mock dataset for data requests when the session source is contract-mock, covering the main pages of the operations frontend (today, products, orders, inventory, customers, support tickets, hotspots, business review, agent team center) and the admin console (governance overview and main admin pages), with response shapes aligned to the backend schemas.

#### Scenario: Pages visit without backend
- **WHEN** a visitor opens the GitHub Pages build (no backend) and logs in with a mock account
- **THEN** the main pages render populated content from the mock dataset instead of the backend-disconnected card

#### Scenario: Mock data is internally consistent
- **WHEN** mock orders, tickets, review numbers and team runs are displayed
- **THEN** orders reference mock products, tickets reference mock orders, review totals match the mock order aggregates, and pending-approval counts match the mock team run records

### Requirement: Mock data is visibly labeled
The UI SHALL display a visible "演示数据（Mock）" indicator (header badge and footer/data-area labeling) whenever mock data is being shown, and mock data SHALL NOT be presented as real operational data.

#### Scenario: Mock session active
- **WHEN** a contract-mock session is active
- **THEN** the header shows the mock badge and the page footer states that the data is demonstration data

### Requirement: Write operations simulated in memory
In mock mode, write operations SHALL be simulated in local memory with visible feedback indicating demonstration mode, and SHALL NOT claim to have persisted data to a server.

#### Scenario: Approving a ticket in mock mode
- **WHEN** the user approves a support ticket reply in mock mode
- **THEN** the UI reflects the state change locally and indicates the change is a demonstration that is not saved to a server

### Requirement: Dual entry points reachable on static hosting
Both entry points (operations `/` and admin `/admin.html`) SHALL be usable on pure static hosting: mock admin can enter the admin console, and mock operator is rejected from the admin console with the same role-guard behavior as real mode.

#### Scenario: Operator opens admin entry
- **WHEN** a mock operator session opens /admin.html
- **THEN** the role guard rejects access and explains the admin console is admin-only

### Requirement: Live layer degrades to static in mock mode
In mock mode, the SSE live layer SHALL NOT open real event-stream connections or spam reconnect messages; the live status SHALL indicate demonstration mode.

#### Scenario: Mock session with live components mounted
- **WHEN** pages with live subscriptions render under a mock session
- **THEN** no EventSource connection to the backend is attempted and the status pill shows demonstration mode

### Requirement: Real mode unaffected
Mock dispatch SHALL activate only for contract-mock sessions. With a real backend session, requests SHALL go to the real API, mock responses SHALL NOT be written into the real GET cache, and a temporarily unreachable backend SHALL still show the disconnected card rather than falling back to mock data.

#### Scenario: Real session, backend down
- **WHEN** a backend-source session is active and the health probe fails
- **THEN** the UI shows the backend-disconnected card and does not display mock data

### Requirement: Demonstration flow walkable
The demonstration flow selection → deep analysis (including loop-round display) → listing materials → support handling → business review SHALL be walkable end-to-end in mock mode, with key buttons producing visible local feedback.

#### Scenario: Walking the demo flow
- **WHEN** the user runs selection analysis, opens deep analysis, generates listing material, handles a support ticket and opens business review in mock mode
- **THEN** each step renders results and the next step can be reached without dead ends or raw errors

### Requirement: Mobile viewport usable
Main pages SHALL render without horizontal overflow or unreadable layout at a 375px viewport in mock mode.

#### Scenario: 375px inspection
- **WHEN** main pages are opened at 375px width
- **THEN** content remains readable and navigable with the mock indicator visible
